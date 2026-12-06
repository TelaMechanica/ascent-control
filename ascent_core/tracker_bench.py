"""Discovery and retention of the reviewed standalone Tracker bench bundle."""
import json
from functools import lru_cache
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
from importlib.util import find_spec
from io import BytesIO
from itertools import chain, islice
from os import fsync, name as os_name
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile, ZipInfo

from . import reviewed_views
from .widget_catalog_io import open_folder
from .widget_catalog import _inspect, _safe_name
from .widget_sdk import MAX_ARCHIVE_BYTES, PackageInvalid

FILENAME = 'ascent-tracker-widget-bench-f2310b8.zip'
FLASH_BUNDLE = 'ascent-tracker-widget-bench-d619b80.zip'
MAX_BUNDLE = 'ascent-tracker-widget-max-9e10d47.zip'
HOME_DESKTOP_BUNDLE = 'ascent-tracker-home-view-d6d41a0.zip'
MAX_BUNDLE_IMAGE = 'firmware/crowpanel/tracker-crowpanel-playback-r2.bin'
MAX_BUNDLE_IMAGE_SHA256 = 'b75de1287a272a69e2e0b6c04814918274c5ffdb35e4d0dad126cfe469c37e6d'
FLASH_IMAGE = 'matc-aat-crowpanel-display-4beda77d-app.bin'
FLASH_IMAGE_SHA256 = '4beda77de705709bc7dddf9626038c31bc1e78c7c3d65b8ced514621294cdf06'
BUNDLES = {
    FILENAME: ('f2310b8', 'a5a976e16a3c2853b86cf413aca0a29eac9da47558eee97e43feb0c26d3ab0c9'),
    'ascent-tracker-widget-bench-7c2c0a9.zip': (
        '7c2c0a9', '5d0dc861d733abd8e63a962c0ee8f2ecc3d1cb46d769b55066926052352a7027'),
    FLASH_BUNDLE: ('d619b80', '3bf66f3eea9d1e3b6a32547b4d359404eeb6faac44b763e317a72c16ea193315'),
    MAX_BUNDLE: ('9e10d47', '8e21399abefe6e8fa36152a8ff8b4a7c0edd84859b209abad7caf8452181545b'),
    HOME_DESKTOP_BUNDLE: ('0.1.5-bench.d6d41a0', '217bbccd439dcbfbbb55830685e0a1127e59f0b6b920dcf93bb8cb38950aba78'),
    'ascent-tracker-standalone-0.1.4.zip': (
        '0.1.4', '56514ba9edd92ae2cc29c419c3c7737185a99656ad2c1262e9676060baf19ec9'),
    'ascent-tracker-standalone-0.1.3.zip': (
        '0.1.3', 'fd7ed6a35f804c0515fa0f17fa9e4f9a854b53aa70088f717cf1b17b1c6b44c9'),
}
RECEIVER_BUNDLES = {
    'ascent-mapster-max-1.2.2.zip': ('mapster', '1.2.2',
        '1467b46004c83e306ef12845b36a836eced35eb32eea35cb3a7933b95613f1d4'),
    'ascent-picker-1.2.1-bundle.zip': ('picker', '1.2.1',
        '5731ec078c88fbae460a29070f00e18f585c89728ca7b5100c18b9604097fe7a'),
    'ascent-netrunner-2.10.2-bundle.zip': ('netrunner', '2.10.2',
        '41859e6c676adcf99c709143d0ff1770913a29d3bcead22cf3860366dbd6764e'),
}
NETRUNNER_BUNDLE = 'ascent-netrunner-2.10.2-bundle.zip'
NETRUNNER_VARIANTS = {'max': 'netrunner-max-2.10.2', 'pro': 'netrunner-pro-2.10.1'}
MAX_BYTES = 128 * 1024
MAX_CONSOLIDATED_BYTES = 10 * 1024 * 1024


def _read(folder, filename):
    if filename not in BUNDLES:
        raise ValueError('Unknown Tracker bundle')
    limit = MAX_CONSOLIDATED_BYTES if filename == MAX_BUNDLE else MAX_BYTES
    with open_folder(folder) as opened:
        return opened.read(filename, opened.stat(filename), limit)


def _store(library, filename, data):
    library.mkdir(parents=True, exist_ok=True)
    destination = library / filename
    with NamedTemporaryFile(dir=library, delete=False) as tmp:
        temporary = Path(tmp.name)
        try:
            tmp.write(data)
            tmp.flush()
            fsync(tmp.fileno())
            tmp.close()  # Windows cannot link a named temporary file while it is open.
            try:
                destination.hardlink_to(temporary)
            except FileExistsError:
                with open_folder(library) as folder:
                    existing = folder.read(filename, folder.stat(filename), len(data))
                if existing != data:
                    raise FileExistsError('A different widget ZIP already occupies that filename')
                return False
            return True
        finally:
            tmp.close()
            temporary.unlink(missing_ok=True)


