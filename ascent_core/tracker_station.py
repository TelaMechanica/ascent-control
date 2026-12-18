"""Widget Manager admission for the legacy WF and packaged two-way Max stations."""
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


def receiver_profile(receiver):
    return recovery.station_profile(receiver.get('device_name'), receiver.get('hardware'),
                                    receiver.get('firmware'), receiver.get('serial_number'))


def legacy_supported(receiver):
    return (receiver_profile(receiver) == 'vrx.max.wf'
            and receiver.get('firmware') == 'Ascent_VRX_Max_19_2_17')


def _private(config, receiver, create=False):
    # Scope recovery to the physical unit, not a changing USB path, boot
    # or browser-selected folder. Never return the folder over HTTP.
    if not legacy_supported(receiver):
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
    for name in (*tracker_bench.STATION_PACKAGES.values(), tracker_bench.STATUS_DESKTOP_BUNDLE):
        try:
            data = tracker_bench._read(library, name)
            if name in tracker_bench.STATION_PACKAGES.values():
                tracker_bench._station_home(data, name)
            if sha256(data).hexdigest() == tracker_bench.BUNDLES[name][1]:
                return True
        except (OSError, ValueError):
            continue
    return False


def _probe(service, reviewed_target, boot_id, script):
    service._require()
    target = service._selector.capture()
    if (not boot_id or reviewed_target != (target.binding, service._widget_target_document(target))
            or not receiver_profile(reviewed_target[1])):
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
        script = script.removesuffix(recovery._LIVE) + '\npanel_mode=observe\n' + recovery._RESUMABLE + """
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
    if not receiver_profile(receiver):
        return inventory
    try:
        packaged = _package_observation(service, reviewed_target, boot_id, inventory, library, config)
    except _FAILURES + (AccessDenied,):
        return inventory
    if packaged is not None:
        return packaged
    if not legacy_supported(receiver):
        return inventory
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
    if action not in ('install', 'unload', 'recover') or not legacy_supported(receiver):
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


# Keep the earlier WF verifier for installed stations and rollback.
DUAL_STATION = recovery.StationInventory(
    '70d47161c92c0f57c150e5eb633c5c779103b4d1f65d32b8043fd4d41e63d3df',
    'a391c7e164efb9b61e3bf16589e5dcb81a546842cd333fca54e38cbfd97c3d77',
    '8528ca3d792bd08828022435e343731bcbdc5ff2c60477c615e402dbcbfbb231', 658)
FIELD_STATION = recovery.StationInventory(
    '5518973e9a5b0506724ea47cf1189982fee3be837d85cd8673e2e2097af695f1',
    '8dac5d303522e765d6a34754295c95930e9e5f05a206290a3e34daf77b05b2c9',
    '2b2f96bed75e07faf6e6d38801519b69075af7ed17b6d2c53aa43e6ba39f2821', 657, optional_panel=True)
EXTRA_INVENTORIES = {tracker_bench.FIELD_VERSION: FIELD_STATION,
                     tracker_bench.DUAL_VERSION: DUAL_STATION,
                     tracker_bench.OPTIONAL_VERSION: recovery.OPTIONAL_STATION}
EXTRA_PROFILES = {tracker_bench.FIELD_VERSION: recovery.DUAL_PROFILES,
                  tracker_bench.DUAL_VERSION: recovery.DUAL_PROFILES,
                  tracker_bench.OPTIONAL_VERSION: recovery.DUAL_PROFILES}


def package_supported(version, profile, firmware):
    if version == tracker_bench.STATION_VERSION:
        return profile == 'vrx.max.wf' and firmware == 'Ascent_VRX_Max_19_2_17'
    profiles = EXTRA_PROFILES.get(version, ())
    if version not in EXTRA_INVENTORIES or profile not in profiles:
        return False
    if profile == 'vrx.max.wf' and firmware == 'Ascent_VRX_Max_19_2_17':
        return True
    return (profiles == recovery.DUAL_PROFILES
            and firmware in ('Ascent_VRX_Max_19_2_14', 'Ascent_VRX_Max_19_2_17'))


def _inventory(version):
    if version == tracker_bench.STATION_VERSION:
        return PACKAGED
    if version not in EXTRA_INVENTORIES:
        raise AccessDenied('TRACKER_PACKAGE_REQUIRED')
    return EXTRA_INVENTORIES[version]


def _imported(library, version=tracker_bench.STATION_VERSION):
    try:
        name = tracker_bench.STATION_PACKAGES[version]
        data = tracker_bench._read(library, name)
        tracker_bench._station_home(data, name)
        return data
    except (OSError, ValueError):
        return None


def _package_probe(boot_id, version=tracker_bench.STATION_VERSION):
    base = recovery.netrunner_boot_guard(boot_id) + recovery._verification_script(_inventory(version), blank_mode="observe")
    if version == tracker_bench.STATION_VERSION:
        base += '\nif ! absent "$init/.acplus-tracker-paused"; then\n' + recovery._PAUSED + recovery._LIVE + """
    echo TRACKER_PAUSED
    exit 0
