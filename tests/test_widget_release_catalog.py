"""Data-only catalog checks. Synthetic ZIPs never execute as widget code."""
from hashlib import sha256
from io import BytesIO
import json
from types import SimpleNamespace
from zipfile import ZipFile, ZipInfo

import pytest

from ascent_core import widget_release_catalog as catalog
from ascent_core.widget_sdk import PackageInvalid
from tools import check_widget_distribution as distribution


def encode(doc):
    return (json.dumps(doc, sort_keys=True, separators=(',', ':')) + '\n').encode()


def digest(data):
    return sha256(data).hexdigest()


def zipped(files):
    result = BytesIO()
    with ZipFile(result, 'w') as archive:
        for name, payload in files.items():
            archive.writestr(ZipInfo(name), payload)
    return result.getvalue()


def fixture(version='1.2.9', revision='a' * 40, *, widget='picker'):
    prefix = 'ascent-' + widget + '-'
    provider = prefix + 'bench-' + revision[:7] + '.zip'
    bundle = prefix + '1.2.1-bundle.zip'
    members = {
        provider: zipped({'host/never_run.py': b'raise RuntimeError()',
                          'picker-bundle.json': encode({'id': widget, 'source': revision, 'files': {},
                                                        'schema': 'ascent.picker.bench-bundle.v1'})}),
        bundle: zipped({'bundle.json': encode({'id': widget, 'version': '1.2.1', 'profiles': {},
                                               'schema': 'ascent.receiver_widget_bundle.v1'})}),
        'widget-package.json': json.dumps({'id': widget, 'schema': catalog.PACKAGE_SCHEMA,
                                           'version': version}, sort_keys=True).encode(),
    }
    archive = zipped(members)
    record = {
        'widget': widget, 'version': version, 'repository': 'TelaMechanica/ascent-' + widget,
        'sdk': catalog.RUNTIME_SCHEMA, 'package_schema': catalog.PACKAGE_SCHEMA,
        'additional_permissions': [],
        'package': {'name': prefix + version + '.zip', 'sha256': digest(archive)},
        'provider': {'name': provider, 'revision': revision, 'sha256': digest(members[provider])},
        'bundle': {'name': bundle, 'version': '1.2.1', 'sha256': digest(members[bundle])},
    }
    return record, archive, members


def doc(*records, sequence=1):
    return {'schema': catalog.SCHEMA, 'repository': catalog.REPOSITORY,
            'sequence': sequence, 'releases': list(records)}


def test_generator_uses_reviewed_inputs_and_retains_previous_versions(monkeypatch):
    old, _, _ = fixture('1.2.8', 'b' * 40)
    prior = encode(doc(old))
    new, payload, _ = fixture()
    provider, bundle = new['provider'], new['bundle']
    name = new['package']['name']
    review = SimpleNamespace(widget='picker', revision=provider['revision'], digest=provider['sha256'])
    tables = distribution.tracker_bench
    monkeypatch.setitem(tables.UNIFIED_WIDGET_SPECS, name,
                        ('picker', new['version'], review, provider['name'], bundle['name']))
    monkeypatch.setitem(tables.RECEIVER_BUNDLES, bundle['name'],
                        ('picker', bundle['version'], bundle['sha256']))
    raw = distribution.build_catalog({name: payload}, 2, previous=prior)
    assert raw == encode(doc(old, new, sequence=2))
    assert catalog.verify_package(raw, name, payload, previous=prior) == new
    assert catalog.validate_catalog(raw, previous=raw)['sequence'] == 2
    review.digest = '5' * 64
    with pytest.raises(PackageInvalid):
        distribution.build_catalog({name: payload}, 2, previous=prior)
    with pytest.raises(ValueError):
        distribution.build_catalog({'unreviewed.zip': payload}, 1)


def test_future_version_does_not_depend_on_host_pins_or_grant_trust():
    old, _, _ = fixture()
    future, payload, _ = fixture('999.10.1', 'c' * 40)
    raw = encode(doc(old, future, sequence=2))
    result = catalog.verify_package(raw, future['package']['name'], payload, previous=encode(doc(old)))
    assert result == future
    assert not {'executable', 'publisher_verified', 'permissions'} & result.keys()


@pytest.mark.parametrize('field,value', [
    ('repository', 'TelaMechanica/ascent-picker-fork'), ('repository', 'telamechanica/ascent-picker'),
    ('widget', 'other'), ('widget', 'tracker'), ('sdk', '0.1'), ('package_schema', 'next'),
    ('version', '01.2.9'), ('version', '1.2.10'), ('version', '1.2.9-beta'),
    ('additional_permissions', ['receiver.write']), ('permissions', []),
    ('publisher_verified', True), ('executable', False), ('package.name', '../package.zip'),
    ('bundle.name', 'ascent-mapster-1.2.1-bundle.zip'), ('bundle.version', '1.2.10'),
    ('provider.name', 'other.zip'), ('provider.revision', 'a' * 7), ('provider.revision', 'b' * 40),
    ('provider.sha256', 'A' * 64), ('bundle.sha256', 'b' * 63), ('package.sha256', 'not a digest'),
])
def test_reject_identity_contract_and_permission_changes(field, value):
    release, _, _ = fixture()
    if '.' in field:
        section, key = field.split('.')
        release[section][key] = value
    else:
        release[field] = value
    with pytest.raises(PackageInvalid):
        catalog.validate_catalog(encode(doc(release)))


@pytest.mark.parametrize('sequence', [0, -1, True, 1.0, '1', 2**53])
def test_reject_invalid_sequence(sequence):
    with pytest.raises(PackageInvalid):
        catalog.validate_catalog(encode(doc(fixture()[0], sequence=sequence)))


def test_immutable_history_and_rollback():
    old, _, _ = fixture()
    current = encode(doc(old, sequence=10))
    new = fixture('1.3.0', 'd' * 40)[0]
    older = fixture('1.2.8', 'b' * 40)[0]
    conflict = {**old, 'package': {**old['package'], 'sha256': 'c' * 64}}
    reused = {**new, 'bundle': {**new['bundle'], 'sha256': 'e' * 64}}
    for invalid in (doc(old, sequence=9), doc(old, new, sequence=10), doc(old, old, sequence=11),
                    doc(new, sequence=11), doc(old, older, sequence=11), doc(conflict, sequence=11),
                    doc(old, reused, sequence=11)):
        with pytest.raises(PackageInvalid):
            catalog.validate_catalog(encode(invalid), previous=current)


def test_reject_bad_catalog_and_duplicate_json_key():
    raw = encode(doc(fixture()[0]))
    for invalid in (raw.replace(b'"sequence":1', b'"sequence":0,"sequence":1'),
                    raw.replace(b'ascent-control', b'ascent-picker'),
                    raw.replace(b'catalog.v1', b'catalog.v2'), b'{}', b'\xff',
                    b' ' * (catalog.MAX_CATALOG_BYTES + 1)):
        with pytest.raises(PackageInvalid):
            catalog.validate_catalog(invalid)


