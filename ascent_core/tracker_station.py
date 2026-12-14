"""Widget Manager admission for the legacy and packaged two-way Max WF station."""
from hashlib import sha256
from pathlib import Path
import re
import subprocess
import tarfile
import time

from . import tracker_bench, tracker_recovery as recovery
from .service_access import AccessDenied
from .widget_catalog_io import open_folder

RELEASE = 'tracker-max-wf-station'
_FAILURES = (OSError, ValueError, EOFError, tarfile.TarError, subprocess.TimeoutExpired)


def _supported(receiver):
    return (str(receiver.get('device_name')).lower() == 'ascent_vrx_max_wf'
            and receiver.get('firmware') == 'Ascent_VRX_Max_19_2_17'
            and receiver.get('hardware') == 'Ascent-VRX-Max-V2.2-10.0'
            and isinstance(receiver.get('serial_number'), str) and bool(receiver['serial_number'].strip()))


def _private(config, receiver, create=False):
    # Scope recovery to the physical unit, not a changing USB path, boot
    # or browser-selected folder. Never return the folder over HTTP.
    if not _supported(receiver):
        raise AccessDenied('TRACKER_PROFILE_UNSUPPORTED')
    key = sha256(('ascent.tracker.station.v1\0' + receiver['serial_number']).encode()).hexdigest()
    path = Path(config)
    if not path.is_absolute():
        raise AccessDenied('TRACKER_RECOVERY_UNVERIFIED')
    with open_folder(path):
        pass
    for component in ('Recovery', 'Tracker', key):
        path /= component
        if create:
            path.mkdir(mode=0o700, exist_ok=True)
        with open_folder(path):
            pass
    return path


def _retained(directory):
    with open_folder(directory) as folder, folder.entries() as entries:
        names = [item.name for item in entries if re.fullmatch(r'tracker-[a-f0-9]{64}[.]tgz', item.name)]
        if len(names) != 1:
            raise AccessDenied('TRACKER_RECOVERY_UNVERIFIED')
        name = names[0]
        data = folder.read(name, folder.stat(name), recovery._MAX)
        folder.check()
    if (name != 'tracker-' + sha256(data).hexdigest() + '.tgz' or
            recovery._bundle(data) != data):
        raise AccessDenied('TRACKER_RECOVERY_UNVERIFIED')
    return directory / name


def _desktop(library):
    for name in (tracker_bench.STATION_PACKAGE, tracker_bench.STATUS_DESKTOP_BUNDLE):
        try:
            data = tracker_bench._read(library, name)
            if name == tracker_bench.STATION_PACKAGE:
                tracker_bench._station_home(data)
            if sha256(data).hexdigest() == tracker_bench.BUNDLES[name][1]:
                return True
        except (OSError, ValueError):
            continue
    return False


def _probe(service, reviewed_target, boot_id, script):
    service._require()
    target = service._selector.capture()
    if (not boot_id or reviewed_target != (target.binding, service._widget_target_document(target))
            or not _supported(reviewed_target[1])):
        raise AccessDenied('RECEIVER_BINDING_CHANGED')
    with service.enrolled(target, key_type=None) as enrollment:
        enrollment.check()
        reply, session = service._read_widget_session(enrollment, target,
            '(\n' + script + '\n) 2>/dev/null', 30)
        enrollment.check()
    if target.binding != service._selector.capture().binding or session.get('boot_id') != boot_id:
        raise AccessDenied('RECEIVER_BINDING_CHANGED')
    return reply


def _inspect(service, reviewed_target, boot_id, action):
    script = recovery._command(boot_id, 'backup').removesuffix(recovery._CAPTURE)
    if action != 'unload':
        script = script.removesuffix(recovery._LIVE) + recovery._RESUMABLE + """
if [ "$resume" = yes ]; then echo TRACKER_RESUME; exit 0; fi
"""
    reply = _probe(service, reviewed_target, boot_id, script + '\necho TRACKER_READY\n')
    if reply.get('rc') == 0:
        if reply.get('stdout') == 'TRACKER_RESUME\n' and action != 'unload':
            return 'recover'
        if reply.get('stdout') == 'TRACKER_READY\n':
            return 'unload' if action == 'unload' else 'install'
    return None


