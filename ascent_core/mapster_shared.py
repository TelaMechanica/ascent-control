"""Mapster ownership on the shared first-generation Ascent VRX widget host."""

from hashlib import sha256
import re

from .mapster_status import classic_boot_guard

TRANSFER_SHA256 = 'fe46b3d5e3de8a3ff1aaac82fd1497bcaf9ce1a338094cb093aa17e130781035'
_BOOT = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')


def verified_engine_transfer(command, data):
    """Only allow the complete reviewed tar on the exact install command."""
    match = _BOOT.search(command) if isinstance(command, str) else None
    return bool(match and isinstance(data, bytes) and len(data) == 1003520
                and sha256(data).hexdigest() == TRANSFER_SHA256
                and command == action_command(match[0], 'install'))


_CHECK = r"""
umask 077
root=/usrdata/ascent/native-widgets-v1
state=/usrdata/ascent/widget_state
lock=/tmp/ascent-native-supervisor
lease=/tmp/ascent_native_widgets.enable
marker="$state/mapster.enabled"
engine="$root/ascent_map_engine"
bridge="$root/ascent_runtime_bridge"
engine_sha=914fec10502d3eeb99cee9b99f5b7fd31535ef59b07038d15cbb471316881ebe
bridge_sha=894f2c9a55eb0d56f37363778bd8ca488628a8a5f71cda84a5deda649c9eb47c
regular() { [ -f "$1" ] && [ ! -L "$1" ]; }
absent() { [ ! -e "$1" ] && [ ! -L "$1" ]; }
directory() { [ -d "$1" ] && [ "$(readlink -f "$1")" = "$1" ]; }
approved() {
    regular "$1" || return 1
    digest=$(sha256sum "$1") || return 1
    [ "${digest%% *}" = "$2" ]
}
# Only this identity is shared. Stock and Industrial use separate ownership.
directory "$root" &&
{ approved "$root/native-start.sh" df26872db8fec9520523a45f4394be6fef504140c3499b9e27e8237f40ce3507 ||
  approved "$root/native-start.sh" 13c85c672112fbf1e1e2daa794c6cf1a35fb90b6d7ad9310f454ebcf6d65b74d; } || exit 3
shared() {
    directory "$state" && regular "$root/.enabled" &&
    { { approved "$root/manifest.json" a8b6292b8bff3644f0914fe24a176450e0815aed65444e7680f70efb467b7b72 &&
        approved "$root/payload.sha256" 71baf3022c331b48b9c3cb79cd408b8c0f40d576ade8f97a03f435c3e40a6df8; } ||
      { approved "$root/manifest.json" dbe276b3a23d0ce169ec901c55b5301bbc02555a33e00cda05c6d23060264622 &&
        approved "$root/payload.sha256" 7e8a64af122a603e03a784a9c3865ef8c61fbd65145f8af304b47077b9aedc41; } ||
      { approved "$root/manifest.json" 2529ab691edb4a4e2263ec517b26fafc6bfa67c0a858f859ac82f39a312a0c8c &&
        approved "$root/payload.sha256" e3cf653ec7b2e79124b072eee8d1c40e37580f9bc06038f3d04256b6d24e5347; } ||
      { approved "$root/manifest.json" 5e1f4e0f82b109be4743e01a831d953832694bb3fbc75e310e152270759246ba &&
        approved "$root/payload.sha256" 84c66b1f4619e5714a41d0c2f651b8eebd1cc3c69179e8ab58658c3626ba19e3; }; } &&
    (cd "$root" && while read -r expected name; do
        approved "$name" "$expected" || exit 1
        case "$name" in *.sh) [ -x "$name" ] || exit 1;; esac
    done <payload.sha256)
}
"""
_COMMON = _CHECK + r"""
shared || exit 5
marks="$state/.mapster-op"
available() {
    for existing in "$marks".*; do
        absent "$existing" && continue
        [ "$existing" != "$claim" ] || continue
        directory "$existing" || return 1
        proc=${existing##*.}
        case "$proc" in ''|*[!0-9]*|0) return 1;; esac
        [ ! -d "/proc/$proc" ] || return 1
    done
}
claim=''
"""

