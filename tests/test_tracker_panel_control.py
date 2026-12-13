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