_UNIFIED_LEGACY = {
    'ascent-mapster.zip': ('mapster', '1.2.2', reviewed_views.CURRENT_MAPSTER,
                          'ascent-mapster-bench-9bd2730.zip', 'ascent-mapster-max-1.2.2.zip'),
    'ascent-picker.zip': ('picker', '1.2.1', reviewed_views.CURRENT_PICKER,
                         'ascent-picker-bench-94ba4e3.zip', 'ascent-picker-1.2.1-bundle.zip'),
    'ascent-netrunner.zip': ('netrunner', '2.10.2', reviewed_views.CURRENT_NETRUNNER,
                            'ascent-netrunner-bench-d6cee1a.zip', NETRUNNER_BUNDLE),
}
_UNIFIED_RELEASES = {
    'ascent-netrunner-2.10.12.zip': ('ascent-netrunner.zip', '2.10.12', reviewed_views.MAX_DIAGNOSTIC_NETRUNNER),
    'ascent-mapster-1.2.12.zip': ('ascent-mapster.zip', '1.2.12', reviewed_views.CLEAR_MAPSTER),
    'ascent-mapster-1.2.13.zip': ('ascent-mapster.zip', '1.2.13', reviewed_views.OWNSHIP_MAPSTER),
    'ascent-mapster-1.2.11.zip': ('ascent-mapster.zip', '1.2.11', reviewed_views.RECOVERY_MAPSTER),
    'ascent-netrunner-2.10.11.zip': ('ascent-netrunner.zip', '2.10.11', reviewed_views.RECOVERY_NETRUNNER),
    'ascent-picker-1.2.9.zip': ('ascent-picker.zip', '1.2.9', reviewed_views.FLEET_PREVIEW_PICKER),
    'ascent-picker-1.2.8.zip': ('ascent-picker.zip', '1.2.8', reviewed_views.FLEET_PREVIEW_PICKER),
    'ascent-picker-1.2.7.zip': ('ascent-picker.zip', '1.2.7', reviewed_views.FLEET_PREVIEW_PICKER),
    'ascent-picker-1.2.6.zip': ('ascent-picker.zip', '1.2.6', reviewed_views.CAPABILITIES_PICKER),
    'ascent-netrunner-2.10.10.zip': ('ascent-netrunner.zip', '2.10.10', reviewed_views.CLIENT_LINK_NETRUNNER),
    'ascent-netrunner-2.10.9.zip': ('ascent-netrunner.zip', '2.10.9', reviewed_views.CAPABILITIES_NETRUNNER),
    'ascent-mapster-1.2.3.zip': ('ascent-mapster.zip', '1.2.3', None),
    'ascent-picker-1.2.2.zip': ('ascent-picker.zip', '1.2.2', None),
    'ascent-netrunner-2.10.3.zip': ('ascent-netrunner.zip', '2.10.3', None),
    'ascent-mapster-1.2.9.zip': ('ascent-mapster.zip', '1.2.9', reviewed_views.LIBRARY_ACTIONS_MAPSTER),
    'ascent-mapster-1.2.10.zip': ('ascent-mapster.zip', '1.2.10', reviewed_views.LIBRARY_ACTIONS_MAPSTER),
    'ascent-mapster-1.2.8.zip': ('ascent-mapster.zip', '1.2.8', reviewed_views.FRESH_CAPABILITIES_MAPSTER),
    'ascent-mapster-1.2.7.zip': ('ascent-mapster.zip', '1.2.7', reviewed_views.CAPABILITIES_MAPSTER),
    'ascent-mapster-1.2.6.zip': ('ascent-mapster.zip', '1.2.6', reviewed_views.RECEIVER_MAPSTER),
    'ascent-mapster-1.2.5.zip': ('ascent-mapster.zip', '1.2.5', reviewed_views.INDUSTRIAL_MAPSTER),
    'ascent-mapster-1.2.4.zip': ('ascent-mapster.zip', '1.2.4', reviewed_views.PRESENTATION_MAPSTER),
    'ascent-netrunner-2.10.7.zip': ('ascent-netrunner.zip', '2.10.7', reviewed_views.AP_DEFAULTS_NETRUNNER),
    'ascent-netrunner-2.10.6.zip': ('ascent-netrunner.zip', '2.10.6', reviewed_views.SETUP_NETRUNNER),
    'ascent-netrunner-2.10.5.zip': ('ascent-netrunner.zip', '2.10.5', reviewed_views.TYPOGRAPHY_NETRUNNER),
    'ascent-netrunner-2.10.4.zip': ('ascent-netrunner.zip', '2.10.4', reviewed_views.PRESENTATION_NETRUNNER),
    'ascent-picker-1.2.4.zip': ('ascent-picker.zip', '1.2.4', reviewed_views.LIVE_PICKER),
    'ascent-picker-1.2.3.zip': ('ascent-picker.zip', '1.2.3', reviewed_views.PRESENTATION_PICKER),
}
UNIFIED_WIDGETS = frozenset(_UNIFIED_LEGACY) | frozenset(_UNIFIED_RELEASES)


