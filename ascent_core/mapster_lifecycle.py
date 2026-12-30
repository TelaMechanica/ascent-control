"""Max platform installation and independent Mapster engine lifecycle."""
from hashlib import sha256
import re

from .mapster_inventory import RELEASES, STATUS_CLOCK, supported_versions
from .service_access import AccessDenied
from .max_repair import WRITE_GUARD
from .widget_release import PairedRelease
from .widget_sdk import MAX_ARCHIVE_BYTES, PackageInvalid, verify_release_payload

VERSION = '1.2.3'
SETTINGS_VERSION = '1.2.4'
_SETTINGS_PROVIDER = '7f3b48eb266e973517d37c88b0be0d4ed93c6550efc20f3104eeb5edd05d9b72'
PREVIOUS_VRX_VERSION = '1.2.5'
VRX_VERSION = '1.2.10'
_VRX_PROVIDER = '0ab5883c523ab710d7ab5e22798e90cf26b81fc5185ea519668a8487c7540140'
MAPSTER_MAX_PROVIDERS = ('ascent-mapster-bench-e56042b.zip', 'ascent-mapster-bench-23af23f.zip', 'ascent-mapster-bench-a0f44c1.zip', 'ascent-mapster-bench-6aad8ce.zip', 'ascent-mapster-bench-545bc90.zip', 'ascent-mapster-bench-b622635.zip',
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

# Deployed payload member (payload/<name>) -> receiver install path in the receipt.
_RECEIPT_PATHS = {
    'ascent_map_engine': 'bin/ascent_map_engine',
    'ascent-start.sh': 'ascent-start.sh',
    'ascent_runtime_bridge': 'bin/ascent_runtime_bridge',
    'libascent_frame_overlay.so': 'bin/libascent_frame_overlay.so',
    'S99zascent': 'S99zascent',
}


def _baseline_receipt():
    # Built from the live module digests so tests may repin the bundled payload.
    return {'bin/ascent_map_engine': _ENGINE, 'ascent-start.sh': _START,
            'bin/ascent_runtime_bridge': _BRIDGE, 'bin/libascent_frame_overlay.so': _OVERLAY,
            'S99zascent': _HOOK}


def receiver_release(version):
    """Resolve the receiver payload a Max version deploys.

    Returns (bundle_name, bundle_sha256, member_digests, receipt_files, component_version).
    A signed payload update supplies all of these from catalog-authenticated bytes;
    every other version keeps the bundled baseline (receipt-only desktop updates share
    one payload). The deploy contract (the receipt file set) never changes.
    """
    from . import tracker_bench as bench
    payload = bench.PAYLOAD_UPDATES.get(('mapster', version))
    if payload is None or payload.get('widget') != 'mapster':
        return MAPSTER_MAX_RECEIVER_ARCHIVE, _RECEIVER, _FILES, _baseline_receipt(), VERSION
    receipt = {_RECEIPT_PATHS[name]: dg for name, dg in payload['files'].items()}
    return (payload['bundle_name'], payload['bundle_sha256'], payload['members'],
            receipt, payload['component_version'])


# Additional providers are installed once, before the desktop starts serving requests.
# The receiver component and every path it owns stay fixed for this adapter.
_EXTRA_PROVIDERS = {}


def providers():
    from .reviewed_views import INDUSTRIAL_MAPSTER, SHARED_MAPSTER, STATUS_MAPSTER, PANEL_MAPSTER
    return {VERSION: _PROVIDER, SETTINGS_VERSION: _SETTINGS_PROVIDER, PREVIOUS_VRX_VERSION: _VRX_PROVIDER,
            '1.2.6': INDUSTRIAL_MAPSTER.digest, '1.2.8': SHARED_MAPSTER.digest, '1.2.9': STATUS_MAPSTER.digest,
            VRX_VERSION: PANEL_MAPSTER.digest, **_EXTRA_PROVIDERS}


def paired_release(version=SETTINGS_VERSION):
    if version == VERSION or version not in providers():
        raise AccessDenied('WIDGET_PROVIDER_ARCHIVE_UNVERIFIED')
    _, bundle_sha, _, receipt_files, component = receiver_release(version)
    return PairedRelease('mapster', 'max', version, component, providers()[version],
                         bundle_sha, receipt_files)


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
    _, bundle_sha, members, _, _ = receiver_release(provider_version(desktop))
    try:
        return verify_release_payload(receiver, archive_digest=bundle_sha,
                                      file_digests=members)['payload/ascent_map_engine']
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
        digest "/proc/$1/exe" "$engine_hash"
}
inspect() {
    missing "$root/bin/ascent_picker_overlay" || exit 1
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
        digest "$engine" "$engine_hash"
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
        if regular "$lock/prior"; then
            if ! test "$engine" -ef "$lock/prior"; then mv "$lock/prior" "$engine"; fi
            if regular "$lock/prior_receipt" && ! test "$receipt" -ef "$lock/prior_receipt"; then
                mv "$lock/prior_receipt" "$receipt"
            fi
            if test -z "$(single_pid ascent_map_engine)"; then
                "$engine" </dev/null >/dev/null 2>&1 &
            fi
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
    rm -f "$lock/publish" "$lock/withdraw" "$lock/prior" "$lock/prior_receipt"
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
digest "$engine" "$engine_hash"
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


# Verify the complete replacement before interrupting the previous engine.
# Keep the old executable, receipt and manifest under the same lifecycle lock.
_SWAP = r"""
test "$count" = 4
test "$paired" = @PREVIOUS@
test -n "$pid"
fresh 0 >/dev/null
cat > "$lock/new"
digest "$lock/new" @ENGINE@
chmod 755 "$lock/new"
awk '$2!="bin/ascent_map_engine"' "$manifest" > "$lock/after"
printf '%s  bin/ascent_map_engine\n' @ENGINE@ >> "$lock/after"
cmp -s "$manifest" "$lock/before"
ln "$engine" "$lock/prior"
if test "$paired" = yes; then ln "$receipt" "$lock/prior_receipt"; fi
owned "$pid"
kill "$pid"
for i in 1 2 3 4 5; do
    pid=$(single_pid ascent_map_engine)
    test -n "$pid" || break
    sleep 1
done
test -z "$(single_pid ascent_map_engine)"
mv "$lock/new" "$engine"
engine_hash=@ENGINE@
mv "$lock/after" "$manifest"
(cd "$root" && sha256sum -c ascent.manifest >/dev/null)
""" + _LOAD[_LOAD.index('since='):_LOAD.index('regular "$marker"')] + r"""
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


# Shared Max runtime from the same reviewed receiver archive. First install
# publishes only the missing platform, with the engine disabled. The ordinary
# engine transaction then owns LOAD. Never relaunch the stock UI here.
_PLATFORM = ('ascent_runtime_bridge', 'libascent_frame_overlay.so', 'ascent-start.sh', 'S99zascent')
_PLATFORM_SIZE = 916229
_PLATFORM_HASH = 'c75395c8b02f9d12444ec2016ef08c14e92115fbd95a6632730938e72a629c24'
_EMPTY = r"""
root=/opt/ascent
hook=/etc/init.d/S99zascent
base=/usrdata/ascent
runtime=$base/runtime
state=$base/widget_state
marker=$state/mapster.unloaded
mirror=$runtime/ascent_runtime_bridge
missing() { test ! -e "$1" && test ! -L "$1"; }
directory() { test -d "$1" && test "$(readlink -f "$1")" = "$1"; }
empty_platform() {
    for p in /opt /etc/init.d /usrdata; do directory "$p" || return 1; done
    for p in "$base" "$runtime" "$state"; do
        missing "$p" || directory "$p" || return 1
    done
    for p in "$root" "$hook" "$marker" "$mirror"; do missing "$p" || return 1; done
    for name in ascent_map_engine ascent_runtime_bridge; do
        if pidof "$name" >/dev/null; then return 1; else test "$?" = 1 || return 1; fi
    done
}
"""
_PROVISION = r"""
umask 077
empty_platform
lock=/opt/.ascent-mapster-first
mkdir "$lock" || exit 8
committed=no
created=no
started=
cleanup_platform() {
    rc=$?
    trap - 0 HUP INT TERM
    set +e
    if test "$committed" != yes; then
        if test -n "$started" && test "$(readlink "/proc/$started/exe")" = "$root/bin/ascent_runtime_bridge"; then
            kill "$started"
        fi
        undo() {
            if test -f "$1" && test ! -L "$2" && test "$1" -ef "$2"; then rm "$2"; fi
        }
        undo "$lock/hook" "$hook"
        undo "$lock/marker" "$marker"
        undo "$lock/bridge" "$mirror"
        if test "$created" = yes; then
            undo "$lock/bridge" "$root/bin/ascent_runtime_bridge"
            undo "$lock/overlay" "$root/bin/libascent_frame_overlay.so"
            undo "$lock/start" "$root/ascent-start.sh"
            undo "$lock/manifest" "$root/ascent.manifest"
            rmdir "$root/bin" "$root/var" "$root/maps" "$root" 2>/dev/null
        fi
    fi
    rm -f "$lock/input" "$lock/bridge" "$lock/overlay" "$lock/start" "$lock/hook" "$lock/marker" "$lock/manifest"
    rmdir "$lock"
    exit "$rc"
}
trap cleanup_platform 0
trap 'exit 73' HUP INT TERM
cat > "$lock/input"
verify() {
    local_sum=$(sha256sum "$1")
    test "${local_sum%% *}" = "$2"
}
verify "$lock/input" @PLATFORM@
head -c 849912 "$lock/input" > "$lock/bridge"
tail -c +849913 "$lock/input" | head -c 53680 > "$lock/overlay"
tail -c +903593 "$lock/input" | head -c 12212 > "$lock/start"
tail -c 425 "$lock/input" > "$lock/hook"
verify "$lock/bridge" @BRIDGE@
verify "$lock/overlay" @OVERLAY@
verify "$lock/start" @START@
verify "$lock/hook" @HOOK@
chmod 755 "$lock/bridge" "$lock/overlay" "$lock/start" "$lock/hook"
: > "$lock/marker"
printf '%s\n' '@BRIDGE@  bin/ascent_runtime_bridge' '@OVERLAY@  bin/libascent_frame_overlay.so' '@START@  ascent-start.sh' > "$lock/manifest"
empty_platform
for p in "$base" "$runtime" "$state"; do
    if missing "$p"; then mkdir "$p"; fi
    directory "$p"
done
mkdir "$root"
created=yes
mkdir "$root/bin" "$root/var" "$root/maps"
ln "$lock/marker" "$marker"
ln "$lock/bridge" "$mirror"
ln "$lock/bridge" "$root/bin/ascent_runtime_bridge"
ln "$lock/overlay" "$root/bin/libascent_frame_overlay.so"
ln "$lock/start" "$root/ascent-start.sh"
ln "$lock/manifest" "$root/ascent.manifest"
(cd "$root" && sha256sum -c ascent.manifest >/dev/null)
"$root/bin/ascent_runtime_bridge" -f </dev/null >/dev/null 2>&1 &
started=$!
sleep 1
test "$(readlink "/proc/$started/exe")" = "$root/bin/ascent_runtime_bridge"
verify "/proc/$started/exe" @BRIDGE@
test "$(pidof ascent_runtime_bridge)" = "$started"
ln "$lock/hook" "$hook"
verify "$hook" @HOOK@
committed=yes
echo MAPSTER_PLATFORM_READY
"""


def _platform_command(boot_id):
    if not isinstance(boot_id, str) or not _BOOT.fullmatch(boot_id):
        raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
    body = WRITE_GUARD + _EMPTY + _PROVISION
    for token, digest in [('PLATFORM', _PLATFORM_HASH), ('BRIDGE', _BRIDGE), ('OVERLAY', _OVERLAY),
                          ('START', _START), ('HOOK', _HOOK)]:
        body = body.replace('@' + token + '@', digest)
    return f'(set -eu\ntest "$(cat /proc/sys/kernel/random/boot_id)" = {boot_id} || exit 9\n' + body + ')'


def verified_platform_transfer(command, data):
    match = _BOOT.search(command) if isinstance(command, str) else None
    return bool(match and isinstance(data, bytes) and len(data) == _PLATFORM_SIZE
                and sha256(data).hexdigest() == _PLATFORM_HASH and command == _platform_command(match[0]))


def _provision(receiver, package, execute, boot_id, version=VERSION):
    _, bundle_sha, members, _, _ = receiver_release(version)
    files = verify_release_payload(package, archive_digest=bundle_sha, file_digests=members)
    data = b''.join(files['payload/' + name] for name in _PLATFORM)
    command = _platform_command(boot_id)
    if not verified_platform_transfer(command, data):
        raise AccessDenied('MAPSTER_PAYLOAD_UNVERIFIED')
    error = 'MAPSTER_PLATFORM_UNCONFIRMED'
    if _receipt(execute(command, 45, source_data=data), error) != 'MAPSTER_PLATFORM_READY\n':
        raise AccessDenied(error)
    after = max_inventory(receiver, execute, boot_id=boot_id)
    if not after['load_available'] or after.get('platform_required'):
        raise AccessDenied(error)


def _command(boot_id, action, *, version=VERSION, previous=None):
    if not isinstance(boot_id, str) or not _BOOT.fullmatch(boot_id):
        raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
    body = {'inventory': _READ, 'load': _WRITE + _LOAD, 'unload': _WRITE + _UNLOAD,
            'update': _WRITE + _UPDATE}[action]
    paired = version != VERSION
    release = paired_release(version if paired else SETTINGS_VERSION)
    replacing = action == 'update' and previous not in (None, VERSION)
    old = paired_release(previous) if replacing else release
    swap = action == 'update' and receiver_release(previous)[3] != receiver_release(version)[3]
    if swap:
        body = _WRITE + _SWAP
    publish = _REPLACE if replacing else _PUBLISH if paired else ':'
    body = body.replace('@PUBLISH@', publish).replace('@PAIRED@', 'yes' if paired else 'no')
    body = body.replace('@PREVIOUS@', 'yes' if replacing else 'no').replace('@OLD@', old.digest)
    body = body.replace('@DOCUMENT@', release.document)
    expected = ':' if action == 'inventory' else 'test "$current" = ' + old.digest
    engine_hash = receiver_release(previous if swap else version)[3]['bin/ascent_map_engine']
    if action == 'inventory':
        # An unpaired engine must match the baseline. Only a verified receipt
        # selects another engine hash. The shared platform stays byte-identical.
        for v in _EXTRA_PROVIDERS:
            paired_engine = receiver_release(v)[3]['bin/ascent_map_engine']
            if paired_engine != engine_hash:
                expected += f'\n        if test "$current" = {paired_release(v).digest}; then engine_hash={paired_engine}; fi'
    check = f'engine_hash={engine_hash}\n' + _CHECK.replace('@EXPECTED@', expected)
    if action == 'inventory':
        check = _EMPTY + 'if empty_platform && missing /opt/.ascent-mapster-first; then echo FRESH; exit 0; fi\n' + check
    # The deployed-file digests the receiver verifies come from the SELECTED release
    # (the bundled baseline, or a signed payload update carrying new engine bytes).
    _, _, _, receipt, _ = receiver_release(version)
    if action != 'inventory':
        check = WRITE_GUARD + check
    script = (check + body).replace("@RECEIPT@", release.digest)
    script = (script.replace('@ENGINE@', receipt['bin/ascent_map_engine'])
              .replace('@HOOK@', receipt['S99zascent']).replace('@START@', receipt['ascent-start.sh'])
              .replace('@BRIDGE@', receipt['bin/ascent_runtime_bridge'])
              .replace('@OVERLAY@', receipt['bin/libascent_frame_overlay.so']))
    return (f'(set -eu\ntest "$(cat /proc/sys/kernel/random/boot_id)" = {boot_id} || '
            '{ echo WIDGET_BOOT_CHANGED; exit 9; }\n' + script + ')')


def verified_engine_transfer(command, data):
    """The SSH input exception is bound to both the full command and payload."""
    match = _BOOT.search(command) if isinstance(command, str) else None
    if not (match and isinstance(data, bytes) and 0 < len(data) <= MAX_ARCHIVE_BYTES):
        return False
    engine = sha256(data).hexdigest()
    # Accept the engine bytes of whichever provider version this exact load command
    # names, so a signed payload update ships genuinely new engine bytes. The digest
    # is the gate; it comes from the selected release's own (catalog-signed) payload.
    for v in providers():
        if engine != receiver_release(v)[3]['bin/ascent_map_engine']:
            continue
        if command == _command(match[0], 'load', version=v):
            return True
        if v != VERSION and any(
                receiver_release(old)[3] != receiver_release(v)[3]
                and command == _command(match[0], 'update', version=v, previous=old)
                for old in providers()):
            return True
    return False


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
    if result == 'FRESH\n':
        return dict(ok=True, files_present=False, installed_version=None, runtime_verified=False,
                    map_file_missing=None, load_available=True, unload_available=False, startup_enabled=False,
                    state='absent', platform_required=True)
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
                or (action == 'rollback' and (installed not in (*_EXTRA_PROVIDERS, '1.2.9', '1.2.8', '1.2.6', PREVIOUS_VRX_VERSION, VRX_VERSION) or new >= old))):
            raise AccessDenied('MAPSTER_STATE_CHANGED')
        swap = receiver_release(installed)[3] != receiver_release(version)[3]
        reply = execute(_command(boot_id, 'update', version=version, previous=installed),
                        45 if swap else 15, **({'source_data': engine} if swap else {}))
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
    if loading and before.get('platform_required'):
        _provision(receiver, receiver_package, execute, boot_id, version=selected)
    error = 'MAPSTER_LOAD_UNCONFIRMED' if loading else 'MAPSTER_REMOVAL_UNCONFIRMED'
    reply = execute(_command(boot_id, action, version=selected), 35, **({'source_data': engine} if loading else {}))
    if _receipt(reply, error) != ('MAPSTER_LOADED\n' if loading else 'MAPSTER_UNLOADED\n'):
        raise AccessDenied(error)
    after = max_inventory(receiver, execute, boot_id=boot_id)
    if after['state'] != ('running' if loading else 'absent') or (loading and after['installed_version'] != version):
        raise AccessDenied(error)
    return after
