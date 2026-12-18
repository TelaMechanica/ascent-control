"""Exercise the actual receiver payload with a local station and synthetic /proc."""
import json
import os
import subprocess
import sys
import time
import pytest
from ascent_core.service_receiver import _TRACKER_PANEL_PROGRAM

pytestmark = pytest.mark.skipif(sys.platform != 'linux', reason='Linux receiver fixture')
BOOT = '12345678-1234-1234-1234-123456789abc'


@pytest.fixture
def station(tmp_path):
    for name in ('proc/1/fd','proc/sys/kernel/random','runtime','tracker','stage'):
        (tmp_path/name).mkdir(parents=True)
    (tmp_path/'proc/sys/kernel/random/boot_id').write_text(BOOT)
    (tmp_path/'tracker/S99ztracker').touch()
    (tmp_path/'hook').symlink_to(tmp_path/'tracker/S99ztracker')
    (tmp_path/'proc/1/fd/1').symlink_to('/dev/ttyS0')
    (tmp_path/'tracker/tracker-ingress').touch()
    (tmp_path/'gui').touch()
    (tmp_path/'proc/1/exe').symlink_to(tmp_path/'tracker/tracker-ingress')
    (tmp_path/'lock').write_text('tracker:1')
    (tmp_path/'station_msl.py').write_text("""
from pathlib import Path
base = Path.cwd()
ROOT, RUNTIME, HOOK, PROC = [base/x for x in ('tracker','runtime','hook','proc')]
def read_config(): return b'5 0'
def parse_config(raw): return (5,0,False)
def runtime_state(): return (True,5) if (base/'lock').exists() else (False,None)
def swap(path):
    exe = PROC/'1/exe'
    exe.unlink()
    exe.symlink_to(path)
def stop():
    assert HOOK.is_symlink()
    (base/'lock').unlink(missing_ok=True)
    swap(base/'gui')
    if (base/'fail-stop').exists(): raise OSError()
def start(expected):
    assert expected==5 and HOOK.is_symlink()
    (base/'lock').write_text('tracker:1')
    swap(ROOT/'tracker-ingress')
    if (base/'fail-start').exists(): raise OSError()
""")
    def run(action, sources=None, age=0, boot=BOOT):
        (tmp_path/'runtime/status.json').write_text(json.dumps(dict(schema='ascent.tracker.sources.v1',
            sources=[] if sources is None else sources,observed_at=time.time()-age)))
        script = _TRACKER_PANEL_PROGRAM.decode().replace('/tmp/esp/lock',str(tmp_path/'lock')).replace(
            '/ar8030soc/GlassesUI',str(tmp_path/'gui')).replace('/ar8030soc/fw',str(tmp_path/'stage')).replace(
            "['pidof','esp_upgrade']", "['false']")
        result=subprocess.run([sys.executable,'-Bs','-',action,boot],input=script,text=True,
            cwd=tmp_path,capture_output=True,timeout=5)
        assert not result.stderr
        return result.stdout.strip()
    return run


def test_control_roundtrip(station,tmp_path):
    assert len(_TRACKER_PANEL_PROGRAM) < 8192
    assert station('pause')=='PAUSED'
    assert not (tmp_path/'hook').exists() and not (tmp_path/'lock').exists()
    assert station('pause')=='UNVERIFIED'
    assert station('resume')=='RESUMED'
    assert (tmp_path/'hook').resolve()==tmp_path/'tracker/S99ztracker'
    assert (tmp_path/'lock').read_text()=='tracker:1'


def test_rejects_unsafe_pause(station,tmp_path):
    assert station('pause',sources=[{}])=='ACTIVE'
    assert station('pause',age=20)=='UNVERIFIED'
    assert station('pause',boot='other')=='UNVERIFIED'
    (tmp_path/'stage/esp_fw_1_19_0.bin').touch()
    assert station('pause')=='UNVERIFIED'
    assert (tmp_path/'hook').is_symlink() and (tmp_path/'lock').exists()


def test_rollback(station,tmp_path):
    failure=tmp_path/'fail-stop'
    failure.touch()
    assert station('pause')=='ROLLED_BACK'
    assert (tmp_path/'hook').is_symlink() and (tmp_path/'lock').exists()
    failure.unlink()
    assert station('pause')=='PAUSED'
    (tmp_path/'fail-start').touch()
    assert station('resume')=='ROLLED_BACK'
    assert not (tmp_path/'hook').exists() and not (tmp_path/'lock').exists()


def test_field_staging_checks_hardware_binding_and_exact_readback():
    from contextlib import nullcontext
    from types import SimpleNamespace
    from ascent_core.service_receiver import ReceiverService
    from ascent_core.service_access import AccessDenied
    binding = SimpleNamespace(receiver_identity='fixture', selection_epoch=4)
    target = SimpleNamespace(binding=binding, serial_number='fixture', device_name='Ascent_VRX_Max_WF',
                             hardware='fixture', firmware='fixture', host='fixture', source_ip='fixture')
    fields = ['receiver.mode', 'tracker.sources', 'tracker.link', 'none']
    calls = []
    reply = dict(rc=0, stdout=json.dumps(dict(persistent=True, fields=fields)))
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, enabled=lambda: True, transport=SimpleNamespace(
                                  _run_reviewed_widget_command=lambda e, cmd, timeout: calls.append(cmd) or reply))
    service.enrolled = lambda *a, **k: nullcontext(SimpleNamespace(check=lambda: None))
    def stage(**kwargs):
        request = dict(reviewed_target=service._widget_target_document(target), binding=binding,
                       boot_id=BOOT, fields=fields)
        service.stage_panel_fields(**dict(request, **kwargs))
    for change in (dict(binding=None), dict(fields=['unknown']*3), dict(boot_id='old')):
        with pytest.raises(AccessDenied):
            stage(**change)
    target.device_name = 'Ascent_VRX_Pro'
    with pytest.raises(AccessDenied):
        stage()
    assert not calls
    target.device_name = 'Ascent_VRX_Max_HF'
    stage()
    assert BOOT in calls[0] and 'save_field_layout(' in calls[0]
    assert 'read_pairing()' not in calls[0]
    for raw in ('', '{}', json.dumps(dict(staged=True, fields=fields)),
                json.dumps(dict(persistent=True, fields=list(reversed(fields))))):
        reply['stdout'] = raw
        with pytest.raises(AccessDenied):
            stage()