@pytest.mark.parametrize('member', ['provider', 'bundle', 'widget-package.json', 'extra.zip'])
def test_outer_digest_cannot_hide_substituted_component_or_manifest(member):
    release, original, files = fixture()
    key = release[member]['name'] if member in ('provider', 'bundle') else member
    files[key] = b'changed'
    changed = zipped(files)
    name = release['package']['name']
    with pytest.raises(PackageInvalid):
        catalog.verify_package(encode(doc(release)), name, changed)
    release['package']['sha256'] = digest(changed)
    with pytest.raises(PackageInvalid):
        catalog.verify_package(encode(doc(release)), name, changed)
    with pytest.raises(PackageInvalid):
        catalog.verify_package(encode(doc(release)), 'unlisted.zip', original)


def test_full_commit_is_checked_inside_provider_beyond_filename_prefix():
    release, archive, _ = fixture()
    release['provider']['revision'] = 'a' * 7 + 'b' * 33
    with pytest.raises(PackageInvalid, match='Provider source differs'):
        catalog.verify_package(encode(doc(release)), release['package']['name'], archive)


def test_receiver_component_version_is_verified_independently():
    release, _, files = fixture()
    name = release['bundle']['name']
    files[name] = zipped({'bundle.json': encode({'id': 'picker', 'version': '1.2.9', 'profiles': {},
                                                'schema': 'ascent.receiver_widget_bundle.v1'})})
    release['bundle']['sha256'] = digest(files[name])
    archive = zipped(files)
    release['package']['sha256'] = digest(archive)
    with pytest.raises(PackageInvalid, match='Bundle version differs'):
        catalog.verify_package(encode(doc(release)), release['package']['name'], archive)


def tracker_fixture(change='', version='0.2.0', *, archives=None):
    revision = 'c' * 40
    release, _, _ = fixture(version, revision, widget='tracker')
    release['provider']['name'] = 'ascent-tracker-home-view-ccccccc.zip'
    release['bundle'].update(name=f'ascent-tracker-{version}-bundle.zip', version=version)
    view = {n: b'fixture' for n in ('host/aat_flash.py', 'host/aat_flash_plan.py',
                                     'host/widget_server.py', 'host/widget_status.py',
                                     'widget/index.html', 'widget/tracker.css', 'widget/tracker.js')}
    station = dict(archives) if archives is not None else {
        'tracker-max-payload.tgz': b'runtime', 'settings.tgz': b'settings'}
    profile = {'source_commit': 'd' * 40, 'files': {k: digest(v) for k, v in station.items()}}
    view_doc = {'id': 'tracker', 'source_commit': revision, 'schema': 'ascent.tracker.bench-view.v1',
                'files': {k: digest(v) for k, v in view.items()}}
    doc = {'id': 'tracker', 'schema': 'ascent.receiver_widget_bundle.v1',
           'version': version, 'profiles': {'vrx.max.wf': profile}}
    if change == 'provider':
        view['host/widget_server.py'] = b'changed'
    if change == 'station':
        station['settings.tgz'] = b'changed'
    if change == 'firmware':
        station['flash.bin'] = b'extra'
        profile['files']['flash.bin'] = digest(b'extra')
    if change in ('dual', 'hf_source', 'hf_digest', 'hf_extra', 'third'):
        hf = dict(profile, files=profile['files'].copy())
        doc['profiles']['vrx.max.hf'] = hf
        if change == 'hf_source':
            hf['source_commit'] = 'e' * 40
        if change == 'hf_digest':
            hf['files']['settings.tgz'] = 'f' * 64
        if change == 'hf_extra':
            hf['alias'] = 'vrx.max.wf'
        if change == 'third':
            doc['profiles']['vrx.pro'] = profile
    if change == 'hf_only':
        doc['profiles'] = {'vrx.max.hf': profile}
    if change == 'alias':
        doc['profiles']['HF'] = profile
    if change == 'unknown':
        profile['source_commit'] = 'partial'
    if change == 'missing':
        del station['tracker-max-payload.tgz']
    if change == 'version':
        doc['version'] = '0.2.1'
    if change == 'source':
        view_doc['source_commit'] = 'd' * 40
    view['tracker-bundle.json'] = encode(view_doc)
    station['bundle.json'] = encode(doc)
    members = {'widget-package.json': json.dumps({'id': 'tracker', 'version': version,
                                                   'schema': catalog.PACKAGE_SCHEMA}, sort_keys=True).encode()}
    for key, files in [('provider', view), ('bundle', station)]:
        payload = zipped(files)
        release[key]['sha256'] = digest(payload)
        members[release[key]['name']] = payload
    data = zipped(members)
    release['package']['sha256'] = digest(data)
    return release, data


def test_tracker_home_and_station_have_one_release():
    release, data = tracker_fixture()
    assert catalog.verify_package(encode(doc(release)), release['package']['name'], data) == release


@pytest.mark.parametrize('change', ['provider', 'station', 'firmware', 'unknown',
                                    'hf_only', 'alias', 'third', 'hf_source', 'hf_digest', 'hf_extra',
                                    'missing', 'version', 'source'])
def test_tracker_rejects_bad_inner_contents_even_with_matching_outer_digests(change):
    release, data = tracker_fixture(change)
    with pytest.raises(PackageInvalid):
        catalog.verify_package(encode(doc(release)), release['package']['name'], data)


@pytest.mark.parametrize('change', ['', 'dual'])
def test_tracker_staging_requires_an_explicit_declared_profile(change, monkeypatch):
    from pathlib import PurePosixPath
    from ascent_core import tracker_payload as payload

    # Use real staging, including link validation and settings checksums, with a synthetic grid.
    links = {k: v for k, v in payload._LINKS.items() if k.startswith('python/')}
    files = {name: (b'fixture', 0o700) for name in (
        'S99ztracker', 'tracker-ingress', 'uart-session', 'python/bin/python3.11',
        'deps/library.py', 'host/receiver_ingress.py', 'host/bridge.py', 'data/egm96_15.gtx')}
    for name, target in links.items():
        files[str(PurePosixPath(name).parent / target)] = b'library', 0o600
    monkeypatch.setattr(payload, '_GRID', digest(b'fixture'))
    settings = {'host/station_supervisor.py': (b'supervisor', 0o600),
                'receiver/S99ztracker-settings': (b'start', 0o700),
                'source.commit': (b'd' * 40 + b'\n', 0o600)}
    sums = ''.join(f'{digest(blob)}  {name}\n' for name, (blob, _) in sorted(settings.items()))
    settings['SHA256SUMS'] = sums.encode(), 0o600
    archives = {'tracker-max-payload.tgz': payload._encode(files, links),
                'settings.tgz': payload._encode(settings, {})}
    release, data = tracker_fixture(change, version='0.2.1', archives=archives)
    args = encode(doc(release)), release['package']['name'], data
    with pytest.raises(TypeError):
        payload.prepare(*args)
    for invalid in (None, '', 'max', 'HF', 'vrx.max.HF', 'vrx.pro', ['vrx.max.wf']):
        with pytest.raises(PackageInvalid):
            payload.prepare(*args, profile=invalid)
    wf = payload.prepare(*args, profile='vrx.max.wf')
    assert wf.profile == 'vrx.max.wf' and isinstance(wf.profiles, frozenset)
    if change == 'dual':
        hf = payload.prepare(*args, profile='vrx.max.hf')
        assert hf.profile == 'vrx.max.hf'
        assert wf.profiles == hf.profiles == {'vrx.max.wf', 'vrx.max.hf'}
        assert hf.application == wf.application and hf.archive == wf.archive
        assert hf.inventory == wf.inventory and hf.release == wf.release
    else:
        assert wf.profiles == {'vrx.max.wf'}
        with pytest.raises(PackageInvalid):
            payload.prepare(*args, profile='vrx.max.hf')


