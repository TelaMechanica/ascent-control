"""UTC sync must be bounded, authenticated by its caller, and read back."""
from types import SimpleNamespace
import threading
from pathlib import Path
import shutil
import subprocess

import pytest

from ascent_core.receiver_clock import sync_max_clock
from ascent_core.service_access import AccessDenied
from runtime import dev_harness as app

BOOT = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
NOW = 1800000000


def test_clock_status_renders_as_live_element():
    if not shutil.which('node'):
        pytest.skip('Node is not installed')
    root = Path(__file__).resolve().parents[1]
    subprocess.run(['node', 'tests/receiver_clock_render.cjs'], cwd=root, check=True, timeout=20)


class Receiver:
    def __init__(self, *, system=NOW, rtc=NOW):
        self.system, self.rtc = system, rtc
        self.commands = []
        self.write_result = {'rc': 0, 'stdout': 'CLOCK_WRITE_COMPLETE\n'}

    def __call__(self, command, timeout):
        self.commands.append(command)
        if 'busybox date' not in command:
            return {'rc': 0, 'stdout': f'{BOOT}\n{self.system}\n{self.rtc}\n'}
        if self.write_result['rc'] == 0:
            self.system = self.rtc = NOW
        return self.write_result


def test_matching_utc_requires_no_clock_step():
    receiver = Receiver()
    assert sync_max_clock(receiver, lambda: None, now=lambda: NOW)['state'] == 'synchronized'
    assert len(receiver.commands) == 1


def test_old_clocks_are_set_and_read_back_under_same_boot():
    receiver = Receiver(system=100, rtc=100)
    result = sync_max_clock(receiver, lambda: None, now=lambda: NOW)
    assert result == {'state': 'synchronized', 'rtc_retention': 'unverified'}
    assert len(receiver.commands) == 3
    assert str(NOW) in receiver.commands[1] and BOOT in receiver.commands[1]
    assert 'hwclock -w -u' in receiver.commands[1]


def test_unknown_write_or_readback_is_not_reported_success():
    receiver = Receiver(system=100, rtc=100)
    receiver.write_result = {'rc': 1, 'stdout': ''}
    with pytest.raises(AccessDenied, match='RECEIVER_CLOCK_WRITE_UNCONFIRMED'):
        sync_max_clock(receiver, lambda: None, now=lambda: NOW)
    assert len(receiver.commands) == 2


def test_pc_clock_invalid_refuses_before_receiver_access():
    receiver = Receiver()
    with pytest.raises(AccessDenied, match='PC_CLOCK_UNTRUSTED'):
        sync_max_clock(receiver, lambda: None, now=lambda: 100)
    assert not receiver.commands


def test_selection_change_before_write_aborts_without_mutation():
    receiver = Receiver(system=100, rtc=100)
    checks = []
    def check():
        checks.append(True)
        if len(checks) == 3:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        sync_max_clock(receiver, check, now=lambda: NOW)
    assert len(receiver.commands) == 1


def test_readback_boot_change_is_unconfirmed():
    receiver = Receiver(system=100, rtc=100)
    def execute(command, timeout):
        result = receiver(command, timeout)
        if len(receiver.commands) == 3:
            result['stdout'] = result['stdout'].replace(BOOT, 'ffffffff-bbbb-4ccc-8ddd-eeeeeeeeeeee')
        return result
    with pytest.raises(AccessDenied, match='RECEIVER_CLOCK_READBACK_UNCONFIRMED'):
        sync_max_clock(execute, lambda: None, now=lambda: NOW)


def test_background_unconfirmed_write_does_not_repeat(monkeypatch):
    target = SimpleNamespace(identity={'device_name': 'Ascent_VRX_max_WF'}, network_target=None)
    monkeypatch.setattr(app, 'SESSION', SimpleNamespace(device=target, generation=1))
    monkeypatch.setattr(app, '_CLOCK_SYNC', {'target': None, 'state': 'not_connected', 'retry_at': 0.0})
    monkeypatch.setattr(app, 'DEVICE_MUTATION_LOCK', threading.Lock())
    monkeypatch.setattr(app, 'DEVICE_OPERATION_STATE', {'active': False})
    monkeypatch.setattr(app, 'HOST_STATE', {'shutting_down': False})
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', True)
    monkeypatch.setattr(app, '_SERVICE_MODE_ENABLED', True)
    attempts = []
    class Service:
        def sync_max_clock(self, *, selection_check):
            selection_check()
            attempts.append(True)
            raise AccessDenied('RECEIVER_CLOCK_WRITE_UNCONFIRMED')
    monkeypatch.setattr(app, '_receiver_service', lambda: Service())
    class Inline:
        def __init__(self, target, **kwargs): self.target = target
        def start(self): self.target()
    monkeypatch.setattr(app.threading, 'Thread', Inline)
    app._clock_sync_tick()
    assert app._clock_sync_status()['state'] == 'write_unconfirmed'
    app._clock_sync_tick()
    assert len(attempts) == 1


def test_previous_selection_cannot_supply_clock_status(monkeypatch):
    target = SimpleNamespace(identity={'device_name': 'Ascent_VRX_max_WF'}, network_target=None)
    session = SimpleNamespace(device=target, generation=3)
    monkeypatch.setattr(app, 'SESSION', session)
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', True)
    monkeypatch.setattr(app, '_SERVICE_MODE_ENABLED', True)
    monkeypatch.setattr(app, '_CLOCK_SYNC', dict(target=target, generation=1, state='synchronized', retry_at=0.0))
    assert app._clock_sync_status()['state'] == 'pending'
    session.generation = 1
    assert app._clock_sync_status()['state'] == 'synchronized'
    monkeypatch.setattr(app, '_SERVICE_MODE_ENABLED', False)
    assert app._clock_sync_status()['state'] == 'not_supported'
