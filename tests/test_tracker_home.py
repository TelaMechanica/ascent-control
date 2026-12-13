from pathlib import Path
from types import SimpleNamespace

import pytest
from ascent_core.service_access import AccessDenied
from ascent_core.service_receiver import ReceiverService
from ascent_core import tracker_home_worker as worker


class Service:
    def __init__(self, running):
        self.running = running
        self.starts = 0
        self.stops = 0
        self.fail_new = False

    def start(self):
        self.starts += 1
        if self.fail_new and self.starts == 1:
            raise OSError()
        self.running = True

    def stop(self):
        self.stops += 1
        self.running = False


def apply(path, service, *, revision=None, value=None, grid=True, unit='fixture-unit', boot='fixture-boot'):
    return worker.transaction(path, unit, boot, revision, value, lambda: service.running,
                              service.stop, service.start, lambda: grid)


@pytest.mark.parametrize('raw,mode,crsf', [(b'10 -30 crsf-msl\n','fixed',True),
                                           (b'10 egm96\n','egm96',False)])
@pytest.mark.parametrize('running',[True,False])
def test_preserve_policy_and_service_state(tmp_path, raw, mode, crsf, running):
    p=tmp_path/'position.conf'
    p.write_bytes(raw)
    service=Service(running)
    old=apply(p,service)
    result=apply(p,service,revision=old['revision'],value=15.5)
    assert result['home_msl_m']==15.5 and result['geoid_mode']==mode and result['crsf_msl']==crsf
    assert result['readback_verified'] is True and result['running']==running
    assert p.read_bytes().split()[1:]==raw.split()[1:]
    assert (service.stops,service.starts)==(int(running),int(running))
    assert apply(p,service,revision=result['revision'],value=15.5)==result
    assert (service.stops,service.starts)==(int(running),int(running))


def test_missing_config_and_verified_grid(tmp_path):
    p=tmp_path/'position.conf'
    service=Service(False)
    initial=apply(p,service)
    assert initial['home_msl_m'] is None and initial['geoid_mode']=='unset'
    with pytest.raises(worker.Failure,match='GEOID_REQUIRED'):
        apply(p,service,revision=initial['revision'],value=12,grid=False)
    assert not p.exists()
    result=apply(p,service,revision=initial['revision'],value=12,grid=True)
    assert result['geoid_mode']=='egm96' and result['crsf_msl'] is False


def test_cas_rejects_changed_unit_boot_or_config(tmp_path):
    p=tmp_path/'position.conf'; p.write_bytes(b'1 -3\n')
    service=Service(True); initial=apply(p,service)
    for overrides in ({'unit':'other'}, {'boot':'other'}):
        with pytest.raises(worker.Failure,match='CHANGED'):
            apply(p,service,revision=initial['revision'],value=10,**overrides)
    p.write_bytes(b'2 -3\n')
    with pytest.raises(worker.Failure,match='CHANGED'):
        apply(p,service,revision=initial['revision'],value=10)
    assert service.stops==0


def test_failed_start_restores_original_config_and_service(tmp_path):
    p=tmp_path/'position.conf'; raw=b'10 -3 crsf-msl\n'; p.write_bytes(raw)
    service=Service(True); service.fail_new=True; initial=apply(p,service)
    with pytest.raises(worker.Failure,match='PREVIOUS_RESTORED'):
        apply(p,service,revision=initial['revision'],value=15)
    assert service.running and p.read_bytes()==raw and service.starts==2


def test_rejects_symlink_and_invalid_inputs(tmp_path):
    p=tmp_path/'position.conf'; p.symlink_to(tmp_path/'other')
    with pytest.raises(worker.Failure): worker.read_config(p)
    for obj in ('1;command',None,float('nan'),True,float('inf'),100001,10**900):
        assert not worker.elevation(obj)
    for raw in (b'',b'1 egm96 crsf-msl extra\n',b'1 2\n3 4\n',b'1 nonsense\n'):
        with pytest.raises(worker.Failure): worker.config(raw)


def test_host_rejects_unsupported_target_and_arbitrary_request():
    svc=ReceiverService(selector=SimpleNamespace(capture=lambda: SimpleNamespace(
        serial_number='fixture',device_name='other')),credentials=None,enrollments=None,transport=None,enabled=lambda:True)
    with pytest.raises(AccessDenied,match='PROFILE_UNSUPPORTED'):
        svc.tracker_home({'action':'read'},selection_check=lambda:None)
    for bad in ({'action':'read','source':'web'},{'action':'set','home_msl_m':float('nan'),'revision':'a'*64}):
        with pytest.raises(AccessDenied,match='HOME_INVALID'):
            svc.tracker_home(bad,selection_check=lambda:None)


def test_installed_worker_respects_existing_source_transport_bound():
    assert 0 < Path(worker.__file__).stat().st_size <= 8192


def test_existing_protected_key_selected_by_enrollment_with_other_default_store():
    import base64
    from ascent_core.service_access import ReceiverBinding
    from ascent_core.service_enrollment import ReceiverEnrollment
    from ascent_core.service_records import host_key_fingerprint
    from test_service_credentials import synthetic

    saved = synthetic()
    kind, encoded = saved.public_key.split()
    other_blob = bytearray(base64.b64decode(encoded))
    other_blob[-1] ^= 1
    other = SimpleNamespace(public_key=kind+' '+base64.b64encode(other_blob).decode())
    target = SimpleNamespace(binding=ReceiverBinding(1,'fixture','fixture'),
                             device_name='Ascent_VRX_max_WF',firmware='fixture',hardware='fixture',serial_number='fixture')
    record = ReceiverEnrollment('fixture', saved.public_key, host_key_fingerprint(saved.public_key))
    def lookup(identity):
        return record if identity == target.binding.receiver_identity else None
    def do_nothing(_target):
        pass
    from ascent_core.service_credentials import CredentialError
    def load_default(algorithm):
        if algorithm != 'ed25519':
            raise CredentialError('CREDENTIAL_NOT_PRESENT')
        return other
    svc = ReceiverService(selector=SimpleNamespace(check=do_nothing, check_selection=do_nothing),
                          credentials=lambda kind: SimpleNamespace(load=lambda: load_default(kind)),
                          enrollments=SimpleNamespace(lookup=lookup),transport=None,enabled=lambda:True)
    with pytest.raises(AccessDenied,match='ENROLLMENT_CREDENTIAL_CHANGED'):
        with svc.enrolled(target,key_type=None):
            pytest.fail('wrong credential admitted')
    with svc.enrolled(target,key_type=None,retained_stores=(SimpleNamespace(load=lambda: saved),)) as session:
        assert session.target is target and session.credential is saved
        session.check()


def test_tracker_home_embedded_message_broker():
    import shutil
    import subprocess
    node=shutil.which('node')
    if not node:
        pytest.skip('Node unavailable')
    root=Path(__file__).resolve().parents[1]
    subprocess.run([node,'tests/tracker_home_bridge.cjs'],cwd=root,check=True,timeout=10)
