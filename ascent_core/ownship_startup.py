"""Verified startup migration for a dormant legacy Max Ownship provider."""
import re
from base64 import b64encode
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

ARCHIVE = '79fcf5c56a9c370fedbb88e71e04a1a8f5ec5df7dac431147d7f0a700937151c'
DAEMON = '7fe3ef77e51a8801389f10f6be890ef4b2065b2d2cbc149978d73bd391d86f9b'
LEGACY_WATCH = '279f488f46f58a85b9d46345452d7369fcfbe197ae4ae53330272be1ae0da504'
LEGACY_BOOT = '1949c7390853b5f8c2433be7914e9fb9ebf06e1f8e0a97a87dfc53809605a388'
WATCH = '1241f3caed3fba355bd1006652286110d6d5ba4f30943796aef3145c380f732e'
BOOT = '234d98a2dc771690d617135e29c44b761eafa76b5117f52e346867b10f05b3cf'


def read_package(data):
    if not isinstance(data, bytes) or sha256(data).hexdigest() != ARCHIVE:
        raise ValueError('OWNSHIP_PACKAGE_INVALID')
    pins = {'ascent_ownship': DAEMON, 'ownship-watch.sh': WATCH, 'S99zownship': BOOT}
    with ZipFile(BytesIO(data)) as z:
        result = {name: z.read(name) for name in pins}
    if any(sha256(result[name]).hexdigest() != pin for name, pin in pins.items()):
        raise ValueError('OWNSHIP_COMPONENT_INVALID')
    return result


@dataclass(frozen=True)
class Observation:
    daemon: str
    legacy_watcher: str
    legacy_startup: str | None
    retained_startup: str | None
    watcher: str | None
    startup: str | None
    config: str
    telemetry_ready: bool
    supervisor_present: bool
    daemon_present: bool


# A same-directory atomic rename parks the old init hook outside the startup
# glob. The retired hook and supervisor are the rollback copy. Reuse the daemon.
STATES = (
    (LEGACY_BOOT, None, None, None),
    (LEGACY_BOOT, None, WATCH, None),
    (None, LEGACY_BOOT, WATCH, None),
    (None, LEGACY_BOOT, WATCH, BOOT),
)
FORWARD = ('stage_watcher', 'park_legacy', 'publish_startup')
BACK = ('withdraw_startup', 'restore_legacy', 'remove_watcher')


def next_step(current, expected_config, goal):
    if goal not in ('upgrade', 'rollback'):
        raise ValueError('OWNSHIP_REQUEST_INVALID')
    if (current.daemon != DAEMON or current.legacy_watcher != LEGACY_WATCH or
            not expected_config or current.config != expected_config or
            current.telemetry_ready is not True):
        raise ValueError('OWNSHIP_PREREQUISITE_CHANGED')
    key = (current.legacy_startup, current.retained_startup, current.watcher, current.startup)
    if key not in STATES:
        raise ValueError('OWNSHIP_FOREIGN_OR_AMBIGUOUS')
    n = STATES.index(key)
    if (goal == 'upgrade' and n == 3) or (goal == 'rollback' and n == 0):
        return 'verify_runtime' if current.daemon_present else 'verify_stopped'
    if current.supervisor_present is not False or current.daemon_present is not False:
        raise ValueError('OWNSHIP_LIVE_OWNER')
    return FORWARD[n] if goal == 'upgrade' else BACK[3-n]