def test_verify_catalog_cli_does_not_install_or_run_code(tmp_path, monkeypatch, capsys):
    release, data = tracker_fixture()
    package = tmp_path / release['package']['name']
    package.write_bytes(data)
    path = tmp_path / 'catalog.json'
    path.write_bytes(encode(doc(release)))
    args = ['check_widget_distribution.py', '--verify-catalog', str(path), str(package)]
    monkeypatch.setattr(distribution.sys, 'argv', args)
    distribution.main()
    assert json.loads(capsys.readouterr().out) == {
        'widget': 'tracker', 'version': '0.2.0', 'sha256': digest(data), 'scope': 'integrity-only'}
    assert set(tmp_path.iterdir()) == {package, path}
    package.write_bytes(data + b'corruption')
    with pytest.raises(SystemExit) as error:
        distribution.main()
    assert error.value.code == 2
    assert not capsys.readouterr().out
    package.write_bytes(data)
    prior = tmp_path / 'previous.json'
    prior.write_bytes(encode(doc(release, sequence=2)))
    monkeypatch.setattr(distribution.sys, 'argv', args + ['--previous', str(prior)])
    with pytest.raises(SystemExit) as error:
        distribution.main()
    assert error.value.code == 2
    assert not capsys.readouterr().out


def test_openssh_signed_catalog_and_independent_upgrade(tmp_path, monkeypatch, capsys):
    import shutil
    import subprocess
    import sys
    from ascent_core.widget_catalog_signature import authenticate

    verifier = shutil.which('ssh-keygen')
    if not verifier:
        pytest.skip('OpenSSH verifier unavailable')
    key = tmp_path / 'fixture'
    public = tmp_path / 'fixture.pub'
    subprocess.run([verifier, '-q', '-t', 'ed25519', '-C', 'fixture', '-N', '', '-f', str(key)], check=True)
    fingerprint = subprocess.check_output([verifier, '-lf', str(public)]).decode().split()[1]
    pub = public.read_bytes()

    def sign(data, namespace='ascent.widget.release-catalog.v1'):
        return subprocess.run([verifier, '-Y', 'sign', '-q', '-f', str(key), '-n', namespace],
                              input=data, capture_output=True, check=True).stdout

    old, _, _ = fixture('1.2.8', 'b' * 40)
    prior = encode(doc(old))
    new, package, _ = fixture('1.2.21')
    data = encode(doc(old, new, sequence=2))
    signature = sign(data)
    args = dict(fingerprint=fingerprint, keygen=verifier)
    assert authenticate(data, signature, pub, previous=prior, **args)['sequence'] == 2
    for payload, detached, publisher in (
        (data + b' ', signature, pub), (data, signature + signature, pub),
        (data, sign(data, 'other'), pub), (data, signature, pub + pub),
        (data, b'', pub), (data, signature, b'ssh-ed25519 ' + b'A' * 68),
    ):
        with pytest.raises(PackageInvalid):
            authenticate(payload, detached, publisher, **args)
    with pytest.raises(PackageInvalid):
        authenticate(data, signature, pub, fingerprint='unapproved', keygen=verifier)
    with pytest.raises(PackageInvalid):
        authenticate(prior, sign(prior), pub, previous=data, **args)
    catalog_path, sig_path = tmp_path / 'catalog.json', tmp_path / 'catalog.sig'
    candidate = tmp_path / new['package']['name']
    candidate.write_bytes(package)
    catalog_path.write_bytes(data)
    sig_path.write_bytes(signature)
    monkeypatch.setattr(sys, 'argv', ['distribution', '--verify-catalog', str(catalog_path), str(candidate),
                                     '--authenticate', str(public), fingerprint, str(sig_path)])
    distribution.main()
    result = json.loads(capsys.readouterr().out)
    assert result['scope'] == 'publisher-authenticated' and result['publisher'] == fingerprint
    assert result['version'] == '1.2.21'
    catalog_path.write_bytes(data + b' ')
    with pytest.raises(SystemExit):
        distribution.main()


def test_tracker_import_keeps_one_verified_zip_and_rechecks_both_halves(tmp_path, monkeypatch):
    from ascent_core import tracker_bench as bench, tracker_station as station
    release, data = tracker_fixture()
    raw = encode(doc(release))
    name = release['package']['name']
    provider = release['provider']['name']
    monkeypatch.setattr(bench, 'station_catalog', lambda: raw)
    monkeypatch.setattr(bench, 'STATUS_DESKTOP_BUNDLE', provider)
    monkeypatch.setitem(bench.BUNDLES, name, (release['version'], digest(data)))
    monkeypatch.setitem(bench.BUNDLES, provider, ('fixture', release['provider']['sha256']))
    library = tmp_path/'library'
    roots = {'downloads': tmp_path}
    (tmp_path/name).write_bytes(data)
    [item] = bench.discover(roots, {})
    assert item['version'] == '0.2.0' and item['kind'] == 'unified'
    assert bench.import_candidate(roots, library, 'downloads', name, {}, expected_sha256=item['sha256'])
    assert list(library.iterdir()) == [library/name]
    assert station._desktop(library) and station._imported(library) == data
    assert digest(bench._station_home(data)) == release['provider']['sha256']
    (library/name).write_bytes(data + b'changed')
    assert not station._desktop(library) and station._imported(library) is None
    rejected = []
    assert bench.discover({'library': library}, {}, rejected=rejected) == []
    assert rejected[0]['reason'] == 'package_verification_failed'
    monkeypatch.setitem(bench.BUNDLES, provider, ('fixture', '0' * 64))
    with pytest.raises(PackageInvalid):
        bench._station_home(data)


def test_packaged_tracker_catalog_matches_reviewed_home_and_package():
    from ascent_core import tracker_bench as bench
    records = catalog.validate_catalog(bench.station_catalog())['releases']
    rows = {row['version']: row for row in records if row['widget'] == 'tracker'}
    assert rows.keys() == bench.STATION_PACKAGES.keys()
    for version, name in bench.STATION_PACKAGES.items():
        row = rows[version]
        assert row['package']['name'] == name
        assert bench.BUNDLES[name] == (version, row['package']['sha256'])
        assert row['provider'] == rows[bench.STATION_VERSION]['provider']
    release = rows[bench.STATION_VERSION]
    assert release['package']['name'] == bench.STATION_PACKAGE
    assert bench.BUNDLES[bench.STATION_PACKAGE] == (release['version'], release['package']['sha256'])
    assert release['provider']['name'] == bench.STATUS_DESKTOP_BUNDLE
    assert release['provider']['sha256'] == bench.BUNDLES[bench.STATUS_DESKTOP_BUNDLE][1]
    assert bench._reviewed_limit(bench.STATION_PACKAGE) == catalog.MAX_TRACKER_BYTES
    assert bench._reviewed_limit(bench.MAX_BUNDLE) == catalog.MAX_PACKAGE_BYTES


