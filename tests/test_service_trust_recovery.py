import base64
import struct
from types import SimpleNamespace

import pytest

from ascent_core.service_access import AccessDenied, ReceiverBinding
from ascent_core.service_enrollment import ProtectedEnrollments, ReceiverEnrollment
from ascent_core.service_receiver import ReceiverService
from ascent_core.service_records import host_key_fingerprint
from ascent_core.service_target import ReceiverTarget
from test_service_credentials import FakeProtection, synthetic


def public(byte):
    raw = struct.pack('>I', 11) + b'ssh-ed25519' + struct.pack('>I', 32) + bytes([byte]) * 32
    return 'ssh-ed25519 ' + base64.b64encode(raw).decode()


class Selector:
    def __init__(self):
        self.target = ReceiverTarget(ReceiverBinding(1, 'shared-container', 'transport'),
            '192.0.2.2', '192.0.2.1', 1, 'COM1', '19.2.17', 'Ascent_VRX_max_WF',
            'synthetic-unit-b', 'synthetic-hardware')
    def capture(self): return self.target
    def check(self, target):
        if self.target != target: raise AccessDenied('RECEIVER_BINDING_CHANGED')
    def check_selection(self, target): self.check(target)


class Transport:
    def __init__(self): self.authenticated = False; self.key = public(8); self.boots = []
    def observe(self, target, check): check(); return self.key
    def authenticate(self, target, key, credential, check):
        check()
        if not self.authenticated: raise AccessDenied('SSH_READINESS_NOT_VERIFIED')
        return object()
    def consume(self, proof, target, fingerprint, client): pass
    def discard(self, proof): pass
    def _run_reviewed_widget_command(self, enrollment, command, timeout):
        assert command == 'cat /proc/sys/kernel/random/boot_id' and timeout == 5
        enrollment.check()
        if not self.authenticated: raise AccessDenied('SSH_READINESS_NOT_VERIFIED')
        return {'rc': 0, 'stdout': self.boots.pop(0) if self.boots else '00000000-0000-0000-0000-000000000001'}


@pytest.fixture
def context(tmp_path):
    store = ProtectedEnrollments(tmp_path, protector=FakeProtection())
    client = synthetic()
    original = ReceiverEnrollment('shared-container', public(9), host_key_fingerprint(client.public_key))
    store.save_new(original)
    selector, transport = Selector(), Transport()
    service = ReceiverService(selector=selector, credentials=lambda kind: SimpleNamespace(load=lambda: client),
                              enrollments=store, transport=transport, enabled=lambda: True)
    return service, store, selector, transport, original


def test_separate_unit_recovery_requires_confirmation_and_authentication(context):
    service, store, selector, transport, original = context
    with pytest.raises(AccessDenied, match='HOST_KEY_CHANGED'): service.inspect()
    observation = service.inspect(allow_recovery=True)
    assert observation['trust_recovery']
    with pytest.raises(AccessDenied, match='CONFIRMATION_REQUIRED'):
        service.verify(observation['observation_id'], observation['host_fingerprint'], confirmed=False)
    assert store.lookup(original.receiver_identity) == original
    with pytest.raises(AccessDenied, match='SSH_READINESS_NOT_VERIFIED'):
        service.verify(observation['observation_id'], observation['host_fingerprint'], confirmed=True)
    assert store.lookup(original.receiver_identity) == original
    observation = service.inspect(allow_recovery=True)
    transport.authenticated = True
    assert service.verify(observation['observation_id'], observation['host_fingerprint'], confirmed=True)['ssh_authenticated']
    assert store.lookup(original.receiver_identity) == original
    assert store.lookup(service._unit_identity(selector.target)).host_public_key == public(8)
    assert service.inspect()['trusted_record_present']
    with service.enrolled(selector.target, key_type='ed25519') as enrollment:
        assert enrollment.host_public_key == public(8)
        enrollment.check()


def test_shared_container_preserves_original_and_scoped_key_mismatch_fails_closed(context):
    from dataclasses import replace
    service, store, selector, transport, original = context
    observation = service.inspect(allow_recovery=True)
    transport.authenticated = True
    service.verify(observation['observation_id'], observation['host_fingerprint'], confirmed=True)
    recovered = selector.target
    transport.key = public(10)
    with pytest.raises(AccessDenied, match='HOST_KEY_CHANGED'): service.inspect(allow_recovery=True)
    selector.target = replace(recovered, serial_number='synthetic-unit-a')
    transport.key = original.host_public_key
    assert service.inspect()['trusted_record_present']
    with service.enrolled(selector.target, key_type='ed25519') as enrollment:
        assert enrollment.host_public_key == original.host_public_key


