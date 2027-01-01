"""Data-only validation of release metadata and immutable ZIP snapshots.

The caller authenticates the catalog separately and retains the last accepted
bytes for rollback checks. These checks grant no permission to run a provider,
change the receiver, replace a review, or trust a publisher.
"""

from hashlib import sha256
from io import BytesIO
import json
import re
import zlib
from zipfile import BadZipFile, ZipFile

from . import vision_widget
from .widget_sdk import PackageInvalid, _archive_names, _json, valid_release_version


SCHEMA = 'ascent.widget.release-catalog.v1'
REPOSITORY = 'TelaMechanica/ascent-control'
WIDGETS = ('mapster', 'netrunner', 'picker', 'tracker', *vision_widget.FAMILIES)
PACKAGE_SCHEMA = 'ascent.widget.package.v1'
# This is the reviewed provider bridge. SDK 0.1 describes declarative text previews.
RUNTIME_SCHEMA = 'ascent.widget.runtime-capabilities.v1'
MAX_CATALOG_BYTES = 1024 * 1024
MAX_PACKAGE_BYTES = 10 * 1024 * 1024
MAX_TRACKER_BYTES = 16 * 1024 * 1024
MAX_RELEASES = 1024


def _check(condition, reason):
    if not condition:
        raise PackageInvalid(reason)


def _fields(obj, names):
    _check(isinstance(obj, dict) and obj.keys() == set(names.split()), 'Unexpected catalog fields')


def _version(value):
    _check(valid_release_version(value) and all(str(int(x)) == x for x in value.split('.')),
           'Invalid release version')
    return tuple(map(int, value.split('.')))


def _artifact(record, expected, fields=''):
    _fields(record, 'name sha256 ' + fields)
    _check(record['name'] == expected, 'Artifact name does not match its identity')
    digest = record['sha256']
    _check(isinstance(digest, str) and re.fullmatch('[a-f0-9]{64}', digest), 'Invalid artifact digest')


def _release(entry):
    _fields(entry, 'widget repository version package provider bundle sdk package_schema additional_permissions')
    widget = entry['widget']
    _check(widget in WIDGETS, 'Unknown official widget repository')
    family = vision_widget.FAMILIES.get(widget)
    expected = family.repository if family else 'TelaMechanica/ascent-' + widget
    _check(entry['repository'] == expected, 'Unknown official widget repository')
    _check(entry['sdk'] == RUNTIME_SCHEMA and entry['package_schema'] == PACKAGE_SCHEMA,
           'Incompatible widget contract')
    _check(entry['additional_permissions'] == [], 'Catalog cannot extend permissions')
    version = _version(entry['version'])
    prefix = 'ascent-' + widget + '-'
    _artifact(entry['package'], prefix + entry['version'] + '.zip')
    provider = entry['provider']
    _fields(provider, 'name sha256 revision')
    revision = provider['revision']
    _check(isinstance(revision, str) and re.fullmatch('[a-f0-9]{40}', revision),
           'Invalid provider revision')
    kind = 'home-view-' if widget == 'tracker' else 'bench-'
    _artifact(provider, prefix + kind + revision[:7] + '.zip', 'revision')
    bundle = entry['bundle']
    _fields(bundle, 'name sha256 version')
    _version(bundle['version'])
    if widget == 'tracker':
        _check(bundle['version'] == entry['version'], 'Tracker station version differs')
    if family:
        _check(bundle['version'] == entry['version'], 'Visual widget version differs')
    suffix = ('max-' + bundle['version'] + '.zip' if widget == 'mapster'
              else bundle['version'] + '-bundle.zip')
    _artifact(bundle, prefix + suffix, 'version')
    return widget, version


