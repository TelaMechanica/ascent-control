from pathlib import Path
from types import SimpleNamespace
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'runtime'))
import dev_harness as app


@pytest.mark.parametrize('portable_algorithm,protected_present,requested,expected', [
    ('ssh-ed25519', True, 'ecdsa', 'protected'),
    ('ssh-ed25519', True, 'ed25519', 'portable'),
    ('ecdsa-sha2-nistp256', True, 'ecdsa', 'portable'),
    ('ssh-ed25519', False, 'ecdsa', 'portable'),
])
def test_portable_mode_preserves_existing_key_and_routes_existing_alternate(
        monkeypatch, portable_algorithm, protected_present, requested, expected):
    class Portable:
        def __init__(self, root): pass
        def load(self): return SimpleNamespace(public_key=portable_algorithm + ' AAAA')
    class Protected:
        def __init__(self, root): pass
        def status(self): return {'credential_present': protected_present}
    monkeypatch.setattr(app.local_settings, 'service_key_mode', lambda: 'portable')
    monkeypatch.setattr(app.local_settings, 'config_root', lambda: Path('/tmp/test'))
    monkeypatch.setattr(app, 'PortableKeyStore', Portable)
    monkeypatch.setattr(app, 'ProtectedCredentialStore', Protected)
    result = app._selected_service_credential(requested)
    assert isinstance(result, {'portable': Portable, 'protected': Protected}[expected])


def test_portable_read_error_does_not_silently_change_store(monkeypatch, tmp_path):
    class Unreadable:
        def load(self):
            raise app.CredentialError('CREDENTIAL_INVALID')

    monkeypatch.setattr(app.local_settings, 'config_root', lambda: tmp_path)
    monkeypatch.setattr(app.local_settings, 'service_key_mode', lambda: 'portable')
    monkeypatch.setattr(app, 'PortableKeyStore', lambda root: Unreadable())
    monkeypatch.setattr(app, 'ProtectedCredentialStore', lambda root: pytest.fail('unexpected fallback'))
    with pytest.raises(app.CredentialError, match='CREDENTIAL_INVALID'):
        app._selected_service_credential('ecdsa')
    assert not list(tmp_path.iterdir())
