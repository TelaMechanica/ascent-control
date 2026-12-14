"""Widget Manager admission for the unversioned two-way Max WF station."""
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
    name = tracker_bench.STATUS_DESKTOP_BUNDLE
    try:
        data = tracker_bench._read(library, name)
    except (OSError, ValueError):
        return False
    return sha256(data).hexdigest() == tracker_bench.BUNDLES[name][1]


def _inspect(service, reviewed_target, boot_id, action):
    service._require()
    target = service._selector.capture()
    if (not boot_id or reviewed_target != (target.binding, service._widget_target_document(target))
            or not _supported(reviewed_target[1])):
        raise AccessDenied('RECEIVER_BINDING_CHANGED')
    # Read-only checks specific to the candidate action. Action execution
    # repeats every guard including the complete receiver file fingerprint.
    script = recovery._command(boot_id, 'backup').removesuffix(recovery._CAPTURE)
    if action != 'unload':
        script = script.removesuffix(recovery._LIVE) + recovery._RESUMABLE + """
if [ "$resume" = yes ]; then echo TRACKER_RESUME; exit 0; fi
"""
    with service.enrolled(target, key_type=None) as enrollment:
        enrollment.check()
        reply, session = service._read_widget_session(enrollment, target,
            '(\n' + script + '\necho TRACKER_READY\n) 2>/dev/null', 30)
        enrollment.check()
    if target.binding != service._selector.capture().binding or session.get('boot_id') != boot_id:
        raise AccessDenied('RECEIVER_BINDING_CHANGED')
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
    live = (inventory.get('state') == 'running' and inventory.get('legacy') is True
            and inventory.get('startup') is True)
    if not (live or inventory.get('state') == 'absent' or
            (inventory.get('state') == 'runtime_unavailable' and inventory.get('legacy') is True)):
        return inventory
    try:
        if live:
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