def _parse(data):
    _check(isinstance(data, bytes) and 0 < len(data) <= MAX_CATALOG_BYTES, 'Invalid catalog size')
    try:
        doc = _json(data.decode('utf-8'))
    except UnicodeError:
        raise PackageInvalid('Invalid catalog encoding') from None
    _fields(doc, 'schema repository sequence releases')
    _check(doc['schema'] == SCHEMA and doc['repository'] == REPOSITORY, 'Unknown catalog source')
    _check(type(doc['sequence']) is int and 0 < doc['sequence'] < 2**53, 'Invalid catalog sequence')
    entries = doc['releases']
    _check(isinstance(entries, list) and 0 < len(entries) <= MAX_RELEASES, 'Invalid release count')
    identities, artifacts = {}, {}
    for entry in entries:
        key = _release(entry)
        _check(key not in identities, 'Duplicate widget release')
        identities[key] = entry
        for field in ('package', 'provider', 'bundle'):
            item = entry[field]
            _check(artifacts.setdefault(item['name'], item) == item, 'Conflicting artifact identity')
    return doc, identities


def validate_catalog(data, *, previous=None):
    """Return parsed data. Previous must be the caller's authenticated high-water mark."""
    doc, entries = _parse(data)
    if previous is not None:
        prior, old = _parse(previous)
        _check(doc['sequence'] > prior['sequence'] or data == previous, 'Catalog rollback or sequence reuse')
        latest = {}
        for key, entry in old.items():
            widget, version = key
            _check(entries.get(key) == entry, 'Prior release removed or changed')
            latest[widget] = max(version, latest.get(widget, ()))
        for widget, version in entries.keys() - old.keys():
            _check(version > latest.get(widget, ()), 'Widget release rollback')
    return doc


def _tracker_component(archive, manifest, entry, provider, manifest_name):
    """Validate the Home provider and station inputs without extracting tar files."""
    if provider:
        _fields(manifest, 'id schema source_commit files')
        _check(manifest['schema'] == 'ascent.tracker.bench-view.v1'
               and manifest['source_commit'] == entry['provider']['revision'],
               'Tracker provider source differs')
        files = manifest['files']
        expected = {'host/aat_flash.py', 'host/aat_flash_plan.py', 'host/widget_server.py',
                    'host/widget_status.py', 'widget/index.html', 'widget/tracker.css',
                    'widget/tracker.js'}
        limit = 4 * 1024 * 1024
    else:
        _fields(manifest, 'id schema version profiles')
        _check(manifest['schema'] == 'ascent.receiver_widget_bundle.v1'
               and manifest['version'] == entry['version'], 'Tracker station version differs')
        profiles = manifest['profiles']
        _check(isinstance(profiles, dict)
               and profiles.keys() in ({'vrx.max.wf'}, {'vrx.max.wf', 'vrx.max.hf'}),
               'Invalid Tracker station profiles')
        profile = profiles['vrx.max.wf']
        # The station ZIP has one shared payload and one settings archive.
        if 'vrx.max.hf' in profiles:
            _check(profiles['vrx.max.hf'] == profile, 'Tracker station profiles differ')
        _fields(profile, 'source_commit files')
        _check(isinstance(profile['source_commit'], str)
               and re.fullmatch('[0-9a-f]{40}', profile['source_commit']),
               'Invalid Tracker station source')
        files = profile['files']
        expected = {'tracker-max-payload.tgz', 'settings.tgz'}
        limit = MAX_TRACKER_BYTES
    names = _archive_names(archive, max_expanded_bytes=limit)
    _check(isinstance(files, dict) and files.keys() == expected
           and set(names) == expected | {manifest_name}, 'Tracker component inventory differs')
    for info in archive.infolist():
        _check(info.file_size > 0 and info.orig_filename == info.filename,
               'Invalid Tracker component member')
        if info.filename != manifest_name:
            _check(sha256(archive.read(info)).hexdigest() == files[info.filename],
                   'Tracker component file digest differs')


