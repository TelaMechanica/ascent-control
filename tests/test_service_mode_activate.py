"""One-button Service Mode activation, orchestrator-backed (public wiring).

These test the WIRING in dev_harness that composes the bench-proven orchestrator
(ascent_core.service_mode_orchestrator, covered standalone by
test_service_mode_orchestrator.py) onto the public primitives. The properties that
matter here, each one a codex static-review finding:

 * finding 1: verify() authenticates against a FRESH observation taken AFTER the
   key is installed -- never a stale pre-install one -- and first access is never
   attempted when the firmware is not qualified.
 * finding 3: a verify failure after install is reported as a receiver that MAY
   hold leftover state (RECOVERY_REQUIRED -> receiver_modified), and a pre-install
   failure as a receiver that was not modified; the only trust-writing path
   (verify) must not have completed in either failure.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'runtime'))
import dev_harness as app  # noqa: E402
from ascent_core.service_access import AccessDenied  # noqa: E402

VALID = {'device_id': 'rx1', 'device_name': 'Ascent_VRX_max_HF',
         'firmware': 'Ascent_VRX_Max_19_2_14'}            # in the validated set
UNQUALIFIED = {'device_id': 'rx9', 'device_name': 'Ascent_VRX_max_HF',
               'firmware': 'Ascent_VRX_Max_99_9_9'}       # recognised MAX platform,
                                                           # unlisted version -> attemptable
UNRECOGNISED = {'device_id': 'rxX', 'device_name': 'Totally_Unknown_Box',
                'firmware': 'Mystery_1_0_0'}               # no recognised platform at all


class _Store:
    def status(self): return {'credential_present': True}
    def load(self): return type('K', (), {'public_key': 'ssh-ed25519 AAAASYNTH test'})()


class _Service:
    """Trusted-host SDK double. Hands out a FRESH observation id on every inspect()
    so a test can prove verify() used the one taken adjacent to it."""
    def __init__(self, *, verify_raises=False, trusted=False, log=None,
                 inspect_exc=None):
        self.verify_raises = verify_raises
        self.trusted = trusted
        self.inspect_calls = 0
        self.verify_token = None
        self.records = []
        self._log = log if log is not None else []
        # When set, inspect() raises this instead of returning -- the shape of a
        # receiver whose SSH identity changed (HOST_KEY_CHANGED) or an unreachable
        # one. Used by the Tier A/B collaborator tests below.
        self._inspect_exc = inspect_exc

    def inspect(self):
        self.inspect_calls += 1
        self._log.append(('inspect', self.inspect_calls))
        if self._inspect_exc is not None:
            raise self._inspect_exc
        return {'observation_id': f'obs-{self.inspect_calls}',
                'host_fingerprint': 'SHA256:synthetic', 'host_key_algorithm': 'ssh-ed25519',
                'receiver_name': 'TestRX', 'firmware': '19.2.14', 'ssh_authenticated': False,
                'trusted_record_present': self.trusted}

    def enrollment_authenticated(self):
        # already_verified() now probes real publickey auth instead of a local record;
        # the double mirrors that with the same trusted flag inspect() reports.
        return self.trusted

    def verify(self, observation_id, fingerprint, *, confirmed, key_type='ed25519', fresh_install=False):
        self.verify_token = observation_id
        self.verify_fresh_install = fresh_install   # one-touch enroll_verify must pass True
        self._log.append(('verify', observation_id))
        if self.verify_raises:
            raise AccessDenied('RECEIVER_SSH_AUTH_FAILED')
        res = {'ssh_authenticated': True, 'trust_record_saved': True, 'receiver_name': 'TestRX'}
        self.records.append(res)
        return res


def _wire(monkeypatch, *, target=VALID, verify_raises=False, trusted=False,
          install_result=None, ready=True, inspect_exc=None):
    log = []
    svc = _Service(verify_raises=verify_raises, trusted=trusted, log=log,
                   inspect_exc=inspect_exc)
    monkeypatch.setattr(app, '_receiver_service', lambda: svc)
    monkeypatch.setattr(app, '_service_mode_identify', lambda: dict(target))
    monkeypatch.setattr(app, '_service_mode_correlated_adapter',
                        lambda: {'ifindex': 29, 'ready': ready})
    monkeypatch.setattr(app, '_selected_service_credential', lambda kind: _Store())
    from ascent_core import first_access as fa
    installed = install_result if install_result is not None else {
        'ok': True, 'installed': 1, 'platform': 'max', 'detail': 'installed'}

    def _install(**kw):
        log.append(('install_key', kw.get('target')))
        return dict(installed)
    monkeypatch.setattr(fa, 'install_key', _install)
    return svc, log


@pytest.fixture(autouse=True)
def _isolate_service_mode_audit(monkeypatch, tmp_path):
    """Keep the durable audit write (Tier A) out of the source tree.

    Activation now records every outcome via operation_audit, whose default path
    resolves under the runtime data dir. Redirect it to a per-test temp file so no
    test in this module writes into runtime/ (the runtime-inventory check scans it)
    and so the audit test reads back exactly its own run."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    import operation_audit
    monkeypatch.setattr(operation_audit, 'audit_path',
                        lambda: tmp_path / 'service_mode_audit.jsonl')