def test_reused_receiver_component_is_byte_identical_across_zip_timestamps(monkeypatch):
    import time
    monkeypatch.setattr(time, 'time', lambda: 1700000000)
    old, _, _ = fixture('1.2.8', 'b' * 40)
    monkeypatch.setattr(time, 'time', lambda: 1700000006)
    new, _, _ = fixture('1.2.21')
    assert old['bundle'] == new['bundle']
    assert old['provider'] != new['provider']


def test_official_catalog_includes_all_current_canonical_widget_packages():
    from ascent_core import tracker_bench as bench
    doc = catalog.validate_catalog(bench.station_catalog())
    assert doc['sequence'] >= 2
    rows = {row['package']['name']: row for row in doc['releases']}
    assert set(rows) >= set(distribution.PACKAGES) | {bench.STATION_PACKAGE}
    assert {row['widget'] for row in rows.values()} == set(catalog.WIDGETS)
    for name in distribution.PACKAGES:
        widget, version, view, desktop, receiver = bench.UNIFIED_WIDGET_SPECS[name]
        row = rows[name]
        assert (row['widget'], row['version']) == (widget, version)
        assert row['provider'] == dict(name=desktop, revision=view.revision, sha256=view.digest)
        owner, component, digest = bench.RECEIVER_BUNDLES[receiver]
        assert owner == widget and row['bundle'] == dict(name=receiver, version=component, sha256=digest)


@pytest.mark.parametrize('name, action, rid, expected', [
    ('picker','install','picker-max-1.2.9',True),
    ('picker','unload','picker-max-1.2.1',True),
    ('picker','install','picker-max-1.2.1',False),
    ('tracker','rollback','tracker-max-wf-station',False),
    ('tracker','recover','tracker-max-wf-station',True),
    ('tracker','install','tracker-max-wf-0.2.0',True),
    ('mapster','unload','mapster-max-1.2.3',True),
    ('mapster','install','mapster-max-1.2.4',True),
    ('mapster','update','mapster-max-1.2.4',True),
    ('mapster','install','mapster-max-1.2.5',True),
    ('mapster','install','mapster-max-1.2.6',True),
    ('mapster','install','mapster-max-1.2.9',True),
    ('mapster','install','mapster-max-1.2.10',True),
    ('mapster','install','mapster-max-1.2.11',False),
    ('netrunner','update','netrunner-max-2.10.2@2.10.12',True),
    ('netrunner','recover','netrunner-max-2.10.2@clear',True),
    ('netrunner','install','netrunner-max-2.10.2@clear',False),
    ('netrunner','recover','netrunner-max-2.10.2@0123456789abcdef',True),
    ('netrunner','recover','netrunner-max-2.10.2@012345',False),
    ('netrunner','install','netrunner-max-2.10.2@0123456789abcdef',False),
    ('netrunner','update','netrunner-max-2.10.2@2.10.13',True),
    ('netrunner','update','netrunner-max-2.10.2@2.10.14',True),
    ('netrunner','update','netrunner-max-2.10.2@2.10.15',True),
    ('netrunner','update','netrunner-max-2.10.2@2.10.16',True),
    ('netrunner','update','netrunner-max-2.10.2@2.10.17',True),
    ('netrunner','update','netrunner-max-2.10.2@2.10.18',True),
    ('netrunner','update','netrunner-max-2.10.2@2.10.20',True),
    ('netrunner','update','netrunner-max-2.10.2@2.10.21',False),
])
def test_request_catalog_respects_release_adapter_and_legacy_limits(name, action, rid, expected):
    from ascent_core import tracker_bench as bench
    assert bench.manager_release_supported(name, action, rid) is expected


def test_admission_requires_exact_trusted_provider_and_catalog_membership(monkeypatch):
    from ascent_core import tracker_bench as bench
    loaded = catalog.validate_catalog(bench.station_catalog())
    original = next(row for row in loaded['releases'] if row['package']['name'] == 'ascent-picker-1.2.9.zip')
    monkeypatch.setattr(bench, 'station_catalog', lambda: encode(loaded))
    assert bench.manager_release_supported('picker', 'install', 'picker-max-1.2.9')
    digest = original['provider']['sha256']
    original['provider']['sha256'] = 'e' * 64
    assert not bench.manager_release_supported('picker', 'install', 'picker-max-1.2.9')
    original['provider']['sha256'] = digest
    loaded['releases'].remove(original)
    assert not bench.manager_release_supported('picker', 'install', 'picker-max-1.2.9')
    assert bench.manager_release_supported('mapster', 'install', 'mapster-max-1.2.3')


def _pin_tracker_fixture(monkeypatch, change=''):
    release, data = tracker_fixture(change)
    bench = distribution.tracker_bench
    name = release['package']['name']
    home = release['provider']['name']
    assert name == bench.STATION_PACKAGE
    monkeypatch.setattr(bench, 'STATUS_DESKTOP_BUNDLE', home)
    monkeypatch.setitem(bench.BUNDLES, name, (release['version'], digest(data)))
    monkeypatch.setitem(bench.BUNDLES, home, ('test', release['provider']['sha256']))
    monkeypatch.setattr(bench, 'station_catalog', lambda: pytest.fail('read the existing catalog'))
    return release, data


def test_tracker_catalog_generation_without_existing_catalog(tmp_path, monkeypatch, capsys):
    release, data = _pin_tracker_fixture(monkeypatch)
    package = tmp_path / release['package']['name']
    package.write_bytes(data)
    monkeypatch.setattr(distribution.sys, 'argv', [
        'check_widget_distribution.py', '--sequence', '1', '--catalog', str(package)])
    distribution.main()
    result = capsys.readouterr()
    assert 'Skipped tracker' not in result.err and 'Skipped picker' in result.err
    assert json.loads(result.out) == doc(release)
    assert list(tmp_path.iterdir()) == [package]


def test_tracker_catalog_checks_package_before_open_and_home_pin(monkeypatch):
    release, data = _pin_tracker_fixture(monkeypatch)
    name = release['package']['name']
    with pytest.raises(ValueError, match='reviewed Tracker'):
        distribution.build_catalog({name: b'not a zip'}, 1)
    monkeypatch.setitem(distribution.tracker_bench.BUNDLES, release['provider']['name'], ('test', '0'*64))
    with pytest.raises(ValueError, match='Tracker Home differs'):
        distribution.build_catalog({name: data}, 1)