def _unified_widget(data, name, pins, *, prepare_netrunner=None):
    release = _UNIFIED_RELEASES.get(name)
    identity = _UNIFIED_LEGACY.get(release[0] if release else name)
    if identity is None:
        return None
    widget, version, review, desktop, receiver = identity
    if release and release[2] is not None:
        review = release[2]
        desktop = f'ascent-{widget}-bench-{review.build}.zip'
    expected = {desktop: review.digest, receiver: RECEIVER_BUNDLES[receiver][2]}
    if release:
        version = release[1]
        manifest = {'schema': 'ascent.widget.package.v1', 'id': widget, 'version': version}
        expected['widget-package.json'] = sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    if widget == 'picker' and version == '1.2.9':
        from .picker_unload import (CLASSIC_PICKER_KITS, CLASSIC_STARTUP_KIT, CLASSIC_STARTUP_DIGEST,
                                    CLASSIC_STARTUP_WORKER, CLASSIC_STARTUP_WORKER_DIGEST)
        name = 'ascent-picker-classic-lifecycle-1.2.9.zip'
        expected.update({name: CLASSIC_PICKER_KITS[name], CLASSIC_STARTUP_KIT: CLASSIC_STARTUP_DIGEST,
                         CLASSIC_STARTUP_WORKER: CLASSIC_STARTUP_WORKER_DIGEST})
    if widget == 'picker' and version == '1.2.8':
        from .picker_unload import CLASSIC_PICKER_KIT, CLASSIC_PICKER_DIGEST
        expected[CLASSIC_PICKER_KIT] = CLASSIC_PICKER_DIGEST
    if widget == 'mapster':
        if version == '1.2.13':
            from .ownship_package import ARCHIVE_NAME, ARCHIVE_SHA256
            expected[ARCHIVE_NAME] = ARCHIVE_SHA256
        from .mapster_status import (CLASSIC_STATUS_ARCHIVE, CLASSIC_LOAD_ARCHIVE, CLASSIC_UNLOAD_ARCHIVE,
                                     CLASSIC_RESTORE_ARCHIVE, _CLASSIC_STATUS_PROGRAM, _CLASSIC_LOAD_PROGRAM,
                                     _CLASSIC_UNLOAD_PROGRAM, _CLASSIC_RESTORE_DIGEST)
        expected.update({CLASSIC_STATUS_ARCHIVE: _CLASSIC_STATUS_PROGRAM.archive_digest,
                         CLASSIC_LOAD_ARCHIVE: _CLASSIC_LOAD_PROGRAM.archive_digest,
                         CLASSIC_UNLOAD_ARCHIVE: _CLASSIC_UNLOAD_PROGRAM.archive_digest,
                         CLASSIC_RESTORE_ARCHIVE: _CLASSIC_RESTORE_DIGEST})
        if version == '1.2.10':
            from .mapster_status import CLASSIC_STOCK_PAYLOAD, _CLASSIC_STOCK_PAYLOAD_DIGEST, _CLASSIC_STOCK_WORKERS
            expected.update({name: program.archive_digest for name, program in _CLASSIC_STOCK_WORKERS.items()})
            expected[CLASSIC_STOCK_PAYLOAD] = _CLASSIC_STOCK_PAYLOAD_DIGEST
    try:
        with ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            if (len(entries) != len(expected) or {entry.filename for entry in entries} != set(expected)
                    or sum(entry.file_size for entry in entries) > MAX_CONSOLIDATED_BYTES):
                raise ValueError('Widget package inventory differs')
            files = {entry.filename: archive.read(entry) for entry in entries}
    except (BadZipFile, RuntimeError, NotImplementedError) as error:
        raise ValueError('Invalid widget package archive') from error
    if any(sha256(files[filename]).hexdigest() != digest for filename, digest in expected.items()):
        raise ValueError('Widget package component digest differs')
    files.pop('widget-package.json', None)
    if widget == 'netrunner':
        prepared = (prepare_netrunner(files[receiver]) if prepare_netrunner is not None
                    else _netrunner_flat_archives(files[receiver], pins))
        files.update(prepared)
    item = {'id': widget, 'version': version, 'kind': 'unified', 'desktop_name': desktop}
    # These are the receiver components whose archive digests were just checked,
    # not an inference from the package's desktop release number.
    if widget == 'netrunner':
        item['receiver_components'] = _netrunner_profiles(files[receiver], pins, RECEIVER_BUNDLES[receiver][1])
    else:
        item['receiver_components'] = [{'profile': 'max', 'version': RECEIVER_BUNDLES[receiver][1]}]
    if review in (reviewed_views.FRESH_CAPABILITIES_MAPSTER, reviewed_views.LIBRARY_ACTIONS_MAPSTER):
        item['refresh_scoped_capabilities'] = True
    return item, files


