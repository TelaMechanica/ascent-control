"""Reversible retirement of one reviewed, backed-up MAX layout.

Caller owns the selected enrollment, backup identity, operation lock and operator
confirmation. No command executes a backed-up file, stops a service, or reboots.
The journal is a private directory. Its name binds the backup and initial boot.
Actual path locations record progress, even if SSH disappeared during a rename.
"""
import re
import stat
from subprocess import TimeoutExpired

from .service_access import AccessDenied


_BOOT = r'[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}'
_SHA = r'[0-9a-f]{64}'
_TREE = '/opt/ascent'
_HOOK = '/etc/init.d/S99zascent'
_VENDOR = '/etc/init.d/S99ar8030'
_MIRROR = '/usrdata/ascent/runtime/ascent_runtime_bridge'
_BRIDGE = 'bin/ascent_runtime_bridge'
_FILES = ('ascent-start.sh', 'ascent.manifest', 'bin/ascent_map_engine',
          'bin/ascent_picker_overlay', _BRIDGE, 'bin/libascent_frame_overlay.so')
_REQUIRED = {_TREE, _TREE + '/bin', _HOOK, _VENDOR, _MIRROR, *(_TREE + '/' + f for f in _FILES)}
_OPTIONAL = {_TREE + '/maps', _TREE + '/var'}
_ACTIONS = ('status', 'disable', 'quarantine', 'rollback', 'commit')
_STATES = ('original', 'restart_required', 'ready', 'partial', 'quarantined',
           'restoring', 'restored_restart_required', 'restored', 'install')

# Guard even an operation from another desktop without access to the backup.
# All unrecognized or multiple journals fail closed. An explicit install marker
# permanently relinquishes the old paths. The quarantine itself remains intact.
_JOURNAL = r"""
absent() { test ! -e "$1" && test ! -L "$1"; }
directory() { test -d "$1" && test "$(readlink -f "$1")" = "$1"; }
regular() { test -f "$1" && test "$(readlink -f "$1")" = "$1"; }
uuid() {
    case "$1" in *[!0-9a-f-]*) return 1;; esac
    printf '%s\n' "$1" | grep -Eq '^@UUID@$'
}
scan() {
    journal=NONE; held=; restoring=; restored=
    directory /opt
    set -- /opt/.ascent-max-recovery*
    test "$#" = 1
    if absent "$1"; then return 0; fi
    held=$1
    directory "$held"
    tag=${held#/opt/.ascent-max-recovery-}
    transaction=${tag%%-*}
    initial=${tag#*-}
    case "$transaction" in *[!0-9a-f]*) exit 1;; esac
    test "${#transaction}" = 64
    uuid "$initial"
    journal=ACTIVE
    for item in "$held"/* "$held"/.[!.]* "$held"/..?*; do
        if absent "$item"; then continue; fi
        case "${item##*/}" in
            hook|mirror) regular "$item";;
            tree) directory "$item";;
            install) directory "$item"; journal=INSTALL;;
            restoring) directory "$item"; restoring=yes;;
            restored-*) directory "$item"; test -z "$restored"
                restored=${item##*/restored-}; uuid "$restored";;
            *) exit 1;;
        esac
    done
    if test "$journal" = INSTALL; then
        test -z "$restored$restoring"
        regular "$held/hook"; regular "$held/mirror"; directory "$held/tree"
    elif test -n "$restored"; then
        test "$restoring" = yes
        absent "$held/hook"; absent "$held/mirror"; absent "$held/tree"
    fi
}
""".replace('@UUID@', _BOOT)
JOURNAL_PROBE = '(set -eu\n' + _JOURNAL + 'scan\necho "$journal"\n)'
WRITE_GUARD = ('journal_reply=$( ' + JOURNAL_PROBE + ') || exit 6\n'
               'case "$journal_reply" in NONE|INSTALL) ;; *) exit 6;; esac\n')