# Publish the PID as part of the directory name. A killed SSH session cannot
# strand an ownerless lock. Competing sessions see one another before writing.
_CLAIM = r"""
claim="$marks.$$"
temporary=''
transfer=''
mkdir "$claim" || exit 4
cleanup() {
    rc=$?
    trap - EXIT INT TERM HUP
    if [ -n "$temporary" ]; then rm -f "$temporary"; fi
    if [ -n "$transfer" ]; then rm -f "$transfer"; fi
    rm -f "$claim/ascent_map_engine" "$claim/ascent_runtime_bridge" "$claim/observer" "$claim/patch"
    rmdir "$claim"
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 74' INT TERM HUP
available || exit 4
shared || exit 5
"""

_OBSERVE = r"""
supervisor() {
    directory "$lock" && regular "$lock/pid" && regular "$lease" || return 1
    owner=$(cat "$lock/pid") || return 1
    case "$owner" in ''|*[!0-9]*|0|1) return 1;; esac
    [ "$(tr '\000' ' ' < "/proc/$owner/cmdline")" = "/bin/sh $root/native-start.sh supervise " ]
}
observe() {
    installed=0
    for binary in "$engine" "$bridge"; do
        absent "$binary" && continue
        if [ "$binary" = "$engine" ]; then pin=$engine_sha; else pin=$bridge_sha; fi
        approved "$binary" "$pin" && [ -x "$binary" ] || exit 5
        installed=$((installed+1))
    done
    absent "$marker" || regular "$marker" || exit 5
    owner=''
    if ! absent "$lock"; then supervisor || exit 5; fi
    have_engine=no
    have_bridge=no
    for exe in /proc/[0-9]*/exe; do
        path=$(readlink "$exe" 2>/dev/null) || continue
        case "$path" in
            "$engine") [ "$have_engine" = no ] || exit 5; have_engine=yes;;
            "$bridge") [ "$have_bridge" = no ] || exit 5; have_bridge=yes;;
            "$engine (deleted)"|"$bridge (deleted)") exit 5;;
            *) continue;;
        esac
        [ -n "$owner" ] && [ "$exe" -ef "$path" ] &&
            [ "$(awk '/^PPid:/ {print $2}' "${exe%/*}/status")" = "$owner" ] || exit 5
    done
    result=MAPSTER_SHARED_PARTIAL
    if [ "$installed" = 2 ] && regular "$marker" &&
       [ "$have_engine:$have_bridge" = yes:yes ] && absent "$lock/mapster.stopped"; then
        result=MAPSTER_SHARED_RUNNING
    elif [ "$installed" = 0 ] && absent "$marker" && [ "$have_engine:$have_bridge" = no:no ]; then
        result=MAPSTER_SHARED_ABSENT
    fi
}
"""

_INSTALL = r"""
transfer=$(mktemp /tmp/.mapster-input.XXXXXX)
cat > "$transfer"
approved "$transfer" fe46b3d5e3de8a3ff1aaac82fd1497bcaf9ce1a338094cb093aa17e130781035 || exit 5
tar -xf "$transfer" -C "$claim"
rm "$transfer"
transfer=''
approved "$claim/ascent_map_engine" "$engine_sha" &&
approved "$claim/ascent_runtime_bridge" "$bridge_sha" || exit 5
for name in ascent_map_engine ascent_runtime_bridge; do
    if absent "$root/$name"; then
        chmod 755 "$claim/$name"
        ln "$claim/$name" "$root/$name"
    fi
done
observe
[ "$installed" = 2 ] || exit 5
if absent "$marker"; then (set -C; : > "$marker"); fi
sync
/bin/sh "$root/native-start.sh" start </dev/null
# start publishes the owner before it finishes checking the host and acquiring the lease.
attempt=0
until supervisor; do
    [ "$attempt" -lt 4 ] || exit 6
    sleep 1
    attempt=$((attempt+1))
done
attempt=0
while :; do
    observe
    [ "$result" != MAPSTER_SHARED_RUNNING ] || break
    [ "$attempt" -lt 12 ] || exit 6
    sleep 1
    attempt=$((attempt+1))
done
"""

_UNLOAD = r"""
if ! absent "$lock"; then
    supervisor || exit 5
    if regular "$lock/mapster.stopped"; then rm "$lock/mapster.stopped"; fi
    absent "$lock/mapster.stopped" || exit 5
fi
if regular "$marker"; then rm "$marker"; fi
attempt=0
while :; do
    observe
    if [ "$have_engine:$have_bridge" = no:no ] &&
       { absent "$lock" || regular "$lock/mapster.stopped"; }; then break; fi
    [ "$attempt" -lt 12 ] || exit 6
    sleep 1
    attempt=$((attempt+1))
done
absent "$marker" && shared || exit 5
for binary in "$engine" "$bridge"; do
    absent "$binary" && continue
    if [ "$binary" = "$engine" ]; then pin=$engine_sha; else pin=$bridge_sha; fi
    approved "$binary" "$pin" || exit 5
    rm "$binary"
done
sync
observe
[ "$result" = MAPSTER_SHARED_ABSENT ] || exit 6
"""


