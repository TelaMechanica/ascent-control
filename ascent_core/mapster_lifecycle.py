"""Engine-only Max WF lifecycle on a verified, already provisioned shared platform."""
from hashlib import sha256
import re

from .mapster_inventory import RELEASES, STATUS_CLOCK, supported_versions
from .service_access import AccessDenied
from .widget_release import PairedRelease
from .widget_sdk import PackageInvalid, verify_release_payload

VERSION = '1.2.3'
SETTINGS_VERSION = '1.2.4'
_SETTINGS_PROVIDER = '7f3b48eb266e973517d37c88b0be0d4ed93c6550efc20f3104eeb5edd05d9b72'
PREVIOUS_VRX_VERSION = '1.2.5'
VRX_VERSION = '1.2.6'
_VRX_PROVIDER = '0ab5883c523ab710d7ab5e22798e90cf26b81fc5185ea519668a8487c7540140'
MAPSTER_MAX_PROVIDERS = ('ascent-mapster-bench-6aad8ce.zip', 'ascent-mapster-bench-545bc90.zip', 'ascent-mapster-bench-b622635.zip',
                         'ascent-mapster-bench-aa382a8.zip')
MAPSTER_MAX_RECEIVER_ARCHIVE = 'ascent-mapster-max-1.2.3.zip'
_PROVIDER = '80ff5239e3b138c66664274f691924e823556e5d8d00d7ef0bca6540de3c1012'
_RECEIVER = 'fea8f474538f8e309744f02386e61332fc127b29105d49b86daecf015e82352c'
_ENGINE, _START, _HOOK, _BRIDGE, _OVERLAY = RELEASES[VERSION]
_FILES = {
    'receiver-package.json': '073a4a68a6bd6e28d835985103f58de74a4b7a500b33dbd7d51b171dee0ef369',
    'payload/ascent_map_engine': _ENGINE,
    'payload/ascent-start.sh': _START,
    'payload/S99zascent': _HOOK,
    'payload/ascent_runtime_bridge': _BRIDGE,
    'payload/libascent_frame_overlay.so': _OVERLAY,
}
_BOOT = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')


# Additional providers are installed once, before the desktop starts serving requests.
# The receiver component and every path it owns stay fixed for this adapter.
_EXTRA_PROVIDERS = {}


def providers():
    from .reviewed_views import INDUSTRIAL_MAPSTER
    return {VERSION: _PROVIDER, SETTINGS_VERSION: _SETTINGS_PROVIDER, PREVIOUS_VRX_VERSION: _VRX_PROVIDER,
            VRX_VERSION: INDUSTRIAL_MAPSTER.digest, **_EXTRA_PROVIDERS}


def paired_release(version=SETTINGS_VERSION):
    if version == VERSION or version not in providers():
        raise AccessDenied('WIDGET_PROVIDER_ARCHIVE_UNVERIFIED')
    return PairedRelease('mapster', 'max', version, VERSION, providers()[version],
                         _RECEIVER, {'bin/ascent_map_engine': _ENGINE, 'ascent-start.sh': _START,
                                     'bin/ascent_runtime_bridge': _BRIDGE,
                                     'bin/libascent_frame_overlay.so': _OVERLAY,
                                     'S99zascent': _HOOK})


def receipt_version(digest):
    return next((v for v in providers() if v != VERSION and paired_release(v).digest == digest), None)


def version_for_digest(digest):
    for version, expected in providers().items():
        if digest == expected:
            return version
    raise AccessDenied('WIDGET_PROVIDER_ARCHIVE_UNVERIFIED')


def provider_version(desktop):
    if not isinstance(desktop, bytes):
        raise AccessDenied('WIDGET_PROVIDER_ARCHIVE_UNVERIFIED')
    return version_for_digest(sha256(desktop).hexdigest())


def build_mapster_max_transfer(desktop, receiver):
    """Verify both zip files. Send only the engine, never an installer or shared asset."""
    provider_version(desktop)
    try:
        return verify_release_payload(receiver, archive_digest=_RECEIVER,
                                      file_digests=_FILES)['payload/ascent_map_engine']
    except PackageInvalid as exc:
        raise AccessDenied('MAPSTER_PAYLOAD_UNVERIFIED') from exc