def _component(entry, kind, data):
    """Bind the full commit and supplied bundle version to their internal records."""
    widget = entry['widget']
    provider = kind == 'provider'
    if provider:
        name = widget + '-bundle.json'
    else:
        name = 'receiver-package.json' if widget == 'mapster' else 'bundle.json'
    with ZipFile(BytesIO(data)) as archive:
        records = archive.infolist()
        matches = [info for info in records if info.filename.casefold() == name]
        _check(len(records) <= 128 and len(matches) == 1 and matches[0].orig_filename == name
               and matches[0].file_size <= 64 * 1024, 'Invalid component manifest')
        manifest = _json(archive.read(matches[0]))
        if widget in vision_widget.FAMILIES:
            vision_widget.verify_component(archive, entry, manifest, name, provider)
        elif widget == 'tracker':
            _tracker_component(archive, manifest, entry, provider, name)
        elif provider:
            source = 'source' if widget == 'picker' else 'source_commit'
            _fields(manifest, 'id schema files ' + source)
            _check(manifest['schema'] == f'ascent.{widget}.bench-bundle.v1'
                   and manifest[source] == entry['provider']['revision'], 'Provider source differs')
        elif widget == 'mapster':
            _fields(manifest, 'id schema receiver_profile engine_version files')
            _check(manifest['schema'] == 'ascent.mapster.receiver-qualification.v1'
                   and manifest['receiver_profile'] == 'max'
                   and manifest['engine_version'] == entry['bundle']['version'], 'Mapster bundle differs')
        else:
            _fields(manifest, 'id schema profiles version')
            _check(manifest['schema'] == 'ascent.receiver_widget_bundle.v1'
                   and manifest['version'] == entry['bundle']['version'], 'Bundle version differs')
        _check(manifest['id'] == widget, 'Component widget differs')


def support_archives(filename, *, bundled=False):
    # The catalog authenticates the complete ZIP. Only host-reviewed archive
    # sets can extend the standard three members of a distribution.
    # A later signed desktop update may retain the complete reviewed kit.
    # A three-member desktop distribution still grants no support files.
    from .picker_unload import (CLASSIC_ARCHIVES as PICKER_STARTUP, CLASSIC_PICKER_KIT,
                                CLASSIC_STARTUP_KIT, CLASSIC_STARTUP_WORKER, LEGACY_ARCHIVES)
    if bundled:
        for widget, current in (('picker', '1.2.20'), ('mapster', '1.2.10'), ('netrunner', '2.10.20')):
            prefix = f'ascent-{widget}-'
            if filename.startswith(prefix) and filename.endswith('.zip'):
                if _version(filename[len(prefix):-4]) > _version(current):
                    filename = prefix + current + '.zip'
                break

    def shared_startup(version):
        # The stage + startup kit a release ships. 1.2.12 is current; the rest
        # are retained in LEGACY_ARCHIVES so prior releases stay verifiable.
        if version == '1.2.12':
            return {name: PICKER_STARTUP[name] for name in (CLASSIC_STARTUP_WORKER, CLASSIC_STARTUP_KIT)}
        return {f'classic-widget-{part}-{version}.zip': LEGACY_ARCHIVES[f'classic-widget-{part}-{version}.zip']
                for part in ('stage', 'startup')}

    def picker_kit(version):
        lifecycle = (f'ascent-picker-classic-lifecycle-{version}.zip')
        digest = PICKER_STARTUP[CLASSIC_PICKER_KIT] if version == '1.2.12' else LEGACY_ARCHIVES[lifecycle]
        return {lifecycle: digest, **shared_startup(version)}

    def two_step():
        # A current release carries both transition pairs so a clean host can be
        # routed 1.2.10 -> 1.2.11 -> 1.2.12 with each worker on its own pinned kit,
        # plus the retained 1.2.10 startup as the 1.2.11 rollback target. The
        # 1.2.11 stage and startup stay byte-identical to the prior release.
        return {**shared_startup('1.2.11'),
                'classic-widget-startup-1.2.10.zip': LEGACY_ARCHIVES['classic-widget-startup-1.2.10.zip']}

    if filename in ('ascent-netrunner-2.10.19.zip','ascent-netrunner-2.10.20.zip'):
        return {**support_archives('ascent-netrunner-2.10.18.zip'),
                'classic-stream-19.2.17.zip': '96187b065b9af4754935739ebca1b4aa4827322dd31478693e3d3d1d467d5bca'}
    if filename in ('ascent-netrunner-2.10.15.zip', 'ascent-netrunner-2.10.16.zip', 'ascent-netrunner-2.10.17.zip', 'ascent-netrunner-2.10.18.zip'):
        return {**support_archives('ascent-netrunner-2.10.14.zip'),
                'classic-usb-client-v1.zip': '1e0319c8eaab7bdf0cc5efbd7a5c67879897c815e27c145f185d55b9f20f14f5'}
    if filename in ('ascent-netrunner-2.10.13.zip', 'ascent-netrunner-2.10.14.zip'):
        return {'classic-usb-policy-v1.zip': '31d779e7f086450df1e5f63518d2cf10415bbbd476dfc37ea6316e56ddfe2db1'}
    if filename in ('ascent-picker-1.2.19.zip', 'ascent-picker-1.2.20.zip'):
        from .picker_unload import OSD_ARCHIVES
        return {**support_archives('ascent-picker-1.2.18.zip'), **OSD_ARCHIVES}
    if filename in ('ascent-picker-1.2.13.zip', 'ascent-picker-1.2.14.zip', 'ascent-picker-1.2.15.zip', 'ascent-picker-1.2.17.zip', 'ascent-picker-1.2.18.zip'):
        return {**picker_kit('1.2.12'), **two_step()}
    if filename == 'ascent-picker-1.2.12.zip':
        return picker_kit('1.2.11')
    if filename in ('ascent-picker-1.2.10.zip', 'ascent-picker-1.2.11.zip'):
        return picker_kit('1.2.10')
    if filename in ('ascent-mapster-1.2.8.zip', 'ascent-mapster-1.2.9.zip', 'ascent-mapster-1.2.10.zip'):
        from .mapster_status import CLASSIC_ARCHIVES, INDUSTRIAL_ARCHIVES
        return {**CLASSIC_ARCHIVES, **INDUSTRIAL_ARCHIVES, **shared_startup('1.2.12'), **two_step()}
    if filename == 'ascent-mapster-1.2.7.zip':
        from .mapster_status import CLASSIC_ARCHIVES, INDUSTRIAL_ARCHIVES
        return {**CLASSIC_ARCHIVES, **INDUSTRIAL_ARCHIVES, **shared_startup('1.2.11')}
    if filename in ('ascent-mapster-1.2.5.zip', 'ascent-mapster-1.2.6.zip'):
        from .mapster_status import CLASSIC_ARCHIVES, INDUSTRIAL_ARCHIVES
        extra = INDUSTRIAL_ARCHIVES if filename == 'ascent-mapster-1.2.6.zip' else {}
        return {**CLASSIC_ARCHIVES, **extra, **shared_startup('1.2.10')}
    return {}


