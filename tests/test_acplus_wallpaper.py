import base64
from contextlib import contextmanager
import hashlib
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from ascent_core.service_access import AccessDenied

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'runtime'))
import acplus_wallpaper as wallpaper
sys.path.pop(0)


def _jpeg(width=1920, height=1080):
    return bytes.fromhex('FFD8FFC0000B08') + height.to_bytes(2, 'big') + width.to_bytes(2, 'big') + bytes.fromhex('01011100FFD9')


class SyntheticReceiver:
    target = SimpleNamespace(device_name='Ascent_VRX_max_HF', firmware='Ascent_VRX_Max_19_2_14', serial_number='fixture')

    def __init__(self):
        self._selector = SimpleNamespace(capture=lambda: self.target)
        self._transport = self
        self.transfers = []
        self.reply = (0, b'WALLPAPER_STAGED\n')

    @staticmethod
    def _widget_target_document(target):
        return {'serial_number': target.serial_number, 'firmware': target.firmware}

    @contextmanager
    def enrolled(self, target, *, key_type):
        assert target is self.target and key_type is None
        yield SimpleNamespace(check=lambda: None, credential='local', host_public_key='pinned')

    @contextmanager
    def _authenticated_args(self, target, host_public_key, credential, check, *, stdin, **options):
        assert target is self.target and (host_public_key, credential, stdin) == ('pinned', 'local', True)
        check()
        yield ['synthetic'], {}

    def _capture(self, args, env, *, source, timeout):
        self.transfers.append((args[-1], source.read()))
        return self.reply


def test_wallpaper_staging_binds_prepared_bytes_and_selected_receiver():
    receiver = SyntheticReceiver()
    data = _jpeg()
    token = wallpaper.remember({'ok': True, 'jpeg_base64': base64.b64encode(data).decode()})['preparation_id']
    expected = wallpaper.review(receiver)['receiver']
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        wallpaper.stage(receiver, expected_target={**expected, 'serial_number': 'other'}, preparation_id=token)
    assert receiver.transfers == []
    with pytest.raises(AccessDenied, match='WALLPAPER_PREPARATION_EXPIRED'):
        wallpaper.stage(receiver, expected_target=expected, preparation_id='expired')
    result = wallpaper.stage(receiver, expected_target=expected, preparation_id=token)
    assert result['staged'] and result['sha256'] == hashlib.sha256(data).hexdigest()
    command, sent = receiver.transfers[0]
    assert sent == data
    assert 'readlink -f' in command and 'sha256sum' in command and 'reboot' not in command
    assert result['message'].endswith('Reboot the receiver to apply it.')


def test_wallpaper_requires_exact_jpeg_dimensions_and_reports_missing_or_uncertain_sd_card():
    receiver = SyntheticReceiver()
    invalid = wallpaper.remember({'ok': True, 'jpeg_base64': base64.b64encode(_jpeg(width=1919)).decode()})
    assert 'preparation_id' not in invalid
    token = wallpaper.remember({'ok': True, 'jpeg_base64': base64.b64encode(_jpeg()).decode()})['preparation_id']
    expected = wallpaper.review(receiver)['receiver']
    for reply, name in [((0, b'WALLPAPER_NO_CARD\n'), 'WALLPAPER_SD_CARD_REQUIRED'),
                        ((1, b''), 'WALLPAPER_STAGE_UNCONFIRMED')]:
        receiver.reply = reply
        with pytest.raises(AccessDenied, match=name):
            wallpaper.stage(receiver, expected_target=expected, preparation_id=token)


def _ground():
    receiver = SyntheticReceiver()
    receiver.target = SimpleNamespace(device_name='Ascent_VRX', firmware='Ascent_G_Gnd_19_2_17',
                                      hardware='FPV-Ascent-Gnd-485-V1.1-1.0', serial_number='fixture',
                                      binding=SimpleNamespace(selection_epoch=1))
    return receiver


def test_ground_identity_and_reselection():
    receiver = _ground()
    token = wallpaper.remember({'ok': True, 'jpeg_base64': base64.b64encode(_jpeg()).decode()})['preparation_id']
    expected = wallpaper.review(receiver)['receiver']
    receiver.target.binding.selection_epoch += 1
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        wallpaper.stage(receiver, expected_target=expected, preparation_id=token)
    for key, value in [('hardware', 'unknown'), ('firmware', 'Ascent_G_Gnd_19_2_14'), ('serial_number', '')]:
        receiver = _ground()
        setattr(receiver.target, key, value)
        with pytest.raises(AccessDenied, match='WALLPAPER_RECEIVER_UNSUPPORTED'):
            wallpaper.review(receiver)
        assert not receiver.transfers


def test_ground_command_checks_mount_and_preserves_pending_file_on_failure(tmp_path):
    receiver = _ground()
    data = _jpeg()
    token = wallpaper.remember({'ok': True, 'jpeg_base64': base64.b64encode(data).decode()})['preparation_id']
    wallpaper.stage(receiver, expected_target=wallpaper.review(receiver)['receiver'], preparation_id=token)
    command, sent = receiver.transfers[0]
    assert sent == data and 'reboot' not in command
    card = tmp_path / 'card'
    card.mkdir()
    dest = card / 'fpv_new_bg_1920x1080.jpg'
    dest.write_bytes(b'pending')
    mounts = tmp_path / 'mounts'
    command = command.replace('/usrdata/record', str(card)).replace('/proc/mounts', str(mounts))
    command = command.replace('\nsync\n', '\n:\n')

    def run(payload):
        result = subprocess.run(['sh', '-c', command], input=payload, capture_output=True)
        assert not list(card.glob('.ascent-background.*'))
        return result

    good = f'/dev/mmcblk2p1 {card} exfat rw,relatime 0 0\n'
    for bad in ['', good * 2, good.replace('rw', 'ro'), good.replace('mmcblk2p1', 'other')]:
        mounts.write_text(bad)
        assert run(data).stdout.strip() == b'WALLPAPER_NO_CARD'
    mounts.write_text(good)
    assert run(data[:-1]).returncode
    assert dest.read_bytes() == b'pending'
    assert run(data).stdout.strip() == b'WALLPAPER_STAGED'
    assert dest.read_bytes() == data
    dest.unlink()
    dest.symlink_to(mounts)
    assert run(data).returncode and mounts.read_text() == good