def _package(folder, name, pins, budget, *, prepare_netrunner=None):
    if not isinstance(name, str) or not _safe_name(name) or not name.lower().endswith('.zip'):
        raise ValueError('Invalid widget ZIP name')
    release = pins.get(name[:-4])
    monitor = reviewed_views.REVIEWS.get(name)
    pin = BUNDLES.get(name)
    limit = MAX_CONSOLIDATED_BYTES if name == MAX_BUNDLE else MAX_ARCHIVE_BYTES
    if name in UNIFIED_WIDGETS:
        data = folder.read(name, folder.stat(name), min(MAX_CONSOLIDATED_BYTES, budget))
        item, components = _unified_widget(data, name, pins, prepare_netrunner=prepare_netrunner)
        return data, item, components
    receiver = RECEIVER_BUNDLES.get(name)
    if release or receiver:
        limit = MAX_CONSOLIDATED_BYTES
    data = folder.read(name, folder.stat(name), min(limit, budget))
    if monitor:
        reviewed_views.verify_view(data, monitor)
        item = {'id': monitor.widget, 'version': monitor.build, 'kind': 'monitor'}
        if monitor in (*reviewed_views.PRESENTATION_REVIEWS, reviewed_views.CURRENT_MAPSTER,
                       reviewed_views.CURRENT_NETRUNNER, reviewed_views.CURRENT_PICKER):
            item['preferred'] = True
            item['presentation'] = monitor in reviewed_views.PRESENTATION_REVIEWS
            if monitor is reviewed_views.LIVE_PICKER:
                item['live_picker'] = True
            if monitor is reviewed_views.AP_DEFAULTS_NETRUNNER:
                item['ap_defaults'] = True
            if monitor is reviewed_views.SETUP_NETRUNNER:
                item['wifi_setup'] = True
            if monitor is reviewed_views.TYPOGRAPHY_NETRUNNER:
                item['shell_typography'] = True
            if monitor in (reviewed_views.LIBRARY_ACTIONS_MAPSTER, reviewed_views.FRESH_CAPABILITIES_MAPSTER, reviewed_views.CAPABILITIES_MAPSTER,
                           reviewed_views.CAPABILITIES_PICKER, reviewed_views.FLEET_PREVIEW_PICKER,
                           reviewed_views.CAPABILITIES_NETRUNNER, reviewed_views.CLIENT_LINK_NETRUNNER,
                           reviewed_views.RECOVERY_NETRUNNER, reviewed_views.MAX_DIAGNOSTIC_NETRUNNER):
                item['runtime_capabilities'] = True
            if monitor is reviewed_views.CLIENT_LINK_NETRUNNER:
                item['client_link_capabilities'] = True
            if monitor is reviewed_views.RECOVERY_NETRUNNER:
                item['recovery_candidate'] = True
            if monitor is reviewed_views.MAX_DIAGNOSTIC_NETRUNNER:
                item['max_diagnostic_candidate'] = True
            if monitor is reviewed_views.RECOVERY_MAPSTER:
                item['recovery_candidate'] = True
            if monitor in (reviewed_views.FRESH_CAPABILITIES_MAPSTER, reviewed_views.LIBRARY_ACTIONS_MAPSTER):
                item['refresh_scoped_capabilities'] = True
            if monitor is reviewed_views.RECEIVER_MAPSTER:
                item['receiver_workflow'] = True
            if monitor is reviewed_views.INDUSTRIAL_MAPSTER:
                item['industrial_presentation'] = True
    elif receiver:
        widget, version, expected = receiver
        if sha256(data).hexdigest() != expected:
            raise ValueError('Widget ZIP digest differs')
        item = {'id': widget, 'version': version, 'kind': 'receiver'}
        if name == NETRUNNER_BUNDLE:
            item['profiles'] = _netrunner_profiles(data, pins, version)
    elif pin or release:
        expected = pin[1] if pin else release['sha256']
        if sha256(data).hexdigest() != expected:
            raise ValueError('Widget ZIP digest differs')
        item = {'id': 'tracker' if pin else release['widget_id'],
                'version': pin[0] if pin else release['version'],
                'kind': 'host' if pin else 'receiver'}
    else:
        package = _inspect(data)
        item = {'id': package['id'], 'version': package['version'], 'kind': 'preview',
                'sha256': sha256(data).hexdigest()}
    return data, item, None


