"""Rebuild a reviewed widget and verify its import into a fresh AC library."""

import argparse
import os
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from shutil import copyfileobj
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.request import ProxyHandler, build_opener
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ascent_core import tracker_bench

PACKAGES = ('ascent-picker-1.2.20.zip', 'ascent-picker-1.2.19.zip', 'ascent-netrunner-2.10.20.zip', 'ascent-netrunner-2.10.19.zip', 'ascent-picker-1.2.18.zip', 'ascent-netrunner-2.10.18.zip', 'ascent-picker-1.2.17.zip', 'ascent-netrunner-2.10.17.zip', 'ascent-mapster-1.2.10.zip', 'ascent-mapster-1.2.9.zip', 'ascent-netrunner-2.10.16.zip', 'ascent-picker-1.2.15.zip', 'ascent-picker-1.2.14.zip', 'ascent-picker-1.2.13.zip', 'ascent-mapster-1.2.8.zip', 'ascent-picker-1.2.12.zip', 'ascent-mapster-1.2.7.zip', 'ascent-picker-1.2.11.zip', 'ascent-mapster-1.2.6.zip', 'ascent-picker-1.2.10.zip', 'ascent-mapster-1.2.5.zip', 'ascent-mapster-1.2.4.zip', 'ascent-mapster-1.2.3.zip', 'ascent-picker-1.2.9.zip', 'ascent-netrunner-2.10.11.zip', 'ascent-netrunner-2.10.12.zip', 'ascent-netrunner-2.10.13.zip', 'ascent-netrunner-2.10.14.zip', 'ascent-netrunner-2.10.15.zip')


def check_picker_provider(library, desktop):
    """Require the imported release alone to support both receiver actions."""
    from ascent_core import picker_unload as picker
    from ascent_core.reviewed_receiver_program import read_receiver_provider
    from ascent_core.widget_catalog_io import open_folder

    selected = picker.provider_release(sha256(desktop).hexdigest())
    if not selected or not picker.picker_max_load_available(library, selected.version):
        raise ValueError('Clean Picker import cannot load the receiver payload')
    with open_folder(library) as folder:
        provider = read_receiver_provider(folder, picker.provider_names(selected.version))
    if provider != desktop:
        raise ValueError('Picker actions selected a different desktop release')
    for loading, expected in ((True, 'managed_load'), (False, 'unload')):
        program = picker.picker_max_program(provider, loading=loading)
        if program.function != expected or program.archive_digest != sha256(desktop).hexdigest():
            raise ValueError('Picker receiver action does not match the imported release')

    # Replay the packaged provider through the real host command fingerprint
    # gate. Only the transport is synthetic. No receiver access in CI.
    from ascent_core.reviewed_receiver_program import run_receiver_program
    removed = False
    quiesced = False

    def execute(command, timeout):
        nonlocal removed, quiesced
        if 'PICKER_INVENTORY_COMPLETE' in command:
            files = ''.join(f'{name} {"absent" if removed else value}\n'
                            for name, value in picker.PICKER_MAX_FILES.items())
            flag = 'no' if removed else 'yes'
            output = files + f'running {flag}\nmapped no\nstartup {flag}\nPICKER_INVENTORY_COMPLETE'
        elif command.endswith('echo PICKER_UNLOAD_LOCKED'):
            output = 'PICKER_UNLOAD_LOCKED'
        elif command.endswith('echo PICKER_UNLOAD_READY'):
            output = 'PICKER_UNLOAD_READY'
        elif 'PICKER_FILES_REMOVED' in command:
            if not quiesced:
                raise ValueError('Picker attempted removal without the runtime barrier')
            removed = True
            output = 'PICKER_FILES_REMOVED'
        elif command.startswith('rmdir '):
            output = ''
        elif 'QUIESCE' in command or 'STATUS' in command:
            quiesced = 'QUIESCE' in command
            output = ('STATUS result=' + ('quiesced' if quiesced else 'status')
                      + f' lifecycle=1 loaded={int(not quiesced)} enabled=1 active=0 cur=-1 '
                      'busy=0 faulted=0 outcome=0 phase=0 reason=0 target=- commanded=-')
        else:
            raise ValueError('Unexpected Picker receiver step')
        return {'exit': 0, 'stdout': output + '\n'}

    outcome = run_receiver_program(provider, picker.picker_max_program(provider, loading=False), execute)
    if not removed or outcome.get('effects') != 'REMOVED' or not outcome.get('ok'):
        raise ValueError('Packaged Picker removal did not complete the reviewed sequence')


