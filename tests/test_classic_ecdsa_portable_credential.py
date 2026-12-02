"""First-time one-touch on an ECDSA-only receiver (Classic/Gnd485) in portable mode.

The Classic's old Dropbear verifies ECDSA only. In portable mode the credential for
an ecdsa receiver must be a SEPARATE portable key file ('receiver_access_ecdsa'), so
a factory-new unit generates an ECDSA key on first touch instead of being handed the
default ed25519 'receiver_access' key (which the receiver rejects at VERIFY with
CLIENT_KEY_ALGORITHM_INCOMPATIBLE). Install and verify both resolve the credential
through _selected_service_credential, so routing it by algorithm fixes both.
"""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'runtime'))

import dev_harness as app  # noqa: E402
import local_settings  # noqa: E402
from ascent_core.service_credentials import ManagedCredential, PortableKeyStore  # noqa: E402


@pytest.fixture
def portable(tmp_path, monkeypatch):
    monkeypatch.setattr(local_settings, 'config_root', lambda: tmp_path)
    monkeypatch.setattr(local_settings, 'service_key_mode', lambda: 'portable')
    return tmp_path


def test_ecdsa_receiver_uses_its_own_portable_key_file(portable):
    # The ecdsa-only receiver gets a distinct file; the default stays ed25519's.
    ecdsa = app._selected_service_credential('ecdsa')
    ed = app._selected_service_credential('ed25519')
    assert ecdsa._path.name == 'receiver_access_ecdsa'
    assert ecdsa._pub.name == 'receiver_access_ecdsa.pub'
    assert ed._path.name == 'receiver_access'
    # Distinct files: enrolling the Classic cannot overwrite the ed25519 key.
    assert ecdsa._path != ed._path


def test_ecdsa_file_absent_when_only_ed25519_exists(portable):
    # Mirrors the live machine: a present ed25519 portable key must NOT make the
    # ecdsa store look populated, or first-touch generation is skipped and the wrong
    # key is installed -- the exact CLIENT_KEY_ALGORITHM_INCOMPATIBLE failure.
    keys = portable / 'Keys'
    keys.mkdir()
    (keys / 'receiver_access').write_bytes(b'dummy-ed25519-private')
    assert app._selected_service_credential('ecdsa').status()['credential_present'] is False


def test_portable_key_name_routes_both_paths(tmp_path):
    named = PortableKeyStore(tmp_path / 'Keys', key_name='receiver_access_ecdsa')
    assert named._path.name == 'receiver_access_ecdsa'
    assert named._pub.name == 'receiver_access_ecdsa.pub'
    assert PortableKeyStore(tmp_path / 'Keys')._path.name == 'receiver_access'


def test_generated_ecdsa_key_round_trips_in_its_own_file(tmp_path):
    # Prove the named store actually holds an ECDSA key end to end: generate a real
    # ecdsa keypair, store it, read it back, and confirm the algorithm.
    if not shutil.which('ssh-keygen'):
        pytest.skip('ssh-keygen not available')
    gen = tmp_path / 'gen'
    subprocess.run(['ssh-keygen', '-q', '-t', 'ecdsa', '-b', '256', '-N', '', '-C', 't',
                    '-f', str(gen)], check=True, stdin=subprocess.DEVNULL)
    private, public = gen.read_bytes(), (tmp_path / 'gen.pub').read_text().strip()
    store = PortableKeyStore(tmp_path / 'Keys', key_name='receiver_access_ecdsa')
    assert store.status()['credential_present'] is False
    store.create(ManagedCredential(public, private))
    assert (tmp_path / 'Keys' / 'receiver_access_ecdsa').read_bytes() == private
    loaded = store.load()
    assert loaded.public_key.split()[0] == 'ecdsa-sha2-nistp256'