def receiver_lifecycle(report, packages):
    """Project manager observations into the same offer format for each widget."""
    widgets = {}

    def widget(widget_id, observed, version, candidates, *, unavailable_reason=None):
        by_action = {}
        for action in ('load', 'update', 'unload', 'rollback'):
            offers = [{'release_id': item['id'], 'receiver_payload_version': item['version']}
                      for item in candidates
                      if ('load' if item['action'] == 'install' else item['action']) == action]
            reason = unavailable_reason or ('receiver_state_unverified' if observed == 'unknown' else
                      'no_reviewed_update' if action in ('update', 'rollback') else
                      'no_verified_package_for_load' if action == 'load' and observed == 'absent' else
                      'operation_unavailable_for_receiver_state')
            by_action[action] = {'available': bool(offers), 'reason': None if offers else reason,
                                 'offers': offers}
        name = report['receiver']['device_name'].lower()
        profile = ('max' if name in ('ascent_vrx_max', 'ascent_vrx_max_hf', 'ascent_vrx_max_wf')
                   else 'pro' if name == 'ascent_vrx_pro' else 'classic' if name == 'ascent_vrx' else None)
        releases = []
        for package in packages:
            if package.get('source') != 'library' or package.get('id') != widget_id or package.get('kind') != 'unified':
                continue
            for component in package.get('receiver_components', ()):
                if component.get('profile') == profile:
                    releases.append({'package_version': package['version'], 'receiver_version': component['version']})
        releases.sort(key=lambda entry: tuple(map(int, entry['package_version'].split('.'))), reverse=True)
        widgets[widget_id] = {
            'desktop_package_versions': sorted({p['version'] for p in packages
                                                if p['id'] == widget_id and p['kind'] == 'unified'}),
            'receiver_payload_version': version,
            'receiver_state': observed,
            'available_receiver_release': releases[0] if releases else None,
            'operations': by_action,
        }

    installed = report.get('installed_version')
    netrunner_state = ('present' if installed or report.get('classic_handoff_verified') is True else
                       'absent' if report.get('files_present') is False else 'unknown')
    widget('netrunner', netrunner_state, installed, report.get('available_releases', ()))
    if installed:
        widgets['netrunner']['operations']['unload'] = {
            'available': False, 'reason': 'netrunner_unload_not_safe', 'offers': []}

    picker = report.get('picker_inventory') or {}
    picker_state = {'Loaded': 'running', 'Absent': 'absent',
                    'Runtime unavailable': 'runtime_unavailable'}.get(picker.get('state'), 'unknown')
    picker_version = picker.get('version')
    picker_offers = []
    picker_max = report['receiver']['device_name'].lower() in (
        'ascent_vrx_max', 'ascent_vrx_max_hf', 'ascent_vrx_max_wf',
    )
    if picker_max and picker_state == 'absent' and picker.get('load_available') is True:
        picker_offers.append({'action': 'install', 'id': 'picker-max-1.2.1', 'version': '1.2.1'})
    classic_ready = (report['receiver']['device_name'] == 'Ascent_VRX'
                     and picker.get('shared_layout_verified') is True)
    if classic_ready:
        from .picker_unload import CLASSIC_PICKER_RELEASE
        if picker.get('load_available') is True:
            picker_offers.append({'action': 'install', 'id': CLASSIC_PICKER_RELEASE, 'version': '1.2.0'})
        if picker.get('unload_available') is True:
            picker_offers.append({'action': 'unload', 'id': CLASSIC_PICKER_RELEASE, 'version': '1.2.0'})
    widget('picker', picker_state, picker_version, picker_offers,
           unavailable_reason=(picker.get('lifecycle_reason', 'classic_picker_lifecycle_unavailable')
                               if report['receiver']['device_name'].lower() == 'ascent_vrx' and not classic_ready else None))
    if picker_max and picker_version == '1.2.1' and picker_state in ('running', 'runtime_unavailable'):
        widgets['picker']['operations']['unload']['reason'] = 'picker_unload_not_safe'

    if 'mapster_inventory' in report:
        mapster = report['mapster_inventory'] or {}
        classic = report['receiver']['device_name'] == 'Ascent_VRX'
        version = '1.2.5' if classic else '1.2.2'
        release = 'mapster-max-1.2.2'
        if classic:
            release = 'mapster-classic-stock-1.2.5' if mapster.get('stock') is True else 'mapster-classic-1.2.5'
        installed = mapster.get('installed_version')
        mapster_state = 'unknown'
        offers = []
        if mapster.get('ok') is True:
            if mapster.get('files_present') is False:
                mapster_state = 'absent'
                if mapster.get('load_available') is True:
                    offers.append({'action': 'install', 'id': release, 'version': version})
            elif mapster.get('files_present') is True and installed == version:
                mapster_state = 'running' if mapster.get('runtime_verified') is True else 'runtime_unavailable'
                if not classic or mapster.get('unload_available') is True:
                    offers.append({'action': 'unload', 'id': release, 'version': version})
                if classic and mapster.get('stock') is True and mapster.get('load_available') is True:
                    offers.append({'action': 'install', 'id': release, 'version': version})
        widget('mapster', mapster_state, installed, offers)
    return {'schema': 'ascent.widget.lifecycle.v1', 'receiver': report['receiver'],
            'receiver_session': report.get('receiver_session'), 'widgets': widgets}