def verify_package(catalog, filename, package, *, previous=None):
    """Check one exact unified ZIP and all its members without extracting or executing code."""
    doc = validate_catalog(catalog, previous=previous)
    entry = next((r for r in doc['releases'] if r['package']['name'] == filename), None)
    _check(entry is not None, 'Unlisted package')
    limit = MAX_TRACKER_BYTES if entry['widget'] == 'tracker' else MAX_PACKAGE_BYTES
    _check(isinstance(package, bytes) and 0 < len(package) <= limit and
           sha256(package).hexdigest() == entry['package']['sha256'], 'Package digest or size differs')
    manifest = {'id': entry['widget'], 'schema': PACKAGE_SCHEMA, 'version': entry['version']}
    expected = {entry[key]['name']: entry[key]['sha256'] for key in ('provider', 'bundle')}
    expected['widget-package.json'] = sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    try:
        with ZipFile(BytesIO(package)) as archive:
            names = _archive_names(archive, max_expanded_bytes=limit)
            expected.update(support_archives(filename, bundled=len(names) > 3))
            _check(set(names) == expected.keys(), 'Package inventory differs')
            for info in archive.infolist():
                content = archive.read(info)
                _check(info.orig_filename == info.filename and info.file_size > 0 and
                       sha256(content).hexdigest() == expected[info.filename],
                       'Package member differs')
                for kind in ('provider', 'bundle'):
                    if info.filename == entry[kind]['name']:
                        _component(entry, kind, content)
    except PackageInvalid:
        raise
    except (BadZipFile, zlib.error, EOFError, OSError, ValueError, OverflowError, RuntimeError) as exc:
        raise PackageInvalid('Malformed unified widget archive') from exc
    return entry
