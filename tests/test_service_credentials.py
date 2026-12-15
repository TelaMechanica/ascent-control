"""Storage fault tests use a reversible fake; they are not DPAPI evidence."""
import base64
import os
from pathlib import Path
import struct
import pytest
from ascent_core.service_credentials import CredentialError, ManagedCredential, ProtectedCredentialStore, PortableKeyStore, CurrentUserDpapi


def synthetic():
    public = struct.pack('>I', 11) + b'ssh-ed25519' + struct.pack('>I', 32) + bytes([7]) * 32
    return ManagedCredential('ssh-ed25519 ' + base64.b64encode(public).decode(),
        b'-----BEGIN OPENSSH PRIVATE KEY-----\nsynthetic-canary-only\n-----END OPENSSH PRIVATE KEY-----\n')


class FakeProtection:
    def protect(self, raw): return b'synthetic-wrapped:' + base64.b64encode(raw)
    def unprotect(self, raw):
        if not raw.startswith(b'synthetic-wrapped:'): raise CredentialError('CREDENTIAL_UNPROTECT_FAILED')
        return base64.b64decode(raw.split(b':', 1)[1], validate=True)


def test_roundtrip_and_metadata_minimization(tmp_path):
    store = ProtectedCredentialStore(tmp_path/'store', protector=FakeProtection())
    assert store.status() == {'credential_present': False, 'receiver_access': False}
    status = store.create(synthetic())
    assert status['credential_present'] is True and status['receiver_access'] is False
    assert set(status) == {'credential_present', 'fingerprint', 'protection', 'receiver_access'}
    assert store.load() == synthetic()
    assert b'synthetic-canary-only' not in (tmp_path/'store/credential.dpapi').read_bytes()
    assert 'synthetic-canary-only' not in repr(store.load())


@pytest.mark.parametrize('failure', ['raise', 'none', 'plaintext', 'unreadable'])
def test_protection_failure_never_writes_plaintext(tmp_path, failure):
    class Broken(FakeProtection):
        def protect(self, raw):
            if failure == 'raise': raise OSError('synthetic-sensitive-path')
            if failure == 'none': return None
            if failure == 'plaintext': return raw
            return b'not-decryptable'
    store = ProtectedCredentialStore(tmp_path/'store', protector=Broken())
    with pytest.raises(CredentialError, match='PROTECT_FAILED') as caught:
        store.create(synthetic())
    assert 'synthetic-sensitive-path' not in str(caught.value)
    assert not (tmp_path/'store').exists()


def test_existing_state_never_replaced(tmp_path):
    store = ProtectedCredentialStore(tmp_path, protector=FakeProtection())
    store.create(synthetic())
    original = (tmp_path/'credential.dpapi').read_bytes()
    with pytest.raises(CredentialError, match='ALREADY_PRESENT'): store.create(synthetic())
    assert (tmp_path/'credential.dpapi').read_bytes() == original
    assert not list(tmp_path.glob('.protected-*'))


def test_corrupt_state_retained_and_not_reinitialized(tmp_path):
    file = tmp_path/'credential.dpapi'
    file.write_bytes(b'corrupt-protected-record')
    store = ProtectedCredentialStore(tmp_path, protector=FakeProtection())
    with pytest.raises(CredentialError, match='FILE_INVALID'): store.status()
    with pytest.raises(CredentialError, match='ALREADY_PRESENT'): store.create(synthetic())
    assert file.read_bytes() == b'corrupt-protected-record'


def test_link_refused(tmp_path):
    file = tmp_path/'credential.dpapi'
    file.symlink_to(tmp_path/'missing')
    with pytest.raises(CredentialError, match='FILE_INVALID'):
        ProtectedCredentialStore(tmp_path, protector=FakeProtection()).load()


def test_non_windows_default_has_no_plaintext_fallback(tmp_path):
    import os
    if os.name == 'nt': pytest.skip('Non-Windows refusal check')
    with pytest.raises(CredentialError, match='WINDOWS_PROTECTION_REQUIRED'):
        ProtectedCredentialStore(tmp_path/'store').create(synthetic())
    assert not (tmp_path/'store').exists()