def test_panel_options_verifies_exact_build_revision_and_readback(monkeypatch, tmp_path):
    from contextlib import nullcontext
    from hashlib import sha256
    import shlex
    from types import SimpleNamespace
    from ascent_core import service_receiver as host
    from ascent_core.service_access import AccessDenied

    binding = SimpleNamespace(receiver_identity='fixture', selection_epoch=4)
    target = SimpleNamespace(binding=binding, serial_number='fixture', device_name='Ascent_VRX_Max_WF',
                             hardware='fixture', firmware='fixture', host='fixture', source_ip='fixture')
    initial = dict(revision='a'*64, digest='d'*64, generation=7, buttons=[0]*5, fields=[4,7,8,5],
                   costume='C01', factory='1.18.4')
    values = [2,3,4,6,10,1,6,0,8]
    updated = dict(initial, revision='b'*64, generation=8, buttons=values[:5], fields=values[5:])
    bridge = tmp_path / 'panel_station.py'
    bridge.write_text(f"""def panel_options(expected=None, selectors=None):
    if expected is None:
        return {initial!r}
    if expected != {'a'*64!r} or selectors != {values!r}:
        raise ValueError()
    return {updated!r}
""")
    monkeypatch.setattr(host, '_PANEL_STATION_SHA256', sha256(bridge.read_bytes()).hexdigest())
    calls = []
    replies = []

    def run(enrollment, command, timeout):
        assert BOOT in command and '/proc/sys/kernel/random/boot_id' in command
        assert 'panel-reply.sock' in command and '/dev/' not in command
        args = shlex.split(command.split('exec "$root/python/bin/python3.11" ', 1)[1])
        calls.append(args[-1])
        if replies:
            return dict(rc=0, stdout=json.dumps(replies.pop(0)))
        response = subprocess.run([sys.executable, *args], cwd=tmp_path, text=True, capture_output=True)
        return dict(rc=response.returncode, stdout=response.stdout)

    enabled = True
    service = host.ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
        enrollments=None, enabled=lambda: enabled, transport=SimpleNamespace(_run_reviewed_widget_command=run))
    service.enrolled = lambda *a, **k: nullcontext(SimpleNamespace(check=lambda: None))
    def request(**changes):
        return service.panel_options(**dict(dict(reviewed_target=service._widget_target_document(target),
                                                binding=binding, boot_id=BOOT), **changes))

    change = dict(expected=initial['revision'], selectors=values)
    assert host._valid_panel_selectors(values[:-1] + [9])  # Picker short name
    for invalid in (dict(binding=None), dict(boot_id='old'), dict(expected='x', selectors=values),
                    dict(expected=initial['revision']), dict(selectors=values),
                    dict(change, selectors=[True]+values[1:]), dict(change, selectors=values[:-1]+[10])):
        with pytest.raises(AccessDenied):
            request(**invalid)
    enabled = False
    with pytest.raises(AccessDenied):
        request()
    enabled = True
    target.device_name = 'Ascent_VRX_Pro'
    with pytest.raises(AccessDenied):
        request()
    target.device_name = 'Ascent_VRX_Max_HF'
    assert not calls
    assert request() == dict(initial, writable=False)
    for pin in (None, ('C01','1.18.5',initial['digest']), ('C02','1.18.4',initial['digest']),
                ('C01','1.18.4',initial['digest'][:-1]+'e')):
        monkeypatch.setattr(host, '_APPROVED_PANEL_OPTIONS', frozenset([pin]))
        with pytest.raises(AccessDenied):
            request(**change)
    assert all('["panel_options"]()' in cmd for cmd in calls)
    monkeypatch.setattr(host, '_APPROVED_PANEL_OPTIONS', frozenset([('C01','1.18.4',initial['digest'])]))
    assert request() == dict(initial, writable=True)
    for bad in (dict(revision='c'*64), dict(generation=0xffffffff), dict(extra='unexpected'),
                dict(buttons=[True]*5), dict(fields=[10]*4), dict(generation=False)):
        replies.append(dict(initial, **bad))
        with pytest.raises(AccessDenied):
            request(**change)
        assert '["panel_options"]()' in calls[-1]
    for bad in (dict(generation=9), dict(revision=initial['revision']), dict(costume='C02'),
                dict(buttons=[0]*5), dict(fields=[0]*4), dict(digest='e'*64)):
        replies.extend([initial,dict(updated, **bad)])
        with pytest.raises(AccessDenied):
            request(**change)
    # Execute the emitted Python for the read, CAS save and stale readback.
    with pytest.raises(AccessDenied):
        request(**change)
    assert sum('["panel_options"]()' not in cmd for cmd in calls[-3:]) == 1
    replies.extend([initial, updated, updated])
    assert request(**change) == dict(updated, writable=True)
    bridge.write_text('raise RuntimeError()')
    with pytest.raises(AccessDenied):
        request()
