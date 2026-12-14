import base64
from contextlib import nullcontext
import hashlib
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from ascent_core import ownship_settings as own
from ascent_core.service_access import AccessDenied

BOOT = '12345678-1234-1234-1234-123456789abc'
IDENTITY = dict(device_name='test', hardware='test', firmware='test', serial_number='Demo')
INITIAL = own._encode('Demo', '', False, 30, 'rx')


@pytest.fixture
def station(tmp_path):
    if not all(shutil.which(x) for x in ('sh', 'sha256sum', 'base64', 'pidof')):
        pytest.skip('POSIX shell fixture')
    config = tmp_path / 'config'
    config.write_bytes(INITIAL)
    (tmp_path / 'ascent_ownship').write_bytes(b'test')
    binding = SimpleNamespace(selection_epoch=12)
    target = SimpleNamespace(**IDENTITY, binding=binding)
    writes = []

    def run(enrollment, selected, script, timeout):
        assert selected is target
        if 'mv "$tmp"' in script:
            writes.append(True)
        script = (script.replace(own.DIRECTORY, str(tmp_path))
                  .replace('/usrdata /usrdata/ascent ', '')
                  .replace(own.PROVIDER, hashlib.sha256(b'test').hexdigest())
                  .replace('cat /proc/sys/kernel/random/boot_id', 'echo ' + BOOT)
                  .replace('pidof ascent_ownship', 'false'))
        proc = subprocess.run(['sh', '-c', script], capture_output=True, text=True, timeout=timeout)
        return dict(stdout=proc.stdout, rc=proc.returncode), dict(boot_id=BOOT)
    service = SimpleNamespace(_require=lambda: None, _selector=SimpleNamespace(capture=lambda: target),
        enrolled=lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)), _read_widget_session=run)
    def call(**kw):
        return own.settings(service, dict(receiver=IDENTITY, **kw), lambda: None)
    report = call()
    assert report['state'] == 'stopped' and report['callsign'] == ''
    edit = {k: report[k] for k in ('selection_epoch', 'revision', 'boot_id')}
    edit['changes'] = dict(enabled=True, callsign='Demo Pilot', stale_seconds=45)
    return call, config, edit, writes


def test_roundtrip_without_widgets(station):
    call, config, edit, writes = station
    saved = call(**edit)
    assert saved == call()
    assert config.read_bytes() == own._encode('Demo', 'Demo Pilot', True, 45, 'rx')
    with pytest.raises(AccessDenied):
        call(**edit)
    edit['revision'] = saved['revision']
    edit['changes']['callsign'] = ''
    assert call(**edit)['callsign'] == ''
    assert config.read_bytes() == own._encode('Demo', '', True, 45, 'rx')
    assert len(writes) == 2


@pytest.mark.parametrize('field,value', [('selection_epoch', 13), ('boot_id', 'other'), ('revision', 'invalid'),
                                          ('callsign', 'a\nb'), ('enabled', 1), ('stale_seconds', 0), ('ring', 'tx')])
def test_rejects_stale_or_invalid(station, field, value):
    call, config, edit, writes = station
    (edit if field in edit else edit['changes'])[field] = value
    with pytest.raises(AccessDenied):
        call(**edit)
    assert not writes and config.read_bytes() == INITIAL


def test_foreign_or_missing_service(station):
    call, config, edit, writes = station
    provider = config.with_name('ascent_ownship')
    provider.write_bytes(b'other')
    with pytest.raises(AccessDenied):
        call(**edit)
    provider.unlink()
    assert call()['state'] == 'absent'
    with pytest.raises(AccessDenied):
        call(**edit)
    assert not writes


def test_config_identity_and_schema():
    for invalid in [INITIAL + b'enabled=1\n', INITIAL.replace(b'Demo', b'Other')]:
        with pytest.raises(AccessDenied):
            own._parse('running\n' + base64.b64encode(invalid).decode() + '\n', 'Demo')