@pytest.mark.parametrize('change', ['station', 'provider', 'firmware', 'missing', 'version'])
def test_tracker_catalog_verifies_nested_contents(monkeypatch, change):
    release, data = _pin_tracker_fixture(monkeypatch, change)
    with pytest.raises(PackageInvalid):
        distribution.build_catalog({release['package']['name']: data}, 1)


@pytest.fixture
def signed_store(tmp_path):
    from pathlib import Path
    import shutil
    import subprocess
    from ascent_core.widget_update_store import UpdateStore
    verifier = shutil.which('ssh-keygen')
    if not verifier:
        pytest.skip('OpenSSH verifier unavailable')
    key = tmp_path / 'fixture'
    public = tmp_path / 'fixture.pub'
    subprocess.run([verifier, '-q', '-t', 'ed25519', '-C', 'fixture', '-N', '', '-f', str(key)], check=True)
    fingerprint = subprocess.check_output([verifier, '-lf', str(public)]).decode().split()[1]
    def sign(raw):
        return subprocess.run([verifier, '-Y', 'sign', '-q', '-f', str(key),
                               '-n', 'ascent.widget.release-catalog.v1'], input=raw,
                              capture_output=True, check=True).stdout
    prior, first, _ = fixture('1.2.9', 'b' * 40)
    new, second, _ = fixture('1.2.21', 'c' * 40)
    baseline = encode(doc(prior))
    newer = encode(doc(prior, new, sequence=2))
    def open_store(floor=baseline, pin=fingerprint):
        return UpdateStore(tmp_path, baseline=floor, fingerprint=pin, keygen=Path(verifier).resolve())
    def inputs(raw=newer, item=new, data=second):
        return raw, sign(raw), public.read_bytes(), item['package']['name'], data
    return SimpleNamespace(open=open_store, baseline=baseline, newer=newer, prior=prior, new=new,
                           old=inputs(baseline, prior, first), upgrade=inputs(), inputs=inputs,
                           fingerprint=fingerprint, public=public)


def test_update_store_reopens_rechecks_and_preserves_previous(signed_store):
    s = signed_store
    store = s.open()
    assert store.retain(*s.old) == s.prior
    assert store.retain(*s.upgrade) == s.new
    assert s.open().retain(*s.upgrade) == s.new
    assert s.open().packages() == [s.prior, s.new]
    for _, _, _, name, data in (s.old, s.upgrade):
        assert s.open().snapshot(name, digest(data)) == (s.newer, data)
    with pytest.raises(PackageInvalid):
        s.open().snapshot(s.old[3], digest(s.upgrade[4]))
    with pytest.raises(PackageInvalid):
        s.open(pin='changed').packages()
    with pytest.raises(PackageInvalid):
        s.open().retain(*s.old)
    with pytest.raises(PackageInvalid):
        s.open().retain(*s.inputs(s.newer + b' '))
    with pytest.raises(PackageInvalid):
        s.open().retain(*s.inputs(encode(doc(s.prior, sequence=3)), s.prior, s.old[4]))
    assert s.open().packages() == [s.prior, s.new]


def test_store_never_advertises_absent_packages_or_grants_bad_signatures(signed_store):
    s = signed_store
    store = s.open()
    data, sig, pub, name, package = s.upgrade
    for invalid in ((data, s.old[1], pub, name, package), (data, sig, pub, name, b'changed')):
        with pytest.raises(PackageInvalid):
            store.retain(*invalid)
    assert not store.path.exists()
    store.retain(*s.upgrade)
    assert store.packages() == [s.new]
    with pytest.raises(PackageInvalid):
        store.snapshot(s.old[3], digest(s.old[4]))


def test_update_store_interruption_before_catalog_commit(signed_store):
    import sqlite3
    s = signed_store
    store = s.open()
    store.retain(*s.old)
    with sqlite3.connect(store.path) as db:
        db.execute("""CREATE TRIGGER interrupt BEFORE INSERT ON accepted
                      BEGIN SELECT RAISE(ABORT, 'interrupted'); END""")
    with pytest.raises(PackageInvalid):
        store.retain(*s.upgrade)
    assert s.open().packages() == [s.prior]
    assert s.open().snapshot(s.old[3], digest(s.old[4])) == (s.baseline, s.old[4])
    with sqlite3.connect(store.path) as db:
        db.execute('DROP TRIGGER interrupt')
    assert store.retain(*s.upgrade) == s.new


@pytest.mark.parametrize('statement', [
    "UPDATE accepted SET signature=x'01'", "UPDATE accepted SET catalog=x'00'",
    "UPDATE packages SET data=x'01'", "DELETE FROM accepted",
])
def test_update_store_rejects_corruption_on_read(signed_store, statement):
    import sqlite3
    s = signed_store
    store = s.open()
    store.retain(*s.upgrade)
    with sqlite3.connect(store.path) as db:
        db.execute(statement)
    with pytest.raises(PackageInvalid):
        s.open().snapshot(s.upgrade[3], digest(s.upgrade[4]))


def test_update_store_honors_new_host_floor(signed_store):
    s = signed_store
    s.open().retain(*s.old)
    advanced = s.open(floor=s.newer)
    assert advanced.snapshot(s.old[3], digest(s.old[4])) == (s.newer, s.old[4])
    with pytest.raises(PackageInvalid):
        advanced.retain(*s.old)
    assert advanced.retain(*s.upgrade) == s.new


def test_update_store_cli_requires_authentication(signed_store, tmp_path, monkeypatch, capsys):
    s = signed_store
    raw, signature, _, name, data = s.upgrade
    path, package, sig = tmp_path / 'catalog', tmp_path / name, tmp_path / 'signature'
    path.write_bytes(raw)
    package.write_bytes(data)
    sig.write_bytes(signature)
    args = ['distribution', '--verify-catalog', str(path), str(package), '--retain', str(tmp_path)]
    monkeypatch.setattr(distribution.sys, 'argv', args)
    with pytest.raises(SystemExit):
        distribution.main()
    assert not s.open().path.exists()
    args.extend(['--authenticate', str(s.public), s.fingerprint, str(sig)])
    with pytest.raises(SystemExit):
        distribution.main()  # The synthetic history cannot replace the bundled one.
    monkeypatch.setattr(distribution.tracker_bench, 'station_catalog', lambda: s.baseline)
    distribution.main()
    assert json.loads(capsys.readouterr().out)['scope'] == 'retained-only'
    assert s.open().snapshot(name, digest(data)) == (raw, data)