def test_selection_change_aborts_recovery(context):
    service, store, selector, transport, original = context
    observation = service.inspect(allow_recovery=True)
    selector.target = None
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        service.verify(observation['observation_id'], observation['host_fingerprint'], confirmed=True)
    assert store.lookup(original.receiver_identity) == original


def test_confirmation_must_match_and_cannot_be_replayed(context):
    service, store, selector, transport, original = context
    observation = service.inspect(allow_recovery=True)
    with pytest.raises(AccessDenied, match='FINGERPRINT_CONFIRMATION_CHANGED'):
        service.verify(observation['observation_id'], 'SHA256:wrong', confirmed=True)
    with pytest.raises(AccessDenied, match='OBSERVATION_EXPIRED'):
        service.verify(observation['observation_id'], observation['host_fingerprint'], confirmed=True)
    assert store.lookup(original.receiver_identity) == original
    assert store.lookup(service._unit_identity(selector.target)) is None


def test_missing_unit_identity_blocks_recovery(context):
    from dataclasses import replace
    service, store, selector, transport, original = context
    selector.target = replace(selector.target, serial_number=None)
    with pytest.raises(AccessDenied, match='RECOVERY_RECEIVER_IDENTITY_REQUIRED'):
        service.inspect(allow_recovery=True)
    assert store.lookup(original.receiver_identity) == original


def test_boot_change_aborts_recovery(context):
    service, store, selector, transport, original = context
    observation = service.inspect(allow_recovery=True)
    transport.authenticated = True
    transport.boots = ['00000000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-000000000002']
    with pytest.raises(AccessDenied, match='RECOVERY_BOOT_CHANGED'):
        service.verify(observation['observation_id'], observation['host_fingerprint'], confirmed=True)
    assert store.lookup(original.receiver_identity) == original
    assert store.lookup(service._unit_identity(selector.target)) is None

@pytest.mark.parametrize('rc,stdout,reason', [
    (255, '', 'SSH_READINESS_NOT_VERIFIED'),
    (1, '', 'RECOVERY_BOOT_UNVERIFIED'),
    (0, 'invalid boot id', 'RECOVERY_BOOT_UNVERIFIED'),
])
def test_recovery_preserves_transport_and_boot_failure_categories(context, rc, stdout, reason):
    service, store, selector, transport, original = context
    def boot_read(enrollment, command, timeout):
        assert command == 'cat /proc/sys/kernel/random/boot_id' and timeout == 5
        return {'rc': rc, 'stdout': stdout}
    transport._run_reviewed_widget_command = boot_read
    observation = service.inspect(allow_recovery=True)
    with pytest.raises(AccessDenied, match='^' + reason + '$'):
        service.verify(observation['observation_id'], observation['host_fingerprint'], confirmed=True)
    assert store.lookup(original.receiver_identity) == original
    assert store.lookup(service._unit_identity(selector.target)) is None


def test_scoped_reverification_rejects_changed_host(context):
    service, store, selector, transport, original = context
    observed = service.inspect(allow_recovery=True)
    transport.authenticated = True
    service.verify(observed['observation_id'], observed['host_fingerprint'], confirmed=True)
    assert service.enrollment_authenticated()
    transport.key = public(10)
    with pytest.raises(AccessDenied, match='HOST_KEY_CHANGED'):
        service.enrollment_authenticated()


def test_prior_record_changed_during_proof(context, monkeypatch):
    service, store, selector, transport, original = context
    observed = service.inspect(allow_recovery=True)
    transport.authenticated = True
    lookup = store.lookup

    def consume(*args):
        monkeypatch.setattr(store, 'lookup', lambda key: None if key == original.receiver_identity else lookup(key))

    monkeypatch.setattr(transport, 'consume', consume)
    with pytest.raises(AccessDenied, match='RECEIVER_ENROLLMENT_CHANGED'):
        service.verify(observed['observation_id'], observed['host_fingerprint'], confirmed=True)
    assert lookup(service._unit_identity(selector.target)) is None


def test_manual_recovery_prompts():
    import shutil
    import subprocess
    from pathlib import Path

    if not shutil.which('node'):
        pytest.skip('Node required for the manual recovery panel')
    subprocess.run(['node', 'tests/service_mode_tofu.cjs'], check=True, cwd=Path(__file__).resolve().parents[1])