def interrupted_command(boot_id):
    """Identify an interrupted prefix of a supported shared startup change.

    The transfer writes the four changed files in a fixed order, so a prefix is
    recognised by its first changed file already advanced while its last is not.
    This read does not authorize a write. The transfer worker also checks all
    unchanged files, directory ownership and the current boot under its lock.
    """
    return 'set -eu\n' + classic_boot_guard(boot_id) + _CHECK + r"""
directory "$state" && regular "$root/.enabled" || exit 5
if approved "$root/native-start.sh" 13c85c672112fbf1e1e2daa794c6cf1a35fb90b6d7ad9310f454ebcf6d65b74d &&
   approved "$root/payload.sha256" 84c66b1f4619e5714a41d0c2f651b8eebd1cc3c69179e8ab58658c3626ba19e3; then
    echo STARTUP_INTERRUPTED
    exit 0
fi
# Current display transition (shared 1.2.11 -> 1.2.12): the Qt overlay is written
# first and payload.sha256 last, so the new overlay beside the prior payload is a
# genuine interrupted prefix (overlay, ui-launch.sh and manifest.json in order)
# that the transfer worker can still complete.
if approved "$root/libascent_native_qt_overlay.so" 38e8e407c6e865db2150a75196c47f4f480b23295ff6391cc775e6e52af2a851 &&
   approved "$root/payload.sha256" e3cf653ec7b2e79124b072eee8d1c40e37580f9bc06038f3d04256b6d24e5347; then
    echo STARTUP_INTERRUPTED
    exit 0
fi
# Prior observer transition (shared 1.2.10 -> 1.2.11): the launcher is added
# before payload.sha256 advances past the 1.2.10 manifest.
approved "$root/uart-launch.sh" 7f11572a2ff9bf8b5d813a22c0ec9e14b6223e6a1d78c8428bc9a699f564940c || exit 5
approved "$root/payload.sha256" 7e8a64af122a603e03a784a9c3865ef8c61fbd65145f8af304b47077b9aedc41 || exit 5
approved "$root/manifest.json" dbe276b3a23d0ce169ec901c55b5301bbc02555a33e00cda05c6d23060264622 ||
    approved "$root/manifest.json" 2529ab691edb4a4e2263ec517b26fafc6bfa67c0a858f859ac82f39a312a0c8c || exit 5
echo STARTUP_INTERRUPTED
"""


def inventory_command(boot_id):
    guard = classic_boot_guard(boot_id)
    return ('set -eu\n' + guard + _COMMON + _OBSERVE + 'available || exit 4\nobserve\n'
            + guard + 'echo "$result"\n')


def action_command(boot_id, action):
    guard = classic_boot_guard(boot_id)
    step = {'install': _INSTALL, 'unload': _UNLOAD}[action]
    return ('set -eu\n' + guard + _COMMON + _CLAIM + _OBSERVE + 'observe\n' + step
            + guard + 'echo "$result"\n')

