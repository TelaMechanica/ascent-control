"""Ownship config validation and on-disk compare-and-swap fixtures."""
from hashlib import sha256
from base64 import b64encode
import subprocess
import pytest
from ascent_core import ownship_control as control


def payload(**changes):
    args = dict(enabled=True, callsign='Friendly One', stale_seconds=30, ring='tx')
    return control.config_bytes('unit-fixture', **(args | changes))


def test_default_name_and_round_trip():
    data = payload(callsign='')
    result = control.parse_config(data, serial='unit-fixture')
    assert result['callsign'] == '' and result['stale_seconds'] == 30
    assert result['revision'] == sha256(data).hexdigest()


@pytest.mark.parametrize('changes', [
    {'callsign': '<bad>'}, {'callsign': 'x\ny'}, {'stale_seconds': True},
    {'stale_seconds': 0}, {'stale_seconds': 86401}, {'ring': '/dev/ttyS2'}, {'enabled': 1},
])
def test_bad_config_is_refused(changes):
    with pytest.raises(ValueError, match='OWNSHIP_CONFIG_INVALID'):
        payload(**changes)


def test_cas_writes_only_owned_config_and_rejects_stale_preimage(tmp_path, monkeypatch):
    root = tmp_path / 'owned'; root.mkdir()
    daemon = root / 'ascent_ownship'; daemon.write_bytes(b'synthetic binary')
    digest = sha256(daemon.read_bytes()).hexdigest()
    monkeypatch.setattr(control, 'ROOT', str(root)); monkeypatch.setattr(control, 'PARENTS', (str(tmp_path),))
    one = payload(); two = payload(callsign='Friendly Two')
    def run(data, expected, transaction):
        script = control.apply_command(data, expected, transaction, digest, serial='unit-fixture')
        return subprocess.run(['sh', '-c', script], capture_output=True, text=True)
    assert run(one, 'absent', '1'*16).returncode == 0
    assert (root / 'config').read_bytes() == one
    assert run(two, 'absent', '2'*16).returncode != 0
    assert (root / 'config').read_bytes() == one
    assert run(two, sha256(one).hexdigest(), '3'*16).returncode == 0
    assert (root / 'config').read_bytes() == two


def test_target_serial_mismatch_cannot_generate_command():
    with pytest.raises(ValueError, match='OWNSHIP_CONFIG_INVALID'):
        control.apply_command(payload(), 'absent', '1'*16, '2'*64, serial='other-fixture')


def test_status_requires_matching_serial_and_fresh_bounded_observation():
    encoded = b64encode(payload()).decode()
    body = b'version=1\nstate=active\neligible=2\nsent=1\nfailed=1\n'
    text = f'OWNSHIP_CONFIG {encoded}\nOWNSHIP_RUNNING 1\nOWNSHIP_STATUS {b64encode(body).decode()}\nOWNSHIP_STATUS_END\n'
    result = control.parse_status(text, serial='unit-fixture')
    assert result['configuration']['stale_seconds'] == 30
    assert result['observation'] == {'state': 'active', 'eligible': 2, 'sent': 1, 'failed': 1}
    with pytest.raises(ValueError, match='OWNSHIP_STATUS_INVALID'):
        control.parse_status(text, serial='different-fixture')
    invalid = body.replace(b'failed=1', b'failed=3')
    with pytest.raises(ValueError, match='OWNSHIP_STATUS_INVALID'):
        control.parse_status(text.replace(b64encode(body).decode(), b64encode(invalid).decode()), serial='unit-fixture')


def test_unqualified_transition_is_reported_as_blocked():
    config = b64encode(payload()).decode()
    status = b64encode(b'version=1\nstate=selection-unqualified\neligible=0\nsent=0\nfailed=0\n').decode()
    text = f'OWNSHIP_CONFIG {config}\nOWNSHIP_RUNNING 1\nOWNSHIP_STATUS {status}\nOWNSHIP_STATUS_END\n'
    assert control.parse_status(text, serial='unit-fixture')['observation']['state'] == 'selection-unqualified'