def check_picker_view(data, review, root):
    """Exercise the packaged child with a synthetic read-only MAX session."""
    from ascent_core import reviewed_views
    from ascent_core.receiver_profiles import receiver_profile_fields, resolve_receiver_profile

    def status():
        profile = resolve_receiver_profile('Ascent_VRX_max_WF', '19.2.17')
        return {
            'runtime_text': ('STATUS result=status enabled=1 active=0 cur=-1 busy=0 faulted=0 '
                             'outcome=0 phase=0 reason=0 target=- commanded=-\n'),
            'receiver_session': {'receiver_id': 'fixture', 'boot_id': 'fixture-boot'},
            **receiver_profile_fields(profile, '19.2.17'),
        }

    reviewed_views.verify_view(data, review)
    opener = build_opener(ProxyHandler({}))
    view = reviewed_views.RunningView(data, review, root, binding='fixture', picker_runtime=status)
    try:
        for route in ('picker.js', 'api/picker?host=1', 'api/picker/runtime'):
            with opener.open(view.url + route, timeout=8) as response:
                payload = response.read()
            if b'pickerAck' in payload or b'acknowledged' in payload:
                raise ValueError('Picker still requires first-use acknowledgment')
            if route == 'api/picker/runtime':
                caps = json.loads(payload)['runtime_capabilities']
                if caps['receiver_profile']['definition_id'] != 'vrx.max.wf':
                    raise ValueError('Embedded Picker lost the selected hardware profile')
                if caps['operations']['picker.select']['available'] is not False:
                    raise ValueError('Picker offered an unbound receiver write')
    finally:
        view.close()


def check_mapster(library, desktop, root):
    """Exercise the imported child and the combined-only Max package path."""
    from ascent_core import mapster_status, reviewed_views
    from ascent_core.service_access import ReceiverBinding

    if not mapster_status.mapster_max_package_available(library):
        raise ValueError('Mapster failed its receiver payload and provider review')
    combined = root / 'downloads'
    if not mapster_status.mapster_max_package_available(combined):
        raise ValueError('Mapster combined package failed receiver verification')
    if mapster_status.mapster_max_provider(combined) != (library / desktop).read_bytes():
        raise ValueError('Mapster desktop provider differs from its release')
    session = dict(receiver_id='fixture', boot_id='12345678-1234-1234-1234-123456789abc')
    target = dict(device_id='fixture', device_name='Ascent_VRX_max_WF',
                  serial_number='fixture', hardware='fixture', firmware='19.2.17')
    manager = reviewed_views.ReviewedViews()
    opener = build_opener(ProxyHandler({}))
    try:
        manager.load(library, root / 'config', desktop,
                     binding=(ReceiverBinding(7, 'fixture', 'attached'), target, session['boot_id']),
                     mapster_reads=(lambda: {}, lambda: session,
                                    lambda: {'connected': True, 'renderer': 'ACTIVE'}),
                     mapster_operations={'mapster_catalog': lambda: {
                         'maps': [{'id': '2', 'selectable': True}], 'stores': []}})
        page = manager.status()[0]['url']
        with opener.open(page + 'api/maps', timeout=8) as response:
            report = json.load(response)
        capabilities = report['runtime_capabilities']
        if (not report['receiver_bound'] or capabilities['receiver_session'] != session
                or not capabilities['operations']['mapster.status']['available']
                or report['embedded_receiver_actions'] != ['status', 'storage']):
            raise ValueError('Mapster lost its read-only receiver session')
        with opener.open(page + 'api/maps/storage', timeout=12) as response:
            storage = json.load(response)
        if not storage['reachable'] or storage['catalog']['maps'] != [{'id': '2', 'selectable': False}]:
            raise ValueError('Mapster read-only storage must not permit map selection')
    finally:
        manager.close()


