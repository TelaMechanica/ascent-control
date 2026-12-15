from contextlib import contextmanager
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from test_service_local_http import request, server, TOKEN, app
from acplus_fcc import FccControl, _PROFILE
from ascent_core.service_access import AccessDenied
from ascent_core.service_target import ReceiverTarget, ReceiverBinding
import acplus_fcc


BOOT = '00000000-0000-0000-0000-000000000001'
NEXT_BOOT = '00000000-0000-0000-0000-000000000002'
TARGET = ReceiverTarget(ReceiverBinding(5, 'synthetic', 'scope'), '192.0.2.3', '192.0.2.4',
                        12, 'COM99', _PROFILE[2], _PROFILE[0], 'fixture', _PROFILE[1])


def report(*, flag=0, boot=BOOT, pending=False):
    return (f'BOOT {boot}\n{"PRESENT" if flag else "ABSENT"}\n'
            f'{"PENDING" if pending else "CLEAR"}\nFACT_ENV\n'
            + json.dumps({'stSetBase': {'bb_stb': flag}})).encode()


class ReceiverFixture:
    def __init__(self, answers):
        self.answers = iter(answers)
        self.commands = []
        self.target = TARGET
        self._selector = self
        self._transport = self

    def capture(self):
        return self.target

    def check(self, target):
        if target != self.target:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')

    @contextmanager
    def enrolled(self, target, *, key_type):
        assert key_type is None
        self.check(target)
        yield SimpleNamespace(target=target, host_public_key='synthetic key',
                              credential=object(), check=lambda: self.check(target))

    @contextmanager
    def _authenticated_args(self, target, host_public_key, credential, check):
        self.check(target)
        check()
        assert host_public_key == 'synthetic key' and credential
        yield ['fixture-ssh'], {}

    def _capture(self, args, env):
        assert args[0] == 'fixture-ssh' and env == {}
        self.commands.append(args[1])
        return 0, next(self.answers)


@pytest.fixture(autouse=True)
def synthetic_host_key(monkeypatch):
    monkeypatch.setattr(acplus_fcc, 'host_key_fingerprint', lambda key: key)


def test_request_requires_same_current_receiver_and_reboot_readback():
    service = ReceiverFixture([report(), report(), b'WROTE\n', b'REBOOTING\n',
                               report(pending=True), report(flag=7, boot=NEXT_BOOT)])
    driver = FccControl()
    status = driver.status(service)
    assert status['observed_mode'] == 'stock'
    assert driver.apply(service, review_id=status['review_id'], enable=True) == {'request_outcome': 'reboot_requested'}
    waiting = driver.status(service)
    assert waiting['request_outcome'] == 'reboot_requested' and waiting['review_id'] is None
    service.target = replace(TARGET, binding=ReceiverBinding(6, 'synthetic', 'scope'))
    readback = driver.status(service)
    assert readback['request_outcome'] == 'confirmed' and readback['observed_mode'] == 'fcc'
    assert any(command.startswith('set -C;') for command in service.commands)


@pytest.mark.parametrize('replacement', [
    replace(TARGET, binding=ReceiverBinding(6, 'other', 'scope')),
    replace(TARGET, firmware='Ascent_VRX_Max_19_2_14'),
])
def test_target_change_or_unsupported_profile_refuses_before_ssh(replacement):
    service = ReceiverFixture([report()])
    driver = FccControl()
    status = driver.status(service)
    service.target = replacement
    with pytest.raises(AccessDenied):
        driver.apply(service, review_id=status['review_id'], enable=True)
    assert len(service.commands) == 1


def test_uncertain_write_never_schedules_reboot_or_retry():
    service = ReceiverFixture([report(), report(), b'broken', report(pending=True)])
    driver = FccControl()
    review_id = driver.status(service)['review_id']
    with pytest.raises(AccessDenied, match='FCC_WRITE_UNCONFIRMED'):
        driver.apply(service, review_id=review_id, enable=True)
    observed = driver.status(service)
    assert observed['request_outcome'] == 'unconfirmed' and observed['review_id'] is None
    assert all('sleep 2' not in command for command in service.commands)


def test_review_revalidates_mode_before_writing():
    service = ReceiverFixture([report(), report(flag=7)])
    driver = FccControl()
    review_id = driver.status(service)['review_id']
    with pytest.raises(AccessDenied, match='FCC_REVIEW_CHANGED'):
        driver.apply(service, review_id=review_id, enable=True)
    assert len(service.commands) == 2