# Use host-owned commands instead of the legacy desktop uninstall program:
# that program also deletes var/show_map. Never run the full launcher, which
# can restart the display and other services. BusyBox need not have stat.
_CHECK = r"""
root=/opt/ascent
state=/usrdata/ascent/widget_state
manifest=$root/ascent.manifest
receipt=$root/.mapster-release-v1
marker=$state/mapster.unloaded
lock=$root/.mapster-unload-lock
engine=$root/bin/ascent_map_engine
status=/tmp/ascent_map_status
hook=/etc/init.d/S99zascent
for d in "$root" "$root/bin" "$state" /etc/init.d; do
    test -d "$d"
    test "$(readlink -f "$d")" = "$d"
done
regular() { test -f "$1" && test ! -L "$1"; }
missing() { test ! -e "$1" && test ! -L "$1"; }
digest() {
    sum=$(sha256sum "$1") || return 1
    test "${sum%% *}" = "$2"
}
single_pid() {
    p=$(pidof "$1") || { test "$?" = 1 && return 0; return 1; }
    case "$p" in ''|*[!0-9]*) return 1;; esac
    test "$p" -gt 1 || return 1
    echo "$p"
}
owned() {
    test "$(readlink "/proc/$1/exe")" = "$engine" &&
        digest "/proc/$1/exe" @ENGINE@
}
inspect() {
    paired=no
    if ! missing "$receipt"; then
        regular "$receipt"
        sum=$(sha256sum "$receipt")
        current=${sum%% *}
        @EXPECTED@
        missing "$marker"
        paired=yes
    fi
    regular "$manifest"
    regular "$hook"
    test -x "$hook"
    digest "$hook" @HOOK@
    for f in ascent-start.sh bin/ascent_runtime_bridge bin/libascent_frame_overlay.so; do
        regular "$root/$f"
    done
    test -x "$root/ascent-start.sh"
    digest "$root/ascent-start.sh" @START@
    digest "$root/bin/ascent_runtime_bridge" @BRIDGE@
    digest "$root/bin/libascent_frame_overlay.so" @OVERLAY@
    bridge=$(single_pid ascent_runtime_bridge)
    test -n "$bridge"
    case "$(readlink "/proc/$bridge/exe")" in
        "$root/bin/ascent_runtime_bridge"|/usrdata/ascent/runtime/ascent_runtime_bridge) ;;
        *) exit 1;;
    esac
    digest "/proc/$bridge/exe" @BRIDGE@
    pid=$(single_pid ascent_map_engine)
    if missing "$engine"; then
        regular "$marker"
        test ! -s "$marker"
        test -z "$pid"
        count=3
    else
        missing "$marker"
        regular "$engine"
        test -x "$engine"
        digest "$engine" @ENGINE@
        if test -n "$pid"; then owned "$pid"; fi
        count=4
    fi
    awk -v count="$count" 'NF!=2 || length($1)!=64 || $1 !~ /^[0-9a-f]+$/ ||
        $2 !~ /^(bin\/(ascent_map_engine|ascent_runtime_bridge|libascent_frame_overlay\.so)|ascent-start\.sh)$/ ||
        seen[$2]++ || (count==3 && $2=="bin/ascent_map_engine") {exit 1}
        END {if (NR!=count) exit 1}' "$manifest"
    (cd "$root" && sha256sum -c ascent.manifest >/dev/null)
}
fresh() {
    regular "$status" || return 1
    awk -F= -v floor="$1" 'FILENAME==ARGV[1] {
        if ($1=="published_ms" && $2 ~ /^[0-9]+$/) stamp=$2
        if ($1=="map_file_missing" && $2 ~ /^[01]$/) absent=$2
        next
    }
    {""" + STATUS_CLOCK + r"""
     if (!fresh_clock || !length(absent) || stamp<floor) exit 1
     print absent}' "$status" /proc/uptime
}
command -v pidof >/dev/null
"""
_READ = r"""
missing "$lock"
inspect
if test "$paired" = yes; then echo "PAIRED $current"; fi
if test "$count" = 3; then echo ABSENT
elif test -n "$pid" && flag=$(fresh 0); then echo "RUNNING $flag"
else echo INACTIVE; fi
missing "$lock"
"""

