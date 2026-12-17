"""Simulated boot continuity during Picker upgrade."""
from ascent_core import picker_unload
from ascent_core.service_receiver import ReceiverService


def test_picker_waits_for_runtime_after_staging(monkeypatch):
    svc = ReceiverService(selector=None, credentials=None, enrollments=None, transport=None, enabled=lambda: True)
    version = picker_unload.CLASSIC_VERSION
    monkeypatch.setattr(picker_unload, 'read_classic_picker_kit', lambda lib: b'fixture')
    monkeypatch.setattr(picker_unload, 'read_classic_picker_transitions', lambda lib: {'osd': ()})
    svc._classic_host_version = lambda *a: '1.2.13'
    svc._classic_widget_host_step = lambda *a, **k: 'CLASSIC_WIDGET_STARTUP_VERIFIED'
    svc._classic_picker_step = lambda *a: 'PICKER_CLASSIC_LOAD_STAGED'
    states = iter([dict(load_available=True), dict(restart_required=True, version=version),
                   dict(state='Loaded', version=version)])
    svc.picker_classic_inventory = lambda **kw: dict(shared_layout_verified=True, **next(states))
    assert svc.apply_picker_classic_action(reviewed_target=None, library=None, boot_id='boot', action='install') is None
    assert next(states, None) is None


def test_old_supervisor_handover_is_singleton_and_stops_on_unload(tmp_path):
    import hashlib
    import subprocess
    import sys
    import time
    import pytest
    from ascent_core.receiver_ssh import _picker_handover_command
    if sys.platform != 'linux':
        pytest.skip('Requires /proc')
    root = tmp_path / 'usrdata/ascent/native-widgets-v1'
    root.mkdir(parents=True)
    lock = tmp_path / 'ascent-native-supervisor'
    lock.mkdir()
    marker = root.parent / 'widget_state/picker.enabled'
    marker.parent.mkdir()
    marker.touch()
    (root / '.enabled').touch()
    claim = tmp_path / 'ascent-picker-current-boot'
    host = root / 'native-start.sh'
    host.write_text('while :; do sleep 1; done\n')
    digest = lambda f: hashlib.sha256(f.read_bytes()).hexdigest()
    pair = picker_unload.classic_pair()
    script = _picker_handover_command(pair, '/usrdata/ascent/native-widgets-v1', 'test -f "$root/boot"')
    script = script.replace('/tmp/ascent-', str(tmp_path / 'ascent-')).replace('/usrdata/', str(tmp_path) + '/usrdata/')
    script = script.replace('df26872db8fec9520523a45f4394be6fef504140c3499b9e27e8237f40ce3507', digest(host))
    (root.parent / '.picker-release-v1').write_text(pair.document)
    events = tmp_path / 'events'
    for name, pin in pair.files.items():
        path = root / name
        path.write_text(f'#!/bin/sh\necho {name} >> "{events}"\nexec sleep 30\n')
        path.chmod(0o700)
        script = script.replace(pin, digest(path))
    def attempt():
        subprocess.run(['/bin/sh', '-c', script], check=True, timeout=3)
        time.sleep(.25)
    with subprocess.Popen(['/bin/sh', str(host), 'supervise']) as proc:
        try:
            (lock / 'pid').write_text(str(proc.pid))
            time.sleep(.1)
            (root / 'boot').touch()
            attempt()
            assert not events.exists()  # ordinary owner
            host.unlink()
            host.write_text('new host')
            (root / 'boot').unlink()
            attempt()
            assert not events.exists() and not claim.exists()
            (root / 'boot').touch()
            attempt()
            attempt()
            assert sorted(events.read_text().splitlines()) == ['ascent_picker_overlay', 'ascent_picker_rt']
            assert claim.is_dir() and proc.poll() is None
            marker.unlink()
            for _ in range(60):
                if not claim.exists():
                    break
                time.sleep(.1)
            assert not claim.exists() and proc.poll() is None
        finally:
            marker.unlink(missing_ok=True)
            proc.terminate()
