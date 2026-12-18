"""AC+ receiver settings for Ownship v1 installations.

The host owns configuration. Only the selected enrolled receiver can supply
identity, telemetry direction and the current configuration revision.
"""
import base64
import hashlib
import re
import secrets
from pathlib import Path

from .service_access import AccessDenied

BUNDLED_SERVICES = Path(__file__).resolve().parents[1] / 'services'

PROVIDER = '7fe3ef77e51a8801389f10f6be890ef4b2065b2d2cbc149978d73bd391d86f9b'
TOKEN = re.compile(r'[a-zA-Z0-9_. -]{1,48}')
DIRECTORY = '/usrdata/ascent/ownship'
_CHECK = f"""dir={DIRECTORY}
for p in /usrdata /usrdata/ascent "$dir"; do
  test -d "$p" && test ! -L "$p" || exit 2
done
cd "$dir" || exit 2
test -f ascent_ownship && test ! -L ascent_ownship || exit 2
test "$(sha256sum ascent_ownship | cut -d' ' -f1)" = {PROVIDER} || exit 2
test -f config && test ! -L config && test "$(wc -c <config)" -le 512 || exit 2
"""
_READ = f"""(
if ! test -e {DIRECTORY}/ascent_ownship; then echo absent; exit 0; fi
{_CHECK}
state=stopped
for pid in $(pidof ascent_ownship 2>/dev/null); do
  test "$(readlink /proc/$pid/exe)" = "$dir/ascent_ownship" || exit 2
  state=running
done
echo "$state"
@READ_CONFIG@
echo
)"""
READ = _READ.replace('@READ_CONFIG@', r"base64 <config | tr -d '\n'")
VRX_READ = _READ.replace('@READ_CONFIG@', """hexdump -v -e '/1 "%02x"' config""")


def _encode(serial, callsign, enabled, timeout, ring):
    if not (isinstance(serial, str) and TOKEN.fullmatch(serial)
            and isinstance(callsign, str) and (not callsign or TOKEN.fullmatch(callsign))
            and type(enabled) is bool and type(timeout) is int and 1 <= timeout <= 86400
            and ring in ('rx', 'tx')):
        raise ValueError
    return (f'version=1\nenabled={int(enabled)}\nserial={serial}\ncallsign={callsign}\n'
            f'stale_seconds={timeout}\nring={ring}\n').encode('ascii')


def _parse(text, serial, *, vrx=False):
    if text == 'absent\n':
        return {'state': 'absent'}, None
    try:
        state, payload, end = text.split('\n')
        if end or state not in ('running', 'stopped') or len(payload) > (1024 if vrx else 684):
            raise ValueError
        raw = bytes.fromhex(payload) if vrx else base64.b64decode(payload, validate=True)
        values = dict(line.split('=', 1) for line in raw.decode('ascii').splitlines())
        timeout = int(values['stale_seconds'])
        enabled = values['enabled'] == '1'
        name, ring = values['callsign'], values['ring']
        if _encode(serial, name, enabled, timeout, ring) != raw:
            raise ValueError
    except (AttributeError, KeyError, ValueError, TypeError):
        raise AccessDenied('OWNSHIP_CONFIG_INVALID') from None
    return dict(state=state, callsign=name, enabled=enabled, stale_seconds=timeout,
                revision=hashlib.sha256(raw).hexdigest()), ring


def _write(raw, revision, boot, *, vrx=False):
    if not re.fullmatch('[a-f0-9]{64}', revision) or not re.fullmatch('[a-f0-9-]{36}', boot):
        raise AccessDenied('OWNSHIP_SESSION_INVALID')
    digest = hashlib.sha256(raw).hexdigest()
    if vrx:
        from .ownship_vrx import encoded
        transfer = encoded(raw)
    else:
        transfer = f"printf %s '{base64.b64encode(raw).decode()}' | base64 -d"
    return f"""(
set -eu
umask 077
{_CHECK}
test "$(cat /proc/sys/kernel/random/boot_id)" = {boot}
tmp=.settings-{secrets.token_hex(12)}
exec 8<"$dir"
flock -nx 8
mkdir .config-lock
trap 'rm -f "$tmp"; rmdir .config-lock' EXIT
(set -C; {transfer} >"$tmp")
test "$(sha256sum "$tmp" | cut -d' ' -f1)" = {digest}
test ! -L config && test -f config || exit 2
test "$(sha256sum config | cut -d' ' -f1)" = {revision}
mv "$tmp" config
test "$(sha256sum config | cut -d' ' -f1)" = {digest}
echo saved
)"""