def _verification(snapshot):
    """Generate commands only from fixed names and strictly typed backup fields."""
    invalid = AccessDenied('MAX_REPAIR_INVALID')
    if not isinstance(snapshot, dict) or not _REQUIRED <= snapshot.keys() <= _REQUIRED | _OPTIONAL:
        raise invalid
    checks = []
    for path in sorted(_REQUIRED | _OPTIONAL):
        name = {_HOOK: '$hook', _VENDOR: '$vendor', _MIRROR: '$mirror'}.get(path, '$tree' + path[len(_TREE):])
        if path not in snapshot:
            checks.append(f'absent "{name}"')
            continue
        item = snapshot[path]
        if not isinstance(item, dict):
            raise invalid
        mode, size, digest = (item.get(k) for k in ('mode', 'size', 'sha256'))
        if type(mode) is not int or not 0 <= mode <= 0o777 or type(size) is not int:
            raise invalid
        if path in _OPTIONAL or path in (_TREE, _TREE + '/bin'):
            if item.get('kind') != 'dir' or size != 0 or digest != '':
                raise invalid
            checks.append(f'metadata "{name}" {stat.filemode(stat.S_IFDIR | mode)}')
        else:
            if (item.get('kind') != 'file' or not 0 < size <= 2097152
                    or not isinstance(digest, str) or not re.fullmatch(_SHA, digest)):
                raise invalid
            checks.append(f'verify "{name}" {stat.filemode(stat.S_IFREG | mode)} {size} {digest}')
    if snapshot[_MIRROR]['sha256'] != snapshot[_TREE + '/' + _BRIDGE]['sha256']:
        raise invalid
    # Match the complete five-entry manifest without opening a path it supplies.
    pairs = ' '.join(f'expected["{name}"]="{snapshot[_TREE + "/" + name]["sha256"]}";'
                     for name in _FILES if name != 'ascent.manifest')
    checks.append("awk 'BEGIN {" + pairs + "} NF!=2 || !($2 in expected) || "
                  """$1!=expected[$2] || seen[$2]++ {exit 1} END {if (NR!=5) exit 1}' "$tree/ascent.manifest" """)
    return '\n'.join(checks)