# The shared lock lives on the engine filesystem. Publish a validated engine
# with an exclusive link. Keep the persistent marker until new output arrives.
_WRITE = r"""
umask 077
mkdir "$lock" || { echo MAPSTER_RECEIVER_LOCK_HELD; exit 8; }
committed=no
marker_added=no
started=
restore() {
    rc=$?
    trap - 0 HUP INT TERM
    set -e
    if test "$committed" != yes; then
        if regular "$lock/new" && test "$engine" -ef "$lock/new" && missing "$marker"; then
            (set -C; : > "$marker")
        fi
        if test -n "$started" && test -d "/proc/$started"; then
            owned "$started"
            kill "$started"
            for i in 1 2 3 4 5; do
                test -d "/proc/$started" || break
                sleep 1
            done
            test ! -d "/proc/$started"
        fi
        if regular "$lock/old"; then
            missing "$engine"
            mv "$lock/old" "$engine"
        fi
        if regular "$lock/new" && test "$engine" -ef "$lock/new"; then
            rm "$engine"
        fi
        if regular "$lock/before" && ! test "$manifest" -ef "$lock/before"; then
            mv "$lock/before" "$manifest"
        fi
        if test "$marker_added" = yes; then rm "$marker"; fi
    fi
    if test "$committed" != yes; then
        if regular "$lock/publish" && test "$receipt" -ef "$lock/publish"; then rm "$receipt"; fi
        if regular "$lock/withdraw"; then missing "$receipt"; mv "$lock/withdraw" "$receipt"; fi
    fi
    rm -f "$lock/publish" "$lock/withdraw"
    rm -f "$lock/new" "$lock/old" "$lock/before" "$lock/after"
    rmdir "$lock"
    exit "$rc"
}
trap restore 0
trap 'exit 73' HUP INT TERM
inspect
ln "$manifest" "$lock/before"
cp -p "$manifest" "$lock/after"
"""
_LOAD = r"""
test "$count" = 3
cat > "$lock/new"
digest "$lock/new" @ENGINE@
chmod 755 "$lock/new"
printf '%s  bin/ascent_map_engine\n' @ENGINE@ >> "$lock/after"
cmp -s "$manifest" "$lock/before"
ln "$lock/new" "$engine"
mv "$lock/after" "$manifest"
(cd "$root" && sha256sum -c ascent.manifest >/dev/null)
since=$(awk '{printf "%.0f", $1*1000+1}' /proc/uptime)
"$engine" </dev/null >/dev/null 2>&1 &
started=$!
for i in 1 2 3 4 5; do
    sleep 1
    owned "$started"
    if fresh "$since" >/dev/null; then break; fi
done
fresh "$since" >/dev/null
test "$(single_pid ascent_map_engine)" = "$started"
regular "$marker"
test ! -s "$marker"
rm "$marker"
@PUBLISH@
committed=yes
sync
echo MAPSTER_LOADED
"""
_UNLOAD = r"""
test "$count" = 4
test "$paired" = @PAIRED@
if test "$paired" = yes; then mv "$receipt" "$lock/withdraw"; fi
awk '$2!="bin/ascent_map_engine"' "$manifest" > "$lock/after"
(set -C; : > "$marker")
marker_added=yes
if test -n "$pid"; then
    owned "$pid"
    kill "$pid"
    for i in 1 2 3 4 5; do
        pid=$(single_pid ascent_map_engine)
        test -n "$pid" || break
        sleep 1
    done
fi
pid=$(single_pid ascent_map_engine)
test -z "$pid"
digest "$engine" @ENGINE@
cmp -s "$manifest" "$lock/before"
mv "$engine" "$lock/old"
mv "$lock/after" "$manifest"
(cd "$root" && sha256sum -c ascent.manifest >/dev/null)
committed=yes
sync
echo MAPSTER_UNLOADED
"""


_PUBLISH = r"""
missing "$receipt"
printf '%s' '@DOCUMENT@' > "$lock/publish"
digest "$lock/publish" @RECEIPT@
ln "$lock/publish" "$receipt"
digest "$receipt" @RECEIPT@
"""
_UPDATE = r"""
test "$count" = 4
test "$paired" = @PREVIOUS@
test -n "$pid"
fresh 0 >/dev/null
@PUBLISH@
committed=yes
sync
echo MAPSTER_UPDATED
"""


# The same-engine transition replaces only the authenticated pairing receipt.
# Both files share a filesystem, so a reader never sees an unpaired interval.
_REPLACE = r"""
printf '%s' '@DOCUMENT@' > "$lock/publish"
digest "$lock/publish" @RECEIPT@
digest "$receipt" @OLD@
mv "$lock/publish" "$receipt"
digest "$receipt" @RECEIPT@
"""


def _command(boot_id, action, *, version=VERSION, previous=None):
    if not isinstance(boot_id, str) or not _BOOT.fullmatch(boot_id):
        raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
    body = {'inventory': _READ, 'load': _WRITE + _LOAD, 'unload': _WRITE + _UNLOAD,
            'update': _WRITE + _UPDATE}[action]
    paired = version != VERSION
    release = paired_release(version if paired else SETTINGS_VERSION)
    replacing = action == 'update' and previous not in (None, VERSION)
    old = paired_release(previous) if replacing else release
    publish = _REPLACE if replacing else _PUBLISH if paired else ':'
    body = body.replace('@PUBLISH@', publish).replace('@PAIRED@', 'yes' if paired else 'no')
    body = body.replace('@PREVIOUS@', 'yes' if replacing else 'no').replace('@OLD@', old.digest)
    body = body.replace('@DOCUMENT@', release.document)
    expected = ':' if action == 'inventory' else 'test "$current" = ' + old.digest
    check = _CHECK.replace('@EXPECTED@', expected)
    script = (check + body).replace("@RECEIPT@", release.digest).replace('@ENGINE@', _ENGINE).replace('@HOOK@', _HOOK)
    script = script.replace('@START@', _START).replace('@BRIDGE@', _BRIDGE).replace('@OVERLAY@', _OVERLAY)
    return (f'(set -eu\ntest "$(cat /proc/sys/kernel/random/boot_id)" = {boot_id} || '
            '{ echo WIDGET_BOOT_CHANGED; exit 9; }\n' + script + ')')