def test_restore_retained_rechecks_adapter_and_preserves_conflicts(signed_store, tmp_path, monkeypatch, capsys):
    s = signed_store
    store = s.open()
    store.retain(*s.upgrade)
    bench = distribution.tracker_bench
    monkeypatch.setattr(bench, 'station_catalog', lambda: s.baseline)
    library = tmp_path / 'library'
    name = s.new['package']['name']
    argv = ['distribution', '--restore-retained', str(tmp_path), s.fingerprint, name,
            digest(s.upgrade[4]), '--output-directory', str(library)]
    monkeypatch.setattr(distribution.sys, 'argv', argv)
    with pytest.raises(SystemExit):
        distribution.main()
    assert not library.exists()
    provider, bundle = s.new['provider'], s.new['bundle']
    review = SimpleNamespace(digest=provider['sha256'])
    monkeypatch.setitem(bench.UNIFIED_WIDGET_SPECS, name,
                        ('picker', s.new['version'], review, provider['name'], bundle['name']))
    monkeypatch.setattr(bench, 'UNIFIED_WIDGETS', set(bench.UNIFIED_WIDGETS) | {name})
    monkeypatch.setitem(bench.RECEIVER_BUNDLES, bundle['name'], ('picker', bundle['version'], bundle['sha256']))
    library.mkdir()
    conflict = library / provider['name']
    conflict.write_bytes(b'unrelated')
    with pytest.raises(SystemExit):
        distribution.main()
    assert list(library.iterdir()) == [conflict] and conflict.read_bytes() == b'unrelated'
    conflict.unlink()
    for changed in (True, False):
        distribution.main()
        assert json.loads(capsys.readouterr().out)['changed'] is changed
    assert (library/name).read_bytes() == s.upgrade[4]
    assert digest(conflict.read_bytes()) == provider['sha256']
    assert digest((library/bundle['name']).read_bytes()) == bundle['sha256']


def test_store_independent_writers_cannot_fork_one_sequence(signed_store):
    from concurrent.futures import ThreadPoolExecutor
    s = signed_store
    s.open().retain(*s.old)
    other, data, _ = fixture('1.2.21', 'd' * 40)
    alternative = s.inputs(encode(doc(s.prior, other, sequence=2)), other, data)
    def attempt(args):
        try:
            return s.open().retain(*args)
        except PackageInvalid:
            return None
    with ThreadPoolExecutor(max_workers=2) as workers:
        winners = list(filter(None, workers.map(attempt, [s.upgrade, alternative])))
    assert len(winners) == 1
    assert s.open().packages() == [s.prior, winners[0]]


def test_signed_mapster_snapshot_requires_approval_and_complete_import(signed_store, tmp_path, monkeypatch):
    from ascent_core import mapster_lifecycle as life, mapster_status, reviewed_views as views
    from ascent_core import tracker_bench as bench, widget_update_store as updates

    # Exercise the actual signature verifier, startup policy, import, desktop
    # selection and host dispatch. No synthetic provider code is executed.
    for module, names in ((life, ['_EXTRA_PROVIDERS']), (views, ['REVIEWS', 'MAPSTER_PROVIDERS']),
                          (bench, ['UNIFIED_WIDGETS', 'UNIFIED_WIDGET_SPECS', '_active_catalog'])):
        for key in names:
            monkeypatch.setattr(module, key, getattr(module, key))
    base = bench.station_catalog()
    raw = json.loads(base)
    version = '1.2.11'
    revision = 'd' * 40
    row = next(r for r in raw['releases'] if r['widget'] == 'mapster' and r['version'] == '1.2.4')
    name = f'ascent-mapster-{version}.zip'
    desktop = 'ascent-mapster-bench-' + revision[:7] + '.zip'
    files = {key: b'fixture' for key in (*views.SETTINGS_MAPSTER.files, 'host/requirements.txt',
             'docs/mapster-widget.md', 'receiver/install-max.sh', 'receiver/S99zascent',
             'receiver/ascent-start.sh')}
    files['mapster-bundle.json'] = encode(dict(
        id='mapster', source_commit=revision, schema='ascent.mapster.bench-bundle.v1',
        files={key: digest(data) for key, data in files.items()}))
    provider = zipped(files)
    receiver = zipped({'receiver-package.json': encode(dict(
        id='mapster', schema='ascent.mapster.receiver-qualification.v1',
        receiver_profile='max', engine_version=life.VERSION, files={}))})
    bundle = life.MAPSTER_MAX_RECEIVER_ARCHIVE
    package = zipped({desktop: provider, bundle: receiver, 'widget-package.json': json.dumps(
        dict(id='mapster', schema=catalog.PACKAGE_SCHEMA, version=version), sort_keys=True).encode()})
    # Model a host whose immutable engine is the disposable receiver fixture.
    for item in raw['releases']:
        if item['bundle']['name'] == bundle:
            item['bundle']['sha256'] = digest(receiver)
    monkeypatch.setattr(life, '_RECEIVER', digest(receiver))
    monkeypatch.setitem(bench.RECEIVER_BUNDLES, bundle, ('mapster', life.VERSION, digest(receiver)))
    base = encode(raw)
    monkeypatch.setattr(bench, 'station_catalog', lambda: base)
    entry = dict(row, version=version, provider=dict(name=desktop, revision=revision, sha256=digest(provider)),
                 package=dict(name=name, sha256=digest(package)))
    raw['sequence'] += 1
    raw['releases'].append(entry)
    store = signed_store.open(base)
    store.retain(*signed_store.inputs(encode(raw), entry, package))
    release = 'mapster-max-' + version
    assert not bench.manager_release_supported('mapster', 'update', release)
    with pytest.raises(PackageInvalid):
        updates.activate_mapster_updates(store, {name: '0' * 64})
    assert desktop not in views.REVIEWS
    approvals = {name: digest(package)}
    (tmp_path / 'reviewed-mapster-v1.json').write_bytes(encode(
        dict(fingerprint=signed_store.fingerprint, packages=approvals)))
    updates.configure_mapster_updates(tmp_path)
    assert bench.manager_release_supported('mapster', 'update', release)
    assert not bench.manager_release_supported('mapster', 'update', 'mapster-max-1.2.12')
    library = tmp_path / 'library'
    bench.import_retained(store, library, name, digest(package), {})
    assert mapster_status.mapster_pair(library) == (provider, receiver)
    data, review, _ = views.read_view(library, desktop)
    assert data == provider and review.revision == revision
    assert life.provider_version(data) == version
    receiver_info = dict(device_name='Ascent_VRX_Max_WF', firmware='Ascent_VRX_Max_19_2_17',
                         device_id='fixture')
    inventory = dict(ok=True, files_present=True, installed_version='1.2.4', runtime_verified=True,
                     lifecycle_release=release, unload_available=True)
    report = dict(receiver=receiver_info, receiver_session=dict(receiver_id='fixture', boot_id='fixture'),
                  mapster_inventory=inventory)
    def operations(packages):
        return bench.receiver_lifecycle(report, packages)['widgets']['mapster']['operations']

    assert operations([])['update']['offers'] == [dict(release_id=release, receiver_payload_version=version)]
    inventory['installed_version'] = version
    assert not operations([])['rollback']['available']
    retained = [dict(id='mapster', source='library', kind='unified', version='1.2.4')]
    assert operations(retained)['rollback']['offers'] == [
        dict(release_id='mapster-max-1.2.4', receiver_payload_version='1.2.4')]
    (library / name).unlink()
    with pytest.raises((OSError, ValueError)):
        views.read_view(library, desktop)