_PROGRAM = r"""(
set -eu
umask 077
export LC_ALL=C
operation=@ACTION@
boot=@BOOT@
backup=@BACKUP@
root=/opt/ascent
startup=/etc/init.d/S99zascent
vendor=/etc/init.d/S99ar8030
copy=/usrdata/ascent/runtime/ascent_runtime_bridge
@JOURNAL@
check_boot() { test "$(cat /proc/sys/kernel/random/boot_id)" = "$boot" || exit 9; }
metadata() {
    test "$(readlink -f "$1")" = "$1"
    ls -ldn "$1" | awk -v mode="$2" '
      NR==1 && $1==mode && $3=="0" && $4=="0" &&
      (substr(mode,1,1)=="d" || $2==1) {ok=1} END {exit !ok}'
}
verify() {
    metadata "$1" "$2"
    test "$(wc -c < "$1")" -eq "$3"
    sum=$(sha256sum "$1")
    test "${sum%% *}" = "$4"
}
locate() {
    if test -n "$held" && ! absent "$held/$2"; then
        absent "$1" || exit 1
        echo "$held/$2"
    else
        echo "$1"
    fi
}
validate() {
    scan
    if test -n "$held"; then test "$transaction" = "$backup"; fi
    if test "$journal" = INSTALL; then state=install; return; fi
    hook=$(locate "$startup" hook)
    mirror=$(locate "$copy" mirror)
    tree=$(locate "$root" tree)
    @VERIFY@
    test -x "$hook"; test -x "$vendor"
    grep -Fq 'ascent-start.sh' "$hook"
    # Both bridge files already passed single-link, exact-path and digest checks.
    # The SD card under /usrdata/record is unrelated to these three moves.
    for file in "$tree"/* "$tree"/.[!.]* "$tree"/..?* "$tree"/bin/* "$tree"/bin/.[!.]* "$tree"/bin/..?*; do
        if absent "$file"; then continue; fi
        case "${file#"$tree"/}" in
            bin|maps|var|ascent.manifest|ascent-start.sh|bin/ascent_picker_overlay|bin/ascent_runtime_bridge|bin/libascent_frame_overlay.so|bin/ascent_map_engine) ;;
            *) exit 1;;
        esac
    done
    # Reject mounts, symlinks, special files and unexpected program locations.
    # Preserve opaque map and widget data by moving the entire directory.
    awk '$5 ~ /^\/(opt|etc)(\/|$)/ || $5=="/usrdata" ||
         $5 ~ /^\/usrdata\/ascent(\/|$)/ {exit 1}' /proc/self/mountinfo
    extras=$(find "$tree" ! -type d ! -type f -print)
    test -z "$extras"
    for file in "$tree"/var/* "$tree"/var/.[!.]* "$tree"/var/..?*; do
        if absent "$file"; then continue; fi
        case "${file##*/}" in
            widget_state) directory "$file";;
            start.log|ascent_runtime_bridge.log|ascent_picker_overlay.log|ascent_map_engine.log|widget-persist.pid)
                regular "$file"; test ! -x "$file";;
            *) exit 1;;
        esac
    done
    for item in /usrdata/ascent/widgets/picker /usrdata/ascent/native-widgets-v1/native-start.sh \
            /etc/init.d/S99zascentpicker /opt/.ascent-mapster-first /usrdata/ascent/widget_state/mapster.unloaded; do
        absent "$item"
    done
    for item in /etc/init.d/S*; do
        if test "$item" = "$startup"; then continue; fi
        if test ! -f "$item"; then continue; fi
        if grep -Eq '/opt/ascent/|ascent-start\.sh|ascent_map_engine|ascent_runtime_bridge|ascent_picker_(overlay|rt)' "$item"; then
            exit 1
        else test "$?" = 1; fi
    done
    if test "$tree" = "$root"; then test "$mirror" = "$copy"; else test "$hook" != "$startup"; fi
    if test -n "$restored"; then
        state=restored
        if test "$restored" = "$boot"; then state=restored_restart_required; fi
    elif test -n "$restoring"; then state=restoring
    elif test "$hook" = "$startup"; then state=original
    elif test "$tree" != "$root"; then
        test "$initial" != "$boot"
        if test "$mirror" = "$copy"; then state=partial; else state=quarantined; fi
    elif test "$initial" = "$boot"; then state=restart_required
    else state=ready; fi
}
running() {
    for name in ascent_runtime_bridge ascent_map_engine ascent_picker_overlay; do
        pid=$(pidof "$name")
        case "$pid" in ''|*[!0-9]*) exit 1;; esac
        test "$(readlink "/proc/$pid/exe")" = "$root/bin/$name"
        observed=$(sha256sum "/proc/$pid/exe")
        expected=$(sha256sum "$root/bin/$name")
        test "${observed%% *}" = "${expected%% *}"
    done
}
quiet() {
    for name in ascent_runtime_bridge ascent_map_engine ascent_picker_overlay ascent_picker_rt; do
        if pidof "$name" >/dev/null; then exit 1; else test "$?" = 1; fi
    done
    for proc in /proc/[0-9]*; do
        if test ! -e "$proc/exe"; then continue; fi
        if grep -Eq '/opt/(ascent/|\.ascent-max-recovery-)|/usrdata/ascent/runtime/ascent_runtime_bridge' "$proc/maps"; then
            exit 1
        else
            rc=$?
            if test ! -d "$proc"; then continue; fi
            test "$rc" = 1
        fi
        refs=$(ls -l "$proc"/fd/ "$proc"/cwd "$proc"/exe 2>/dev/null) || {
            if test ! -d "$proc"; then continue; fi
            exit 1
        }
        case "$refs" in *"$root/"*|*"$held/"*|*"$copy"*|*" -> $root") exit 1;; esac
    done
}
move() {
    check_boot
    absent "$2"
    mv -nT "$1" "$2" || exit 7
    absent "$1" || exit 7
    sync || exit 7
}
mark() {
    check_boot
    mkdir "$1" || exit 7
    sync || exit 7
}
check_boot
directory /opt
exec 9</opt
flock -nx 9 || exit 8
validate
case "$operation:$state" in
    status:*|disable:restart_required|disable:ready|quarantine:quarantined|rollback:restored*|commit:install) ;;
    disable:original)
        running
        if test -z "$held"; then
            mark "/opt/.ascent-max-recovery-$backup-$boot"
            validate
        elif test "$initial" != "$boot"; then
            # A power loss between reserving the journal and moving the hook
            # leaves all sources live. Require a new boot after THIS disable.
            move "$held" "/opt/.ascent-max-recovery-$backup-$boot"
            validate
        fi
        test "$initial" = "$boot"
        move "$startup" "$held/hook";;
    quarantine:ready|quarantine:partial)
        quiet
        if test "$tree" = "$root"; then move "$root" "$held/tree"; validate; fi
        quiet
        move "$copy" "$held/mirror";;
    rollback:restart_required|rollback:ready|rollback:partial|rollback:quarantined|rollback:restoring)
        if test "$tree" != "$root"; then quiet; fi
        if test -z "$restoring"; then mark "$held/restoring"; fi
        if test "$mirror" != "$copy"; then move "$mirror" "$copy"; fi
        if test "$tree" != "$root"; then move "$tree" "$root"; fi
        validate
        if test "$hook" != "$startup"; then move "$hook" "$startup"; fi
        mark "$held/restored-$boot";;
    commit:quarantined)
        quiet
        mark "$held/install";;
    *) exit 5;;
esac
if test "$operation" != status; then validate; fi
check_boot
echo "MAX_REPAIR $state"
)"""


