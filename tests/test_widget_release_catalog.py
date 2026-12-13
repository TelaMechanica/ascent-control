"""Data-only catalog checks. Synthetic ZIPs never execute as widget code."""
from hashlib import sha256
from io import BytesIO
import json
from types import SimpleNamespace
from zipfile import ZipFile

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
            archive.writestr(name, payload)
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