def test_success_records_trust_and_verifies_against_a_fresh_observation(monkeypatch):
    svc, log = _wire(monkeypatch)
    result = app.local_service_activate({})
    assert result['ok'] is True
    assert result['verification']['receiver_name'] == 'TestRX'
    assert len(svc.records) == 1                      # trust recorded only via verify()
    # THE FIX, proven strictly: the observation verify() used must come from an
    # inspect() that ran AFTER install_key. Each inspect() hands out obs-<N> with N
    # incrementing, so if verify's N does not exceed the number of inspects taken
    # BEFORE install, verify reused a stale pre-install observation. (The weaker
    # "verify used the last observation" assertion passes even then, which is why it
    # is not used here.)
    kinds = [e[0] for e in log]
    install_i = kinds.index('install_key')
    inspects_before_install = sum(1 for e in log[:install_i] if e[0] == 'inspect')
    assert svc.verify_token is not None
    verify_n = int(svc.verify_token.split('-')[1])
    assert verify_n > inspects_before_install, 'verify() used a stale pre-install observation'
    assert any(e[0] == 'inspect' for e in log[install_i + 1:]), 'no fresh observation after install'


def test_unlisted_firmware_on_a_recognised_platform_now_attempts(monkeypatch):
    # OPERATOR DECISION 2026-12-14: the firmware-version gate that refused to attempt
    # one-touch on an unlisted-but-recognised firmware is removed. A factory-fresh
    # unit whose exact version has no evidence row still ATTEMPTS first access --
    # settled by the live result -- with no "acknowledge this is unproven" modal.
    svc, log = _wire(monkeypatch, target=UNQUALIFIED)
    result = app.local_service_activate({})
    assert result['ok'] is True                           # proceeds, not blocked
    assert any(e[0] == 'install_key' for e in log)        # first access was attempted
    assert svc.verify_token is not None                   # and the live verify ran


def test_unrecognised_device_still_blocks_before_any_first_access(monkeypatch):
    # The remaining floor is device IDENTITY, not firmware version: a device whose
    # platform is not recognised at all fails closed before any first access, because
    # there are no platform-aware enrollment commands to run on it.
    svc, log = _wire(monkeypatch, target=UNRECOGNISED)
    result = app.local_service_activate({})
    assert result['ok'] is False
    assert result['state'] == 'BLOCKED'
    assert not any(e[0] == 'install_key' for e in log)   # the exploit never fired
    assert svc.verify_token is None and svc.records == []


def test_verify_failure_after_install_reports_modified_and_writes_no_record(monkeypatch):
    svc, log = _wire(monkeypatch, verify_raises=True)
    result = app.local_service_activate({})
    assert result['ok'] is False
    assert result['state'] == 'RECOVERY_REQUIRED'         # may hold leftover state
    assert result['receiver_modified'] is True and result['modification_state'] == 'modified'
    assert svc.records == []                               # trust never recorded
    assert any(e[0] == 'install_key' for e in log)        # but the key WAS installed


def test_pre_shell_failure_leaves_receiver_unmodified(monkeypatch):
    # No root shell (uid=0 not confirmed): the authorized_keys append provably never
    # ran, so "not modified" is an evidenced claim, not a guess.
    svc, log = _wire(monkeypatch, install_result={'ok': False, 'stage': 'privilege',
                                                  'detail': 'uid=0 not confirmed'})
    result = app.local_service_activate({})
    assert result['ok'] is False and result['state'] == 'BLOCKED'
    assert result['modification_state'] == 'untouched'
    assert result['receiver_modified'] is False
    assert svc.verify_token is None and svc.records == []