TAP = '35b27ea25dc1189bedacfcf15b4193103092bec0cb66421b2e0b3c62e9b5b4b7'
_BASE = """(
set -eu
umask 077
base=/usrdata/ascent
dir=$base/ownship
init=/etc/init.d
old=$init/S99zmapster-ownship
saved=$init/.ascent-retained-ownship-v1
new=$init/S99zownship
watch=$dir/ownship-watch.sh
absent() { test ! -L "$1" && test ! -e "$1"; }
match() {
    test -f "$1" && test ! -L "$1" || return 1
    digest=$(sha256sum "$1") || return 1
    test "${digest%% *}" = "$2"
}
for path in "$base" "$init" "$base/widget-deps-v1"; do
    test -d "$path" && test "$(readlink -f "$path")" = "$path" || exit 2
done
exec 9<"$base"
flock -nx 9
"""
_DORMANT = """
absent "$base/.mapster-ownship-install.lock"
absent "$dir/.config-lock"
absent /tmp/ascent_ownship_supervisor.lock
if pidof ascent_ownship >/dev/null; then exit 3; else test "$?" = 1; fi
"""
_LOCK_DIRECTORY = """
test -d "$dir" && test "$(readlink -f "$dir")" = "$dir" || exit 2
exec 8<"$dir"
flock -nx 8
"""
HEADER = _BASE + _LOCK_DIRECTORY + _DORMANT
PUBLISH = """
stage="${target%/*}/.ascent-ownship-stage-v1"
if absent "$stage"; then
    (set -C; printf %s '@DATA@' | base64 -d > "$stage")
fi
match "$stage" "$expected"
chmod 700 "$stage"
absent "$target"
mv "$stage" "$target"
match "$target" "$expected"
"""


def command(data, before, config_digest, boot, goal):
    files = read_package(data)
    if (not re.fullmatch('[a-f0-9]{64}', config_digest)
            or not re.fullmatch('[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', boot)):
        raise ValueError('OWNSHIP_SESSION_INVALID')
    step = next_step(before, config_digest, goal)
    if step.startswith('verify_'):
        return None
    text = HEADER + f'test "$(cat /proc/sys/kernel/random/boot_id)" = {boot}\n'
    for path, value in (
        ('$dir/config', config_digest), ('$base/widget-deps-v1/libascent_uart_mirror_tap.so', TAP),
        ('$dir/ascent_ownship', before.daemon), ('$dir/supervisor.sh', before.legacy_watcher),
        ('$old', before.legacy_startup), ('$saved', before.retained_startup),
        ('$watch', before.watcher), ('$new', before.startup)):
        text += f'match "{path}" {value}\n' if value else f'absent "{path}"\n'
    if step in ('stage_watcher', 'publish_startup'):
        target, pin, name = (('$watch', WATCH, 'ownship-watch.sh') if step == 'stage_watcher'
                             else ('$new', BOOT, 'S99zownship'))
        text += f'target="{target}"\nexpected={pin}\n'
        text += PUBLISH.replace('@DATA@', b64encode(files[name]).decode('ascii'))
    elif step in ('park_legacy', 'restore_legacy'):
        src, dest = ('$old', '$saved') if step == 'park_legacy' else ('$saved', '$old')
        text += f'mv "{src}" "{dest}"\nmatch "{dest}" {LEGACY_BOOT}\n'
    else:
        target = {'remove_watcher': '$watch', 'withdraw_startup': '$new'}[step]
        text += f'rm "{target}"\nabsent "{target}"\n'
    return text + 'sync\necho OWNSHIP_STEP_VERIFIED\n)'


PACKAGE = 'ascent-ownship-max-1.0.0.zip'
LABELS = ('legacy', 'staged', 'parked', 'independent', 'pending', 'standalone')
PROBE = HEADER + """
digest() {
    if absent "$1"; then echo -; return; fi
    test -f "$1" && test ! -L "$1" || exit 2
    value=$(sha256sum "$1")
    echo "${value%% *}"
}
test -x "$dir/ascent_ownship"
for file in "$old" "$saved" "$watch" "$new"; do
    absent "$file" || test -x "$file"
done
for file in "$dir/ascent_ownship" "$dir/supervisor.sh" "$old" "$saved" "$watch" "$new" "$dir/config" "$base/widget-deps-v1/libascent_uart_mirror_tap.so"; do
    digest "$file"
done
)"""


