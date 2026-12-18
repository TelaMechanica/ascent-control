"""Inspect may reconcile a C01 hold without ever launching a new transfer."""
from hashlib import sha256
import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from test_nightwitch_preference import desktop, desktop_server, request


@pytest.mark.parametrize('case', ['verified', 'pending', 'refused', 'reboot', 'wrong_factory', 'wrong_digest',
                                  'wrong_file', 'wrong_costume', 'reselect', 'replacement', 'blocked_save',
                                  'malformed', 'other_mode'])
def test_pending_c01_inspection(tmp_path, monkeypatch, case):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    monkeypatch.setattr(desktop, 'APP_EDITION', desktop.EDITION_ACPLUS)
    token = '2' * 64
    monkeypatch.setattr(desktop, '_HOST_SESSION_TOKEN', token)
    settings = desktop.local_settings
    settings.set_nightwitch_enabled(True)
    target = {'device_id': 'fixture'}
    unit = sha256(b'fixture').hexdigest()
    boot = '12345678-1234-1234-1234-123456789abc'
    previous = '12345678-1234-1234-1234-123456789abd'
    rebooted = case in ('reboot', 'wrong_factory', 'wrong_digest', 'wrong_file', 'wrong_costume')
    image = b'payload' + b'a' * 32
    digest = sha256(image).hexdigest()
    record = dict(mode='C01', boot_id=previous if rebooted else boot, patch='5', transaction='a'*32,
                  sha256=digest)
    if case == 'other_mode':
        record['mode'] = 'C02'
    marker = settings.config_root() / f'panel-pending-{unit}.json'
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text('{' if case == 'malformed' else json.dumps(record))
    last = marker.with_name(f'panel-last-{unit}.json')
    last.write_text('prior')
    observed = marker.with_name(f'panel-observed-{unit}-' + 'a'*32 + '.json')
    binding = SimpleNamespace(selection_epoch=9)
    session = dict(receiver_id='fixture', boot_id=boot)
    service = Mock()
    service.widget_manager_session.side_effect = [
        (binding, session), (SimpleNamespace(selection_epoch=10) if case == 'reselect' else binding, session)]
    service.tracker_boot_inventory.return_value = {}
    service.panel_updater_inventory.return_value = dict(state='independent')
    service.panel_transfer_status.return_value = case if case in ('pending', 'refused') else 'verified'

    def inspect(**kw):
        assert 'expected' not in kw and 'selectors' not in kw
        if case == 'replacement':
            marker.write_text('changed')
        return dict(revision='a'*64, digest='d'*64 if case == 'wrong_digest' else image[-32:].hex(),
                    generation=3, buttons=[0, 2, 3, 4, 0], fields=[4, 7, 8, 5],
                    costume='C02' if case == 'wrong_costume' else 'C01',
                    factory='1.18.4' if case == 'wrong_factory' else '1.18.5', writable=True)

    service.panel_options.side_effect = inspect
    monkeypatch.setattr(desktop, '_receiver_service', lambda: service)
    monkeypatch.setattr(desktop, 'panel_helpers_present', lambda: True)
    monkeypatch.setattr(desktop, 'panel_display_files', lambda *a, **kw: None)
    firmware = Mock()
    firmware.shared_transfer_image.return_value = b'other' + image if case == 'wrong_file' else image
    monkeypatch.setitem(sys.modules, 'front_panel_firmware', firmware)
    body = dict(receiver=target, selection_epoch=9, boot_id=boot, action='inspect')
    if case == 'blocked_save':
        body.update(action='save', confirmed=True, revision='a'*64, fields=settings.panel_fields(),
                    bindings=settings.shared_panel_profile()['bindings'])
    with desktop_server() as port:
        code, reply = request(port, 'POST', '/api/front-panel/options', body, token=token)
    service.push_panel.assert_not_called()
    if case in ('pending', 'refused', 'blocked_save', 'malformed', 'other_mode'):
        service.panel_options.assert_not_called()
    if rebooted:
        service.panel_transfer_status.assert_not_called()
        firmware.shared_transfer_image.assert_called_once_with('C01', digest)
    elif case not in ('blocked_save', 'malformed', 'other_mode'):
        service.panel_transfer_status.assert_called_once_with(reviewed_target=target, transaction='a'*32, patch='5')
    if case in ('verified', 'reboot'):
        assert code == 200 and reply['ok'] and not marker.exists()
        assert reply['pending_resolution'] == ('running_image_verified' if rebooted else 'transfer_verified')
        assert json.loads((observed if rebooted else last).read_text()) == record
    else:
        assert (code, reply) == (409, dict(ok=False, error='PANEL_CHECK_RECEIPT'))
        assert marker.exists()
    if case != 'verified':
        assert last.read_text() == 'prior'
    if case != 'reboot':
        assert not observed.exists()
