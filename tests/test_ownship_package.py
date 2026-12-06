from io import BytesIO
from hashlib import sha256
from tarfile import open as open_tar
from zipfile import ZipFile

import pytest

from ascent_core import ownship_package
from ascent_core.widget_sdk import PackageInvalid


def test_ownship_transfer_checks_all_bytes_and_uses_fixed_names(monkeypatch):
    payload = {'install-ownship-max.sh': b'installer', 'payload/ascent_ownship': b'daemon',
               'payload/supervisor.sh': b'supervisor', 'payload/S99zmapster-ownship': b'hook',
               'receiver-package.json': b'{}'}
    output = BytesIO()
    with ZipFile(output, 'w') as archive:
        for name, data in payload.items():
            archive.writestr(name, data)
    data = output.getvalue()
    monkeypatch.setattr(ownship_package, 'ARCHIVE_SHA256', sha256(data).hexdigest())
    monkeypatch.setattr(ownship_package, 'FILES', {name: sha256(blob).hexdigest() for name, blob in payload.items()})
    transfer = ownship_package.build_transfer(data)
    with open_tar(fileobj=BytesIO(transfer)) as archive:
        assert set(archive.getnames()) == {'install-ownship-max.sh', 'ascent_ownship',
                                           'supervisor.sh', 'S99zmapster-ownship'}
    with pytest.raises((PackageInvalid, ValueError)):
        ownship_package.build_transfer(data + b'tamper')


def test_ownship_reads_verified_combined_release_when_sidecar_missing(tmp_path, monkeypatch):
    from ascent_core import tracker_bench
    combined = b'combined fixture'
    component = b'receiver fixture'
    (tmp_path / ownship_package.UNIFIED_NAME).write_bytes(combined)
    seen = []
    def verify(data, name, pins):
        seen.append((data, name, pins))
        return {'id': 'mapster', 'version': '1.2.13'}, {ownship_package.ARCHIVE_NAME: component}
    monkeypatch.setattr(tracker_bench, '_unified_widget', verify)
    assert ownship_package.read_archive(tmp_path) == component
    assert seen == [(combined, ownship_package.UNIFIED_NAME, {})]
    assert not (tmp_path / ownship_package.ARCHIVE_NAME).exists()


def test_existing_invalid_sidecar_is_not_bypassed(tmp_path, monkeypatch):
    from ascent_core import tracker_bench
    (tmp_path / ownship_package.ARCHIVE_NAME).write_bytes(b'invalid receiver fixture')
    (tmp_path / ownship_package.UNIFIED_NAME).write_bytes(b'combined fixture')
    monkeypatch.setattr(tracker_bench, '_unified_widget', lambda *_: pytest.fail('unexpected fallback'))
    with pytest.raises((PackageInvalid, ValueError)):
        ownship_package.build_transfer(ownship_package.read_archive(tmp_path))