def inspect(text, config):
    values = text.splitlines()
    if len(values) != 8 or any(not re.fullmatch(r'[0-9a-f]{64}|-', v) for v in values):
        raise ValueError('OWNSHIP_STATUS_INVALID')
    obs = Observation(*(None if v == '-' else v for v in values[:7]), values[-1] == TAP, False, False)
    if (obs.legacy_watcher is None and obs.daemon == DAEMON and obs.config == config
            and config and obs.telemetry_ready and obs.legacy_startup is None
            and obs.retained_startup is None and obs.watcher == WATCH and obs.startup in (None, BOOT)):
        return obs, 4 if obs.startup is None else 5
    next_step(obs, config, 'upgrade')
    return obs, STATES.index((obs.legacy_startup, obs.retained_startup, obs.watcher, obs.startup))


def package(root):
    if root.is_symlink():
        raise ValueError("OWNSHIP_PACKAGE_REQUIRED")
    path = root / PACKAGE
    if not path.is_file() or path.is_symlink():
        raise ValueError('OWNSHIP_PACKAGE_REQUIRED')
    with path.open('rb') as stream:
        data = stream.read(65537)
    read_package(data)
    return data


def observe(run, config, boot):
    output, observed = run(PROBE)
    if observed != boot:
        raise ValueError('WIDGET_BOOT_CHANGED')
    return inspect(output, config)


def transition(run, config, boot, data, goal, expected):
    """Never repeat a mutation. Require a fresh inventory after each completed step."""
    if goal not in ('upgrade', 'rollback'):
        raise ValueError('OWNSHIP_REQUEST_INVALID')
    before, index = observe(run, config, boot)
    end = 3 if goal == 'upgrade' else 0
    if index >= len(STATES) or LABELS[index] != expected or index == end:
        raise ValueError('OWNSHIP_STARTUP_CHANGED')
    for _ in range(abs(end - index)):
        script = command(data, before, config, boot, goal)
        if run(script) != ('OWNSHIP_STEP_VERIFIED\n', boot):
            raise ValueError('OWNSHIP_STARTUP_UNVERIFIED')
        before, actual = observe(run, config, boot)
        index += 1 if goal == 'upgrade' else -1
        if index != actual:
            raise ValueError('OWNSHIP_STARTUP_CHANGED')
    return LABELS[index]


def install_command(data, config, boot, *, finish=False):
    """Publish a new dormant Max service. Never adopt an unknown installation."""
    from .receiver_ssh import netrunner_boot_guard
    if not boot:
        raise ValueError('OWNSHIP_SESSION_INVALID')
    files = read_package(data)
    # Acquire the same parent lock as migration. The directory is published
    # before the hook so a power loss cannot boot an incomplete service.
    script = _BASE + netrunner_boot_guard(boot) + '\n'
    if finish:
        script += _LOCK_DIRECTORY
    script += _DORMANT + f"""
absent "$old"
absent "$saved"
absent "$new"
match "$base/widget-deps-v1/libascent_uart_mirror_tap.so" {TAP}
"""
    if finish:
        script += """
absent "$dir/supervisor.sh"
"""
    else:
        script += """
absent "$dir"
tmp=$(mktemp -d "$base/.ownship-new.XXXXXX")
trap 'rm -f "$tmp/ascent_ownship" "$tmp/config" "$tmp/ownship-watch.sh"; rmdir "$tmp"' EXIT
"""
        for name, value in [('config', config), ('ascent_ownship', files['ascent_ownship']),
                            ('ownship-watch.sh', files['ownship-watch.sh'])]:
            script += f"""
(set -C; printf %s '{b64encode(value).decode()}' | base64 -d > "$tmp/{name}")
match "$tmp/{name}" {sha256(value).hexdigest()}
"""
        script += """
chmod 700 "$tmp/ascent_ownship" "$tmp/ownship-watch.sh"
sync
absent "$dir"
mv -T "$tmp" "$dir"
trap - EXIT
"""
    script += f"""
match "$dir/ascent_ownship" {DAEMON}
match "$watch" {WATCH}
match "$dir/config" {sha256(config).hexdigest()}
test -x "$dir/ascent_ownship" && test -x "$watch" || exit 2
target="$new"
expected={BOOT}
"""
    script += PUBLISH.replace('@DATA@', b64encode(files['S99zownship']).decode())
    return script + 'sync\necho OWNSHIP_INSTALLED\n)'
