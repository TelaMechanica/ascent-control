import hashlib
import io
import json
import tarfile
import zipfile

import pytest

from ascent_core import pro_deploy
from ascent_core.service_access import AccessDenied


def _fixture_archive(installer=b'#!/bin/sh\necho PRO_WIDGET_FILES_VERIFIED\n'):
    """Build a small, valid Pro receiver archive and return (bytes, member_digests)."""
    members = {
        'payload/ascent-start.sh': b'start',
        'payload/ascent_map_engine': b'engine',
        'payload/ascent_picker_overlay': b'overlay',
        'payload/ascent_picker_rt': b'rt',
        'payload/ascent_runtime_bridge': b'bridge',
        'payload/libascent_frame_overlay.so': b'frame',
        'payload/libascent_uart_mirror_tap.so': b'tap',
        'payload/picker-start.sh': b'pstart',
        'payload/picker_ascent_picker_overlay': b'poverlay',
        'payload/picker_libascent_frame_overlay.so': b'pframe',
        'payload/S99zascent': b'boot',
        'payload/S99zascentpicker': b'pboot',
        'receiver/install-pro.sh': installer,
    }
    manifest = {'schema': 'ascent.pro.receiver-qualification.v1', 'id': 'pro-widgets',
                'installer_sha256': hashlib.sha256(installer).hexdigest()}
    members['receiver-package.json'] = (json.dumps(manifest, sort_keys=True) + '\n').encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        for name, data in sorted(members.items()):
            z.writestr(name, data)
    data = buf.getvalue()
    digests = {name: hashlib.sha256(z).hexdigest() for name, z in members.items()}
    return data, digests


@pytest.fixture
def pinned(monkeypatch):
    data, digests = _fixture_archive()
    monkeypatch.setattr(pro_deploy, '_PRO_RECEIVER_ARCHIVE_DIGEST', hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(pro_deploy, '_PRO_RECEIVER_FILES', digests)
    monkeypatch.setattr(pro_deploy, 'INSTALLER_DIGEST_PRO', digests['receiver/install-pro.sh'])
    return data


def test_build_transfer_accepts_pinned_archive_and_shapes_the_tar(pinned):
    transfer = pro_deploy.build_pro_widget_transfer(pinned)
    with tarfile.open(fileobj=io.BytesIO(transfer)) as tar:
        names = set(tar.getnames())
    # install-pro.sh plus the flat payload members install-pro.sh reads as $payload/<member>.
    assert names == {
        'install-pro.sh', 'ascent-start.sh', 'ascent_map_engine', 'ascent_picker_overlay',
        'ascent_picker_rt', 'ascent_runtime_bridge', 'libascent_frame_overlay.so',
        'libascent_uart_mirror_tap.so', 'picker-start.sh', 'picker_ascent_picker_overlay',
        'picker_libascent_frame_overlay.so', 'S99zascent', 'S99zascentpicker',
    }


def test_build_transfer_rejects_a_tampered_archive(pinned):
    with pytest.raises(Exception):
        pro_deploy.build_pro_widget_transfer(pinned[:-1] + bytes([pinned[-1] ^ 0xFF]))


def test_build_transfer_rejects_a_mismatched_installer(monkeypatch):
    data, digests = _fixture_archive()
    monkeypatch.setattr(pro_deploy, '_PRO_RECEIVER_ARCHIVE_DIGEST', hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(pro_deploy, '_PRO_RECEIVER_FILES', digests)
    monkeypatch.setattr(pro_deploy, 'INSTALLER_DIGEST_PRO', 'f' * 64)  # does not match
    with pytest.raises(AccessDenied, match='PRO_WIDGET_INSTALLER_UNVERIFIED'):
        pro_deploy.build_pro_widget_transfer(data)


def test_package_available_true_false(tmp_path, monkeypatch, pinned):
    (tmp_path / pro_deploy.PRO_RECEIVER_ARCHIVE).write_bytes(pinned)
    assert pro_deploy.pro_widget_package_available(str(tmp_path)) is True
    (tmp_path / pro_deploy.PRO_RECEIVER_ARCHIVE).write_bytes(b'corrupt')
    assert pro_deploy.pro_widget_package_available(str(tmp_path)) is False
    assert pro_deploy.pro_widget_package_available(str(tmp_path / 'missing')) is False