def test_write_stage_failure_reports_modified(monkeypatch):
    # install_key reached 'verify_install': the authorized_keys append RAN and its
    # readback failed. The receiver WAS modified; never report it untouched.
    svc, log = _wire(monkeypatch, install_result={'ok': False, 'stage': 'verify_install',
                                                  'installed': 0, 'detail': 'readback != 1'})
    result = app.local_service_activate({})
    assert result['ok'] is False and result['state'] == 'BLOCKED'
    assert result['modification_state'] == 'modified'
    assert result['receiver_modified'] is True


def test_shell_stage_failure_reports_unknown_not_unmodified(monkeypatch):
    # A root session was obtained (stage 'root_home') but the write outcome is not
    # evidenced. Must be 'unknown' -- never asserted as untouched.
    svc, log = _wire(monkeypatch, install_result={'ok': False, 'stage': 'root_home',
                                                  'detail': 'home not reported'})
    result = app.local_service_activate({})
    assert result['ok'] is False and result['state'] == 'BLOCKED'
    assert result['modification_state'] == 'unknown'
    assert result['receiver_modified'] is True          # not-modified is never asserted here


def test_already_enrolled_reverifies_without_reinstalling(monkeypatch):
    svc, log = _wire(monkeypatch, trusted=True)
    result = app.local_service_activate({})
    assert result['ok'] is True
    assert result['already_verified'] is True
    assert not any(e[0] == 'install_key' for e in log)    # idempotent: no second key


def test_declined_elevation_is_operator_blocked_not_a_fault(monkeypatch):
    svc, log = _wire(monkeypatch, ready=False)
    monkeypatch.setattr(app, '_configure_rndis_elevated',
                        lambda *a, **k: (_ for _ in ()).throw(
                            app.ElevationDeclined('the elevation prompt was dismissed')))
    result = app.local_service_activate({})
    assert result['ok'] is False
    assert result['state'] == 'BLOCKED'
    assert result['failure_class'] == 'OPERATOR_DECLINED'
    assert not any(e[0] == 'install_key' for e in log)


# -- 0.50.3 Tier A+B collaborators: durable audit, host-key recovery, live probe -- #
#
# All three are host-side or read-only: no device write, no command execution. They
# are wired in _build_activation_orchestrator; these prove the wiring, not the
# orchestrator logic (which test_activation_orchestrator.py covers standalone).


def test_activation_outcome_is_written_to_the_durable_audit(monkeypatch):
    # Tier A audit_sink: every activation lands in the append-only operation audit
    # that survives the backend exiting. Before this it lived only in a Python list
    # that died with the process -- the exact gap that once left a destroyed managed
    # credential with no record of the attempt, the outcome, or the decision. (The
    # audit path is redirected to a temp file by the autouse fixture above.)
    import operation_audit
    svc, log = _wire(monkeypatch)
    result = app.local_service_activate({})
    assert result['ok'] is True
    acts = [r for r in operation_audit.read_all()
            if r.get('operation') == 'service_mode_activation']
    assert len(acts) == 1
    assert acts[0]['outcome'] == 'VERIFIED'            # the terminal outcome, recorded
    assert acts[0]['device']['device_id'] == 'rx1'     # the device identity, recorded
    # key material is never written, whatever the record carried
    blob = str(acts[0])
    assert 'private_key' not in blob and 'AAAASYNTH' not in blob


def test_host_key_change_on_auth_failure_withdraws_the_leftover_state_alarm(monkeypatch):
    # Tier A host_key_matches: when authentication fails AND the receiver's SSH host
    # key has changed, our authorized_keys line and the host key moved together -- a
    # firmware upgrade replaced the rootfs -- so nothing we installed persists. The
    # honest report is BLOCKED (a prerequisite changed), NOT RECOVERY_REQUIRED ("go
    # remove a key"), because there is nothing left to remove. Without this
    # collaborator wired, the same failure would report RECOVERY_REQUIRED.
    from ascent_core.service_access import AccessDenied
    svc, log = _wire(monkeypatch, trusted=True,
                     inspect_exc=AccessDenied('HOST_KEY_CHANGED'))
    result = app.local_service_activate({})
    assert result['ok'] is False
    assert result['state'] == 'BLOCKED'
    assert result['state'] != 'RECOVERY_REQUIRED'


