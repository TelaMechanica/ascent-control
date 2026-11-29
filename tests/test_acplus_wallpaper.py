import base64
from contextlib import contextmanager
import hashlib
from pathlib import Path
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
    def _authenticated_args(self, target, host_public_key, credential, check, *, stdin):
        assert target is self.target and (host_public_key, credential, stdin) == ('pinned', 'local', True)
        check()
        yield ['synthetic'], {}

    def _capture(self, args, env, *, source):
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