def settings(service, body, check, *, config_root=None):
    startup = 'startup' in body
    editing = 'changes' in body
    required = {'receiver', 'boot_id', 'selection_epoch', 'revision', 'changes'} if editing else {'receiver'}
    if startup:
        required = {'receiver', 'boot_id', 'selection_epoch', 'revision', 'startup', 'expected_startup'}
    if set(body) != required:
        raise AccessDenied('OWNSHIP_REQUEST_INVALID')
    service._require()
    target = service._selector.capture()
    identity = {key: getattr(target, key) for key in ('device_name', 'serial_number', 'hardware', 'firmware')}
    epoch = target.binding.selection_epoch
    if identity != body['receiver'] or not target.serial_number or ((editing or startup) and (
            type(body['selection_epoch']) is not int or body['selection_epoch'] != epoch)):
        raise AccessDenied('RECEIVER_BINDING_CHANGED')
    with service.enrolled(target, key_type=None) as enrollment:
        def run(command):
            check()
            enrollment.check()
            reply, session = service._read_widget_session(enrollment, target, command, 12)
            enrollment.check()
            check()
            if reply.get('rc') != 0 or not session['boot_id']:
                raise AccessDenied('OWNSHIP_UNVERIFIED')
            if (editing or startup) and session['boot_id'] != body['boot_id']:
                raise AccessDenied('WIDGET_BOOT_CHANGED')
            return reply['stdout'], session['boot_id']

        from . import ownship_startup as owner, ownship_vrx
        from .receiver_profiles import widget_dependency_plan

        profile = widget_dependency_plan(target.device_name, target.hardware, target.firmware)
        family = (profile or {}).get('definition_id')
        vrx = family == 'vrx.classic' and target.firmware == 'Ascent_G_Gnd_19_2_17'
        read = VRX_READ if family == 'vrx.classic' else READ
        output, boot = run(read)
        result, ring = _parse(output, target.serial_number, vrx=family == 'vrx.classic')
        if family == 'vrx.classic' and not vrx and (editing or startup):
            raise AccessDenied('OWNSHIP_STARTUP_UNAVAILABLE')

        def inventory(revision):
            text, observed = run(ownship_vrx.inspect_script(revision))
            if observed != boot:
                raise AccessDenied('WIDGET_BOOT_CHANGED')
            return ownship_vrx.inventory(text, revision)

        def package():
            # A bundled installation is self-contained. Never substitute
            # a user copy for a damaged or partially removed service.
            if BUNDLED_SERVICES.is_symlink() or BUNDLED_SERVICES.exists():
                try:
                    return owner.package(BUNDLED_SERVICES)
                except (OSError, ValueError) as error:
                    raise ValueError('OWNSHIP_PACKAGE_REQUIRED') from error
            if config_root is None:
                raise ValueError('OWNSHIP_PACKAGE_REQUIRED')
            for root in (config_root / 'services', Path.home() / 'Downloads'):
                try:
                    return owner.package(root)
                except (OSError, ValueError):
                    continue
            raise ValueError('OWNSHIP_PACKAGE_REQUIRED')

        if startup or result['state'] == 'absent':
            supported = vrx or family in ('vrx.max.hf', 'vrx.max.wf')
            if not supported and result['state'] == 'absent':
                result['install_issue'] = 'profile'
            if result['state'] == 'absent' and not editing and not startup and supported:
                try:
                    package()
                    result['install_available'] = True
                except ValueError:
                    result['install_available'] = False
                    result['install_issue'] = 'package'
                if vrx and result['install_available']:
                    try:
                        inventory(None)
                    except ValueError:
                        result.update(install_available=False, install_issue='startup')
                    except AccessDenied as error:
                        if str(error) != 'OWNSHIP_UNVERIFIED':
                            raise
                        result.update(install_available=False, install_issue='telemetry')
        if startup:
            mode = body['startup']
            fresh = mode == 'install' and result['state'] == 'absent'
            if not supported or config_root is None or (not fresh and (
                    not ring or result['state'] != 'stopped')):
                raise AccessDenied('OWNSHIP_STARTUP_UNAVAILABLE')
            if result.get('revision') != body['revision']:
                raise AccessDenied('OWNSHIP_CONFIG_CHANGED')
            try:
                if vrx:
                    before, state = inventory(result.get('revision'))
                    if mode == 'inspect' and body['expected_startup'] is None:
                        result['startup'] = state
                    elif (state == 'pending' and
                          ((fresh and body['expected_startup'] is None) or
                           (mode == 'finish' and body['expected_startup'] == 'pending'))):
                        config = (_encode(target.serial_number, '', False, 30, 'tx') if fresh else
                                  _encode(target.serial_number, result['callsign'], result['enabled'],
                                          result['stale_seconds'], ring))
                        command = ownship_vrx.install(package(), config, boot, before, finish=not fresh)
                        if run(command) != ('OWNSHIP_INSTALLED\n', boot):
                            raise ValueError
                        result, _ = _parse(run(read)[0], target.serial_number, vrx=True)
                        if (result.get('revision') != hashlib.sha256(config).hexdigest() or
                                inventory(result['revision'])[1] != 'standalone'):
                            raise ValueError
                        result['startup'] = 'standalone'
                    else:
                        raise AccessDenied('OWNSHIP_STARTUP_UNAVAILABLE')
                elif fresh or mode == 'finish':
                    if fresh:
                        if body['expected_startup'] is not None:
                            raise ValueError
                        config = _encode(target.serial_number, '', False, 30, 'tx')
                    else:
                        _, index = owner.observe(run, result['revision'], boot)
                        if owner.LABELS[index] != 'pending' or body['expected_startup'] != 'pending':
                            raise ValueError
                        config = _encode(target.serial_number, result['callsign'], result['enabled'],
                                         result['stale_seconds'], ring)
                    command = owner.install_command(package(), config, boot, finish=not fresh)
                    if run(command) != ('OWNSHIP_INSTALLED\n', boot):
                        raise ValueError
                    result, _ = _parse(run(read)[0], target.serial_number, vrx=vrx)
                    if result.get('revision') != hashlib.sha256(config).hexdigest():
                        raise ValueError
                    _, index = owner.observe(run, result['revision'], boot)
                    if owner.LABELS[index] != 'standalone':
                        raise ValueError
                    result['startup'] = 'standalone'
                elif mode == 'inspect' and body['expected_startup'] is None:
                    _, index = owner.observe(run, result['revision'], boot)
                    result['startup'] = owner.LABELS[index]
                elif mode in ('upgrade', 'rollback'):
                    data = package()
                    result['startup'] = owner.transition(run, result['revision'], boot, data,
                                                         mode, body['expected_startup'])
                else:
                    raise AccessDenied('OWNSHIP_REQUEST_INVALID')
            except ValueError as error:
                raise AccessDenied('OWNSHIP_STARTUP_UNVERIFIED') from error
            try:
                package()
                result['startup_package'] = True
            except (OSError, ValueError):
                result['startup_package'] = False
        elif editing:
            patch = body['changes']
            if not ring or result['revision'] != body['revision']:
                raise AccessDenied('OWNSHIP_CONFIG_CHANGED')
            if not isinstance(patch, dict) or set(patch) != {'callsign', 'enabled', 'stale_seconds'}:
                raise AccessDenied('OWNSHIP_REQUEST_INVALID')
            try:
                raw = _encode(target.serial_number, patch['callsign'], patch['enabled'],
                              patch['stale_seconds'], ring)
            except ValueError:
                raise AccessDenied('OWNSHIP_REQUEST_INVALID') from None
            if run(_write(raw, result['revision'], boot, vrx=vrx))[0] != 'saved\n':
                raise AccessDenied('OWNSHIP_UNVERIFIED')
            result, _ = _parse(run(read)[0], target.serial_number, vrx=vrx)
            if result.get('revision') != hashlib.sha256(raw).hexdigest():
                raise AccessDenied('OWNSHIP_UNVERIFIED')
        return dict(ok=True, selection_epoch=epoch, boot_id=boot, **result)