def _real_ed25519_key(tmp_path):
    """A real OpenSSH keypair; PortableKeyStore derives the public via ssh-keygen -y,
    so the synthetic canary key used elsewhere cannot exercise it."""
    import shutil, subprocess
    if not shutil.which('ssh-keygen'):
        pytest.skip('ssh-keygen not available')
    path = tmp_path / 'gen'
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', 't', '-f', str(path)],
                   check=True, stdin=subprocess.DEVNULL)
    return path.read_bytes(), (tmp_path / 'gen.pub').read_text().strip()


def test_portable_key_store_roundtrip_is_plaintext_and_create_only(tmp_path):
    private, public = _real_ed25519_key(tmp_path)
    store = PortableKeyStore(tmp_path / 'Keys')
    assert store.status() == {'credential_present': False, 'receiver_access': False}
    status = store.create(ManagedCredential(public, private))
    assert status['credential_present'] is True and status['receiver_access'] is False
    assert status['protection'] == 'portable'
    assert set(status) == {'credential_present', 'fingerprint', 'protection', 'key_path', 'receiver_access'}
    # Portable, by design: the private key is on disk verbatim, copyable to another machine.
    assert (tmp_path / 'Keys' / 'receiver_access').read_bytes() == private
    loaded = store.load()
    assert loaded.private_key == private
    assert loaded.public_key.split()[1] == public.split()[1]   # public re-derived, matches
    with pytest.raises(CredentialError, match='ALREADY_PRESENT'):
        store.create(ManagedCredential(public, private))


def test_portable_key_store_absent_and_symlink_refused(tmp_path):
    store = PortableKeyStore(tmp_path / 'Keys')
    with pytest.raises(CredentialError, match='NOT_PRESENT'):
        store.load()
    (tmp_path / 'Keys').mkdir()
    (tmp_path / 'Keys' / 'receiver_access').symlink_to(tmp_path / 'missing')
    with pytest.raises(CredentialError, match='FILE_INVALID'):
        store.load()


@pytest.mark.parametrize('raw', [b'{}', b'[]', b'null', b'{"schema":1,"schema":2}', b'bad'])
def test_invalid_decrypted_records_refused(raw):
    with pytest.raises(CredentialError): ManagedCredential.decode(raw)


def test_corrupt_private_payload_with_old_checksum_is_refused():
    import json
    doc = json.loads(synthetic().encode())
    doc['private_key'] = doc['private_key'].replace('synthetic-canary-only', 'changed-canary-only')
    with pytest.raises(CredentialError, match='DATA_INVALID'):
        ManagedCredential.decode(json.dumps(doc).encode())


def test_legacy_adoption_checks_profile_before_opening_store(tmp_path):
    from ascent_core.service_access import AccessDenied
    from ascent_core.service_credentials import adopt_windows_credential

    root = tmp_path/'protected'
    store = ProtectedCredentialStore(root, protector=FakeProtection())
    with pytest.raises(AccessDenied, match='CLIENT_KEY_ALGORITHM_INCOMPATIBLE'):
        adopt_windows_credential(store, synthetic(), device_name='Ascent_VRX',
                                 firmware='Ascent_G_Gnd_19_2_14')
    assert not root.exists()


@pytest.mark.parametrize('returncode', [0, 1])
def test_legacy_adoption_verifies_pair_before_protecting(tmp_path, monkeypatch, returncode):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from ascent_core import service_credentials, windows_key_material

    key = synthetic()
    store = ProtectedCredentialStore(tmp_path/'protected', protector=FakeProtection())

    @contextmanager
    def materialize(credential):
        assert credential == key
        yield tmp_path/'identity', {}, tmp_path/'System32'

    monkeypatch.setattr(windows_key_material, 'materialized_credential', materialize)
    monkeypatch.setattr(service_credentials.subprocess, 'run', lambda *a, **kw:
                        SimpleNamespace(returncode=returncode, stdout=key.public_key))
    if returncode:
        with pytest.raises(CredentialError, match='KEY_PAIR_MISMATCH'):
            service_credentials.adopt_windows_credential(store, key, device_name='Ascent_VRX_Max')
        assert not (tmp_path/'protected').exists()
    else:
        status = service_credentials.adopt_windows_credential(store, key, device_name='Ascent_VRX_Max')
        assert store.load() == key and status['receiver_access'] is False