def discover(roots, pins):
    # Each desktop release still checks its complete outer inventory and hashes.
    # Multiple releases can carry identical, already reviewed receiver bytes.
    @lru_cache(maxsize=1)
    def prepare_netrunner(bundle):
        return _netrunner_flat_archives(bundle, pins)

    def package_versions():
        specs = chain(
            ((name, spec[0], spec[1]) for name, spec in _UNIFIED_LEGACY.items()),
            ((name, _UNIFIED_LEGACY[spec[0]][0], spec[1]) for name, spec in _UNIFIED_RELEASES.items()),
        )
        yield from specs
        for name, (version, _) in BUNDLES.items():
            release = version.partition('-')[0]
            components = release.split('.')
            if len(components) == 3 and all(part.isdecimal() for part in components):
                yield name, 'tracker', release

    families = {}
    for name, widget, version in package_versions():
        families.setdefault(widget, []).append((tuple(map(int, version.split('.'))), name))
    rows = []
    reviewed = set(BUNDLES) | set(RECEIVER_BUNDLES) | UNIFIED_WIDGETS | set(reviewed_views.REVIEWS) | {key + '.zip' for key in pins}
    for source, path in roots.items():
        try:
            with open_folder(path) as folder, folder.entries() as entries:
                # Give each widget's latest available ZIP a turn before older releases.
                ranked = []
                for versions in families.values():
                    present = []
                    for _, name in sorted(versions, reverse=True):
                        try:
                            size = folder.stat(name).st_size
                        except OSError:
                            continue
                        if 0 < size <= MAX_CONSOLIDATED_BYTES:
                            present.append(name)
                    ranked.extend(enumerate(present))
                preferred = [name for _, name in sorted(ranked)]
                review_order = preferred + sorted(reviewed - set(preferred))
                candidates = (entry.name for entry in islice(entries, 8192)
                              if entry.name not in reviewed and entry.name.lower().endswith('.zip'))
                budget = 32 * 1024 * 1024
                for name in chain(review_order, candidates):
                    try:
                        size = folder.stat(name).st_size
                        limit = MAX_CONSOLIDATED_BYTES if name in reviewed else MAX_ARCHIVE_BYTES
                        if not 0 < size <= min(limit, budget):
                            continue
                        budget -= size
                        _, item, _ = _package(folder, name, pins, size, prepare_netrunner=prepare_netrunner)
                    except (OSError, ValueError, PackageInvalid):
                        continue
                    rows.append({'source': source, 'name': name, **item})
        except OSError:
            continue
    return sorted(rows, key=lambda row: (row['id'], row['version'], row['name'], row['source']))


def _netrunner_profiles(data, pins, version):
    """Describe the reviewed receiver bundle independently of any receiver."""
    try:
        with ZipFile(BytesIO(data)) as outer:
            manifest = json.loads(outer.read('bundle.json'))
        if (manifest['schema'], manifest['id'], manifest['version']) != (
                'ascent.receiver_widget_bundle.v1', 'netrunner', version):
            raise ValueError('NetRunner bundle descriptor differs')
        profiles = []
        for profile, info in manifest['profiles'].items():
            if profile not in ('classic', 'max', 'pro') or info['file'] != f'variants/{profile}.zip':
                raise ValueError('NetRunner profile differs')
            release_id = NETRUNNER_VARIANTS.get(profile)
            release = pins.get(release_id)
            profiles.append({'profile': profile, 'version': info['version'],
                             'manager_release': release_id if release and
                             release['version'] == info['version'] else None})
        return profiles
    except (KeyError, BadZipFile, TypeError, AttributeError) as error:
        raise ValueError('NetRunner bundle inventory differs') from error


def _netrunner_flat_archives(data, pins):
    """Derive only the flat archives already admitted by the receiver manager."""
    derived = {}
    try:
        with ZipFile(BytesIO(data)) as outer:
            for profile, release_id in NETRUNNER_VARIANTS.items():
                release = pins[release_id]
                target = BytesIO()
                with (ZipFile(BytesIO(outer.read(f'variants/{profile}.zip'))) as variant,
                      ZipFile(target, 'w') as flat):
                    for name, expected in release['files'].items():
                        blob = variant.read(f'payload/{name}')
                        if sha256(blob).hexdigest() != expected:
                            raise ValueError('NetRunner variant file differs from the application pin')
                        entry = ZipInfo(name)
                        entry.create_system = 3
                        entry.external_attr = 0o100644 << 16
                        flat.writestr(entry, blob, compress_type=ZIP_DEFLATED, compresslevel=9)
                archive = target.getvalue()
                if sha256(archive).hexdigest() != release['sha256']:
                    raise ValueError('NetRunner archive differs from the application pin')
                derived[release_id + '.zip'] = archive
    except (KeyError, BadZipFile) as error:
        raise ValueError('NetRunner bundle inventory differs') from error
    return derived