@pytest.mark.parametrize('edition', [False, True])
def test_desktop_routes_enforce_edition_and_host_token(server, monkeypatch, edition):
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', edition)
    monkeypatch.setattr(app, '_receiver_service', lambda: pytest.fail('must not enter receiver context'))
    expected = 403 if edition else 404
    for method, path in (
        ('GET', '/api/acplus/fcc/status'), ('POST', '/api/acplus/fcc/apply'),
    ):
        assert request(server, method, path)[0] == expected
    assert request(server, 'POST', '/api/acplus/fcc/apply', token=TOKEN,
                   body={'confirmed': True, 'enable': True, 'command': 'bogus'})[0] == (400 if edition else 404)
    if edition:
        assert request(server, 'POST', '/api/acplus/fcc/apply', token=TOKEN,
                       body={'confirmed': True, 'enable': True, 'review_id': 'a'*32},
                       origin='http://invalid.example')[0] == 403


@pytest.mark.parametrize('name,board,firmware,flag,mode', [
    ('Ascent_VRX', 'FPV-Ascent-Gnd-485-V1.1-1.0', 'Ascent_G_Gnd_19_2_14', 7, 'fcc'),
    ('Ascent_VRX', 'FPV-Ascent-Gnd-485-V1.1-1.0', 'Ascent_G_Gnd_19_2_17', 0, 'unknown'),
    ('Ascent_VRX', 'FPV-Ascent-Gnd-485-V1.1-1.0', 'Ascent_G_Gnd_19_2_17', 7, 'fcc'),
    (_PROFILE[0], _PROFILE[1], 'Ascent_VRX_Max_19_2_17', 7, 'fcc'),
    ('Ascent_VRX_max_HF', 'Ascent-VRX-Max-V2.2-3.0', 'Ascent_VRX_Max_19_2_14', 7, 'fcc'),
    ('Ascent_VRX_max_HF', 'Ascent-VRX-Max-V2.2-3.0', 'Ascent_VRX_Max_18_21_7', 0, 'stock'),
    ('Ascent_VRX_max_HF', 'Ascent-VRX-Max-V2.2-3.0', 'Ascent_VRX_Max_19_2_17', 4, 'unknown'),
    ('Ascent_VRX_max_HF', 'Ascent-VRX-Max-V2.1-3.0', 'Ascent_VRX_Max_19_2_17', 4, 'unknown'),
    (_PROFILE[0], _PROFILE[1], 'Ascent_VRX_Max_19_2_14', 4, 'unknown'),
    ('Ascent_VRX_pro', 'Ascent-VRX-Pro-V3.0-1.0', 'Ascent_VRX_Pro_18_21_10', 4, 'stock'),
    ('Ascent_VRX_pro', 'Ascent-VRX-Pro-V3.0-1.0', 'Ascent_VRX_Pro_18_21_10', 7, 'fcc'),
    ('Ascent_VRX_pro', 'Ascent-VRX-Pro-V3.0-1.0', 'Ascent_VRX_Pro_18_21_10', 0, 'unknown'),
])
def test_observation_only_profiles_do_not_authorize_changes(name, board, firmware, flag, mode):
    service = ReceiverFixture([report(flag=flag)])
    service.target = replace(TARGET, device_name=name, hardware=board, firmware=firmware)
    driver = FccControl()
    doc = driver.status(service)
    assert doc['observed_mode'] == mode
    assert doc['read_only'] and doc['review_id'] is None
    with pytest.raises(AccessDenied, match='FCC_REVIEW_EXPIRED'):
        driver.apply(service, review_id='a' * 32, enable=False)
    assert len(service.commands) == 1


@pytest.mark.parametrize('changes', [
    {'device_name': 'Ascent_VRX_pro', 'hardware': 'Ascent-VRX-Pro-V3.0-1.0', 'firmware': 'Ascent_VRX_Pro_19_2_17'},
    {'device_name': 'Ascent_VRX_pro', 'hardware': 'Ascent-VRX-Pro-V3.0-1.0', 'firmware': 'Ascent_VRX_Pro_19_2_14'},
    {'device_name': 'Ascent_VRX', 'hardware': 'FPV-Ascent-Gnd-485-V1.1-1.0', 'firmware': 'Ascent_G_Gnd_18_21_10'},
    {'firmware': 'Ascent_VRX_Max_19_2_17_extra'},
    {'firmware': 'Ascent_VRX_Max_19_2_17', 'hardware': 'Ascent-VRX-Max-V2.2-3.0'},
    {'firmware': 'Ascent_VRX_Max_19_2_17', 'device_name': 'Ascent_VRX_Max'},
    {'firmware': 'Ascent_VRX_Max_19_2_17', 'device_name': 'Ascent VRX max WF'},
    {'firmware': 'Ascent_VRX_Max_19_2_17', 'hardware': 'other'},
    {'firmware': 'Ascent_VRX_Max_19_2_17', 'device_name': 'Ascent_VRX_max_HF'},
    {'firmware': 'Ascent_VRX_Pro_18_21_10'},
    {'firmware': 'Ascent_VRX_Max_19_2_17', 'serial_number': ''},
])
def test_unmatched_status_refuses_before_transport(changes):
    service = ReceiverFixture([])
    service.target = replace(TARGET, **changes)
    with pytest.raises(AccessDenied):
        FccControl().status(service)
    assert not service.commands