def test_unknown_firmware_is_settled_by_live_readonly_ssh_observation(monkeypatch):
    # Tier B probe_ssh: a firmware the table has never seen (stage2 UNKNOWN) is no
    # longer a dead end when the unit itself answers. The transport is up, so the
    # receiver is asked -- a read-only SSH handshake, NO command executed -- and a
    # reachable sshd upgrades UNKNOWN -> supported. First access IS qualified here,
    # so the firmware gate is the only thing in the way and observation clears it.
    from ascent_core import service_firmware as sf
    monkeypatch.setattr(sf, 'stage2_supported', lambda name, fw: None)
    svc, log = _wire(monkeypatch)                      # VALID: stage1_supported True
    result = app.local_service_activate({})
    assert result['ok'] is True                        # impossible before the probe existed
    fw = next((s for s in (result.get('steps') or []) if s.get('step') == 'FIRMWARE'), None)
    assert fw is not None and fw.get('evidence') == 'observed'   # settled by measurement


def test_unknown_firmware_without_a_reachable_sshd_stays_blocked(monkeypatch):
    # The other side of the probe: UNKNOWN firmware with NO answering sshd is not
    # upgraded, and the exploit is never fired on an unproven firmware.
    from ascent_core.service_access import AccessDenied
    from ascent_core import service_firmware as sf
    monkeypatch.setattr(sf, 'stage2_supported', lambda name, fw: None)
    svc, log = _wire(monkeypatch,
                     inspect_exc=AccessDenied('RECEIVER_SSH_UNREACHABLE'))
    result = app.local_service_activate({})
    assert result['ok'] is False and result['state'] == 'BLOCKED'
    assert not any(e[0] == 'install_key' for e in log)   # unproven firmware, exploit withheld


# -- A6 regression: desktop disable/re-enable preserves enrollment -- #
#
# Reconciliation matrix A6: the recovered USB/trust-recovery work edits the service
# modules, so the preserve-side property it must not break needs an explicit lock.
# The pieces existed separately -- `test_already_enrolled_reverifies_without_reinstalling`
# (activation reuses enrollment) and the HTTP disable tests in test_service_local_http.py
# (disable retires the session) -- but nothing tied them across a full disable -> re-enable
# cycle. `set_desktop_service_mode` is documented to "end desktop access without changing
# enrollment or receiver state"; this pins that contract end to end.


def test_disable_then_reenable_preserves_enrollment_and_reverifies_without_reinstall(
        monkeypatch, tmp_path):
    from ascent_core.service_enrollment import ReceiverEnrollment, ProtectedEnrollments
    from ascent_core.service_records import host_key_fingerprint
    from test_service_credentials import FakeProtection, synthetic

    # The enrollment store lives at config_root()/receiver-trust-v1 (see
    # _current_receiver_service). Point config_root at a temp dir and seed a real
    # enrollment record there, so "untouched by the cycle" is a faithful on-disk claim.
    monkeypatch.setattr(app.local_settings, 'config_root', lambda: tmp_path)
    store_root = tmp_path / 'receiver-trust-v1'
    store = ProtectedEnrollments(store_root, protector=FakeProtection())
    key = synthetic().public_key
    enrolled = ReceiverEnrollment('synthetic-receiver-a', key, host_key_fingerprint(key))
    store.save_new(enrolled)
    before = sorted((p.name, p.read_bytes()) for p in store_root.glob('*.dpapi'))
    assert before, 'precondition: an enrollment record exists on disk'

    class _Views:
        def status(self):
            return []                      # no bound widget views to stop
        def unload(self, name):            # pragma: no cover - must not be reached
            raise AssertionError('no bound view should be unloaded')

    # A real disable -> re-enable cycle through the lifecycle handler.
    monkeypatch.setattr(app, '_SERVICE_MODE_ENABLED', True)
    monkeypatch.setattr(app, '_RECEIVER_SERVICE', None)
    assert app.set_desktop_service_mode({'enabled': False}, _Views()) == {
        'ok': True, 'enabled': False}
    assert app._SERVICE_MODE_ENABLED is False
    assert app.local_service_activate({})['error'] == 'SERVICE_MODE_DISABLED'   # disabled blocks
    assert app.set_desktop_service_mode({'enabled': True}, _Views()) == {
        'ok': True, 'enabled': True}
    assert app._SERVICE_MODE_ENABLED is True

    # (a) enrollment preserved: the on-disk record is byte-for-byte unchanged.
    after = sorted((p.name, p.read_bytes()) for p in store_root.glob('*.dpapi'))
    assert after == before, 'disable/re-enable must not alter the enrollment record'
    assert store.lookup('synthetic-receiver-a') == enrolled

    # (b) the activation after the cycle reuses it: fresh publickey-auth verification
    #     ran, ENROLL was skipped, and the key was NOT reinstalled.
    svc, log = _wire(monkeypatch, trusted=True)
    probe_calls = {'n': 0}
    real_probe = svc.enrollment_authenticated
    def _counting_probe():
        probe_calls['n'] += 1
        return real_probe()
    svc.enrollment_authenticated = _counting_probe

    result = app.local_service_activate({})
    assert result['ok'] is True
    assert result['already_verified'] is True                 # ENROLL SKIPPED_ALREADY_ENROLLED
    assert probe_calls['n'] >= 1, 'fresh publickey-auth verification did not run'
    assert not any(e[0] == 'install_key' for e in log)        # key NOT reinstalled


