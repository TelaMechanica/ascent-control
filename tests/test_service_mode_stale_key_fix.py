"""Reproduces the 2026-12-14 Ascent VRX (Gnd485) one-touch VERIFY stale-key trap and
proves the fresh_install fix. See engineering corpus
CLASSIC_VERIFY_BANNER_TIMEOUT_2026-12-14.md (cause #2).

The trap: after first access reinstalls the CURRENT managed ecdsa key, VERIFY followed a
stale enrollment record's fingerprint to a RETAINED, superseded key via
PortableEcdsaStore.load_for_enrollment, authenticated with THAT old key, and the device
(holding the current key) refused it -> publickey denied, record never updated, stuck forever.

The fix: enroll_verify runs only after a fresh first-access install, so it passes
fresh_install=True; VERIFY then loads the CURRENT key (store.load(), never a retained one)
and supersedes the stale record via the controlled replace_after_proof -- only after the
live auth proves the current key on THIS same device (host key unchanged).
"""
import pytest

from ascent_core.service_access import AccessDenied, ReceiverBinding
from ascent_core.service_credentials import CredentialError, ManagedCredential, PortableEcdsaStore
from ascent_core.service_enrollment import ProtectedEnrollments, ReceiverEnrollment
from ascent_core.service_receiver import ReceiverService
from ascent_core.service_records import host_key_fingerprint
from ascent_core.service_target import ReceiverTarget
from test_service_credentials import FakeProtection

# Real, on-curve P-256 public keys (host_key_fingerprint validates the curve point);
# private halves are irrelevant here -- the transport double compares public keys.
_CUR_PUB = 'ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBBHLNbcQed7ZkT4ecxHB+cT5nUCNnVImGN1BXbD+86cn5fAIy+eVA9F/jclf/UfwPJc1CunS2f8Dem5LP31sRq+I='
_OLD_PUB = 'ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBBOLqUrTudLYqFFwmc4CpGvg90f9/HSaa3FHxNWHCp2NtoegczCstu+xBOTe7zlT3dUTlACjvxHWPdYJhnFfLvOw='
HOST_PUB = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBkGwPKGkzIMjqRPcRbekBegEu8/ejboUf2tLRuS1BnZ'
OTHER_HOST_PUB = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAICf9nDyKD4p1iQZ52yOaXpDSXwcoGp8D4zcdY2g2imWP'

CURRENT = ManagedCredential(_CUR_PUB, 'synthetic-ecdsa-private-current')  # key first access (re)installed
OLD = ManagedCredential(_OLD_PUB, 'synthetic-ecdsa-private-old')          # superseded, retained (.bak)


class TrapEcdsaStore(PortableEcdsaStore):
    """Real PortableEcdsaStore subclass: load() = CURRENT, load_for_enrollment(old_fp) = OLD."""
    def __init__(self): pass   # no file I/O; only the two selection methods matter here
    def load(self): return CURRENT
    def load_for_enrollment(self, fingerprint):
        if host_key_fingerprint(CURRENT.public_key) == fingerprint: return CURRENT
        if host_key_fingerprint(OLD.public_key) == fingerprint: return OLD
        raise CredentialError('CREDENTIAL_NOT_PRESENT')


def _classic_target():
    return ReceiverTarget(ReceiverBinding(1, 'classic-container', 'transport'),
                          '192.0.2.2', '192.0.2.1', 1, 'COM1',
                          'Ascent_G_Gnd_19_2_17', 'Ascent_VRX',
                          'synthetic-serial', 'FPV-Ascent-Gnd-485-V1.1-1.0')


class Selector:
    def __init__(self, target): self.target = target
    def capture(self): return self.target
    def check(self, target):
        if self.target != target: raise AccessDenied('RECEIVER_BINDING_CHANGED')
    def check_selection(self, target): self.check(target)


class Transport:
    """Device authorizes ONLY the current key -- authenticating the OLD key is refused,
    exactly the live 'Permission denied (publickey)'."""
    def __init__(self): self.host = HOST_PUB
    def observe(self, target, check): check(); return self.host
    def authenticate(self, target, key, credential, check):
        check()
        if credential.public_key != CURRENT.public_key:
            raise AccessDenied('SSH_READINESS_NOT_VERIFIED')
        return object()
    def consume(self, proof, target, fingerprint, client): pass
    def discard(self, proof): pass


def _service(tmp_path):
    store = ProtectedEnrollments(tmp_path, protector=FakeProtection())
    target = _classic_target()
    service = ReceiverService(selector=Selector(target),
                              credentials=lambda kind: TrapEcdsaStore(),
                              enrollments=store, transport=Transport(), enabled=lambda: True)
    identity = service._record_identity(target)
    # Seed a STALE record: SAME device (host key), OLD client fingerprint.
    store.save_new(ReceiverEnrollment(identity, HOST_PUB, host_key_fingerprint(OLD.public_key)))
    return service, store, identity


def test_stale_record_traps_default_verify_but_fresh_install_recovers(tmp_path):
    service, store, identity = _service(tmp_path)

    # (1) THE TRAP reproduced: default verify follows the stale record to the OLD key;
    #     the device refuses it -> VERIFY fails, record unchanged (the fifth-time loop).
    obs = service.inspect()
    with pytest.raises(AccessDenied, match='SSH_READINESS_NOT_VERIFIED'):
        service.verify(obs['observation_id'], obs['host_fingerprint'], confirmed=True, key_type='ecdsa')
    assert store.lookup(identity).client_fingerprint == host_key_fingerprint(OLD.public_key)

    # (2) THE FIX: fresh_install=True authenticates with the CURRENT key (just installed),
    #     the device accepts it, and the stale record is superseded.
    obs = service.inspect()
    result = service.verify(obs['observation_id'], obs['host_fingerprint'],
                            confirmed=True, key_type='ecdsa', fresh_install=True)
    assert result['ssh_authenticated'] is True
    assert store.lookup(identity).client_fingerprint == host_key_fingerprint(CURRENT.public_key)


def test_replace_after_proof_refuses_a_changed_host_key(tmp_path):
    # Immutability intent preserved: a DIFFERENT device (changed host key) is never
    # silently superseded, even on fresh install.
    service, store, identity = _service(tmp_path)
    other_device = ReceiverEnrollment(identity, OTHER_HOST_PUB, host_key_fingerprint(CURRENT.public_key))
    with pytest.raises(AccessDenied, match='HOST_KEY_CHANGED'):
        store.replace_after_proof(other_device)


def test_factory_fresh_fresh_install_creates_record_without_a_prior(tmp_path):
    # No prior record (factory-fresh unit): fresh_install verifies and creates cleanly.
    store = ProtectedEnrollments(tmp_path, protector=FakeProtection())
    target = _classic_target()
    service = ReceiverService(selector=Selector(target),
                              credentials=lambda kind: TrapEcdsaStore(),
                              enrollments=store, transport=Transport(), enabled=lambda: True)
    identity = service._record_identity(target)
    assert store.lookup(identity) is None
    obs = service.inspect()
    result = service.verify(obs['observation_id'], obs['host_fingerprint'],
                            confirmed=True, key_type='ecdsa', fresh_install=True)
    assert result['ssh_authenticated'] is True
    assert store.lookup(identity).client_fingerprint == host_key_fingerprint(CURRENT.public_key)