def check_netrunner_view(library, desktop, version, root):
    """Read the packaged view with an observed AP and no Wi-Fi write bindings."""
    from ascent_core import reviewed_views
    from ascent_core.receiver_profiles import receiver_profile_fields, resolve_receiver_profile

    session = {'receiver_id': 'fixture', 'boot_id': 'fixture-boot'}
    profile = resolve_receiver_profile('Ascent_VRX_max_WF', '19.2.17')
    observed = {'state': 'enabled', 'interface': 'wlan0'}
    def network():
        return dict(interfaces_text='wlan0', device_name='Ascent_VRX_max_WF',
                    receiver_session=session, observed_access_point=observed, observed_wifi_mode=None,
                    **receiver_profile_fields(profile, '19.2.17'))

    views = reviewed_views.ReviewedViews()
    try:
        digest = sha256((library / f'ascent-netrunner-{version}.zip').read_bytes()).hexdigest()
        views.load(library, root / 'config', desktop, binding='fixture', netrunner_network=network,
                   release_sha256=digest)
        with build_opener(ProxyHandler({})).open(views.status()[0]['url'] + 'status', timeout=8) as response:
            report = json.load(response)
        caps = report['runtime_capabilities']
        if (report['control_version'] != version or report.get('release_version') != version
                or report.get('release_sha256') != digest or not report.get('provider_control_version')
                or report.get('provider_build') != reviewed_views.REVIEWS[desktop].build
                or report.get('observed_access_point') != observed
                or caps['receiver_session'] != session or caps['receiver_profile']['definition_id'] != 'vrx.max.wf'
                or any(op['available'] for op in caps['operations'].values())):
            raise ValueError('NetRunner did not preserve the observed-only AP and receiver session')
    finally:
        views.close()


def check(package, source, receiver_bundle, *, output_directory=None):
    widget, version, review, desktop, receiver = tracker_bench.UNIFIED_WIDGET_SPECS[package]
    source = source.resolve()
    pins_path = Path(__file__).resolve().parents[1] / "runtime" / "netrunner-download-pins.json"
    pins = json.loads(pins_path.read_text(encoding="utf-8"))
    with TemporaryDirectory() as directory:
        root = Path(directory)
        downloads = root / 'downloads'
        downloads.mkdir()
        library = root / 'Widgets'
        desktop_archive = root / desktop
        subprocess.run(
            [sys.executable, str(source / 'tools' / f'build_{widget}_widget.py'),
             str(desktop_archive), '--revision', review.revision],
            cwd=source, check=True,
        )
        manifest = {'id': widget, 'schema': 'ascent.widget.package.v1', 'version': version}
        components = {
            'widget-package.json': json.dumps(manifest, sort_keys=True).encode(),
            desktop: desktop_archive.read_bytes(),
            receiver: receiver_bundle.read_bytes(),
        }
        support = tracker_bench.widget_release_catalog.support_archives(package)
        for filename, expected in support.items():
            data = _read_local(receiver_bundle.parent / filename, tracker_bench.MAX_CONSOLIDATED_BYTES)
            if sha256(data).hexdigest() != expected:
                raise ValueError('Receiver support archive differs')
            components[filename] = data
        with ZipFile(downloads / package, 'w') as archive:
            for name, data in sorted(components.items()):
                archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
        roots = {'downloads': downloads}
        if not tracker_bench.import_candidate(roots, library, 'downloads', package, pins):
            raise ValueError('Expected the clean library to import the package')
        if tracker_bench.import_candidate(roots, library, 'downloads', package, pins):
            raise ValueError('Reimport should leave the library unchanged')
        rows = tracker_bench.discover({'library': library}, pins)
        if not any(row['name'] == package and row['id'] == widget
                   and row['version'] == version and row['kind'] == 'unified' for row in rows):
            raise ValueError('Imported package is missing from the library catalog')
        for name in (desktop, receiver):
            if (library / name).read_bytes() != components[name]:
                raise ValueError(f'Imported component differs from {name}')
        if support:
            tracker_bench.verified_support_files(library, package)
        if widget == 'mapster':
            check_mapster(library, desktop, root)
        if widget == 'picker':
            check_picker_provider(library, components[desktop])
            check_picker_view(components[desktop], review, root)
        if widget == 'netrunner':
            check_netrunner_view(library, desktop, version, root)
            for family in ('max', 'pro-18.21.10'):
                _, pairs = tracker_bench.netrunner_pairs(family, pins)
                if tracker_bench.imported_netrunner_pair(library, pins, pairs) != pairs[package]:
                    raise ValueError('Imported NetRunner release does not match the receiver receipt')
            release = pins[tracker_bench.NETRUNNER_VARIANTS['max']]
            helper_digest = release['files']['ascent_wifi_channels']
            script = subprocess.check_output(
                [sys.executable, '-c',
                 'from netrunner_persist import build_boot_script; import sys; '
                 'sys.stdout.buffer.write(build_boot_script(channel_digest=sys.argv[1]).encode())',
                 helper_digest],
                cwd=source / 'host',
            )
            if tracker_bench.netrunner_startup_payload(library, release) != script:
                raise ValueError('Imported NetRunner cannot rebuild the verified startup script')
            if sha256(script).hexdigest() != release['startup_sha256']:
                raise ValueError('Generated NetRunner startup script differs from the receiver release pin')
        if output_directory:
            output_directory.mkdir(parents=True, exist_ok=True)
            with (library / package).open('rb') as verified, (output_directory / package).open('xb') as output:
                copyfileobj(verified, output)
        print(f'Imported {package} from {review.revision} with receiver component {receiver}')