def reviewed_unified_component(library, widget, component_names):
    """Read a reviewed Mapster/Picker component without extracting the ZIP.

    Called only when the standalone component is absent. A corrupt newest
    combined release is an error, not a reason to silently use an older one.
    The complete release inventory is verified before any component is used.
    """
    if widget not in ('mapster', 'picker') or not component_names:
        raise ValueError('Unsupported unified widget component')
    names = sorted(
        (name for name, release in _UNIFIED_RELEASES.items()
         if _UNIFIED_LEGACY[release[0]][0] == widget),
        key=lambda name: tuple(map(int, _UNIFIED_RELEASES[name][1].split('.'))),
        reverse=True,
    ) + [f'ascent-{widget}.zip']
    with open_folder(library) as folder:
        for name in names:
            try:
                entry = folder.stat(name)
            except FileNotFoundError:
                continue
            data = folder.read(name, entry, MAX_CONSOLIDATED_BYTES)
            item, components = _unified_widget(data, name, {})
            if item['id'] != widget:
                raise ValueError('Unexpected unified widget identity')
            for component in component_names:
                if component in components:
                    return components[component]
    raise FileNotFoundError('Reviewed widget component unavailable')


def netrunner_unified_release(library, release_id, pins):
    """Read a pinned receiver release from a completely verified unified ZIP.

    Discovery is read-only. A present but invalid newer package is refused rather
    than silently replaced by an older package, and the entire package inventory
    is checked before returning the separately pinned receiver bytes.
    """
    from .widget_sdk import verify_release_payload

    pin = pins.get(release_id)
    if not isinstance(pin, dict) or release_id not in NETRUNNER_VARIANTS.values():
        return None
    names = sorted(
        (name for name, release in _UNIFIED_RELEASES.items()
         if release[0] == 'ascent-netrunner.zip'),
        key=lambda name: tuple(map(int, _UNIFIED_RELEASES[name][1].split('.'))),
        reverse=True,
    ) + ['ascent-netrunner.zip']
    with open_folder(library) as folder:
        for name in names:
            try:
                info = folder.stat(name)
            except FileNotFoundError:
                continue
            try:
                data = folder.read(name, info, MAX_CONSOLIDATED_BYTES)
                _, components = _unified_widget(data, name, pins)
            except (ValueError, PackageInvalid) as error:
                raise PackageInvalid('Unified NetRunner package is invalid') from error
            archive = components.get(release_id + '.zip')
            if archive is not None:
                verify_release_payload(archive, archive_digest=pin['sha256'],
                                       file_digests=pin['files'])
                return archive
    return None


def prepare_netrunner_unified_release(library, release_id, pins):
    """Publish a missing reviewed component only after an explicit action."""
    archive = netrunner_unified_release(library, release_id, pins)
    if archive is None:
        raise FileNotFoundError('Reviewed NetRunner receiver release unavailable')
    return _store(Path(library), release_id + '.zip', archive)

def import_candidate(roots, library, source, name, pins):
    if source not in ('library', 'downloads', 'application', 'application_widgets'):
        raise ValueError('Unknown widget source')
    with open_folder(roots[source]) as folder:
        data, _, derived = _package(folder, name, pins, MAX_CONSOLIDATED_BYTES)
    if derived is None and name == NETRUNNER_BUNDLE:
        derived = _netrunner_flat_archives(data, pins)
    if source == 'library' and not derived:
        raise ValueError('Only a reviewed combined package can be prepared from the library')
    if not derived:
        return _store(library, name, data)
    library.mkdir(parents=True, exist_ok=True)
    # Check for conflicts before publishing any of the package's admitted variants.
    # Per-file hard links still enforce the conflict rule if another writer races us.
    with open_folder(library) as folder:
        for filename, archive in ((name, data), *derived.items()):
            try:
                existing = folder.read(filename, folder.stat(filename), len(archive))
            except FileNotFoundError:
                continue
            if existing != archive:
                raise FileExistsError('A different widget ZIP already occupies that filename')
    copied = False
    for filename, archive in derived.items():
        copied = _store(library, filename, archive) or copied
    return _store(library, name, data) or copied


VIEW_FILES = (
    'host/widget_server.py', 'host/widget_status.py',
    'widget/index.html', 'widget/tracker.css', 'widget/tracker.js',
)


FLASH_VIEW_FILES = ('host/aat_flash.py', 'host/aat_flash_plan.py')


def _flash_image(library, *, consolidated_bundle=None):
    if os_name != 'nt':
        return None
    try:
        if version('esptool') != '4.5.1' or find_spec('serial') is None:
            return None
        if consolidated_bundle is not None:
            from zipfile import ZipFile
            from io import BytesIO

            with ZipFile(BytesIO(consolidated_bundle)) as package:
                image = package.read(MAX_BUNDLE_IMAGE)
            return image if sha256(image).hexdigest() == MAX_BUNDLE_IMAGE_SHA256 else None
        with open_folder(library) as folder:
            image = folder.read(FLASH_IMAGE, folder.stat(FLASH_IMAGE), 0x300000)
    except (OSError, PackageNotFoundError):
        return None
    return image if sha256(image).hexdigest() == FLASH_IMAGE_SHA256 else None


