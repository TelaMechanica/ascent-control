"""Discovery and retention of the reviewed standalone Tracker bench bundle."""
import json
import re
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

from . import reviewed_views, widget_release_catalog
from .receiver_profiles import resolve_receiver_profile
from .widget_catalog_io import open_folder
from .widget_catalog import _inspect, _safe_name
from .widget_sdk import MAX_ARCHIVE_BYTES, PackageInvalid

FILENAME = 'ascent-tracker-widget-bench-f2310b8.zip'
FLASH_BUNDLE = 'ascent-tracker-widget-bench-d619b80.zip'
MAX_BUNDLE = 'ascent-tracker-widget-max-9e10d47.zip'
STATUS_DESKTOP_BUNDLE = 'ascent-tracker-home-view-46c5e91.zip'
PREVIOUS_STATUS_BUNDLE = 'ascent-tracker-home-view-3e35958.zip'
STATION_PACKAGE = 'ascent-tracker-0.2.0.zip'
OPTIONAL_VERSION = '0.2.2'
OPTIONAL_PACKAGE = f'ascent-tracker-{OPTIONAL_VERSION}.zip'
DUAL_VERSION = '0.2.1'
DUAL_PACKAGE = f'ascent-tracker-{DUAL_VERSION}.zip'
STATION_CATALOG_SHA256 = 'c56d5cd2d47b605ef2a4086f6195c62efb8e77822fe5e12391b2af1f042672cc'
STATUS_DESKTOP_BUNDLES = (STATUS_DESKTOP_BUNDLE, PREVIOUS_STATUS_BUNDLE)
HOME_PROVIDERS = (*STATUS_DESKTOP_BUNDLES, STATION_PACKAGE, DUAL_PACKAGE, OPTIONAL_PACKAGE)
HOME_DESKTOP_BUNDLE = 'ascent-tracker-home-view-d6d41a0.zip'
MAX_BUNDLE_IMAGE = 'firmware/crowpanel/tracker-crowpanel-playback-r2.bin'
MAX_BUNDLE_IMAGE_SHA256 = 'b75de1287a272a69e2e0b6c04814918274c5ffdb35e4d0dad126cfe469c37e6d'
FLASH_IMAGE = 'matc-aat-crowpanel-display-4beda77d-app.bin'
FLASH_IMAGE_SHA256 = '4beda77de705709bc7dddf9626038c31bc1e78c7c3d65b8ced514621294cdf06'
BUNDLES = {
    OPTIONAL_PACKAGE: (OPTIONAL_VERSION, 'a84cdcb690da94ddc6b60fa885175fdfe5c5be40467642c3fb270192d670a752'),
    DUAL_PACKAGE: (DUAL_VERSION, 'c2a01603c1a14df931096ac0ff6f92dde1fedd00a02fdd2c06199b489b3f7798'),
    STATION_PACKAGE: ('0.2.0', '5a4cc566c4379af22b9abc0abc492a49d6f7a05c20bcbcde6074499f22f89922'),
    FILENAME: ('f2310b8', 'a5a976e16a3c2853b86cf413aca0a29eac9da47558eee97e43feb0c26d3ab0c9'),
    'ascent-tracker-widget-bench-7c2c0a9.zip': (
        '7c2c0a9', '5d0dc861d733abd8e63a962c0ee8f2ecc3d1cb46d769b55066926052352a7027'),
    FLASH_BUNDLE: ('d619b80', '3bf66f3eea9d1e3b6a32547b4d359404eeb6faac44b763e317a72c16ea193315'),
    MAX_BUNDLE: ('9e10d47', '8e21399abefe6e8fa36152a8ff8b4a7c0edd84859b209abad7caf8452181545b'),
    STATUS_DESKTOP_BUNDLE: ('0.1.7-bench.46c5e91', 'da9bb17c808a3bb72943e772dafda123c515b7f4ffd538569c76835e914a6625'),
    PREVIOUS_STATUS_BUNDLE: ('0.1.6-bench.3e35958', '700d1d0eb76f92ec7dfa30fa32481b03a8f729552f3fc78f007d98501728bc33'),
    HOME_DESKTOP_BUNDLE: ('0.1.5-bench.d6d41a0', '217bbccd439dcbfbbb55830685e0a1127e59f0b6b920dcf93bb8cb38950aba78'),
    'ascent-tracker-standalone-0.1.4.zip': (
        '0.1.4', '56514ba9edd92ae2cc29c419c3c7737185a99656ad2c1262e9676060baf19ec9'),
    'ascent-tracker-standalone-0.1.3.zip': (
        '0.1.3', 'fd7ed6a35f804c0515fa0f17fa9e4f9a854b53aa70088f717cf1b17b1c6b44c9'),
}
STATION_VERSION = BUNDLES[STATION_PACKAGE][0]
STATION_RELEASE = 'tracker-max-wf-' + STATION_VERSION
RECEIVER_BUNDLES = {
    'ascent-mapster-max-1.2.3.zip': ('mapster', '1.2.3',
        'fea8f474538f8e309744f02386e61332fc127b29105d49b86daecf015e82352c'),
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


def _reviewed_limit(name):
    return (widget_release_catalog.MAX_TRACKER_BYTES if name in STATION_PACKAGES.values()
            else MAX_CONSOLIDATED_BYTES)


# Registered once at startup after checking the signed snapshots. A release
# must have a distinct receiver tree. A newer ZIP alone never changes status.
STATION_PACKAGES = {STATION_VERSION: STATION_PACKAGE, DUAL_VERSION: DUAL_PACKAGE,
                    OPTIONAL_VERSION: OPTIONAL_PACKAGE}


def station_version_key(version):
    return tuple(map(int, version.split('.')))


_active_catalog = None
_netrunner_updates = frozenset()
_signed_kits = frozenset()


def manager_catalog():
    return _active_catalog if _active_catalog is not None else station_catalog()


def station_catalog():
    # An imported ZIP cannot nominate its own provider, trust root or catalog.
    path = Path(__file__).resolve().parents[1] / 'runtime' / 'widget-release-catalog.json'
    with path.open('rb') as stream:
        raw = stream.read(widget_release_catalog.MAX_CATALOG_BYTES + 1)
    if sha256(raw).hexdigest() != STATION_CATALOG_SHA256:
        raise PackageInvalid('Widget release catalog differs')
    return raw


@lru_cache(maxsize=2)
def _catalog_rows(raw):
    return widget_release_catalog.validate_catalog(raw)['releases']


def manager_release_supported(widget, action, release_id):
    """Resolve a request against the trusted catalog and the installed receiver adapters.

    A catalog entry alone does not add a transport, platform variant or grant.
    Retained pre-catalog generations have explicitly bounded recovery operations.
    """
    if widget == 'mapster' and isinstance(release_id, str):
        from .mapster_status import CLASSIC_RELEASES, INDUSTRIAL_PACKAGE, INDUSTRIAL_START, INDUSTRIAL_RELEASE, SHARED_RELEASE
        if release_id in (INDUSTRIAL_START, INDUSTRIAL_RELEASE, SHARED_RELEASE):
            allowed = ('install', 'update') if release_id == INDUSTRIAL_START else ('install', 'unload')
            return action in allowed and any(
                row['package']['name'] == INDUSTRIAL_PACKAGE for row in _catalog_rows(manager_catalog()))
        if release_id in CLASSIC_RELEASES:
            from .mapster_status import CLASSIC_PACKAGE
            return action in ('install', 'unload') and any(
                row['package']['name'] == CLASSIC_PACKAGE for row in _catalog_rows(manager_catalog()))
    if widget == 'tracker' and release_id == 'tracker-max-wf-station':
        return action in ('install', 'unload', 'recover')
    if widget == 'netrunner' and (release_id is None or isinstance(release_id, str)
                                  and '@' not in release_id):
        # Receiver-only identifiers remain subject to the family pin table.
        return True
    if not isinstance(release_id, str):
        return False
    # A recovery token names an interrupted operation, never a package version.
    # ReceiverService checks the complete token against the live pending record.
    if widget == 'netrunner' and action == 'recover' and re.fullmatch(
            r'[A-Za-z0-9._-]+@[a-f0-9]{16}', release_id):
        return True
    rows = _catalog_rows(manager_catalog())
    for row in rows:
        if row['widget'] != widget:
            continue
        version = row['version']
        if widget == 'tracker':
            from . import tracker_station
            if STATION_PACKAGES.get(version) != row['package']['name']:
                continue
            if (release_id == 'tracker-max-wf-' + version or
                    (release_id == 'tracker-max-hf-' + version and
                     'vrx.max.hf' in tracker_station.EXTRA_PROFILES.get(version, ()))):
                return action in ('install', 'update', 'unload', 'recover', 'rollback')
            continue
        identity = UNIFIED_WIDGET_SPECS.get(row['package']['name'])
        if identity is None:
            continue
        owner, registered, provider, desktop, bundle = identity
        if (owner != widget or version != registered
                or row['provider'] != dict(name=desktop, revision=provider.revision, sha256=provider.digest)
                or RECEIVER_BUNDLES.get(bundle) != (widget, row['bundle']['version'], row['bundle']['sha256'])
                or row['bundle']['name'] != bundle):
            continue
        if widget == 'mapster':
            from .mapster_lifecycle import VERSION, providers
            if version != VERSION and version in providers() and release_id == "mapster-max-" + version:
                return (action in ("install", "unload", "update")
                        or (action == 'rollback' and any(tuple(map(int, v.split('.'))) >
                            tuple(map(int, version.split('.'))) for v in providers())))
            if version == VERSION and release_id == 'mapster-max-' + version:
                return action in ('install', 'unload')
        elif widget == 'picker':
            from .picker_unload import CLASSIC_PICKER_RELEASE, CLASSIC_VERSION, releases, version_key
            if release_id == CLASSIC_PICKER_RELEASE and version == CLASSIC_VERSION:
                return action in ('install', 'unload', 'update')
            if version not in releases():
                continue
            if release_id == 'picker-max-' + version:
                return (action in ('install', 'update', 'unload', 'recover', 'show', 'hide')
                        or (action == 'rollback' and any(version_key(v) > version_key(version) for v in releases())))
            if release_id == 'picker-max-' + row['bundle']['version']:
                return action in ('unload', 'show', 'hide')
        elif widget == 'netrunner':
            component, _, requested = release_id.partition('@')
            from .netrunner_card import RELEASE
            if component == RELEASE and requested == version:
                return (provider in reviewed_views.PROFILE_NETRUNNERS
                        and bundle == NETRUNNER_BUNDLE
                        and action in ('install', 'update', 'rollback', 'unload', 'recover'))
            if component in NETRUNNER_VARIANTS.values():
                if requested == 'clear':
                    return action == 'recover'
                if requested == version and provider in reviewed_views.PROFILE_NETRUNNERS:
                    if action == 'rollback':
                        return any(w == widget and r in reviewed_views.PROFILE_NETRUNNERS
                                   and tuple(map(int, v.split('.'))) > tuple(map(int, version.split('.')))
                                   for w, v, r, _, _ in UNIFIED_WIDGET_SPECS.values())
                    return action in ('install', 'update')
    return False


def _station_home(data, name=STATION_PACKAGE):
    entry = widget_release_catalog.verify_package(manager_catalog(), name, data)
    if (STATION_PACKAGES.get(entry['version']) != name
            or (entry['version'], entry['package']['sha256']) != BUNDLES[name]
            or entry['provider']['name'] != STATUS_DESKTOP_BUNDLE
            or entry['provider']['sha256'] != BUNDLES[STATUS_DESKTOP_BUNDLE][1]):
        raise PackageInvalid('Tracker Home provider differs')
    with ZipFile(BytesIO(data)) as package:
        return package.read(STATUS_DESKTOP_BUNDLE)


def _read(folder, filename):
    if filename not in BUNDLES:
        raise ValueError('Unknown Tracker bundle')
    limit = _reviewed_limit(filename) if filename == MAX_BUNDLE or filename in STATION_PACKAGES.values() else MAX_BYTES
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


UNIFIED_WIDGET_SPECS = {
    'ascent-mapster-1.2.6.zip': (
        'mapster', '1.2.6', reviewed_views.INDUSTRIAL_MAPSTER,
        'ascent-mapster-bench-6aad8ce.zip', 'ascent-mapster-max-1.2.3.zip',
    ),
    'ascent-mapster-1.2.5.zip': (
        'mapster', '1.2.5', reviewed_views.VRX_MAPSTER,
        'ascent-mapster-bench-545bc90.zip', 'ascent-mapster-max-1.2.3.zip',
    ),
    'ascent-mapster-1.2.4.zip': (
        'mapster', '1.2.4', reviewed_views.SETTINGS_MAPSTER,
        'ascent-mapster-bench-b622635.zip', 'ascent-mapster-max-1.2.3.zip',
    ),
    'ascent-mapster-1.2.3.zip': (
        'mapster', '1.2.3', reviewed_views.LIBRARY_ACTIONS_MAPSTER,
        'ascent-mapster-bench-aa382a8.zip', 'ascent-mapster-max-1.2.3.zip',
    ),
    'ascent-mapster.zip': (
        'mapster', '1.2.2', reviewed_views.CURRENT_MAPSTER,
        'ascent-mapster-bench-2671451.zip', 'ascent-mapster-max-1.2.2.zip',
    ),
    'ascent-picker.zip': (
        'picker', '1.2.1', reviewed_views.CURRENT_PICKER,
        'ascent-picker-bench-94ba4e3.zip', 'ascent-picker-1.2.1-bundle.zip',
    ),
    'ascent-picker-1.2.11.zip': (
        'picker', '1.2.11', reviewed_views.CONNECTED_PICKER,
        'ascent-picker-bench-7b8ab1f.zip', 'ascent-picker-1.2.1-bundle.zip',
    ),
    'ascent-picker-1.2.10.zip': (
        'picker', '1.2.10', reviewed_views.VRX_PICKER,
        'ascent-picker-bench-160ebda.zip', 'ascent-picker-1.2.1-bundle.zip',
    ),
    'ascent-picker-1.2.9.zip': (
        'picker', '1.2.9', reviewed_views.PORTABLE_PICKER,
        'ascent-picker-bench-c92487b.zip', 'ascent-picker-1.2.1-bundle.zip',
    ),
    'ascent-picker-1.2.8.zip': (
        'picker', '1.2.8', reviewed_views.SHARED_PICKER,
        'ascent-picker-bench-cc430a4.zip', 'ascent-picker-1.2.1-bundle.zip',
    ),
    'ascent-picker-1.2.7.zip': (
        'picker', '1.2.7', reviewed_views.PROFILE_PICKER,
        'ascent-picker-bench-66b9850.zip', 'ascent-picker-1.2.1-bundle.zip',
    ),
    'ascent-picker-1.2.6.zip': (
        'picker', '1.2.6', reviewed_views.CAPABILITIES_PICKER,
        'ascent-picker-bench-2f9a278.zip', 'ascent-picker-1.2.1-bundle.zip',
    ),
    'ascent-picker-1.2.5.zip': (
        'picker', '1.2.5', reviewed_views.LIVE_PICKER,
        'ascent-picker-bench-3f2ca29.zip', 'ascent-picker-1.2.1-bundle.zip',
    ),
    'ascent-netrunner.zip': (
        'netrunner', '2.10.2', reviewed_views.CURRENT_NETRUNNER,
        'ascent-netrunner-bench-d6cee1a.zip', NETRUNNER_BUNDLE,
    ),
    'ascent-netrunner-2.10.6.zip': (
        'netrunner', '2.10.6', reviewed_views.SETUP_NETRUNNER,
        'ascent-netrunner-bench-78d4839.zip', NETRUNNER_BUNDLE,
    ),
    'ascent-netrunner-2.10.8.zip': (
        'netrunner', '2.10.8', reviewed_views.AP_DEFAULTS_NETRUNNER,
        'ascent-netrunner-bench-f853ee4.zip', NETRUNNER_BUNDLE,
    ),
    'ascent-netrunner-2.10.12.zip': (
        'netrunner', '2.10.12', reviewed_views.OBSERVED_AP_NETRUNNER,
        'ascent-netrunner-bench-81c0dcc.zip', NETRUNNER_BUNDLE,
    ),
    'ascent-netrunner-2.10.11.zip': (
        'netrunner', '2.10.11', reviewed_views.PROFILE_NETRUNNER,
        'ascent-netrunner-bench-c317574.zip', NETRUNNER_BUNDLE,
    ),
    'ascent-netrunner-2.10.10.zip': (
        'netrunner', '2.10.10', reviewed_views.CLIENT_LINK_NETRUNNER,
        'ascent-netrunner-bench-b61dd8e.zip', NETRUNNER_BUNDLE,
    ),
    'ascent-netrunner-2.10.9.zip': (
        'netrunner', '2.10.9', reviewed_views.CAPABILITIES_NETRUNNER,
        'ascent-netrunner-bench-af7f606.zip', NETRUNNER_BUNDLE,
    ),
}

UNIFIED_WIDGETS = frozenset(UNIFIED_WIDGET_SPECS)


def _netrunner_provider_release(review):
    """A profile-enabled provider identifies one unambiguous package."""
    matches = [(name, version, desktop, bundle)
               for name, (widget, version, provider, desktop, bundle) in UNIFIED_WIDGET_SPECS.items()
               if widget == 'netrunner' and provider.digest == review.digest]
    if len(matches) != 1:
        raise ValueError('Ambiguous NetRunner desktop release')
    package, version, desktop, bundle = matches[0]
    if (package != f'ascent-netrunner-{version}.zip' or bundle != NETRUNNER_BUNDLE
            or desktop != f'ascent-netrunner-bench-{review.build}.zip'):
        raise ValueError('Invalid NetRunner desktop release')
    return package, version, desktop, bundle


# Catch duplicate pins even before a user opens the corresponding page.
for _provider in reviewed_views.PROFILE_NETRUNNERS:
    _netrunner_provider_release(_provider)


def netrunner_view_release(folder, review, data):
    """Bind a loaded desktop to the actual imported ZIP, never a loose provider."""
    package, version, desktop, bundle = _netrunner_provider_release(review)
    raw = folder.read(package, folder.stat(package), MAX_CONSOLIDATED_BYTES)
    # Admission checks the exact manifest, provider and full receiver bundle.
    # Launch does not rebuild receiver variants or grant install permission.
    _, verified = _unified_widget(raw, package, {}, prepare_netrunner=lambda _: {})
    if (verified[desktop] != data
            or folder.read(bundle, folder.stat(bundle), MAX_CONSOLIDATED_BYTES) != verified[bundle]):
        raise ValueError('NetRunner release components differ')
    return dict(release_version=version, release_sha256=sha256(raw).hexdigest(),
                provider_build=review.build, release_name=package)


def verify_provider_import(folder, widget, version, desktop):
    """A loose desktop cannot substitute for a complete signed import."""
    name = f'ascent-{widget}-{version}.zip'
    raw = folder.read(name, folder.stat(name), MAX_CONSOLIDATED_BYTES)
    row = widget_release_catalog.verify_package(manager_catalog(), name, raw)
    bundle = row['bundle']['name']
    payload = folder.read(bundle, folder.stat(bundle), MAX_CONSOLIDATED_BYTES)
    if (sha256(desktop).hexdigest() != row['provider']['sha256']
            or sha256(payload).hexdigest() != row['bundle']['sha256']):
        raise PackageInvalid('Widget release components differ')


def support_source(library, package):
    """Locate identical support bytes without changing a receiver receipt."""
    if not _signed_kits or _active_catalog is None:
        return package
    # Prefer the original, and never silently fall back around damaged files.
    try:
        (Path(library) / package).lstat()
        return package
    except FileNotFoundError:
        pass
    pins = widget_release_catalog.support_archives(package)
    if not pins:
        return package
    candidates = sorted((name for name in _signed_kits if name in UNIFIED_WIDGET_SPECS),
                        key=lambda name: station_version_key(UNIFIED_WIDGET_SPECS[name][1]), reverse=True)
    for name in candidates:
        if widget_release_catalog.support_archives(name, bundled=True) != pins:
            continue
        try:
            (Path(library) / name).lstat()
            return name
        except FileNotFoundError:
            continue
    return package


def verified_support_files(library, package):
    '''Bind the full imported release and every component to one catalog snapshot.'''
    if package not in UNIFIED_WIDGET_SPECS:
        raise PackageInvalid('Unsupported widget archive set')
    with open_folder(library) as folder:
        raw = folder.read(package, folder.stat(package), MAX_CONSOLIDATED_BYTES)
        _, components = _unified_widget(raw, package, {})
        support = widget_release_catalog.support_archives(package, bundled=len(components) > 2)
        if not support:
            raise PackageInvalid('Unsupported widget archive set')
        for name, data in components.items():
            if folder.read(name, folder.stat(name), MAX_CONSOLIDATED_BYTES) != data:
                raise PackageInvalid('Widget release components differ')
    return {name: components[name] for name in support}


def _unified_widget(data, name, pins, *, prepare_netrunner=None):
    identity = UNIFIED_WIDGET_SPECS.get(name)
    if identity is None:
        return None
    widget, version, review, desktop, receiver = identity
    support = widget_release_catalog.support_archives(name)
    if name in _netrunner_updates or support:
        widget_release_catalog.verify_package(manager_catalog(), name, data)
    signed_update = False
    if widget in ('mapster', 'picker') and _active_catalog is not None:
        from .mapster_lifecycle import _EXTRA_PROVIDERS
        from .picker_unload import EXTRA_RELEASES
        if version in (_EXTRA_PROVIDERS if widget == 'mapster' else EXTRA_RELEASES):
            widget_release_catalog.verify_package(manager_catalog(), name, data)
            signed_update = True
    expected = {desktop: review.digest, receiver: RECEIVER_BUNDLES[receiver][2], **support}
    # Only the original unversioned bundles predate widget-package.json.
    if name != f'ascent-{widget}.zip':
        manifest = {'id': widget, 'schema': 'ascent.widget.package.v1', 'version': version}
        expected['widget-package.json'] = sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    if name == 'ascent-mapster.zip':
        expected.update({
            'classic-status.zip': 'fbc385afea51c0d60f6492109f7c2b84f75291499463af42a185e5b864a51662',
            'classic-load.zip': 'fad8354b29713895658e97c1164f8c90f9f316c2af3d5801bbbd4520d95a5a6e',
            'classic-unload.zip': '7c216b9dd30af4f6171413c7ea5d9d61e2771843adcf816b40311626dffde338',
            'classic-restore.zip': '8693d1bcdd573526c8e12d327e9bb8fe129bfb3d3dfb1f108c17260c4e4a2e62',
        })
    try:
        with ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            if signed_update and len(entries) > 3:
                expected.update(widget_release_catalog.support_archives(name, bundled=True))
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
    return {'id': widget, 'version': version, 'kind': 'unified', 'desktop_name': desktop}, files


def _package(folder, name, pins, budget, *, prepare_netrunner=None):
    if not isinstance(name, str) or not _safe_name(name) or not name.lower().endswith('.zip'):
        raise ValueError('Invalid widget ZIP name')
    release = pins.get(name[:-4])
    monitor = reviewed_views.REVIEWS.get(name)
    pin = BUNDLES.get(name)
    limit = _reviewed_limit(name) if name == MAX_BUNDLE or name in STATION_PACKAGES.values() else MAX_ARCHIVE_BYTES
    if name in UNIFIED_WIDGETS:
        data = folder.read(name, folder.stat(name), min(MAX_CONSOLIDATED_BYTES, budget))
        item, components = _unified_widget(data, name, pins, prepare_netrunner=prepare_netrunner)
        item['sha256'] = sha256(data).hexdigest()
        return data, item, components
    receiver = RECEIVER_BUNDLES.get(name)
    if release or receiver:
        limit = MAX_CONSOLIDATED_BYTES
    data = folder.read(name, folder.stat(name), min(limit, budget))
    if monitor:
        reviewed_views.verify_view(data, monitor)
        item = {'id': monitor.widget, 'version': monitor.build, 'kind': 'monitor'}
        if monitor in reviewed_views.PROFILE_NETRUNNERS:
            item['release_required'] = True
        if monitor.receiver_page:
            item['receiver_page'] = True
        if monitor in (reviewed_views.CURRENT_MAPSTER, *reviewed_views.MAPSTER_PROVIDERS,
                       reviewed_views.CURRENT_NETRUNNER, reviewed_views.SETUP_NETRUNNER,
                       reviewed_views.AP_DEFAULTS_NETRUNNER, reviewed_views.CAPABILITIES_NETRUNNER, reviewed_views.CLIENT_LINK_NETRUNNER, *reviewed_views.PROFILE_NETRUNNERS, reviewed_views.CURRENT_PICKER, reviewed_views.LIVE_PICKER, reviewed_views.CAPABILITIES_PICKER, reviewed_views.PROFILE_PICKER, reviewed_views.SHARED_PICKER, reviewed_views.PORTABLE_PICKER, reviewed_views.VRX_PICKER, reviewed_views.CONNECTED_PICKER):
            item['preferred'] = True
        if monitor is reviewed_views.SETUP_NETRUNNER:
            item['setup_workflow'] = True
        if monitor in (reviewed_views.CLIENT_LINK_NETRUNNER, *reviewed_views.PROFILE_NETRUNNERS):
            item['client_link_capabilities'] = True
        if monitor in (reviewed_views.CAPABILITIES_NETRUNNER, reviewed_views.CLIENT_LINK_NETRUNNER, *reviewed_views.PROFILE_NETRUNNERS):
            item['runtime_capabilities'] = True
        if monitor is reviewed_views.AP_DEFAULTS_NETRUNNER:
            item['ap_defaults'] = True
        if monitor in (reviewed_views.CAPABILITIES_PICKER, reviewed_views.PROFILE_PICKER, reviewed_views.SHARED_PICKER, reviewed_views.PORTABLE_PICKER, reviewed_views.VRX_PICKER, reviewed_views.CONNECTED_PICKER):
            item['runtime_capabilities'] = True
        if monitor in reviewed_views.RUNTIME_PICKERS:
            from .picker_unload import provider_release, EXTRA_RELEASES
            provider = provider_release(monitor.digest)
            if provider:
                item.update(preferred=True, runtime_capabilities=True, release_version=provider.version)
                if provider.version in EXTRA_RELEASES:
                    verify_provider_import(folder, 'picker', provider.version, data)
        if monitor is reviewed_views.LIVE_PICKER:
            item['live_picker'] = True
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
        if name in STATION_PACKAGES.values():
            _station_home(data, name)
        item = {'id': 'tracker' if pin else release['widget_id'],
                'version': pin[0] if pin else release['version'],
                'kind': 'unified' if name in STATION_PACKAGES.values() else 'host' if pin else 'receiver'}
        if not pin:
            # A reviewed per-target payload is distinct from a multi-target bundle.
            item['variant'] = name[:-4].removesuffix('-' + item['version'])
    else:
        package = _inspect(data)
        item = {'id': package['id'], 'version': package['version'], 'kind': 'preview'}
    item['sha256'] = sha256(data).hexdigest()
    return data, item, None


# Package review is separate from the hardware catalog. Each entry applies only
# when the corresponding inventory provider has verified the current receiver.
_MAPSTER_RELEASES = {
    'classic': ('mapster-classic-1.2.5', '1.2.5'),
    'max': ('mapster-max-1.2.2', '1.2.2'),
}


def picker_page_source(profile):
    """Choose the desktop page's data source independently of installation or access."""
    if profile.get('status') == 'ambiguous':
        return None
    return 'receiver' if profile.get('family') in ('classic', 'max') else 'local_preview'


def receiver_lifecycle(report, packages):
    """Project manager observations into the same offer format for each widget."""
    widgets = {}

    def widget(widget_id, observed, version, candidates, extra_actions=()):
        # A desktop import survives disconnects. Receiver versions and offers
        # belong only to the verified observation that produced them.
        if observed == 'unknown':
            candidates = ()
        if observed in ('unknown', 'absent'):
            version = None
        by_action = {}
        try:
            candidates = [item for item in candidates
                          if manager_release_supported(widget_id, item['action'], item['id'])]
        except (OSError, PackageInvalid):
            candidates = []
        for action in ('load', 'update', 'unload', 'rollback', *extra_actions):
            offers = [{'release_id': item['id'], 'receiver_payload_version': item['version']}
                      for item in candidates
                      if ('load' if item['action'] == 'install' else item['action']) == action]
            reason = ('receiver_state_unverified' if observed == 'unknown' else
                      'no_reviewed_update' if action in ('update', 'rollback') else
                      'no_verified_package_for_load' if action == 'load' and observed == 'absent' else
                      'operation_unavailable_for_receiver_state')
            by_action[action] = {'available': bool(offers), 'reason': None if offers else reason,
                                 'offers': offers}
        widgets[widget_id] = {
            'desktop_package_versions': sorted({p['version'] for p in packages
                                                if p['id'] == widget_id and p['kind'] == 'unified'}),
            'receiver_payload_version': version,
            'receiver_state': observed,
            'operations': by_action,
        }

    receiver = report['receiver']
    session = report.get('receiver_session') or {}
    boot, unit = session.get('boot_id'), session.get('receiver_id')
    bound = (isinstance(boot, str) and bool(boot.strip())
             and isinstance(unit, str) and bool(unit.strip()) and unit == receiver.get('device_id'))
    profile = resolve_receiver_profile(receiver.get('device_name'), receiver.get('firmware')) if bound else {}
    family = profile.get('family')
    installed = report.get('installed_version')
    netrunner_state = 'unknown'
    valid_observation = bound and family in ('classic', 'max', 'pro')
    classic_handoff = family == 'classic' and report.get('classic_handoff_verified') is True
    if valid_observation:
        if (isinstance(installed, str) and installed) or classic_handoff:
            netrunner_state = 'present'
        elif report.get('files_present') is False:
            netrunner_state = 'absent'
    candidates = report.get('available_releases', ()) if valid_observation else ()
    if valid_observation and report.get('recovery_required') is True:
        widget('netrunner', 'interrupted', None,
               [item for item in candidates if item.get('action') == 'recover'], extra_actions=('recover',))
    else:
        widget('netrunner', netrunner_state, installed, candidates)
        if netrunner_state == 'present' and report.get('importable_upgrades'):
            widgets['netrunner']['importable_upgrades'] = report['importable_upgrades']
        if netrunner_state == 'present' and report.get('component_version'):
            widgets['netrunner']['receiver_component_version'] = report['component_version']

    picker = report.get('picker_inventory') or {}
    source = picker_page_source(profile) if bound else None
    picker_state = 'unknown'
    if source == 'receiver':
        picker_state = {'Loaded': 'running', 'Absent': 'absent',
                        'Runtime unavailable': 'runtime_unavailable'}.get(picker.get('state'), 'unknown')
    from .picker_unload import PICKER_RELEASE, releases, version_key
    known = releases()
    legacy = PICKER_RELEASE.component_version
    available = [v for v in picker.get('available_versions', [PICKER_RELEASE.version]) if v in known]
    current = max(available, key=version_key, default=PICKER_RELEASE.version)
    interrupted = picker.get('receipt_version', PICKER_RELEASE.version)
    if source == 'receiver' and family == 'max' and picker.get('state') == 'Interrupted':
        picker_state = 'interrupted'
    picker_version = picker.get('version')
    picker_offers = []
    if family == 'max' and picker_state == 'absent' and picker.get('load_available') is True:
        picker_offers.append({'action': 'install', 'id': 'picker-max-' + current, 'version': current})
    elif picker_state == 'interrupted' and interrupted in available and picker.get('load_available') is True:
        picker_offers.append({'action': 'recover', 'id': 'picker-max-' + interrupted, 'version': interrupted})
    elif family == 'max' and picker_version in (*known, legacy) and picker_state in ('running', 'runtime_unavailable'):
        if (picker.get('libraries_mapped') is False and picker.get('load_available') is True
                and (PICKER_RELEASE.version if picker_version == legacy else picker_version) in available):
            picker_offers.append({'action': 'unload', 'id': 'picker-max-' + picker_version, 'version': picker_version})
        if (picker_state == 'running' and picker.get('load_available') is True
                and version_key(picker_version) < version_key(current)):
            picker_offers.append({'action': 'update', 'id': 'picker-max-' + current, 'version': current})
        prior = [v for v in available if version_key(v) < version_key(picker_version)]
        if picker_state == 'running' and prior and picker.get('load_available') is True:
            rollback = max(prior, key=version_key)
            picker_offers.append(dict(action='rollback', id='picker-max-' + rollback, version=rollback))
        visible = picker.get('visible')
        if picker_state == 'running' and isinstance(visible, bool):
            picker_offers.append({'action': 'hide' if visible else 'show', 'id': 'picker-max-' + picker_version, 'version': picker_version})
    if source == 'receiver' and family == 'classic':
        from .picker_unload import CLASSIC_PICKER_RELEASE, CLASSIC_VERSION
        if picker_state == 'running' and picker.get('update_available') is True:
            picker_offers.append(dict(action='update', id=CLASSIC_PICKER_RELEASE, version=CLASSIC_VERSION))
        if picker_state in ('absent', 'runtime_unavailable') and picker.get('load_available') is True:
            picker_offers.append(dict(action='install', id=CLASSIC_PICKER_RELEASE, version=CLASSIC_VERSION))
        if picker_state in ('running', 'runtime_unavailable') and picker.get('unload_available') is True:
            picker_offers.append(dict(action='unload', id=CLASSIC_PICKER_RELEASE, version=CLASSIC_VERSION))
    widget('picker', picker_state, picker_version, picker_offers, extra_actions=('show', 'hide', 'recover'))
    if family == PICKER_RELEASE.family and picker_state == 'running' and picker_version in (*known, legacy):
        upgrades = sorted((v for v in known if version_key(v) > version_key(picker_version)),
                          key=version_key, reverse=True)
        if upgrades:
            widgets['picker']['importable_upgrades'] = upgrades
    if picker.get('component_version') == legacy and picker_version in known and picker_state in ('running', 'runtime_unavailable'):
        widgets['picker']['receiver_component_version'] = legacy
    if family == 'max' and picker_state in ('running', 'runtime_unavailable') and picker.get('libraries_mapped') is True:
        widgets['picker']['operations']['unload']['reason'] = {
            'overlay': 'picker_overlay_in_use', 'uart': 'picker_uart_in_use',
        }.get(picker.get('mapped_component'), 'picker_libraries_in_use')
    elif (family == 'max' and picker_version in (*known, legacy)
          and (picker.get('load_available') is not True
               or (PICKER_RELEASE.version if picker_version == legacy else picker_version) not in available)):
        widgets['picker']['operations']['unload']['reason'] = 'picker_package_required'
    if family == 'classic' and picker_state == 'running' and picker.get('component_version') == '1.2.0':
        widgets['picker']['receiver_component_version'] = '1.2.0'
    if source:
        widgets['picker']['page_source'] = source

    if 'tracker_inventory' in report:
        from . import tracker_station
        station_profile = tracker_station.receiver_profile(receiver) if bound else None
        prefix = 'tracker-max-hf-' if station_profile == 'vrx.max.hf' else 'tracker-max-wf-'
        supported = {v for v in STATION_PACKAGES if tracker_station.package_supported(
            v, station_profile, receiver.get('firmware'))} if station_profile else set()
        can_use_legacy = bound and tracker_station.legacy_supported(receiver)
        tracker = report['tracker_inventory'] or {}
        # Keep read-only legacy telemetry visible with incomplete board details.
        # All action offers still require the matching station hardware profile.
        known_wf = profile.get('definition_id') == 'vrx.max.wf'
        observed = tracker.get('state') if station_profile or known_wf else None
        legacy = (known_wf and observed in ('running', 'runtime_unavailable') and tracker.get('legacy') is True
                  and type(tracker.get('startup')) is bool)
        action = tracker.get('station_action')
        interrupted = can_use_legacy and observed == 'interrupted' and action == 'recover'
        package_action = tracker.get('package_action')
        version = tracker.get('version')
        selected = tracker.get('package_version', STATION_VERSION)
        current = (observed == 'running' and version in supported
                   and tracker.get('startup') is True and not legacy)
        interrupted = interrupted or (observed == 'interrupted' and package_action == 'recover')
        offers = []
        if can_use_legacy and ((legacy and observed == 'running' and tracker['startup'] and action == 'unload')
                or (package_action is None and (interrupted or (observed == 'absent' and action == 'install')))):
            offers.append(dict(action=action, id='tracker-max-wf-station', version='Legacy'))
        if ((package_action == 'install' and observed == 'absent')
                or (package_action == 'update' and can_use_legacy and legacy and observed == 'running' and tracker['startup'])
                or (package_action == 'unload' and current)
                or (package_action == 'recover' and interrupted)):
            if selected in supported:
                offers.append(dict(action=package_action, id=prefix + selected, version=selected))
                if can_use_legacy and interrupted and tracker.get('rollback_available') is True:
                    offers.append(dict(action='rollback', id=prefix + selected, version='Legacy'))
            if current or (interrupted and tracker.get('parked')):
                for other in tracker.get('alternatives', ()):
                    if selected not in supported or other not in supported or other == selected:
                        continue
                    newer = station_version_key(other) > station_version_key(selected)
                    if current or not newer:
                        offers.append(dict(action='update' if newer else 'rollback',
                                           id=prefix + other, version=other))
        widget('tracker', observed if legacy or current or interrupted or observed == 'absent' else 'unknown',
               version if current else None, offers, ('recover',) if interrupted else ())
        if current:
            widgets['tracker']['startup'] = True
        if (legacy or current) and tracker.get('station_reason') == 'tracker_package_required':
            widgets['tracker']['operations']['unload']['reason'] = 'tracker_package_required'
        if can_use_legacy and legacy and observed == 'running' and tracker['startup'] and tracker.get('package_eligible'):
            widgets['tracker']['importable_upgrades'] = [v for v in STATION_PACKAGES if v in supported]
        # A station switch rehearses both releases before stopping services.
        # A newer ZIP cannot replace the missing rollback copy of the live station.
        if current and package_action == 'unload' and selected == version:
            widgets['tracker']['importable_upgrades'] = [
                v for v in STATION_PACKAGES if v in supported and station_version_key(v) > station_version_key(version)]
        if legacy:
            widgets['tracker'].update(legacy=True, startup=tracker['startup'])

    if 'mapster_inventory' in report:
        mapster = report['mapster_inventory'] or {}
        reviewed_release = _MAPSTER_RELEASES.get(family)
        installed = mapster.get('installed_version')
        mapster_state = 'unknown'
        importable = []
        offers = []
        if family == 'classic' and mapster.get('ok') is True:
            release, version = reviewed_release
            if mapster.get('stock') is True:
                release = 'mapster-classic-stock-1.2.5'
            if mapster.get('legacy') is True:
                running = (mapster.get('engine_running') is True and mapster.get('files_present') is True
                           and installed is None and mapster.get('lifecycle_release') is None)
                if running and mapster.get('upgrade_available') is True:
                    from .mapster_status import INDUSTRIAL_START
                    offers.append(dict(action='update', id=INDUSTRIAL_START, version='1.2.6'))
                widget('mapster', 'running' if running else 'unknown', None, offers)
                if running:
                    widgets['mapster']['legacy'] = True
                return {'schema': 'ascent.widget.lifecycle.v1', 'receiver': report['receiver'],
                        'receiver_session': report.get('receiver_session'), 'widgets': widgets}
            from .mapster_status import INDUSTRIAL_START, INDUSTRIAL_RELEASE, SHARED_RELEASE
            if mapster.get('lifecycle_release') == SHARED_RELEASE and mapster.get('stock') is True:
                release, version = SHARED_RELEASE, '1.2.6'
            if mapster.get('lifecycle_release') == INDUSTRIAL_RELEASE and not mapster.get('stock'):
                release, version = INDUSTRIAL_RELEASE, '1.2.6'
            if mapster.get('lifecycle_release') == INDUSTRIAL_START:
                if (installed is None and mapster.get('stock') is not True and mapster.get('files_present') is True
                        and mapster.get('runtime_verified') is False and mapster.get('load_available') is True):
                    mapster_state = 'runtime_unavailable'
                    release, version = INDUSTRIAL_START, '1.2.6'
            elif mapster.get('lifecycle_release') not in (None, release):
                # A report for another adapter must not authorize any action.
                installed = None
            elif mapster.get('files_present') is False and installed is None:
                mapster_state = 'absent'
            elif mapster.get('files_present') is True and installed == version:
                mapster_state = 'running' if mapster.get('runtime_verified') is True else 'runtime_unavailable'
                if mapster.get('unload_available') is True:
                    offers.append(dict(action='unload', id=release, version=version))
            if mapster_state in ('absent', 'runtime_unavailable') and mapster.get('load_available') is True:
                offers.append(dict(action='install', id=release, version=version))
        elif reviewed_release and mapster.get('ok') is True and mapster.get('stock') is not True:
            release, version = reviewed_release
            from .mapster_inventory import supported_versions
            from .mapster_lifecycle import VERSION, PREVIOUS_VRX_VERSION, VRX_VERSION, providers, _EXTRA_PROVIDERS
            candidate = mapster.get('lifecycle_release')
            if candidate is not None:
                if (candidate not in tuple('mapster-max-' + v for v in providers())
                        or VERSION not in supported_versions(receiver)):
                    widget('mapster', 'unknown', None, ())
                    return {'schema': 'ascent.widget.lifecycle.v1', 'receiver': report['receiver'],
                            'receiver_session': session, 'widgets': widgets}
                release, version = candidate, candidate.removeprefix('mapster-max-')
            if (installed in providers() and VERSION in supported_versions(receiver)
                    and mapster.get('files_present') is True):
                mapster_state = 'running' if mapster.get('runtime_verified') is True else 'runtime_unavailable'
                if candidate and mapster.get('unload_available') is True:
                    offers.append({'action': 'unload', 'id': 'mapster-max-' + installed, 'version': installed})
                if (mapster_state == 'running' and version in providers()
                        and tuple(map(int, installed.split('.'))) < tuple(map(int, version.split('.')))):
                    offers.append({'action': 'update', 'id': release, 'version': version})
                # Disk discovery may suggest an import. Only the new observation
                # after import can offer an actual receiver operation.
                if mapster_state == 'running':
                    try:
                        importable = sorted(
                            (v for v in providers() if version_key(v) > version_key(installed)
                             and manager_release_supported('mapster', 'update', 'mapster-max-' + v)),
                            key=version_key, reverse=True)
                    except (OSError, PackageInvalid):
                        importable = []
                if installed in (*_EXTRA_PROVIDERS, PREVIOUS_VRX_VERSION, VRX_VERSION) and mapster_state == 'running':
                    retained = {item.get('version') for item in packages if item.get('id') == 'mapster'
                                and item.get('kind') == 'unified' and item.get('source') == 'library'}
                    prior = [v for v in providers() if v != VERSION and v in retained
                             and tuple(map(int, v.split('.'))) < tuple(map(int, installed.split('.')))]
                    if prior:
                        target = max(prior, key=lambda v: tuple(map(int, v.split('.'))))
                        offers.append(dict(action='rollback', id='mapster-max-' + target, version=target))
            elif mapster.get('files_present') is False:
                mapster_state = 'absent'
                if mapster.get('load_available') is True:
                    offers.append({'action': 'install', 'id': release, 'version': version})
            elif mapster.get('files_present') is True and installed == version:
                mapster_state = 'running' if mapster.get('runtime_verified') is True else 'runtime_unavailable'
                if mapster.get('unload_available', family == 'max') is True:
                    offers.append({'action': 'unload', 'id': release, 'version': version})
        widget('mapster', mapster_state, installed, offers)
        if importable:
            widgets['mapster']['importable_upgrades'] = importable
    return {'schema': 'ascent.widget.lifecycle.v1', 'receiver': report['receiver'],
            'receiver_session': report.get('receiver_session'), 'widgets': widgets}


def discover(roots, pins, *, rejected=None):
    # Each desktop release still checks its complete outer inventory and hashes.
    # Multiple releases can carry identical, already reviewed receiver bytes.
    @lru_cache(maxsize=1)
    def prepare_netrunner(bundle):
        return _netrunner_flat_archives(bundle, pins)

    def package_versions():
        specs = ((name, spec[0], spec[1]) for name, spec in UNIFIED_WIDGET_SPECS.items())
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
                        if 0 < size <= _reviewed_limit(name):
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
                        is_reviewed = name in reviewed
                        limit = _reviewed_limit(name) if is_reviewed else MAX_ARCHIVE_BYTES
                        # Reviewed packages are a bounded, digest-verified set (the known
                        # page/monitor and receiver widgets); they must always be scanned so
                        # a bloated library of unreviewed candidates cannot starve the budget
                        # before the reviewed Picker/Mapster/NetRunner PAGE packages are
                        # reached. Only unreviewed candidates draw down the shared budget.
                        if is_reviewed:
                            if not 0 < size <= limit:
                                raise ValueError('Invalid reviewed widget size')
                        else:
                            if not 0 < size <= min(limit, budget):
                                continue
                            budget -= size
                        _, item, _ = _package(folder, name, pins, size, prepare_netrunner=prepare_netrunner)
                    except (ValueError, PackageInvalid):
                        # Keep invalid packages out of the sidebar and all executable offers.
                        # Report only filenames from the fixed host release catalog.
                        if rejected is not None and name in STATION_PACKAGES.values():
                            rejected.append(dict(id='tracker', name=name, version=BUNDLES[name][0],
                                                 source=source, reason='package_verification_failed'))
                        elif rejected is not None and name in UNIFIED_WIDGET_SPECS:
                            widget, version = UNIFIED_WIDGET_SPECS[name][:2]
                            rejected.append(dict(id=widget, name=name, version=version, source=source,
                                                 reason='package_verification_failed'))
                        continue
                    except OSError:
                        continue
                    rows.append({'source': source, 'name': name, **item})
        except OSError:
            continue
    # A loose profile provider is not an imported release. Keep it visible
    # for diagnostics, but require the verified ZIP and bundle in the same root.
    by_name = {(item['source'], item['name']): item for item in rows}
    for item in rows:
        if item['id'] == 'mapster' and item['kind'] == 'monitor':
            for name, (widget, version, _, desktop, bundle) in UNIFIED_WIDGET_SPECS.items():
                if widget == 'mapster' and desktop == item['name'] and name != 'ascent-mapster.zip':
                    item['release_version'] = version
                    break
        if not item.get('release_required'):
            continue
        review = reviewed_views.REVIEWS[item['name']]
        package, version, _, bundle = _netrunner_provider_release(review)
        outer = by_name.get((item['source'], package))
        if outer and (item['source'], bundle) in by_name:
            item.update(release_version=version, release_sha256=outer['sha256'])

    # The sidebar takes the first eligible monitor. Its build field is a
    # commit prefix, so rank verified desktop artifacts by release instead.
    releases = {}
    for widget, version, _, desktop, _ in UNIFIED_WIDGET_SPECS.values():
        release = tuple(map(int, version.split('.')))
        key = (widget, desktop)
        releases[key] = max(releases.get(key, ()), release)

    def order(row):
        release = releases.get((row['id'], row['name'])) if row['kind'] == 'monitor' else None
        rank = tuple(-n for n in release) if release else (0, 0, 0)
        return row['id'], rank, row['version'], row['name'], row['source']

    return sorted(rows, key=order)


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
            if profile == 'classic':
                from . import netrunner_card as card
                if info.get('sha256') == card.VARIANT and info['version'] == card.COMPONENT:
                    profiles.append(dict(profile=profile, version=info['version'], manager_release=card.RELEASE))
                    continue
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

def reviewed_unified_component(library, widget, names):
    """Read an exact reviewed component without importing or unpacking the ZIP.

    Only consider releases matching the caller's allowlist. A present but
    damaged release must not silently fall back to another revision.
    """
    releases = sorted(
        ((tuple(map(int, version.split('.'))), package, (desktop, receiver))
         for package, (kind, version, _, desktop, receiver) in UNIFIED_WIDGET_SPECS.items()
         if kind == widget and (desktop in names or receiver in names)),
        reverse=True,
    )
    with open_folder(library) as folder:
        for _, package, members in releases:
            try:
                entry = folder.stat(package)
            except FileNotFoundError:
                continue
            data = folder.read(package, entry, MAX_CONSOLIDATED_BYTES)
            _, files = _unified_widget(data, package, {})
            return next(files[name] for name in names if name in members)
    raise FileNotFoundError('No matching reviewed widget package')


def netrunner_pairs(profile, pins):
    """Known receiver receipts are independent of which computer supplied them."""
    from .widget_release import PairedRelease

    family = {'max': 'max', 'pro-18.21.10': 'pro'}.get(profile)
    release = NETRUNNER_VARIANTS.get(family)
    pin = pins.get(release)
    if not pin or not pin.get('startup_sha256'):
        return None, {}
    return release, {
        name: PairedRelease('netrunner', family, version, pin['version'], review.digest,
                            RECEIVER_BUNDLES[bundle][2], pin['files'])
        for name, (widget, version, review, _, bundle) in UNIFIED_WIDGET_SPECS.items()
        if widget == 'netrunner' and review in reviewed_views.PROFILE_NETRUNNERS
    }


def imported_netrunner_pair(library, pins, pairs):
    """Require an intact combined release and the matching imported provider."""
    with open_folder(library) as folder:
        for package, pair in sorted(pairs.items(), reverse=True,
                                    key=lambda entry: tuple(map(int, entry[1].version.split('.')))):
            try:
                entry = folder.stat(package)
            except FileNotFoundError:
                continue
            raw = folder.read(package, entry, MAX_CONSOLIDATED_BYTES)
            _, components = _unified_widget(raw, package, pins)
            desktop, bundle = UNIFIED_WIDGET_SPECS[package][3:]
            for name in (desktop, bundle, NETRUNNER_VARIANTS[pair.family] + '.zip'):
                if folder.read(name, folder.stat(name), MAX_CONSOLIDATED_BYTES) != components[name]:
                    raise ValueError('NetRunner imported component differs from selected release')
            return pair
    return None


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
        (name for name, release in UNIFIED_WIDGET_SPECS.items()
         if release[0] == 'netrunner' and name != 'ascent-netrunner.zip'),
        key=lambda name: tuple(map(int, UNIFIED_WIDGET_SPECS[name][1].split('.'))),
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

def import_candidate(roots, library, source, name, pins, *, expected_sha256=None):
    if source not in ('downloads', 'application', 'application_widgets'):
        raise ValueError('Unknown widget source')
    with open_folder(roots[source]) as folder:
        data, _, derived = _package(folder, name, pins, _reviewed_limit(name))
    if expected_sha256 is not None and sha256(data).hexdigest() != expected_sha256:
        raise ValueError('Package changed after discovery. Scan for widgets again.')
    return _import_verified(library, name, data, derived, pins)


def import_retained(store, library, name, expected_sha256, pins):
    """Restore through the same adapter and component checks as a local import."""
    _, data = store.snapshot(name, expected_sha256)
    if name in STATION_PACKAGES.values():
        _station_home(data, name)
        derived = None
    elif name in UNIFIED_WIDGETS:
        _, derived = _unified_widget(data, name, pins)
    else:
        raise PackageInvalid('This host lacks a compatible widget adapter')
    return _import_verified(library, name, data, derived, pins)


def _import_verified(library, name, data, derived, pins):
    if derived is None and name == NETRUNNER_BUNDLE:
        derived = _netrunner_flat_archives(data, pins)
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
        if filename in STATION_PACKAGES.values():
            data = _station_home(data, filename)
        status_file = status_file.resolve()
        supports_flash = filename in (FLASH_BUNDLE, MAX_BUNDLE, HOME_DESKTOP_BUNDLE, *HOME_PROVIDERS)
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

def netrunner_startup_payload(library, pin):
    """Rebuild the pinned hook from the same reviewed desktop provider as the sidebar."""
    import os
    import subprocess
    import sys
    from tempfile import TemporaryDirectory

    with open_folder(library) as folder:
        for review in reviewed_views.PROFILE_NETRUNNERS:
            name = f'ascent-netrunner-bench-{review.build}.zip'
            try:
                entry = folder.stat(name)
            except FileNotFoundError:
                continue
            data = folder.read(name, entry, MAX_ARCHIVE_BYTES)
            dynamic = _netrunner_provider_release(review)[0] in _netrunner_updates
            if dynamic:
                netrunner_view_release(folder, review, data)
            break
        else:
            raise FileNotFoundError('No reviewed NetRunner startup provider')
    reviewed_views.verify_view(data, review)
    with TemporaryDirectory() as directory:
        root = Path(directory)
        with ZipFile(BytesIO(data)) as bundle:
            from .widget_update_store import NETRUNNER_BOOT_FILES
            for path in (NETRUNNER_BOOT_FILES if dynamic else review.files):
                if path.startswith('host/') and path.endswith('.py'):
                    dest = root / path
                    dest.parent.mkdir(exist_ok=True)
                    dest.write_bytes(bundle.read(path))
        program = ('import os,sys;sys.path.insert(0,os.getcwd());'
                   'from netrunner_persist import build_boot_script;'
                   'sys.stdout.buffer.write(build_boot_script(channel_digest=sys.argv[1]).encode())')
        payload = subprocess.check_output(
            [sys.executable, '-IB', '-c', program, pin['files']['ascent_wifi_channels']],
            cwd=root / 'host', timeout=10, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={k: v for k, v in os.environ.items() if k.upper() in ('SYSTEMROOT', 'WINDIR', 'TEMP', 'TMPDIR')})
    if not 0 < len(payload) <= 8192 or sha256(payload).hexdigest() != pin['startup_sha256']:
        raise ValueError('Unverified NetRunner startup script')
    return payload