def _tracker_release(data, catalog):
    """Derive both component identities only after checking the reviewed outer digest."""
    name = tracker_bench.STATION_PACKAGE
    version, expected = tracker_bench.BUNDLES[name]
    if (not isinstance(data, bytes) or len(data) > catalog.MAX_TRACKER_BYTES
            or sha256(data).hexdigest() != expected):
        raise ValueError('Expected the reviewed Tracker package')
    desktop = tracker_bench.STATUS_DESKTOP_BUNDLE
    receiver = f'ascent-tracker-{version}-bundle.zip'
    with ZipFile(BytesIO(data)) as package:
        provider = package.read(desktop)
        bundle_digest = sha256(package.read(receiver)).hexdigest()
    if sha256(provider).hexdigest() != tracker_bench.BUNDLES[desktop][1]:
        raise ValueError('Tracker Home differs from its review')
    with ZipFile(BytesIO(provider)) as view:
        revision = json.loads(view.read('tracker-bundle.json'))['source_commit']
    return {
        'widget': 'tracker', 'version': version, 'repository': 'TelaMechanica/ascent-tracker',
        'sdk': catalog.RUNTIME_SCHEMA, 'package_schema': catalog.PACKAGE_SCHEMA,
        'additional_permissions': [],
        'package': {'name': name, 'sha256': expected},
        'provider': {'name': desktop, 'revision': revision, 'sha256': sha256(provider).hexdigest()},
        'bundle': {'name': receiver, 'version': version, 'sha256': bundle_digest},
    }


def build_catalog(packages, sequence, *, previous=None):
    """Catalog reviewed distribution ZIPs only. Never invoke a widget or read receiver state."""
    from ascent_core import widget_release_catalog as catalog

    releases = {}
    if previous is not None:
        for item in catalog.validate_catalog(previous)['releases']:
            releases[item['package']['name']] = item
    if not packages:
        raise ValueError('No reviewed ZIPs supplied')
    for name, data in packages.items():
        if name in tracker_bench.vision_widget.RELEASES:
            releases[name] = catalog.verify_package(tracker_bench.station_catalog(), name, data)
            continue
        if name == tracker_bench.STATION_PACKAGE:
            releases[name] = _tracker_release(data, catalog)
            continue
        if name not in PACKAGES or not isinstance(data, bytes) or len(data) > catalog.MAX_PACKAGE_BYTES:
            raise ValueError('Expected a reviewed distribution ZIP')
        widget, version, review, desktop, receiver = tracker_bench.UNIFIED_WIDGET_SPECS[name]
        owner, component, digest = tracker_bench.RECEIVER_BUNDLES[receiver]
        if owner != widget or review.widget != widget:
            raise ValueError('Reviewed components belong to different widgets')
        releases[name] = {
            'widget': widget, 'version': version, 'repository': 'TelaMechanica/ascent-' + widget,
            'sdk': catalog.RUNTIME_SCHEMA, 'package_schema': catalog.PACKAGE_SCHEMA,
            'additional_permissions': [],
            'package': {'name': name, 'sha256': sha256(data).hexdigest()},
            'provider': {'name': desktop, 'revision': review.revision, 'sha256': review.digest},
            'bundle': {'name': receiver, 'version': component, 'sha256': digest},
        }
    doc = {'schema': catalog.SCHEMA, 'repository': catalog.REPOSITORY, 'sequence': sequence,
           'releases': [releases[name] for name in sorted(releases)]}
    raw = (json.dumps(doc, sort_keys=True, separators=(',', ':')) + '\n').encode()
    catalog.validate_catalog(raw, previous=previous)
    for name, data in packages.items():
        catalog.verify_package(raw, name, data)
    return raw