def observation(service, reviewed_target, boot_id, inventory, library, config):
    receiver = reviewed_target[1]
    if not _supported(receiver):
        return inventory
    try:
        packaged = _package_observation(service, reviewed_target, boot_id, inventory, library, config)
    except _FAILURES + (AccessDenied,):
        return inventory
    if packaged is not None:
        return packaged
    live = (inventory.get('state') == 'running' and inventory.get('legacy') is True
            and inventory.get('startup') is True)
    if not (live or inventory.get('state') == 'absent' or
            (inventory.get('state') == 'runtime_unavailable' and inventory.get('legacy') is True)):
        return inventory
    try:
        if live:
            inventory = dict(inventory, package_eligible=True)
            if not _desktop(library):
                inventory = dict(inventory, station_reason='tracker_package_required')
            elif _inspect(service, reviewed_target, boot_id, 'unload') == 'unload':
                return dict(inventory, station_action='unload')
        _retained(_private(config, receiver))
        # Only a verified retained copy permits waiting for a handoff.
        # Access denial, receiver changes and invalid backups fail closed.
        absent = inventory.get('state') == 'absent'
        for attempt in range(2 if absent else 1):
            if attempt:
                time.sleep(0.35)
            try:
                action = _inspect(service, reviewed_target, boot_id, 'recover')
            except (AccessDenied, PermissionError):
                return dict(inventory, station_reason='access_denied') if absent else inventory
            except (OSError, subprocess.TimeoutExpired):
                # Let the manager schedule a fresh read. A second synchronous
                # timeout can exceed the request deadline.
                return dict(inventory, station_pending=True) if absent else inventory
            if action is not None:
                break
        if action == 'recover':
            return dict(inventory, state='interrupted', station_action='recover')
        if action == 'install' and inventory.get('state') == 'absent':
            return dict(inventory, station_action='install')
    except _FAILURES + (AccessDenied,):
        pass
    return inventory


def apply(service, reviewed_target, boot_id, action, library, config):
    receiver = reviewed_target[1]
    if action not in ('install', 'unload', 'recover') or not _supported(receiver):
        raise AccessDenied('TRACKER_PROFILE_UNSUPPORTED')
    if action == 'unload' and not _desktop(library):
        raise AccessDenied('TRACKER_PACKAGE_REQUIRED')
    try:
        # LOAD may follow a just-released panel UART. Repeat only an
        # inconclusive, same-boot preflight. Never repeat a transfer.
        started = time.monotonic()
        observed = _inspect(service, reviewed_target, boot_id, action)
        if action == 'install' and observed is None and time.monotonic() - started < 10:
            time.sleep(0.35)
            observed = _inspect(service, reviewed_target, boot_id, action)
        if observed != action:
            raise AccessDenied('TRACKER_PREFLIGHT_UNCONFIRMED')
        directory = _private(config, receiver, create=action == 'unload')
        if action == 'unload':
            def verified(receipt):
                if not _desktop(library) or _retained(_private(config, receiver)) != receipt:
                    raise AccessDenied('TRACKER_RECOVERY_UNVERIFIED')
            recovery.run(service, reviewed_target, boot_id, 'unload', directory, before_unload=verified)
        else:
            recovery.run(service, reviewed_target, boot_id, 'restore', _retained(directory))
    except _FAILURES:
        raise AccessDenied('TRACKER_RECOVERY_UNVERIFIED') from None


# The complete normalized application inventory is separate from the outer
# desktop digest. No uploaded manifest is accepted as receiver evidence.
PACKAGED = recovery.StationInventory(
    'd637861455520a50a3c57bea8e1b6e7c0b6dfe5a4abe9a6712143b1813e01477',
    'b4ff111f2315539d9ae15a8d9a33b7ae31ff2502574d0d3bacaf6f949774afa0',
    '7ecbb80a9473cf2e31f9764c2b04a5deb88081a8e37ed9723493b242c5a1ddd4', 658)


def _imported(library):
    try:
        data = tracker_bench._read(library, tracker_bench.STATION_PACKAGE)
        tracker_bench._station_home(data)
        return data
    except (OSError, ValueError):
        return None


