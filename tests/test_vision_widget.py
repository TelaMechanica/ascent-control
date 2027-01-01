"""Reviewed visual worker admission never enables programs in the public preview."""
from io import BytesIO
import json
from pathlib import Path
import xml.etree.ElementTree as ET
from zipfile import ZipFile

import pytest

from ascent_core import tracker_bench as bench, vision_widget as vision, widget_release_catalog as catalog
from ascent_core.widget_sdk import inspect_package_bytes, PackageInvalid
from tools.widget_sdk import build_example
from vision_samples import admit, archive, encode, HEADER, sample


def test_reviewed_host_and_distribution_are_paired():
    entries = catalog.validate_catalog(bench.station_catalog())['releases']
    rows = [r for r in entries if r['widget'] in vision.FAMILIES]
    assert not rows and not vision.RELEASES and not vision.FAMILIES
    assert not vision.vision_registry.SERVICE_SHA256
    assert not vision.vision_registry.CATALOG_SHA256
    root = Path(__file__).resolve().parents[1]
    links = {node.text.replace(chr(92), '/') for node in ET.parse(
        root / 'src/Ascent.Desktop/Ascent.Desktop.csproj').iter('Link')}
    profile = json.loads((root / 'release/public-payload.json').read_bytes())
    payload = {r['target'] for r in profile['files']}
    for name in ('vision_widget', 'vision_service', 'vision_registry'):
        assert 'ascent_core/' + name + '.py' in links & payload


def test_registered_pair(monkeypatch):
    rows = catalog.validate_catalog(admit(monkeypatch, sample()))['releases']
    assert len(rows) == len(vision.RELEASES) == 1
    for row in rows:
        assert vision.RELEASES[row['package']['name']].matches(row)
        assert row['additional_permissions'] == []
        assert row['repository'] == vision.FAMILIES[row['widget']].repository


def test_library_is_data_only_and_rechecked_at_operation(tmp_path, monkeypatch):
    record = sample()
    release, _, data = record
    admit(monkeypatch, record)
    downloads, library = tmp_path / 'input', tmp_path / 'library'
    downloads.mkdir()
    roots = {'downloads': downloads}
    src = downloads / release.name
    src.write_bytes(data)
    row, = bench.discover(roots, {})
    assert row['vision']['summary'] == 'Outline only'
    assert row['kind'] == 'unified' and not library.exists()
    assert bench.automatic_imports([row], []) == [
        dict(source='downloads', name=release.name, sha256=release.package_sha256)]
    args = (roots, library, 'downloads', release.name, {})
    src.write_bytes(data[:-1])
    with pytest.raises(PackageInvalid):
        bench.import_candidate(*args, expected_sha256=row['sha256'])
    assert not library.exists()
    src.write_bytes(data)
    with pytest.raises(ValueError, match='changed'):
        bench.import_candidate(*args, expected_sha256='0' * 64)
    bench.import_candidate(*args, expected_sha256=row['sha256'])
    assert list(library.iterdir()) == [library / release.name]
    for profile in vision.PROFILES:
        assert vision.read_worker(library, release, profile) == HEADER
    with pytest.raises(PackageInvalid):
        vision.read_worker(library, release, 'vrx.max')
    (library / release.name).write_bytes(data[:-3])
    rejected = []
    assert not bench.discover({'library': library}, {}, rejected=rejected)
    assert not bench.automatic_imports([row], rejected)
    with pytest.raises(PackageInvalid):
        vision.read_worker(library, release, 'vrx.max.wf')


@pytest.mark.parametrize('fault', ['desktop_code', 'long', 'view_operation', 'control', 'revision', 'view_hash',
    'swapped', 'extra', 'missing', 'substituted', 'duplicate', 'case', 'path'])
def test_inner_contract_even_when_outer_digests_match(monkeypatch, fault):
    record = sample(fault=fault)
    release, _, data = record
    admit(monkeypatch, record)
    with pytest.raises(PackageInvalid):
        vision.describe(data, release.name)


@pytest.mark.parametrize('worker', [bytes(64), HEADER[:25], HEADER.replace(b'\xb7', b'\x3e')])
def test_architecture(monkeypatch, worker):
    record = sample(worker=worker)
    release, _, data = record
    admit(monkeypatch, record)
    with pytest.raises(PackageInvalid):
        vision.describe(data, release.name)


def test_catalog_cannot_expand_host_review(monkeypatch):
    record = sample()
    release, row, data = record
    doc = json.loads(admit(monkeypatch, record))
    monkeypatch.setattr(vision, 'RELEASES', {})
    with pytest.raises(PackageInvalid):
        vision.describe(data, release.name)
    for change in (dict(repository='TelaMechanica/ascent-outline'),
                   dict(additional_permissions=['receiver.video.read']),
                   dict(bundle=dict(row['bundle'], version='9.9.9'))):
        with pytest.raises(PackageInvalid):
            catalog.validate_catalog(encode(dict(doc, releases=[dict(row, **change)])))


def test_preview_cannot_impersonate_a_receiver_family(tmp_path, monkeypatch):
    admit(monkeypatch, sample())
    path = tmp_path / 'example.zip'
    build_example(path)
    with ZipFile(BytesIO(path.read_bytes())) as z:
        members = {name: z.read(name) for name in z.namelist()}
    manifest = json.loads(members['widget.json'])
    for name in vision.FAMILIES:
        members['widget.json'] = encode(dict(manifest, id=name))
        with pytest.raises(PackageInvalid, match='Reserved'):
            inspect_package_bytes(archive(members))