_ATTACH = r"""
fpv=/usrdata/fpv
gui="$fpv/gui_run.sh"
launcher="$fpv/fpv_gnd_run.sh"
gui_stock=d6cba209b085430e7af8493ba19cbd09b6d15c23ae8169acde4a68afaf549de5
gui_native=fa6968282c7e80835f079beceed6f5b793ea0bd2754ed5a10bd8408ad02d9eef
gnd_stock=4702a8049dfe33956610913d96b6f55386216333a419a991c58ceae3a2c818d7
gnd_native=f64dc6ba29f4118b2ff42ebe907ec0c71544a9890d9e5234df640442d235b93f
directory "$fpv" && approved "$root/gui_run.native.sh" "$gui_native" || exit 5
if approved "$fpv/ar_ldy_gnd" 1abc70673b05110c79833d85e9e066193f4c10f962c18e26805f1fe88699ae19; then
    approved /tmp/fpvdata/bin/GlassesUI 4da6a97374139187246fd7b0869720ccafb5c8cf531951d72a5c1c03b5022b06 || exit 5
elif approved "$fpv/ar_ldy_gnd" 28d82894a1e11f3ae59b69b1ee6d53e975bce725e0283c25e55269c620a7b99d; then
    approved /tmp/fpvdata/bin/GlassesUI b05695c528c7e582eeb51324c63b01c6ff2767c377cc66bf78dad0353b92d935 || exit 5
else
    exit 5
fi
check_boot() {
    [ -x "$1" ] || exit 5
    if approved "$1" "$3"; then
        approved "$4" "$2" || exit 5
    else
        approved "$1" "$2" || exit 5
        absent "$4" || approved "$4" "$2" || exit 5
    fi
}
attach() {
    if approved "$1" "$3"; then return; fi
    approved "$1" "$2" || exit 5
    if absent "$4"; then
        temporary=$(mktemp "$root/.boot.XXXXXX")
        cp -p "$1" "$temporary"
        approved "$temporary" "$2" || exit 5
        ln "$temporary" "$4"
        rm "$temporary"
        temporary=''
    fi
    approved "$4" "$2" || exit 5
    temporary=$(mktemp "$fpv/.boot.XXXXXX")
    cp -p "$1" "$temporary"
    cat "$5" > "$temporary"
    /bin/sh -n "$temporary"
    approved "$temporary" "$3" && approved "$1" "$2" || exit 5
    sync
    mv -f "$temporary" "$1"
    temporary=''
    sync
}
gb="$root/gui_run.original.sh"
lb="$root/fpv_gnd_run.original.sh"
check_boot "$gui" "$gui_stock" "$gui_native" "$gb"
check_boot "$launcher" "$gnd_stock" "$gnd_native" "$lb"
if approved "$launcher" "$gnd_stock"; then
    cat > "$claim/observer" <<'OBSERVER'
# ascent-native-rc-observer-v1 (passive mirror, stock fallback)
if [ -x /usrdata/ascent/native-widgets-v1/uart-launch.sh ]; then
    nice -n -2 /bin/sh /usrdata/ascent/native-widgets-v1/uart-launch.sh --board_type $board_type --board_ver $board_ver --rf_board $RF_BOARD &
else
    nice -n -2 ./ar_ldy_gnd --board_type $board_type --board_ver $board_ver --rf_board $RF_BOARD &
fi
OBSERVER
    awk -v replacement="$claim/observer" '
    $0 == "nice -n -2 ./ar_ldy_gnd --board_type $board_type --board_ver $board_ver --rf_board $RF_BOARD &" {
        count++
        while ((rc = getline text < replacement) > 0) print text
        if (rc < 0) exit 1
        close(replacement)
        next
    }
    {print}
    END {if (count != 1) exit 1}' "$launcher" > "$claim/patch"
    approved "$claim/patch" "$gnd_native" || exit 5
fi
attach "$launcher" "$gnd_stock" "$gnd_native" "$lb" "$claim/patch"
attach "$gui" "$gui_stock" "$gui_native" "$gb" "$root/gui_run.native.sh"
approved "$gui" "$gui_native" && approved "$launcher" "$gnd_native" &&
approved "$gb" "$gui_stock" && approved "$lb" "$gnd_stock" || exit 5
"""


def boot_command(boot_id):
    """Attach both verified hooks or finish a prior interrupted attachment."""
    guard = classic_boot_guard(boot_id)
    return ('set -eu\n' + guard + _COMMON + _CLAIM + _ATTACH
            + guard + 'echo SHARED_WIDGET_BOOT_ATTACHED\n')


# Both imported ZIPs are checked by the host. Never send arbitrary archives
# through the widget channel or run the legacy supervisor after conversion.
HOST_TRANSFER = 'd318a93849110b82266e6f22afa17733d492e703cb9e8ff0e9251dbc2e0f3c89'


def upgrade_payload(library, archives):
    from io import BytesIO
    from zipfile import ZipFile
    from . import picker_unload as picker
    from .mapster_status import _receiver_transfer, shared_engine_transfer
    from .service_access import AccessDenied
    if sha256(shared_engine_transfer(archives)).hexdigest() != TRANSFER_SHA256:
        raise AccessDenied('MAPSTER_REVIEWED_PACKAGE_REQUIRED')
    assets = picker._classic_assets(library)
    with ZipFile(BytesIO(assets[picker.OSD_HOST])) as host:
        files = {name: host.read(name) for name in sorted(host.namelist())}
    with ZipFile(BytesIO(assets[picker.OSD_KIT])) as kit:
        files.update({name: kit.read(name) for name in sorted(picker.CLASSIC_FILES)})
    data = _receiver_transfer(files)
    if sha256(data).hexdigest() != HOST_TRANSFER:
        raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED')
    return data