fi
"""
    # The previous release may be parked before its first retirement move.
    # Let the retained archive verify and restore that generation.
    return base + f'''
panel_mode=observe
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
    if absent "$base"; then seed_space "${base%/*}"; else seed_space "$base"; fi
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


def _package_state(service, reviewed_target, boot_id, version=tracker_bench.STATION_VERSION):
    reply = _probe(service, reviewed_target, boot_id, _package_probe(boot_id, version))
    if reply.get('rc') != 0:
        return None
    return {'TRACKER_BLANK\n': 'seed', 'TRACKER_PRESERVED\n': 'restore',
            'TRACKER_PAUSED\n': 'paused', 'TRACKER_CURRENT\n': 'unload', 'TRACKER_INTERRUPTED\n': 'recover',
            'TRACKER_PARKED\n': 'parked'}.get(reply.get('stdout'))


def _selected_version(service, reviewed_target, boot_id, fallback):
    # This read selects a verifier only. The full tree is independently checked
    # under the installation lock before it can be reported or replaced.
    if not EXTRA_INVENTORIES:
        return tracker_bench.STATION_VERSION
    script = recovery.netrunner_boot_guard(boot_id) + recovery._verification_script(PACKAGED, selecting=True) + """
for path in "$root" "$held" "$retired"; do
    if [ -L "$path/station-settings/current" ]; then
        readlink "$path/station-settings/current"
        exit 0
    fi