# -- A6 follow-up (Codex review of 80a84ca): prove the saved enrollment is actually
# REUSED, not a mock that assumes trust. These drive the REAL
# ReceiverService.enrollment_authenticated() -- the function that decides "already set
# up" -- backed by a real ProtectedEnrollments store, with ONLY the SSH transport (the
# genuine receiver boundary) doubled. Trust is therefore derived from the persisted
# record + the selected receiver identity, the same throughout the cycle.


def _reuse_env(tmp_path):
    from types import SimpleNamespace
    from ascent_core.service_access import ReceiverBinding
    from ascent_core.service_target import ReceiverTarget
    from ascent_core.service_channel import LOOPBACK
    from ascent_core.service_receiver import ReceiverService
    from ascent_core.service_enrollment import ProtectedEnrollments
    from ascent_core.service_credentials import CredentialError
    from test_service_credentials import FakeProtection, synthetic

    import base64
    import struct
    credential = synthetic()                       # ssh-ed25519 managed credential
    _host_blob = struct.pack('>I', 11) + b'ssh-ed25519' + struct.pack('>I', 32) + bytes([5]) * 32
    host_key = 'ssh-ed25519 ' + base64.b64encode(_host_blob).decode()   # valid synthetic host key
    target = ReceiverTarget(ReceiverBinding(1, 'synthetic-receiver', 'synthetic-binding'),
                            LOOPBACK, LOOPBACK, 1, 'synthetic-port', 'synthetic-firmware',
                            'synthetic-receiver')

    class Selector:
        def capture(self): return target
        def check(self, t):
            from ascent_core.service_access import AccessDenied
            if t != target: raise AccessDenied('RECEIVER_BINDING_CHANGED')
        check_selection = check

    class Vault:                                    # kind-aware, like _selected_service_credential
        def __init__(self, kind): self.kind = kind
        def load(self):
            if self.kind == 'ed25519': return credential
            raise CredentialError('CREDENTIAL_NOT_PRESENT')   # only an ed25519 key is held

    calls = {'observe': 0, 'authenticate': 0, 'discard': 0}

    class Transport:                                # the one genuine receiver boundary, doubled
        def observe(self, t, check): check(); calls['observe'] += 1; return host_key
        def authenticate(self, t, host_public_key, cred, check):
            check(); calls['authenticate'] += 1
            assert cred == credential               # the credential the record selected is used
            return ('proof',)
        def discard(self, proof): calls['discard'] += 1

    store = ProtectedEnrollments(tmp_path / 'records', protector=FakeProtection())
    state = [True]
    controller = ReceiverService(selector=Selector(), credentials=lambda kind: Vault(kind),
                                 enrollments=store, transport=Transport(), enabled=lambda: state[0])
    return SimpleNamespace(controller=controller, store=store, state=state, calls=calls,
                           credential=credential, target=target, host_key=host_key,
                           records_dir=tmp_path / 'records')


