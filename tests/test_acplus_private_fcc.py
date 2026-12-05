from contextlib import contextmanager
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from test_service_local_http import request, server, TOKEN, app
from acplus_fcc import FccControl
from ascent_core.service_access import AccessDenied
from ascent_core.service_target import ReceiverTarget, ReceiverBinding
import acplus_fcc


BOOT = '00000000-0000-0000-0000-000000000001'
NEXT_BOOT = '00000000-0000-0000-0000-000000000002'
# (device_name, hardware, firmware) per family
MAX_ID = ('Ascent_VRX_max_WF', 'Ascent-VRX-Max-V2.2-10.0', 'Ascent_VRX_Max_19_2_4')
PRO_ID = ('Ascent_VRX_pro', 'Ascent-VRX-Pro-V3.0-1.0', 'Ascent_VRX_Pro_18_21_10')
CLASSIC_ID = ('Ascent_VRX', 'FPV-Ascent-Gnd-485-V1.1-1.0', 'Ascent_G_Gnd_19_2_14')
TARGET = ReceiverTarget(ReceiverBinding(5, 'synthetic', 'scope'), '192.0.2.3', '192.0.2.4',
                        12, 'COM99', MAX_ID[2], MAX_ID[0], 'fixture', MAX_ID[1])
PRO_TARGET = ReceiverTarget(ReceiverBinding(5, 'synthetic', 'scope'), '192.0.2.3', '192.0.2.4',
                            12, 'COM99', PRO_ID[2], PRO_ID[0], 'fixture', PRO_ID[1])
CLASSIC_TARGET = ReceiverTarget(ReceiverBinding(5, 'synthetic', 'scope'), '192.0.2.3', '192.0.2.4',
                                12, 'COM99', CLASSIC_ID[2], CLASSIC_ID[0], 'fixture', CLASSIC_ID[1])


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


def test_pro_unlocks_via_direct_fact_env_write_stock_is_four():
    service = ReceiverFixture([report(flag=4), report(flag=4), b'WROTE\n', b'REBOOTING\n',
                               report(flag=4), report(flag=7, boot=NEXT_BOOT)])
    service.target = PRO_TARGET
    driver = FccControl()
    status = driver.status(service)
    assert status['observed_mode'] == 'stock' and status['flag'] == 4
    # The Pro stock value (4) is hardware-confirmed, so no restore caveat.
    assert status['stock_unverified'] is False
    assert driver.apply(service, review_id=status['review_id'], enable=True) == {'request_outcome': 'reboot_requested'}
    waiting = driver.status(service)
    assert waiting['request_outcome'] == 'reboot_requested' and waiting['review_id'] is None
    service.target = replace(PRO_TARGET, binding=ReceiverBinding(6, 'synthetic', 'scope'))
    readback = driver.status(service)
    assert readback['request_outcome'] == 'confirmed' and readback['observed_mode'] == 'fcc'
    # The Pro write is a direct fact_env edit to bb_stb=7 -- never the SD Ascent_std.txt setter.
    assert any('fccbak' in command and '"bb_stb": 7' in command for command in service.commands)
    assert all('set -C' not in command for command in service.commands)


def test_classic_uses_direct_fact_env_write_like_pro():
    service = ReceiverFixture([report(flag=0), report(flag=0), b'WROTE\n', b'REBOOTING\n',
                               report(flag=0), report(flag=7, boot=NEXT_BOOT)])
    service.target = CLASSIC_TARGET
    driver = FccControl()
    status = driver.status(service)
    assert status['observed_mode'] == 'stock' and status['flag'] == 0
    # The Classic stock value is not hardware-confirmed, so status says so and the UI warns.
    assert status['stock_unverified'] is True
    assert driver.apply(service, review_id=status['review_id'], enable=True) == {'request_outcome': 'reboot_requested'}
    driver.status(service)
    service.target = replace(CLASSIC_TARGET, binding=ReceiverBinding(6, 'synthetic', 'scope'))
    readback = driver.status(service)
    assert readback['request_outcome'] == 'confirmed' and readback['observed_mode'] == 'fcc'
    # Classic unlocks by a direct fact_env write (no SD Ascent_std.txt setter).
    assert any('fccbak' in command and '"bb_stb": 7' in command for command in service.commands)
    assert all('set -C' not in command for command in service.commands)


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
