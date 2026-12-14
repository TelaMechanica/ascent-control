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


@pytest.mark.parametrize('fault', ['none', 'host', 'boot', 'client', 'failed_auth', 'stale'])
def test_industrial_record_survives_unit_recovery(context, monkeypatch, fault):
    from dataclasses import replace
    from test_service_p256_keys import key_for, packet
    service, store, selector, transport, _ = context
    target = selector.target = replace(selector.target, device_name='Ascent_VRX', firmware='Ascent_G_Gnd_19_2_14',
                                       hardware='FPV-Ascent-Gnd-485-fixture')
    # Public generator point for a synthetic P-256 credential, never used for SSH.
    point = bytes.fromhex('046b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296'
                          '4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5')
    retained = SimpleNamespace(public_key=key_for(point))
    pin = host_key_fingerprint(retained.public_key)
    server = 'ssh-rsa ' + base64.b64encode(packet(b'ssh-rsa', b'\x01\x00\x01',
                                               b'\x00\x80' + b'\x01' * 255)).decode()
    target = selector.target = replace(target, binding=ReceiverBinding(1, 'industrial', 'transport'))
    previous = ReceiverEnrollment('industrial', server, host_key_fingerprint(public(2)))
    store.save_new(previous)
    before = store._store('industrial')._read()
    transport.authenticated = fault != 'failed_auth'
    transport.key = public(3) if fault == 'host' else server
    if fault == 'boot':
        transport.boots = ['00000000-0000-0000-0000-00000000000' + x for x in '12']
    service._credentials = lambda kind: SimpleNamespace(load=lambda: retained)
    if fault == 'stale':
        def changed(*args):
            selector.target = replace(target, serial_number='another')
            return server
        monkeypatch.setattr(transport, 'observe', changed)
    scoped = service._unit_identity(target)
    if fault == 'none':
        assert service.recover_industrial_enrollment(pin)
        assert store.lookup(scoped) == ReceiverEnrollment(scoped, server, pin)
        assert not service.recover_industrial_enrollment(pin)
        assert service.enrollment_authenticated()
        with service.enrolled(target, key_type=None) as enrollment:
            enrollment.check()
            assert enrollment.credential == retained
    else:
        with pytest.raises(AccessDenied):
            service.recover_industrial_enrollment(host_key_fingerprint(public(4)) if fault == 'client' else pin)
        assert store.lookup(scoped) is None
    assert store._store('industrial')._read() == before