class TrackerView:
    """Own the reviewed widget server and its extraction directory."""
    def __init__(self):
        from threading import Lock
        import atexit

        self._lock = Lock()
        self._process = None
        self._directory = None
        self._status_file = None
        self._filename = None
        self._flash_enabled = False
        self._url = None
        self._parent_origin = None
        atexit.register(self.close)

    def status(self):
        with self._lock:
            if self._process is None or self._process.poll() is not None:
                return {'loaded': False}
            return {'loaded': True, 'name': self._filename, 'url': self._url}

    def unload(self):
        with self._lock:
            self._stop()

    def close(self):
        with self._lock:
            self._stop(wait_for_flash=True)

    def _stop(self, *, wait_for_flash=False):
        from subprocess import TimeoutExpired

        if self._process is not None:
            if self._process.stdin is not None:
                self._process.stdin.close()
                try:
                    self._process.wait(timeout=None if wait_for_flash else 2)
                except TimeoutExpired:
                    raise OSError('Tracker is finishing a firmware operation.') from None
            elif self._process.poll() is None:
                self._process.terminate()
                try:
                    self._process.wait(timeout=2)
                except TimeoutExpired:
                    self._process.kill()
                    self._process.wait()
            self._process.stdout.close()
            self._process = None
        if self._directory is not None:
            self._directory.cleanup()
            self._directory = None
        self._status_file = self._filename = self._url = None
        self._parent_origin = None
        self._flash_enabled = False

    def open(self, library, status_file, filename=FILENAME, *, parent_origin=None):
        from io import BytesIO
        from queue import Empty, Queue
        import re
        import subprocess
        import sys
        import os
        from tempfile import TemporaryDirectory
        from threading import Thread
        from zipfile import ZipFile

        if parent_origin is not None and not re.fullmatch(r'http://127[.]0[.]0[.]1:[0-9]{1,5}', parent_origin):
            raise ValueError('Invalid Tracker parent origin')
        data = _read(library, filename)
        if sha256(data).hexdigest() != BUNDLES[filename][1]:
            raise ValueError('Tracker bundle digest differs')
        status_file = status_file.resolve()
        supports_flash = filename in (FLASH_BUNDLE, MAX_BUNDLE, HOME_DESKTOP_BUNDLE)
        image = (_flash_image(library, consolidated_bundle=data if filename == MAX_BUNDLE else None)
                 if supports_flash else None)
        with self._lock:
            if (self._process is not None and self._process.poll() is None
                    and self._status_file == status_file and self._filename == filename
                    and self._parent_origin == parent_origin
                    and self._flash_enabled == (image is not None)
                    and (self._process.stdin is None or not self._process.stdin.closed)):
                return self._url
            self._stop()
            self._directory = TemporaryDirectory(prefix='ascent-tracker-view-')
            root = Path(self._directory.name)
            try:
                with ZipFile(BytesIO(data)) as bundle:
                    for name in VIEW_FILES + (FLASH_VIEW_FILES if supports_flash else ()):
                        target = root / name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(bundle.read(name))
                if parent_origin is None:
                    bootstrap = ('import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); '
                                 'sys.argv.pop(0); runpy.run_path(sys.argv[0], run_name="__main__")')
                else:
                    bootstrap = ('import sys; sys.argv.pop(1)\n' +
                                 reviewed_views._EMBEDDED_WIDGET_BOOTSTRAP.replace('HANDLER_NAME', 'TrackerHandler') +
                                 '\nwidget_server.main()')
                env = os.environ.copy()
                if parent_origin is not None:
                    env['ASCENT_WIDGET_PARENT_ORIGIN'] = parent_origin
                else:
                    env.pop('ASCENT_WIDGET_PARENT_ORIGIN', None)
                options = ['--parent-pipe'] if supports_flash else []
                if image is not None:
                    image_name = Path(MAX_BUNDLE_IMAGE).name if filename == MAX_BUNDLE else FLASH_IMAGE
                    application = root / image_name
                    application.write_bytes(image)
                    options += ['--aat-application', str(application), '--aat-backups',
                                str(status_file.parent / 'tracker-aat-recovery')]
                self._process = subprocess.Popen(
                    [sys.executable, '-I', '-B', '-c', bootstrap, str(root / 'host'),
                     str(root / 'host/widget_server.py'), str(status_file), *options],
                    stdin=subprocess.PIPE if supports_flash else None, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), env=env)
                result = Queue()
                stream = self._process.stdout

                def announce():
                    try:
                        result.put(stream.readline(128))
                    except (OSError, ValueError):
                        result.put(b'')

                Thread(target=announce, daemon=True).start()
                try:
                    announcement = result.get(timeout=5).strip().decode('ascii')
                except (Empty, UnicodeError):
                    raise OSError('Tracker did not report a ready view') from None
                match = re.fullmatch(r'http://127\.0\.0\.1:([0-9]{1,5})/', announcement)
                if not match or not 0 < int(match[1]) <= 65535:
                    raise OSError('Tracker reported an invalid view address')
                self._status_file = status_file
                self._filename = filename
                self._flash_enabled = image is not None
                self._url = announcement
                self._parent_origin = parent_origin
                return announcement
            except Exception:
                self._stop()
                raise


view = TrackerView()