def _records_bytes(env):
    return sorted(p.read_bytes() for p in env.records_dir.glob('*.dpapi'))


def test_enrollment_authenticated_reuses_the_persisted_record_across_the_cycle(tmp_path):
    from ascent_core.service_enrollment import ReceiverEnrollment
    from ascent_core.service_records import host_key_fingerprint
    from ascent_core.service_access import AccessDenied
    env = _reuse_env(tmp_path)
    record = ReceiverEnrollment(env.target.binding.receiver_identity, env.host_key,
                                host_key_fingerprint(env.credential.public_key))
    env.store.save_new(record)
    before = _records_bytes(env)

    # reuse: lookup(identity) found the record, its client credential authenticated.
    assert env.controller.enrollment_authenticated() is True
    assert env.calls['authenticate'] == 1 and env.calls['discard'] == 1

    env.state[0] = False                                   # desktop disable
    with pytest.raises(AccessDenied, match='PROVIDER_UNAVAILABLE'):
        env.controller.enrollment_authenticated()

    env.state[0] = True                                    # re-enable: SAME persisted record
    assert env.controller.enrollment_authenticated() is True
    assert _records_bytes(env) == before                   # record byte-identical across cycle
    assert env.store.lookup(env.target.binding.receiver_identity) == record


def test_enrollment_authenticated_is_false_without_a_persisted_record(tmp_path):
    # negative (missing): no record for this identity -> not reused, transport never reached.
    env = _reuse_env(tmp_path)
    assert env.controller.enrollment_authenticated() is False
    assert env.calls['authenticate'] == 0


def test_enrollment_authenticated_is_false_on_mismatched_enrollment(tmp_path):
    # negative (mismatched): a record exists for the identity, but its client fingerprint
    # is a DIFFERENT key than the held credential -> not our enrollment, read False.
    import base64
    import struct
    from ascent_core.service_enrollment import ReceiverEnrollment
    from ascent_core.service_records import host_key_fingerprint
    env = _reuse_env(tmp_path)
    other_blob = struct.pack('>I', 11) + b'ssh-ed25519' + struct.pack('>I', 32) + bytes([9]) * 32
    other_pub = 'ssh-ed25519 ' + base64.b64encode(other_blob).decode()
    record = ReceiverEnrollment(env.target.binding.receiver_identity, env.host_key,
                                host_key_fingerprint(other_pub))
    env.store.save_new(record)
    assert env.controller.enrollment_authenticated() is False
    assert env.calls['authenticate'] == 0                  # mismatch rejected before auth


@pytest.mark.parametrize('failure', [False, True])
def test_dependency_setup_follows_verified_service_without_reenrollment(monkeypatch, failure):
    from types import SimpleNamespace
    svc, log = _wire(monkeypatch, trusted=True)
    calls = []
    def prepare(generation, identity):
        calls.append((generation, identity['device_id']))
        if failure:
            raise OSError('unavailable')
        return {'status': 'verified'}
    monkeypatch.setattr(svc, 'prepare_widget_dependencies', prepare, raising=False)
    monkeypatch.setattr(app, 'SESSION', SimpleNamespace(generation=7, device=SimpleNamespace(
        identity={'serial_number': 'fixture'})))
    result = app.local_service_activate({})
    assert calls == [(7, 'fixture')]
    assert result['ok'] and result['already_verified']
    assert result['widget_dependencies']['status'] == ('unconfirmed' if failure else 'verified')


def test_industrial_reuse_rechecks_without_install_on_success_or_uncertainty(monkeypatch):
    target = dict(VALID, device_name='Ascent_VRX', firmware='Ascent_G_Gnd_19_2_14')
    for uncertain in (False, True):
        svc, log = _wire(monkeypatch, target=target)
        monkeypatch.setattr(app, '_industrial_client_fingerprint', lambda: 'fixture')
        def recover(pin):
            assert pin == 'fixture'
            log.append(('recover',))
            if uncertain:
                raise AccessDenied('RECOVERY_BOOT_CHANGED')
            return True
        svc.recover_industrial_enrollment = recover
        result = app.local_service_activate({})
        assert result['ok'] is (not uncertain)
        assert log.count(('recover',)) == 1
        assert not any(e[0] == 'install_key' for e in log)
        if not uncertain:
            assert result['already_verified'] and svc.verify_token