done
echo NONE
"""
    reply = _probe(service, reviewed_target, boot_id, script)
    if reply.get('rc') == 0:
        link = reply.get('stdout')
        if link == 'NONE\n':
            if fallback in EXTRA_INVENTORIES and EXTRA_INVENTORIES[fallback].optional_panel:
                return fallback
            return tracker_bench.STATION_VERSION if legacy_supported(reviewed_target[1]) else fallback
        if link in (PACKAGED.current + '\n', recovery._CURRENT + '\n'):
            return tracker_bench.STATION_VERSION
        for version, inventory in EXTRA_INVENTORIES.items():
            if link == inventory.current + '\n':
                return version
    raise AccessDenied('TRACKER_RECOVERY_UNVERIFIED')


def _available(library, profile, firmware):
    versions = [v for v in EXTRA_INVENTORIES
                if package_supported(v, profile, firmware) and _imported(library, v) is not None]
    if package_supported(tracker_bench.STATION_VERSION, profile, firmware) and _imported(library) is not None:
        versions.append(tracker_bench.STATION_VERSION)
    return sorted(versions, key=tracker_bench.station_version_key, reverse=True)


def _package_observation(service, reviewed_target, boot_id, inventory, library, config):
    receiver = reviewed_target[1]
    profile = receiver_profile(receiver)
    firmware = receiver.get('firmware')
    versions = _available(library, profile, firmware)
    live = (inventory.get('state') == 'running' and inventory.get('legacy') is True
            and inventory.get('startup') is True)
    if live:
        if versions and legacy_supported(receiver) and _inspect(service, reviewed_target, boot_id, 'unload') == 'unload':
            return dict(inventory, station_action='unload', package_action='update',
                        package_version=versions[0], package_eligible=True)
        return None
    if inventory.get('state') not in ('unknown', 'absent', 'runtime_unavailable'):
        return None
    if not versions and inventory.get('state') != 'unknown':
        return None
    if not legacy_supported(receiver) and not any(
            package_supported(v, profile, firmware) for v in EXTRA_INVENTORIES):
        return None
    selected = _selected_version(service, reviewed_target, boot_id, versions[0] if versions else None)
    if not package_supported(selected, profile, firmware):
        return None
    state = _package_state(service, reviewed_target, boot_id, selected)
    if state == 'paused' and selected == tracker_bench.STATION_VERSION:
        row = dict(state='runtime_unavailable', startup=False, version=selected, package_version=selected)
        if selected not in versions:
            return dict(row, station_reason='tracker_package_required')
        if tracker_bench.FIELD_VERSION in versions:
            row['package_action'] = 'switch_paused'
        return row
    if state == 'unload':
        row = dict(state='running', startup=True, version=selected, package_version=selected)
        if selected in versions:
            return dict(row, package_action='unload', alternatives=versions)
        return dict(row, station_reason='tracker_package_required')
    if not versions:
        return None
    if state in ('seed', 'restore') and inventory.get('state') == 'absent':
        return dict(state='absent', package_action='install', station_action='install',
                    package_version=versions[0])
    if state in ('recover', 'parked') and selected in versions:
        row = dict(state='interrupted', package_action='recover', package_version=selected)
        if state == 'parked':
            row.update(parked=True, alternatives=versions)
            if not legacy_supported(receiver):
                return row
            try:
                _retained(_private(config, reviewed_target[1]))
                row['rollback_available'] = True
            except _FAILURES + (AccessDenied,):
                pass
        return row
    return None


def _prepared(library, version, profile):
    from .tracker_payload import prepare
    inventory = _inventory(version)
    data = (_imported(library) if version == tracker_bench.STATION_VERSION
            else _imported(library, version))
    if data is None:
        raise AccessDenied('TRACKER_PACKAGE_REQUIRED')
    name = tracker_bench.STATION_PACKAGES[version]
    package = prepare(tracker_bench.manager_catalog(), name, data, profile=profile)
    if package.inventory != inventory or package.version != version:
        raise AccessDenied('TRACKER_RECOVERY_UNVERIFIED')
    return data, package


def apply_package(service, reviewed_target, boot_id, action, library, config,
                  version=tracker_bench.STATION_VERSION):
    receiver = reviewed_target[1]
    profile = receiver_profile(receiver)
    if not boot_id or not package_supported(version, profile, receiver.get('firmware')):
        raise AccessDenied('TRACKER_PROFILE_UNSUPPORTED')
    try:
        data, station = _prepared(library, version, profile)
        path = previous = None
        required = {version: data}
        selected = _selected_version(service, reviewed_target, boot_id, version)
        if not package_supported(selected, profile, receiver.get('firmware')):
            raise AccessDenied('TRACKER_PROFILE_UNSUPPORTED')
        if (action == 'update' and legacy_supported(receiver)
                and _inspect(service, reviewed_target, boot_id, 'unload') == 'unload'):
            path = _private(config, receiver, create=True)
            operation = 'update'
        else:
            state = _package_state(service, reviewed_target, boot_id, selected)
            if action in ('update', 'rollback') and selected != version:
                newer = tracker_bench.station_version_key(version) > tracker_bench.station_version_key(selected)
                paused = (state == 'paused' and selected == tracker_bench.STATION_VERSION
                          and version == tracker_bench.FIELD_VERSION and action == 'update')
                if ((action == 'update') != newer or (state not in ('unload', 'parked') and not paused)
                        or (state == 'parked' and newer)):
                    raise AccessDenied('TRACKER_PREFLIGHT_UNCONFIRMED')
                required[selected], previous = _prepared(library, selected, profile)
                operation = 'switch_paused' if paused else 'switch' if state == 'unload' else 'replace_parked'
            else:
                operation = {('install', 'seed'): 'seed', ('install', 'restore'): 'restore',
                             ('recover', 'recover'): 'restore', ('recover', 'parked'): 'restore',
                             ('rollback', 'parked'): 'rollback', ('unload', 'unload'): 'unload'}.get((action, state))
                if operation is None or (action != 'install' and version != selected):
                    raise AccessDenied('TRACKER_PREFLIGHT_UNCONFIRMED')
                if operation == 'rollback':
                    path = _retained(_private(config, receiver))

        def confirmed(receipt):
            for release, original in required.items():
                fresh = (_imported(library) if release == tracker_bench.STATION_VERSION
                         else _imported(library, release))
                if fresh != original:
                    raise AccessDenied('TRACKER_PACKAGE_REQUIRED')
            if receipt is not None and _retained(_private(config, receiver)) != receipt:
                raise AccessDenied('TRACKER_RECOVERY_UNVERIFIED')

        recovery.run(service, reviewed_target, boot_id, operation, path,
                     before_unload=confirmed, station=station, previous=previous)
    except _FAILURES:
        raise AccessDenied('TRACKER_RECOVERY_UNVERIFIED') from None