def _package_probe(boot_id):
    base = recovery.netrunner_boot_guard(boot_id) + recovery._verification_script(PACKAGED)
    # The previous release may be parked before its first retirement move.
    # Let the retained archive verify and restore that generation.
    return base + f'''
if [ -L "$held/station-settings/current" ] &&
   [ "$(readlink "$held/station-settings/current")" = "{recovery._CURRENT}" ]; then
    exit 76
fi
''' + r"""
if absent "$root" && absent "$held"; then
    absent "$retired"
    absent "$main"
    absent "$settings"
    absent "$init/.acplus-tracker-paused"
    idle
    test "$(df -Pk "$base" | awk 'END {print $4}')" -ge 45056
    echo TRACKER_BLANK
    exit 0
fi
if ! absent "$root" && absent "$retired" && healthy; then
""" + recovery._LIVE + r"""
    echo TRACKER_CURRENT
    exit 0
fi
""" + recovery._RESUMABLE + r"""
if test "$resume" = no; then
    echo TRACKER_PRESERVED
elif ! absent "$held" && absent "$retired" && (verify "$held"); then
    echo TRACKER_PARKED
else
    echo TRACKER_INTERRUPTED
fi
"""


def _package_state(service, reviewed_target, boot_id):
    reply = _probe(service, reviewed_target, boot_id, _package_probe(boot_id))
    if reply.get('rc') != 0:
        return None
    return {'TRACKER_BLANK\n': 'seed', 'TRACKER_PRESERVED\n': 'restore',
            'TRACKER_CURRENT\n': 'unload', 'TRACKER_INTERRUPTED\n': 'recover',
            'TRACKER_PARKED\n': 'parked'}.get(reply.get('stdout'))


def _package_observation(service, reviewed_target, boot_id, inventory, library, config):
    imported = _imported(library) is not None
    live = (inventory.get('state') == 'running' and inventory.get('legacy') is True
            and inventory.get('startup') is True)
    if live:
        if imported and _inspect(service, reviewed_target, boot_id, 'unload') == 'unload':
            return dict(inventory, station_action='unload', package_action='update', package_eligible=True)
        return None
    if inventory.get('state') not in ('unknown', 'absent', 'runtime_unavailable'):
        return None
    if not imported and inventory.get('state') != 'unknown':
        return None
    state = _package_state(service, reviewed_target, boot_id)
    if state == 'unload':
        row = dict(state='running', startup=True, version=tracker_bench.STATION_VERSION)
        if imported:
            return dict(row, package_action='unload')
        return dict(row, station_reason='tracker_package_required')
    if not imported:
        return None
    if state in ('seed', 'restore') and inventory.get('state') == 'absent':
        return dict(state='absent', package_action='install', station_action='install')
    if state in ('recover', 'parked'):
        row = dict(state='interrupted', package_action='recover')
        if state == 'parked':
            try:
                _retained(_private(config, reviewed_target[1]))
                row['rollback_available'] = True
            except _FAILURES + (AccessDenied,):
                pass
        return row
    return None


def apply_package(service, reviewed_target, boot_id, action, library, config):
    from .tracker_payload import prepare
    receiver = reviewed_target[1]
    if not _supported(receiver) or not boot_id:
        raise AccessDenied('TRACKER_PROFILE_UNSUPPORTED')
    try:
        data = _imported(library)
        if data is None:
            raise AccessDenied('TRACKER_PACKAGE_REQUIRED')
        station = prepare(tracker_bench.station_catalog(), tracker_bench.STATION_PACKAGE,
                          data, profile='vrx.max.wf')
        if station.inventory != PACKAGED or station.version != tracker_bench.STATION_VERSION:
            raise AccessDenied('TRACKER_RECOVERY_UNVERIFIED')
        path = None
        if action == 'update':
            if _inspect(service, reviewed_target, boot_id, 'unload') != 'unload':
                raise AccessDenied('TRACKER_PREFLIGHT_UNCONFIRMED')
            path = _private(config, receiver, create=True)
            operation = 'update'
        else:
            state = _package_state(service, reviewed_target, boot_id)
            operation = {('install', 'seed'): 'seed', ('install', 'restore'): 'restore',
                         ('recover', 'recover'): 'restore', ('recover', 'parked'): 'restore',
                         ('rollback', 'parked'): 'rollback', ('unload', 'unload'): 'unload'}.get((action, state))
            if operation is None:
                raise AccessDenied('TRACKER_PREFLIGHT_UNCONFIRMED')
            if operation == 'rollback':
                path = _retained(_private(config, receiver))

        def confirmed(receipt):
            if _imported(library) != data:
                raise AccessDenied('TRACKER_PACKAGE_REQUIRED')
            if receipt is not None and _retained(_private(config, receiver)) != receipt:
                raise AccessDenied('TRACKER_RECOVERY_UNVERIFIED')

        recovery.run(service, reviewed_target, boot_id, operation, path,
                     before_unload=confirmed, station=station)
    except _FAILURES:
        raise AccessDenied('TRACKER_RECOVERY_UNVERIFIED') from None