#: The current shared Mapster release and the retained predecessor whose receipt
#: must still be recognized. Both desktop providers are byte-identical, so the
#: installed release is distinguished by its receipt, never by the provider hash.
SHARED_VERSION = '1.2.10'
SHARED_PREDECESSOR = '1.2.9'


def shared_pair(*, prior=False, version=SHARED_VERSION):
    from .mapster_status import _CLASSIC_COMPONENTS, industrial_pair
    from dataclasses import replace
    from .reviewed_views import SHARED_MAPSTER, STATUS_MAPSTER, PANEL_MAPSTER
    pair = replace(industrial_pair(), bundle_sha256=TRANSFER_SHA256, files=_CLASSIC_COMPONENTS)
    if prior:
        return pair
    provider = {SHARED_VERSION: PANEL_MAPSTER, '1.2.9': STATUS_MAPSTER, '1.2.8': SHARED_MAPSTER, '1.2.7': SHARED_MAPSTER}[version]
    return replace(pair, version=version, provider_sha256=provider.digest)


def verified_upgrade(command, data):
    match = _BOOT.search(command) if isinstance(command, str) else None
    return bool(match and isinstance(data, bytes) and len(data) == 235520
                and sha256(data).hexdigest() == HOST_TRANSFER and command == upgrade_command(match[0]))


_UPGRADE_LAYOUT = r"""
parent=/usrdata/ascent
prior="$parent/.industrial-before-shared"
state="$parent/widget_state"
test "$(readlink -f "$parent")" = "$parent"
awk '$2=="/usrdata" && $4 ~ /^rw,/ {ok=1} END {exit !ok}' /proc/mounts
for f in "$prior" "$state/picker.enabled" "$state/mapster.enabled" "$parent/.picker-release-v1" "$parent/.mapster-release-v1"; do
    test ! -e "$f" && test ! -L "$f" || exit 1
done
if [ -e "$state" ] || [ -L "$state" ]; then
    test -d "$state" && test "$(readlink -f "$state")" = "$state" || exit 1
fi
check_hash() {
    test -f "$1" && test ! -L "$1" && test "$(sha256sum "$1" | cut -d' ' -f1)" = "$2"
}
check_hash gui_run.original.sh d6cba209b085430e7af8493ba19cbd09b6d15c23ae8169acde4a68afaf549de5
check_hash fpv_gnd_run.original.sh 4702a8049dfe33956610913d96b6f55386216333a419a991c58ceae3a2c818d7
check_hash /usrdata/fpv/gui_run.sh fa6968282c7e80835f079beceed6f5b793ea0bd2754ed5a10bd8408ad02d9eef
check_hash /usrdata/fpv/fpv_gnd_run.sh f64dc6ba29f4118b2ff42ebe907ec0c71544a9890d9e5234df640442d235b93f
test -d layout && test ! -L layout
for entry in layout/* layout/.[!.]* layout/..?*; do
    test ! -L "$entry" || exit 1
    test ! -e "$entry" || test -f "$entry" || exit 1
done
test "$(du -sk layout | cut -f1)" -lt 256
test "$space" -ge 2048
command -v flock >/dev/null
"""


