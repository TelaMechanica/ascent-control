"""A reviewed combined ZIP is sufficient for MAX receiver lifecycle reads."""
from hashlib import sha256
from io import BytesIO
import json
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from ascent_core import mapster_status, picker_unload, tracker_bench
from ascent_core.service_access import AccessDenied


def _combined(monkeypatch, widget, version):
    """Create a fully inventoried, independently pinned synthetic package."""
    provider_name = f'ascent-{widget}-bench-fixture.zip'
    receiver_name = f'ascent-{widget}-receiver.zip'
    provider, receiver = b'provider fixture', b'receiver fixture'
    review = SimpleNamespace(build='fixture', digest=sha256(provider).hexdigest())
    legacy = f'ascent-{widget}.zip'
    name = f'ascent-{widget}-{version}.zip'
    monkeypatch.setattr(tracker_bench, '_UNIFIED_LEGACY', {
        legacy: (widget, '1.0.0', review, provider_name, receiver_name)})
    monkeypatch.setattr(tracker_bench, '_UNIFIED_RELEASES', {name: (legacy, version, review)})
    monkeypatch.setattr(tracker_bench, 'RECEIVER_BUNDLES', {
        receiver_name: (widget, '1.0.0', sha256(receiver).hexdigest())})
    files = {provider_name: provider, receiver_name: receiver,
             'widget-package.json': json.dumps({'schema': 'ascent.widget.package.v1',
                                                'id': widget, 'version': version},
                                               sort_keys=True).encode()}
    if widget == 'mapster':
        from ascent_core import ownship_package
        monkeypatch.setattr(ownship_package, 'ARCHIVE_SHA256', sha256(b'ownship fixture').hexdigest())
        files[ownship_package.ARCHIVE_NAME] = b'ownship fixture'
        for attr, digest_attr in (('CLASSIC_STATUS_ARCHIVE', '_CLASSIC_STATUS_PROGRAM'),
                                  ('CLASSIC_LOAD_ARCHIVE', '_CLASSIC_LOAD_PROGRAM'),
                                  ('CLASSIC_UNLOAD_ARCHIVE', '_CLASSIC_UNLOAD_PROGRAM')):
            filename = getattr(mapster_status, attr)
            data = filename.encode()
            files[filename] = data
            monkeypatch.setattr(mapster_status, digest_attr,
                                SimpleNamespace(archive_digest=sha256(data).hexdigest()))
        filename = mapster_status.CLASSIC_RESTORE_ARCHIVE
        files[filename] = filename.encode()
        monkeypatch.setattr(mapster_status, '_CLASSIC_RESTORE_DIGEST', sha256(files[filename]).hexdigest())
    output = BytesIO()
    with ZipFile(output, 'w') as archive:
        for filename, data in files.items():
            archive.writestr(filename, data)
    return name, output.getvalue(), provider_name, provider, receiver_name, receiver


@pytest.mark.parametrize('widget,version', [('mapster', '1.2.13'), ('picker', '1.2.6')])
def test_combined_package_is_verified_and_read_without_extracting(tmp_path, monkeypatch, widget, version):
    name, data, provider_name, provider, receiver_name, receiver = _combined(monkeypatch, widget, version)
    (tmp_path / name).write_bytes(data)
    assert tracker_bench.reviewed_unified_component(tmp_path, widget, (provider_name,)) == provider
    assert tracker_bench.reviewed_unified_component(tmp_path, widget, (receiver_name,)) == receiver
    assert [p.name for p in tmp_path.iterdir()] == [name]
    with ZipFile(BytesIO(data)) as archive:
        files = {entry.filename: archive.read(entry) for entry in archive.infolist()}
    files[receiver_name] = b'tampered receiver'
    output = BytesIO()
    with ZipFile(output, 'w') as archive:
        for filename, blob in files.items():
            archive.writestr(filename, blob)
    (tmp_path / name).write_bytes(output.getvalue())
    with pytest.raises(ValueError, match='digest'):
        tracker_bench.reviewed_unified_component(tmp_path, widget, (provider_name,))


def test_present_invalid_picker_provider_is_not_bypassed(tmp_path, monkeypatch):
    name, data, provider_name, _, receiver_name, _ = _combined(monkeypatch, 'picker', '1.2.6')
    (tmp_path / name).write_bytes(data)
    (tmp_path / provider_name).write_bytes(b'corrupt sidecar')
    monkeypatch.setattr(picker_unload, 'PICKER_MAX_PROVIDERS', (provider_name,))
    monkeypatch.setattr(picker_unload, 'PICKER_MAX_BUNDLE', receiver_name)
    with pytest.raises(AccessDenied, match='WIDGET_PROVIDER_ARCHIVE_UNVERIFIED'):
        picker_unload.picker_max_program(picker_unload.picker_max_provider(tmp_path), loading=True)
    assert not picker_unload.picker_max_load_available(tmp_path)


def test_present_invalid_mapster_receiver_is_not_bypassed(tmp_path, monkeypatch):
    name, data, _, _, receiver_name, _ = _combined(monkeypatch, 'mapster', '1.2.13')
    (tmp_path / name).write_bytes(data)
    (tmp_path / receiver_name).write_bytes(b'corrupt sidecar')
    monkeypatch.setattr(mapster_status, 'MAPSTER_MAX_RECEIVER_ARCHIVE', receiver_name)
    assert mapster_status.mapster_max_receiver_package(tmp_path) == b'corrupt sidecar'
    assert not mapster_status.mapster_max_package_available(tmp_path)


def test_delivered_mapster_ownship_view_is_a_reviewed_lifecycle_provider():
    assert ('ascent-mapster-bench-b7078c9.zip' in mapster_status.MAPSTER_MAX_PROVIDERS)
    assert mapster_status._MAPSTER_MAX_PRESENTATIONS['ascent-mapster-bench-b7078c9.zip'] == (
        '437b9295eca77f3fee3fc7ef38734178cbff7ebbba40d74478298b205a171ad2')