def _read_local(path, limit):
    if path.is_symlink() or not path.is_file():
        raise ValueError('Expected a regular local file')
    with path.open('rb') as handle:
        return handle.read(limit + 1)


def _verifier():
    return (Path(os.environ.get('SystemRoot', '')) / 'System32/OpenSSH/ssh-keygen.exe'
            if os.name == 'nt' else Path('/usr/bin/ssh-keygen'))


def _restore_retained(args, parser):
    from ascent_core.widget_update_store import UpdateStore

    if (args.package or args.pin or args.source or args.receiver_bundle or not args.output_directory
            or args.catalog or args.sequence is not None or args.verify_catalog or args.retain
            or args.authenticate or args.stage_station or args.previous):
        parser.error('use --restore-retained separately with --output-directory')
    directory, fingerprint, name, digest = args.restore_retained
    try:
        store = UpdateStore(Path(directory), baseline=tracker_bench.station_catalog(),
                            fingerprint=fingerprint, keygen=_verifier())
        pins_path = Path(__file__).resolve().parents[1] / 'runtime' / 'netrunner-download-pins.json'
        pins = json.loads(pins_path.read_text(encoding='utf-8'))
        if name.startswith('ascent-mapster-') and name not in tracker_bench.UNIFIED_WIDGETS:
            from ascent_core.widget_update_store import configure_mapster_updates
            configure_mapster_updates(Path(directory))
        if name.startswith('ascent-picker-') and name not in tracker_bench.UNIFIED_WIDGETS:
            from ascent_core.widget_update_store import configure_picker_updates
            configure_picker_updates(Path(directory))
        if name.startswith('ascent-netrunner-') and name not in tracker_bench.UNIFIED_WIDGETS:
            from ascent_core.widget_update_store import configure_netrunner_updates
            configure_netrunner_updates(Path(directory))
            pins = tracker_bench.signed_netrunner_pins(pins)
        if name.startswith('ascent-tracker-') and name not in tracker_bench.STATION_PACKAGES.values():
            from ascent_core.widget_update_store import configure_tracker_updates
            configure_tracker_updates(Path(directory))
        changed = tracker_bench.import_retained(store, args.output_directory, name, digest, pins)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps({'scope': 'library-only', 'changed': changed, 'sha256': digest}, sort_keys=True))


def _verify_catalog_cli(args, parser):
    from ascent_core import widget_release_catalog as catalog

    if (args.package or args.pin or args.source or args.receiver_bundle or args.output_directory
            or args.catalog or args.sequence is not None):
        parser.error('use --verify-catalog CATALOG ZIP separately from build options')
    if args.retain is not None and (not args.authenticate or args.stage_station):
        parser.error('--retain requires --authenticate and a package verification without staging')
    catalog_path, package_path = args.verify_catalog
    try:
        raw = _read_local(catalog_path, catalog.MAX_CATALOG_BYTES)
        prior = _read_local(args.previous, catalog.MAX_CATALOG_BYTES) if args.previous else None
        package = _read_local(package_path, catalog.MAX_TRACKER_BYTES)
        publisher = None
        if args.authenticate:
            from ascent_core.widget_catalog_signature import authenticate
            verifier = _verifier()
            public, fingerprint, signature = args.authenticate
            detached = _read_local(Path(signature), 4096)
            key = _read_local(Path(public), 4096)
            if args.retain is None:
                authenticate(raw, detached, key, fingerprint=fingerprint, keygen=verifier, previous=prior)
            elif prior is not None:
                catalog.validate_catalog(raw, previous=prior)
            publisher = fingerprint
        if args.stage_station:
            from ascent_core.tracker_payload import prepare
            station = prepare(raw, package_path.name, package, profile='vrx.max.wf', previous=prior)
            print(json.dumps({'scope': 'offline-staging', 'publisher': publisher,
                              'application_sha256': sha256(station.application).hexdigest(),
                              'application_files': station.inventory.count,
                              'paired_release_sha256': station.release.digest,
                              'application_tree_sha256': station.inventory.tree,
                              'application_directories_sha256': station.inventory.directories,
                              'version': station.version,
                              'package_sha256': station.package_digest,
                              'archive_sha256': sha256(station.archive).hexdigest(),
                              'file_tree_sha256': station.tree_digest,
                              'regular_files': station.regular_files,
                              'omitted_caches': station.omitted_caches,
                              'expanded_bytes': station.expanded_bytes}, sort_keys=True))
            return
        if args.retain is not None:
            from ascent_core.widget_update_store import UpdateStore
            store = UpdateStore(args.retain, baseline=tracker_bench.station_catalog(),
                                fingerprint=fingerprint, keygen=verifier)
            record = store.retain(raw, detached, key, package_path.name, package)
        else:
            record = catalog.verify_package(raw, package_path.name, package, previous=prior)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    result = {'widget': record['widget'], 'version': record['version'],
              'sha256': record['package']['sha256'], 'scope': 'integrity-only'}
    if publisher:
        result.update(scope='publisher-authenticated', publisher=publisher)
    if args.retain is not None:
        result.update(scope='retained-only', catalog_sha256=sha256(raw).hexdigest())
    print(json.dumps(result, sort_keys=True))