def verified_engine_transfer(command, data):
    """The SSH input exception is bound to both the full command and payload."""
    match = _BOOT.search(command) if isinstance(command, str) else None
    return bool(match and isinstance(data, bytes) and len(data) == 87944
                and sha256(data).hexdigest() == _ENGINE
                and any(command == _command(match[0], 'load', version=v)
                        for v in providers()))


def _receipt(reply, error):
    output = reply.get('stdout')
    if output in ('WIDGET_BOOT_CHANGED\n', 'MAPSTER_RECEIVER_LOCK_HELD\n'):
        raise AccessDenied(output.strip())
    if reply.get('rc') != 0 or not isinstance(output, str):
        raise AccessDenied(error)
    return output


def max_inventory(receiver, execute, *, boot_id):
    if VERSION not in supported_versions(receiver):
        raise AccessDenied('MAPSTER_PROFILE_UNSUPPORTED')
    result = _receipt(execute(_command(boot_id, 'inventory'), 15), 'MAPSTER_OWNERSHIP_UNVERIFIED')
    version = VERSION
    if result.startswith('PAIRED '):
        header, _, result = result.partition('\n')
        version = receipt_version(header.removeprefix('PAIRED '))
        if not version or result == 'ABSENT\n':
            raise AccessDenied('MAPSTER_OWNERSHIP_UNVERIFIED')
    if result not in ('ABSENT\n', 'INACTIVE\n', 'RUNNING 0\n', 'RUNNING 1\n'):
        raise AccessDenied('MAPSTER_OWNERSHIP_UNVERIFIED')
    present = result != 'ABSENT\n'
    running = result.startswith('RUNNING')
    return dict(ok=True, files_present=present, installed_version=version if present else None,
                runtime_verified=running, map_file_missing=(result == 'RUNNING 1\n') if running else None,
                load_available=not present, unload_available=present, startup_enabled=present,
                state='running' if running else 'runtime_unavailable' if present else 'absent')


def run_max_lifecycle(receiver, action, desktop, receiver_package, execute, *, boot_id, release_id=None):
    if action not in ('load', 'unload', 'update', 'rollback'):
        raise AccessDenied('MAPSTER_ACTION_UNSUPPORTED')
    engine = build_mapster_max_transfer(desktop, receiver_package)
    before = max_inventory(receiver, execute, boot_id=boot_id)
    version = provider_version(desktop)
    installed = before['installed_version']
    selected = installed if action == 'unload' else version
    if release_id is not None and (not selected or release_id != 'mapster-max-' + selected):
        raise AccessDenied('MAPSTER_STATE_CHANGED')
    if action in ('update', 'rollback'):
        if not before['runtime_verified'] or installed not in providers() or version == VERSION:
            raise AccessDenied('MAPSTER_STATE_CHANGED')
        new = tuple(map(int, version.split('.')))
        old = tuple(map(int, installed.split('.')))
        if ((action == 'update' and new <= old)
                or (action == 'rollback' and (installed not in (*_EXTRA_PROVIDERS, PREVIOUS_VRX_VERSION, VRX_VERSION) or new >= old))):
            raise AccessDenied('MAPSTER_STATE_CHANGED')
        reply = execute(_command(boot_id, 'update', version=version, previous=installed), 15)
        error = 'MAPSTER_UPDATE_UNCONFIRMED'
        if _receipt(reply, error) != 'MAPSTER_UPDATED\n':
            raise AccessDenied(error)
        after = max_inventory(receiver, execute, boot_id=boot_id)
        if not after['runtime_verified'] or after['installed_version'] != version:
            raise AccessDenied(error)
        return after
    if not before[action + '_available']:
        raise AccessDenied('MAPSTER_STATE_CHANGED')
    loading = action == 'load'
    error = 'MAPSTER_LOAD_UNCONFIRMED' if loading else 'MAPSTER_REMOVAL_UNCONFIRMED'
    reply = execute(_command(boot_id, action, version=selected), 35, **({'source_data': engine} if loading else {}))
    if _receipt(reply, error) != ('MAPSTER_LOADED\n' if loading else 'MAPSTER_UNLOADED\n'):
        raise AccessDenied(error)
    after = max_inventory(receiver, execute, boot_id=boot_id)
    if after['state'] != ('running' if loading else 'absent') or (loading and after['installed_version'] != version):
        raise AccessDenied(error)
    return after