def test_portable_creation_preserves_untrusted_sidecar(tmp_path):
    private, public = _real_ed25519_key(tmp_path)
    store = PortableKeyStore(tmp_path)
    existing = tmp_path / 'receiver_access.pub'
    existing.write_bytes(b'untrusted prior metadata')
    store.create(ManagedCredential(public, private))
    assert existing.read_bytes() == b'untrusted prior metadata'
    assert store.load().public_key.split()[:2] == public.split()[:2]


def test_windows_portable_stages_and_verifies_before_no_replace(tmp_path, monkeypatch):
    from contextlib import contextmanager
    import os
    from ascent_core import windows_key_material
    store = PortableKeyStore(tmp_path)
    private, public = _real_ed25519_key(tmp_path)
    candidate = ManagedCredential(public, private)
    destination = tmp_path / 'receiver_access'

    @contextmanager
    def staged(credential, *, parent):
        assert parent == tmp_path
        path = parent / 'staged'
        path.write_bytes(credential.private_key)
        path.chmod(0o600)
        try:
            yield path, {}, None
        finally:
            path.unlink(missing_ok=True)

    monkeypatch.setattr(windows_key_material, 'materialized_credential', staged)
    with pytest.raises(CredentialError, match='KEY_PAIR_MISMATCH'):
        store._create_windows(ManagedCredential(synthetic().public_key, private))
    assert not destination.exists()
    calls = []

    def collision(source, target):
        calls.append(target)
        assert source.read_bytes() == private
        target.write_bytes(b'concurrent writer')
        raise FileExistsError

    monkeypatch.setattr(os, 'rename', collision)
    with pytest.raises(CredentialError, match='ALREADY_PRESENT'):
        store._create_windows(candidate)
    assert calls == [destination]
    assert destination.read_bytes() == b'concurrent writer'
    assert not (tmp_path / 'staged').exists()


@pytest.mark.skipif(os.name != 'nt', reason='Windows OpenSSH and ACLs')
@pytest.mark.parametrize('kind', ['ed25519', 'ecdsa'])
def test_portable_restore_create_only(tmp_path, kind):
    import shutil
    from ascent_core import service_credentials as api

    cls = api.PortableKeyStore if kind == 'ed25519' else api.PortableEcdsaStore
    original = cls(tmp_path / 'original')
    status = api.generate_windows_credential(original, key_type=kind)
    source = tmp_path / cls.KEY_NAME
    # A file copied via a removable drive may have inherited its folder ACL.
    shutil.copyfile(tmp_path / 'original' / cls.KEY_NAME, source)
    destination = tmp_path / 'destination'
    result = api.restore_portable_copy(destination, source)
    assert result == dict(ok=True, algorithm=original.load().public_key.split()[0],
                          fingerprint=status['fingerprint'], receiver_access=False)
    # Windows OpenSSH refuses a private file with overbroad permissions.
    assert cls(destination).load().public_key == original.load().public_key
    with pytest.raises(CredentialError, match='CREDENTIAL_ALREADY_PRESENT'):
        api.restore_portable_copy(destination, source)
    assert (destination / cls.KEY_NAME).read_bytes() == source.read_bytes()
    broken = tmp_path / 'broken'
    broken.mkdir()
    existing = broken / cls.KEY_NAME
    existing.write_bytes(b'unreadable copy')
    with pytest.raises(CredentialError, match='CREDENTIAL_ALREADY_PRESENT'):
        api.restore_portable_copy(broken, source)
    assert existing.read_bytes() == b'unreadable copy'