def _catalog_cli(args, parser):
    from ascent_core import widget_release_catalog as catalog

    if (args.package or args.pin or args.source or args.receiver_bundle or args.output_directory
            or not args.sequence or len(args.catalog) > len(PACKAGES) + 1):
        parser.error('use --catalog ZIP ... --sequence N [--previous FILE] separately from build options')

    try:
        packages = {}
        for path in args.catalog:
            if path.name in packages or path.name not in (*PACKAGES, tracker_bench.STATION_PACKAGE):
                raise ValueError('Duplicate or unreviewed widget package')
            limit = (catalog.MAX_TRACKER_BYTES if path.name == tracker_bench.STATION_PACKAGE
                     else catalog.MAX_PACKAGE_BYTES)
            packages[path.name] = _read_local(path, limit)
        prior = _read_local(args.previous, catalog.MAX_CATALOG_BYTES) if args.previous else None
        raw = build_catalog(packages, args.sequence, previous=prior)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    included = {row['widget'] for row in catalog.validate_catalog(raw)['releases']
                if row['package']['name'] in packages}
    for widget in sorted(set(catalog.WIDGETS) - included):
        print(f'Skipped {widget}: no reviewed unified ZIP supplied for this run.', file=sys.stderr)
    sys.stdout.buffer.write(raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', choices=PACKAGES, nargs='?')
    parser.add_argument('--catalog', nargs='+', type=Path, help='Emit data-only JSON from reviewed local ZIPs')
    parser.add_argument('--verify-catalog', nargs=2, type=Path, metavar=('CATALOG', 'ZIP'),
                        help='Check a local package against supplied catalog bytes without installing it')
    parser.add_argument('--authenticate', nargs=3, metavar=('PUBLIC_KEY', 'FINGERPRINT', 'SIGNATURE'),
                        help='Verify exact catalog bytes against an independently approved OpenSSH key')
    parser.add_argument('--restore-retained', nargs=4, metavar=('DIRECTORY', 'FINGERPRINT', 'ZIP', 'SHA256'),
                        help='Restore an exact retained release through host library admission')
    parser.add_argument('--retain', type=Path, metavar='DIRECTORY',
                        help='Keep a signed catalog and verified ZIP without activation')
    parser.add_argument('--stage-station', action='store_true',
                        help='Check Tracker deployment inventory in memory without execution')
    parser.add_argument('--sequence', type=int)
    parser.add_argument('--previous', type=Path)
    parser.add_argument('--source', type=Path)
    parser.add_argument('--receiver-bundle', type=Path)
    parser.add_argument('--output-directory', type=Path)
    parser.add_argument('--pin', action='store_true')
    args = parser.parse_args()
    if args.restore_retained:
        return _restore_retained(args, parser)
    if args.verify_catalog:
        return _verify_catalog_cli(args, parser)
    if args.authenticate or args.retain is not None:
        parser.error('--authenticate and --retain require --verify-catalog')
    if args.stage_station:
        parser.error('--stage-station requires --verify-catalog')
    if args.catalog:
        return _catalog_cli(args, parser)
    if not args.package or args.previous is not None or args.sequence is not None:
        parser.error('specify a package or use --catalog with --sequence')
    if args.pin:
        print(tracker_bench.UNIFIED_WIDGET_SPECS[args.package][2].revision)
    elif args.source and args.receiver_bundle:
        check(args.package, args.source, args.receiver_bundle, output_directory=args.output_directory)
    else:
        parser.error('provide --source and --receiver-bundle to verify import')


if __name__ == '__main__':
    main()
