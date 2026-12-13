"""Service Mode owns shared receiver files. Widgets never own this directory."""
from .picker_unload import PICKER_MAX_FILES

_TAP = 'libascent_uart_mirror_tap.so'
_TAP_HASH = PICKER_MAX_FILES[_TAP]


def storage_checks(handoff):
    """Report live evidence separately from the requirements of a future map."""
    sd = handoff.get('sd') or {}
    if sd.get('mounted') is False:
        wifi = 'insert_sd'
    elif sd.get('mounted') is not True:
        wifi = 'check_mount'
    elif handoff.get('wifi_assets') == 'verified':
        wifi = 'verified'
    else:
        wifi = 'check_wifi_assets'
    return {'netrunner_wifi': wifi, 'sd_writable': sd.get('writable'),
            'mapster_maps': 'check_dataset_capacity'}


# Adopt only an exact, already installed UART2 mirror. Hard-linking preserves
# the inode in Ground and both telemetry streams. Never restart a stock process.
# A retry after interruption sees either the old hook or the complete new one.
MAX_UART2 = rf"""(
set -eu
parent=/usrdata/ascent
picker=$parent/widgets/picker
pack=$parent/widget-deps-v1
old=$picker/{_TAP}
new=$pack/{_TAP}
init=/etc/init.d/S99ar8030
orig=$picker/S99ar8030.orig
for f in "$parent" "$init"; do test "$(readlink -f "$f")" = "$f"; done
test -f "$init" && test -x "$init" || exit 7
test ! -L "$pack"
test ! -L "$new"
test ! -e /usrdata/ascent/native-widgets-v1/native-start.sh
test ! -e /tmp/fpvdata/bin/GlassesUI
verify() {{
    test -f "$1" || exit 7
    sum=$(sha256sum "$1")
    test "${{sum%% *}}" = {_TAP_HASH} || exit 7
}}
if [ -e "$new" ]; then
    verify "$new"
    if grep -Fq "LD_PRELOAD=$new nice -n -6 /ar8030soc/ar_ldy_gnd" "$init"; then
        test "$(grep -Fc '{_TAP}' "$init")" = 1
        echo PACK_VERIFIED
        exit 0
    fi
fi
if [ ! -e "$old" ]; then echo PACK_INPUT_REQUIRED; exit 0; fi
for f in "$old" "$orig"; do
    test "$(readlink -f "$f")" = "$f"
    test -f "$f"
done
verify "$old"
test "$(grep -Fc 'nice -n -6 /ar8030soc/ar_ldy_gnd' "$orig")" = 1
if grep -Fq LD_PRELOAD "$orig"; then exit 7; else test "$?" = 1; fi
render() {{
    sed "s|nice -n -6 /ar8030soc/ar_ldy_gnd|LD_PRELOAD=$1 nice -n -6 /ar8030soc/ar_ldy_gnd|" "$orig"
}}
render "$old" | cmp -s - "$init"
mkdir "$picker/.install-lock"
tmp=
cleanup() {{
    if [ -n "$tmp" ]; then rm -f "$tmp"; fi
    rmdir "$picker/.install-lock"
}}
trap cleanup EXIT
if [ ! -d "$pack" ]; then mkdir "$pack"; fi
if [ ! -e "$new" ]; then ln "$old" "$new"; fi
test "$new" -ef "$old"
verify "$new"
sync
tmp=$(mktemp /etc/init.d/.ascent-deps.XXXXXX)
render "$new" > "$tmp"
test -s "$tmp"
sh -n "$tmp"
chmod 755 "$tmp"
render "$old" | cmp -s - "$init"
mv "$tmp" "$init"
tmp=
sync
render "$new" | cmp -s - "$init"
verify "$new"
echo PACK_ADOPTED
)"""