def _reply(execute, command, timeout):
    try:
        result = execute(command, timeout)
    except (OSError, TimeoutExpired) as exc:
        raise AccessDenied('MAX_REPAIR_UNCONFIRMED') from exc
    if not isinstance(result, dict) or type(result.get('rc')) is not int:
        raise AccessDenied('MAX_REPAIR_UNCONFIRMED')
    if result['rc'] != 0:
        errors = {1: 'MAX_REPAIR_CONFLICT', 5: 'MAX_REPAIR_ACTION_UNAVAILABLE',
                  8: 'MAX_REPAIR_BUSY', 9: 'MAX_REPAIR_BOOT_CHANGED'}
        raise AccessDenied(errors.get(result['rc'], 'MAX_REPAIR_UNCONFIRMED'))
    return result.get('stdout')


def journal_state(execute):
    text = _reply(execute, JOURNAL_PROBE, 5)
    if text not in ('ACTIVE\n', 'NONE\n', 'INSTALL\n'):
        raise AccessDenied('MAX_REPAIR_UNCONFIRMED')
    return text.strip().lower()


def run(execute, *, action, boot_id, snapshot, transaction_id):
    """Run at most one requested step. Inspect status after ambiguous delivery."""
    if (action not in _ACTIONS or not isinstance(boot_id, str) or not re.fullmatch(_BOOT, boot_id)
            or not isinstance(transaction_id, str) or not re.fullmatch(_SHA, transaction_id)):
        raise AccessDenied('MAX_REPAIR_INVALID')
    command = (_PROGRAM.replace('@ACTION@', action).replace('@BOOT@', boot_id)
               .replace('@BACKUP@', transaction_id).replace('@JOURNAL@', _JOURNAL)
               .replace('@VERIFY@', _verification(snapshot)))
    text = _reply(execute, command, 30)
    for state in _STATES:
        if text == 'MAX_REPAIR ' + state + '\n':
            return {'state': state, 'reboot_required': state in ('restart_required', 'restored_restart_required')}
    raise AccessDenied('MAX_REPAIR_UNCONFIRMED')
