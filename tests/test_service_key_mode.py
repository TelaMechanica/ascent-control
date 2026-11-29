"""Portable Access Key is the default Service Mode key store; Settings -> Advanced
switches it to the Windows-protected (DPAPI) store. Owner directive 2026-11-29."""
import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'runtime'))
import dev_harness as app
import local_settings
from ascent_core.service_credentials import PortableKeyStore, ProtectedCredentialStore


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(local_settings, 'config_root', lambda: tmp_path)
    return tmp_path


def test_default_mode_is_portable(cfg):
    assert local_settings.service_key_mode() == 'portable'


def test_set_and_get_round_trip(cfg):
    assert local_settings.set_service_key_mode('windows_protected') == {
        'ok': True, 'service_key_mode': 'windows_protected'}
    assert local_settings.service_key_mode() == 'windows_protected'
    local_settings.set_service_key_mode('portable')
    assert local_settings.service_key_mode() == 'portable'


def test_invalid_mode_refused_and_leaves_state_unchanged(cfg):
    local_settings.set_service_key_mode('portable')
    with pytest.raises(local_settings.LocalSettingsError):
        local_settings.set_service_key_mode('plaintext-everywhere')
    assert local_settings.service_key_mode() == 'portable'


def test_unknown_stored_value_reads_as_default(cfg, monkeypatch):
    monkeypatch.setattr(local_settings, 'load', lambda: {'service_key_mode': 'nonsense'})
    assert local_settings.service_key_mode() == 'portable'


def test_store_selection_follows_the_mode(cfg):
    local_settings.set_service_key_mode('portable')
    assert isinstance(app._host_credential_store(), PortableKeyStore)
    assert isinstance(app._selected_service_credential('ed25519'), PortableKeyStore)
    assert isinstance(app._selected_service_credential('ecdsa'), PortableKeyStore)

    local_settings.set_service_key_mode('windows_protected')
    assert isinstance(app._host_credential_store(), ProtectedCredentialStore)
    assert isinstance(app._selected_service_credential('ed25519'), ProtectedCredentialStore)
    assert isinstance(app._selected_service_credential('ecdsa'), ProtectedCredentialStore)