@pytest.mark.parametrize('change', ['', 'dual'])
def test_signed_tracker_requires_distinct_station_and_identical_home(signed_store, monkeypatch, tmp_path, change):
    from ascent_core import tracker_bench as bench, tracker_payload, tracker_station as station
    from ascent_core import widget_update_store as updates
    prior, previous = tracker_fixture()
    new, data = tracker_fixture(change, version='0.2.1')
    base = encode(doc(prior))
    raw = encode(doc(prior, new, sequence=2))
    name = new['package']['name']
    home = new['provider']['name']
    approved = {name: digest(data)}
    store = signed_store.open(base)
    store.retain(*signed_store.inputs(raw, new, data))
    monkeypatch.setattr(bench, 'station_catalog', lambda: base)
    monkeypatch.setattr(bench, '_active_catalog', None)
    monkeypatch.setattr(bench, 'STATION_PACKAGES', dict(bench.STATION_PACKAGES))
    monkeypatch.setattr(bench, 'HOME_PROVIDERS', bench.HOME_PROVIDERS)
    monkeypatch.setattr(bench, 'STATUS_DESKTOP_BUNDLE', home)
    monkeypatch.setattr(bench, 'BUNDLES', {**bench.BUNDLES, home: ('test', '0' * 64)})
    # This fixture starts with the original WF-only catalog.
    bench.STATION_PACKAGES.pop(bench.DUAL_VERSION)
    bench.BUNDLES.pop(bench.DUAL_PACKAGE)
    monkeypatch.setattr(station, 'EXTRA_INVENTORIES', {})
    monkeypatch.setattr(station, 'EXTRA_PROFILES', {})
    # Only the archive expansion boundary is simulated here.
    inventory = SimpleNamespace(current=station.PACKAGED.current, tree='new')
    profiles = {'vrx.max.wf', 'vrx.max.hf'} if change == 'dual' else {'vrx.max.wf'}
    package = SimpleNamespace(inventory=inventory, profiles=frozenset(profiles))
    monkeypatch.setattr(tracker_payload, 'prepare', lambda *a, **k: package)
    with pytest.raises(PackageInvalid, match='Home adapter'):
        updates._activate_tracker(store, approved)
    bench.BUNDLES[home] = ('test', new['provider']['sha256'])
    with pytest.raises(PackageInvalid, match='Ambiguous'):
        updates._activate_tracker(store, approved)
    inventory.current, inventory.tree = 'distinct', station.PACKAGED.tree
    with pytest.raises(PackageInvalid, match='Ambiguous'):
        updates._activate_tracker(store, approved)
    assert not station.EXTRA_INVENTORIES and not station.EXTRA_PROFILES and name not in bench.BUNDLES
    assert not bench.manager_release_supported('tracker', 'update', 'tracker-max-wf-0.2.1')
    inventory.tree = 'new'
    old_name = prior['package']['name']
    store.retain(*signed_store.inputs(raw, prior, previous))
    with pytest.raises(PackageInvalid):
        updates._activate_tracker(store, {**approved, old_name: '0' * 64})
    assert not station.EXTRA_INVENTORIES and name not in bench.BUNDLES
    # The local policy kept the old release for rollback. The newer desktop
    # already bundles its adapter. Either policy order must still load the update.
    retained = {old_name: digest(previous)}
    policy = {**approved, **retained} if change else {**retained, **approved}
    if change == 'dual':
        # A fresh restore process must load the same independent approvals as the host.
        library = tmp_path / 'restored'
        monkeypatch.setattr(distribution.sys, 'argv', [
            'distribution', '--restore-retained', str(tmp_path), signed_store.fingerprint,
            name, digest(data), '--output-directory', str(library)])
        with pytest.raises(SystemExit):
            distribution.main()
        assert not library.exists()
        (tmp_path / 'reviewed-tracker-v1.json').write_bytes(encode(dict(
            fingerprint=signed_store.fingerprint, packages=policy)))
        distribution.main()
        assert (library / name).read_bytes() == data
    else:
        updates._activate_tracker(store, policy)
    assert bench.HOME_PROVIDERS.count(old_name) == 1
    assert station.EXTRA_PROFILES['0.2.1'] == package.profiles
    assert station.package_supported('0.2.1', 'vrx.max.wf', 'Ascent_VRX_Max_19_2_17')
    assert station.package_supported('0.2.1', 'vrx.max.hf', 'Ascent_VRX_Max_19_2_17') == (change == 'dual')
    assert not station.package_supported('0.2.0', 'vrx.max.hf', 'Ascent_VRX_Max_19_2_17')
    assert bench.manager_release_supported('tracker', 'update', 'tracker-max-wf-0.2.1')
    assert not bench.manager_release_supported('tracker', 'update', 'tracker-max-wf-0.2.2')
    (tmp_path / name).write_bytes(data)
    assert station._desktop(tmp_path)
    (tmp_path / name).write_bytes(data + b'changed')
    assert not station._desktop(tmp_path)


def test_later_picker_can_retain_only_a_complete_unchanged_support_kit(monkeypatch):
    from ascent_core import picker_unload
    row, _, provider = fixture('1.2.21')
    # The current kit carries both transition pairs plus the 1.2.10 rollback kit.
    two_step = ('classic-widget-stage-1.2.11.zip', 'classic-widget-startup-1.2.11.zip',
                'classic-widget-startup-1.2.10.zip')
    names = list(picker_unload.CLASSIC_ARCHIVES) + list(picker_unload.OSD_ARCHIVES) + list(two_step)
    original = {name: name.encode() for name in names}
    monkeypatch.setattr(picker_unload, 'OSD_ARCHIVES',
                        {k: digest(original[k]) for k in picker_unload.OSD_ARCHIVES})
    monkeypatch.setattr(picker_unload, 'CLASSIC_ARCHIVES',
                        {k: digest(original[k]) for k in picker_unload.CLASSIC_ARCHIVES})
    monkeypatch.setattr(picker_unload, 'LEGACY_ARCHIVES',
                        {**picker_unload.LEGACY_ARCHIVES, **{k: digest(original[k]) for k in two_step}})

    def check(kit):
        payload = zipped({**provider, **kit})
        row['package']['sha256'] = digest(payload)
        return catalog.verify_package(encode(doc(row)), row['package']['name'], payload)

    assert check(original) == row
    assert check({}) == row  # Signed updates without a kit still work.
    for name in original:
        with pytest.raises(PackageInvalid, match='inventory differs'):
            check({k: v for k, v in original.items() if k != name})
        with pytest.raises(PackageInvalid, match='member differs'):
            check({**original, name: b'changed'})
    with pytest.raises(PackageInvalid, match='inventory differs'):
        check({**original, 'additional.zip': b'unknown'})


@pytest.mark.parametrize('widget,old,new', [('mapster', '1.2.10', '1.2.11'), ('picker', '1.2.20', '1.2.21')])
def test_signed_kit_cannot_cross_widgets_or_replace_previous_generation(widget, old, new):
    previous = catalog.support_archives(f'ascent-{widget}-{old}.zip')
    name = f'ascent-{widget}-{new}.zip'
    assert previous and catalog.support_archives(name, bundled=True) == previous
    assert catalog.support_archives(name) == {}
    assert catalog.support_archives(f'ascent-{widget}-1.2.4.zip', bundled=True) == {}
    assert catalog.support_archives(f'ascent-tracker-{new}.zip', bundled=True) == {}