def upgrade_command(boot_id):
    from .mapster_status import _INDUSTRIAL_ACTIVE, _INDUSTRIAL_STOP, INDUSTRIAL_ROOT
    from .picker_unload import classic_pair
    guard = classic_boot_guard(boot_id)
    # Prepare and verify everything first. The originals stay intact under
    # a fixed recovery name. No hooks, card contents or user config are edited.
    prepare = r"""
umask 077
exec 9<"$parent"
flock -n 9
work=$(mktemp -d "$parent/.shared-prepare.XXXXXX")
candidate="$work/next"
mkdir "$candidate"
phase=preparing
cleanup() {
    code=$?
    trap - EXIT INT HUP TERM
    if [ "$phase" = switched ]; then
        if [ -e "$owner" ]; then /bin/sh "$root/native-start.sh" stop 9<&- || exit 74; fi
        test ! -e "$owner" || exit 74
        mv "$root" "$candidate" || exit 74
        phase=retired
    fi
    if [ "$phase" = retired ]; then
        test ! -e "$root" && mv "$prior" "$root" || exit 74
        phase=stopped
    fi
    if [ "$phase" = stopped ]; then
        for name in picker mapster; do
            mark="$state/$name.enabled"
            if [ -f "$mark" ] && [ "$mark" -ef "$work/$name.enabled" ]; then rm "$mark"; fi
            receipt="$parent/.$name-release-v1"
            if [ -f "$receipt" ] && [ "$receipt" -ef "$work/$name.receipt" ]; then rm "$receipt"; fi
        done
        touch "$root/.enabled"
        /bin/sh "$root/native-start.sh" start 9<&- || exit 74
    fi
    rm -rf "$work"
    exit "$code"
}
trap cleanup EXIT
trap 'exit 73' INT HUP TERM
tar -xf - -C "$candidate"
chmod 755 "$candidate"/*.sh "$candidate"/ascent_picker_*
for name in ascent_map_engine ascent_runtime_bridge gui_run.original.sh fpv_gnd_run.original.sh; do
    cp -p "$root/$name" "$candidate/$name"
done
check_hash "$candidate/native-start.sh" 13c85c672112fbf1e1e2daa794c6cf1a35fb90b6d7ad9310f454ebcf6d65b74d
check_hash "$candidate/payload.sha256" 71baf3022c331b48b9c3cb79cd408b8c0f40d576ade8f97a03f435c3e40a6df8
check_hash "$candidate/manifest.json" a8b6292b8bff3644f0914fe24a176450e0815aed65444e7680f70efb467b7b72
(cd "$candidate" && sha256sum -c payload.sha256 >/dev/null)
mkdir -p "$state"
: > "$work/picker.enabled"
: > "$work/mapster.enabled"
: > "$candidate/.enabled"
"""
    for pair in (classic_pair(), shared_pair()):
        for name, digest in pair.files.items():
            prepare += f'check_hash "$candidate/{name}" {digest}\n'
        prepare += (f"""printf '%s' '{pair.document}' > "$work/{pair.widget}.receipt"
check_hash "$work/{pair.widget}.receipt" {pair.digest}
""")
    switch = r"""
phase=stopped
cp -R "$root/layout" "$candidate/layout"
cd "$parent"
for name in picker mapster; do
    ln -T "$work/$name.enabled" "$state/$name.enabled"
    ln -T "$work/$name.receipt" "$parent/.$name-release-v1"
done
sync
test ! -e "$prior" && test ! -L "$prior" || exit 1
mv "$root" "$prior"
phase=retired
mv "$candidate" "$root"
phase=switched
sync
/bin/sh "$root/native-start.sh" start 9<&- </dev/null
cd "$root"
attempt=0
while ! picker_check STATUS status 1; do
    test "$attempt" -lt 6
    sleep 1
    attempt=$((attempt+1))
done
"""
    return (guard + _INDUSTRIAL_ACTIVE + _UPGRADE_LAYOUT + prepare + guard +
            _INDUSTRIAL_STOP.replace('echo INDUSTRIAL_PAIR_STOPPED', '') + switch +
            '(\n' + classic_pair().verify(INDUSTRIAL_ROOT) + ') >/dev/null\n(\n' +
            shared_pair().verify(INDUSTRIAL_ROOT) + ') >/dev/null\n' +
            'test "$(\n' + inventory_command(boot_id) + ')" = MAPSTER_SHARED_RUNNING\n' +
            guard + 'phase=done\necho SHARED_UPGRADE_VERIFIED\n')


ROOT = '/usrdata/ascent/native-widgets-v1'


def upgrade(boot_id, data, dispatch):
    from .service_access import AccessDenied
    command = upgrade_command(boot_id)
    if not verified_upgrade(command, data):
        raise AccessDenied('MAPSTER_CLASSIC_TRANSFER_UNVERIFIED')
    reply = dispatch(command, data)
    if reply.get('rc') != 0 or reply.get('stdout') != 'SHARED_UPGRADE_VERIFIED\n':
        raise AccessDenied('MAPSTER_CLASSIC_MIGRATION_UNCONFIRMED')
    return dict(ok=True, state='stock_loaded', installed_version=SHARED_VERSION, runtime_active=True)
