"""Service Mode owns shared receiver files. Widgets never own this directory."""
from hashlib import sha256
from pathlib import Path
import re

from .picker_unload import PICKER_MAX_FILES, inline_claim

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
    mounted = sd.get('mounted')
    assets = handoff.get('wifi_assets') if mounted is True else None
    free = sd.get('free_kib') if mounted is True else None
    return {'netrunner_wifi': wifi, 'sd_mounted': mounted,
            'sd_writable': sd.get('writable') if mounted is True else None,
            'sd_free_mib': free // 1024 if type(free) is int and free >= 0 else None,
            'wifi_assets': assets if assets in ('verified', 'absent', 'unverified') else None,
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
        if [ -e "$pack/S99ar8030.orig" ]; then
            pid=$(pidof ar_ldy_gnd || :)
            case "$pid" in ''|*[!0-9]*) echo PACK_RESTART_REQUIRED; exit 0;; esac
            if ! grep -Fq "$new" "/proc/$pid/maps"; then
                echo PACK_RESTART_REQUIRED
                exit 0
            fi
        fi
        echo PACK_VERIFIED
        exit 0
    fi
fi
if [ ! -e "$old" ]; then
    sum=$(sha256sum "$init")
    echo "PACK_INPUT_REQUIRED ${{sum%% *}}"
    exit 0
fi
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
{inline_claim()}
tmp=
cleanup() {{
    if [ -n "$tmp" ]; then rm -f "$tmp"; fi
    unlock_picker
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


def verified_mirror(data):
    return len(data) == 17720 and sha256(data).hexdigest() == _TAP_HASH


def mirror_payload():
    """The Windows publish contains the library even with an empty widget library."""
    path = Path(__file__).resolve().parents[1] / 'runtime/device_tools/service/max-uart2-v1' / _TAP
    if path.is_symlink() or not path.is_file():
        raise ValueError('Missing UART mirror')
    with path.open('rb') as stream:
        data = stream.read(17721)
    if not verified_mirror(data):
        raise ValueError('Unverified UART mirror')
    return data


def fresh_install(boot, expected):
    """Install from the verified build input. Never restart the receiver or Ground."""
    if (not re.fullmatch(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', boot)
            or not re.fullmatch(r'[a-f0-9]{64}', expected)):
        raise ValueError('Invalid UART installation evidence')
    return rf"""(
set -eu
umask 022
parent=/usrdata/ascent
pack=$parent/widget-deps-v1
new=$pack/{_TAP}
init=/etc/init.d/S99ar8030
orig=$pack/S99ar8030.orig
vendor={expected}
check() {{
    test -f "$1" && test ! -L "$1" || exit 7
    sum=$(sha256sum "$1")
    test "${{sum%% *}}" = "$2" || exit 7
}}
stock() {{
    test "$(cat /proc/sys/kernel/random/boot_id)" = {boot}
    test "$(readlink -f "$init")" = "$init"
    test -x "$init"
    check "$init" "$vendor"
    for f in "$parent/native-widgets-v1/native-start.sh" /tmp/fpvdata/bin/GlassesUI \
             "$parent/widgets/picker/.install-lock" "$parent/widgets/picker/{_TAP}"; do
        test ! -e "$f" && test ! -L "$f" || exit 7
    done
}}
stock
test "$(grep -Fc 'nice -n -6 /ar8030soc/ar_ldy_gnd' "$init")" = 1
if grep -Fq LD_PRELOAD "$init"; then exit 7; else test "$?" = 1; fi
for f in "$parent" "$pack"; do
    test ! -L "$f"
    test "$(readlink -f "$f")" = "$f"
    if [ ! -d "$f" ]; then mkdir "$f"; fi
done
for f in "$new" "$orig"; do test ! -L "$f"; done
if [ -e "$new" ]; then check "$new" {_TAP_HASH}; fi
if [ -e "$orig" ]; then check "$orig" "$vendor"; fi
asset=
backup=
tmp=
cleanup() {{
    for f in "$asset" "$backup" "$tmp"; do
        if [ -n "$f" ]; then rm -f "$f"; fi
    done
}}
trap cleanup EXIT
asset=$(mktemp "$pack/.uart.XXXXXX")
cat > "$asset"
check "$asset" {_TAP_HASH}
chmod 755 "$asset"
backup=$(mktemp "$pack/.vendor.XXXXXX")
cat "$init" > "$backup"
check "$backup" "$vendor"
chmod 755 "$backup"
tmp=$(mktemp /etc/init.d/.ascent-deps.XXXXXX)
render() {{
    sed "s|nice -n -6 /ar8030soc/ar_ldy_gnd|LD_PRELOAD=$new nice -n -6 /ar8030soc/ar_ldy_gnd|" "$backup"
}}
render > "$tmp"
test -s "$tmp"
grep -Fq "LD_PRELOAD=$new nice -n -6 /ar8030soc/ar_ldy_gnd" "$tmp"
sh -n "$tmp"
chmod 755 "$tmp"
test -x "$tmp"
stock
if [ ! -e "$new" ]; then ln "$asset" "$new"; fi
if [ ! -e "$orig" ]; then ln "$backup" "$orig"; fi
check "$new" {_TAP_HASH}
check "$orig" "$vendor"
sync
stock
mv "$tmp" "$init"
tmp=
sync
render | cmp -s - "$init"
test -x "$init"
echo PACK_RESTART_REQUIRED
)"""