def test_signed_support_source_is_scoped_and_preserves_original(tmp_path, monkeypatch):
    from ascent_core import tracker_bench as bench
    base = 'ascent-picker-1.2.14.zip'
    earlier = 'ascent-picker-1.2.15.zip'
    latest = 'ascent-picker-1.2.18.zip'
    other = 'ascent-mapster-1.2.14.zip'
    preview = 'ascent-picker-1.2.21.zip'
    monkeypatch.setattr(bench, '_active_catalog', b'fixture')
    monkeypatch.setattr(bench, '_signed_kits', frozenset({earlier, latest, other}))
    for name in (earlier, latest, other, preview):
        widget, version = name[7:-4].split('-')
        monkeypatch.setitem(bench.UNIFIED_WIDGET_SPECS, name, (widget, version))
        (tmp_path / name).touch()
    assert bench.support_source(tmp_path, base) == latest
    (tmp_path / latest).unlink()
    assert bench.support_source(tmp_path, base) == earlier
    (tmp_path / base).write_bytes(b'broken')
    assert bench.support_source(tmp_path, base) == base
    (tmp_path / base).unlink()
    monkeypatch.setattr(bench, '_active_catalog', None)
    assert bench.support_source(tmp_path, base) == base


@pytest.mark.parametrize('widget', ['picker', 'tracker'])
def test_host_catches_up_to_signed_package_without_registering_twice(widget, signed_store, monkeypatch):
    from ascent_core import tracker_bench as bench, widget_update_store as updates
    from ascent_core import tracker_station as station, reviewed_views as views
    if widget == 'tracker':
        row, data = tracker_fixture()
    else:
        row, data, _ = fixture('1.2.9')
    base = encode(doc(row))
    name = row['package']['name']
    store = signed_store.open(base)
    store.retain(*signed_store.inputs(base, row, data))
    monkeypatch.setattr(bench, 'station_catalog', lambda: base)
    monkeypatch.setattr(bench, '_active_catalog', None)

    def apply(policy):
        if widget == 'tracker':
            updates._activate_tracker(store, policy)
        else:
            updates._activate(store, policy, widget)

    original = bench.UNIFIED_WIDGET_SPECS, bench.BUNDLES, views.REVIEWS, station.EXTRA_INVENTORIES
    with pytest.raises(PackageInvalid):
        apply({name: '0' * 64})
    with pytest.raises(PackageInvalid):
        updates._activate(store, {name: digest(data)}, 'mapster')
    apply({name: digest(data)})
    assert all(a is b for a, b in zip(original, (
        bench.UNIFIED_WIDGET_SPECS, bench.BUNDLES, views.REVIEWS, station.EXTRA_INVENTORIES)))
    assert bench._active_catalog is None
    assert store.snapshot(name, digest(data)) == (base, data)


@pytest.mark.parametrize('variant', ['hf', 'wf'])
@pytest.mark.parametrize('build', [14, 17])
def test_reviewed_dual_station_is_available_without_local_publisher(variant, build):
    from ascent_core import tracker_bench as bench, tracker_station as station
    profile = 'vrx.max.' + variant
    firmware = f'Ascent_VRX_Max_19_2_{build}'
    assert station.package_supported('0.2.1', profile, firmware)
    for action in ('install', 'unload', 'recover'):
        assert bench.manager_release_supported('tracker', action, f'tracker-max-{variant}-0.2.1')
    assert station.package_supported('0.2.0', profile, firmware) == (variant == 'wf' and build == 17)
    assert not bench.manager_release_supported('tracker', 'install', 'tracker-max-hf-0.2.0')


def test_manager_signed_review_and_approval_are_separate(signed_store, tmp_path, monkeypatch):
    from ascent_core import widget_update_review as review, tracker_bench
    s = signed_store
    root = tmp_path/'updates'
    downloads = tmp_path/'incoming'
    downloads.mkdir()
    monkeypatch.setattr(tracker_bench, 'station_catalog', lambda: s.baseline)
    raw, sig, key, name, data = s.upgrade
    for filename, value in [('catalog.json', raw), ('catalog.json.sig', sig),
                            ('publisher.pub', key), (name, data)]:
        (downloads/filename).write_bytes(value)
    body = dict(name=name, fingerprint=s.fingerprint)
    for changed in [dict(name='../'+name), dict(fingerprint='SHA256:'+'x'*43), dict(widget='tracker')]:
        with pytest.raises(PackageInvalid):
            review.review(root, downloads, dict(body, **changed), approve=False)
    # The minimal synthetic ZIP lacks a real adapter. Fail before any local retention.
    with pytest.raises(PackageInvalid):
        review.review(root, downloads, body, approve=False)
    checks = []
    def adapter(directory, widget):
        checks.append(widget)
        policy = json.loads((directory/'reviewed-picker-v1.json').read_bytes())
        assert policy == dict(fingerprint=s.fingerprint, packages={name: digest(data)})
    monkeypatch.setattr(review, '_check_adapter', adapter)
    info = review.review(root, downloads, body, approve=False)
    assert info['approved'] is False and not root.exists()
    assert info['provider_sha256'] == s.new['provider']['sha256']
    assert info['receiver_sha256'] == s.new['bundle']['sha256']
    assert info['receiver_version'] == s.new['bundle']['version']
    approval = dict(body, confirmed=True, sha256=info['sha256'], catalog_sha256=info['catalog_sha256'])
    for changed in [dict(confirmed=1), dict(sha256='0'*64), dict(catalog_sha256='0'*64)]:
        with pytest.raises(PackageInvalid):
            review.review(root, downloads, dict(approval, **changed), approve=True)
    (downloads/name).write_bytes(data+b'changed')
    with pytest.raises(PackageInvalid):
        review.review(root, downloads, approval, approve=True)
    assert not root.exists()
    (downloads/name).write_bytes(data)
    assert review.review(root, downloads, approval, approve=True)['approved']
    assert checks == ['picker', 'picker']
    assert json.loads((root/'reviewed-picker-v1.json').read_bytes())['packages'] == {name: digest(data)}
    assert (root/'official-widget-updates-v1.sqlite3').exists()
    assert not (root/name).exists()
    assert not (root/'reviewed-tracker-v1.json').exists()


@pytest.mark.parametrize('worker', ['host/aat_flash.py', 'host/aat_flash_plan.py', 'host/widget_server.py'])
def test_tracker_updated_home_requires_reviewed_workers(monkeypatch, worker):
    from ascent_core import tracker_bench as bench
    entry, package = tracker_fixture('dual', version='0.2.3')
    pins = {key: digest(b'fixture') for key in bench._TRACKER_WORKERS}
    monkeypatch.setattr(bench, '_TRACKER_WORKERS', pins)
    assert digest(bench._verified_home(package, entry)) == entry['provider']['sha256']
    pins[worker] = digest(b'different')
    with pytest.raises(PackageInvalid, match='adapter worker'):
        bench._verified_home(package, entry)
