"""No receiver, real package, transport credentials or release approval required."""
from contextlib import nullcontext
from hashlib import sha256
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from ascent_core import panel_status as files, service_receiver
from ascent_core.service_access import AccessDenied

BOOT = '12345678-1234-1234-1234-123456789abc'
RECEIPT = dict(costume='C01', factory='1.18.5', digest='a'*64, revision='b'*64)
PIN = ('C01', '1.18.5', 'a'*64)


@pytest.fixture
def component(tmp_path, monkeypatch):
    path = tmp_path / files.NAME
    template = 'fixture ' + files._SLOT
    payload = b'x'*5365760
    with ZipFile(path, 'w') as archive:
        archive.writestr('inspect', 'read ' + files._SLOT)
        archive.writestr('install', template)
        archive.writestr('ascent-panel-status-max.tar', payload)
    monkeypatch.setattr(files, 'BUNDLE', sha256(path.read_bytes()).hexdigest())
    monkeypatch.setattr(files, 'INSTALL', sha256(template.encode()).hexdigest())
    monkeypatch.setattr(files, 'PAYLOAD', sha256(payload).hexdigest())
    return path


def test_exact_input(component):
    read, install, data = files._files(component, BOOT)
    assert files.verified_upload(install, data)
    for other in (install + ' ', install + BOOT, read, install.upper(), install.replace(BOOT, 'stale')):
        assert not files.verified_upload(other, data)
    for altered in (data[:-1], b'y'+data[1:], data+b'z'):
        assert not files.verified_upload(install, altered)
    for boot in ('old', files._SLOT):
        with pytest.raises(AccessDenied):
            files._files(component, boot)
    with component.open('ab') as dest:
        dest.write(b'changed')
    with pytest.raises(AccessDenied):
        files._files(component, BOOT)


@pytest.mark.parametrize('variant,board', [('WF', '10.0'), ('HF', '3.0')])
def test_max_bound_single_upload(monkeypatch, component, variant, board):
    receiver = dict(device_name='Ascent_VRX_Max_'+variant, firmware='Ascent_VRX_Max_19_2_17',
                    hardware='Ascent-VRX-Max-V2.2-'+board, serial_number='fixture')
    binding = object()
    target = SimpleNamespace(binding=binding)
    state = 'ABSENT'
    enabled = True
    fault = None
    uploads = []

    def command(enrollment, script, timeout, *, source_data=None):
        assert timeout + 5 <= 70  # Service channel includes the transport margin.
        nonlocal state
        if source_data is not None:
            assert files.verified_upload(script, source_data) and BOOT in script
            uploads.append(True)
            if fault != 'interrupted':
                state = 'PRESENT'
            if fault in ('lost', 'interrupted'):
                raise OSError()
            if fault == 'switched':
                target.binding = object()
        elif script.startswith('df '):
            return dict(rc=0, stdout='0' if fault == 'space' else '1')
        else:
            assert script == 'read '+BOOT
        return dict(rc=0, stdout='PANEL_STATUS_'+state+'\n')

    service = SimpleNamespace(_selector=SimpleNamespace(capture=lambda: target),
        _transport=SimpleNamespace(_run_reviewed_widget_command=command), _require=lambda: None,
        _widget_target_document=lambda t: receiver, panel_status_enabled=lambda: enabled,
        enrolled=lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)))

    def run(expected=RECEIPT['revision'], **changes):
        return files.provision(service, receiver, binding, BOOT, dict(RECEIPT, **changes), component,
                               expected=expected)

    with pytest.raises(AccessDenied):
        run()
    monkeypatch.setattr(service_receiver, '_APPROVED_PANEL_OPTIONS', frozenset({PIN}))
    for bad in (dict(expected='c'*64), dict(costume='C02'), dict(factory='1.18.4'), dict(digest='e'*64)):
        with pytest.raises(AccessDenied):
            run(**bad)
    model = receiver['device_name']
    for name in ('Ascent_VRX', 'Ascent_VRX_Pro', 'Ascent_VRX_Max_'+('HF' if variant == 'WF' else 'WF')):
        receiver['device_name'] = name
        with pytest.raises(AccessDenied):
            run()
    receiver['device_name'] = model
    enabled = False
    with pytest.raises(AccessDenied):
        run()
    enabled = True
    fault = 'space'
    with pytest.raises(AccessDenied):
        run()
    assert run(None) == 'absent' and not uploads
    fault = 'interrupted'
    with pytest.raises(AccessDenied):
        run()
    assert len(uploads) == 1
    state = 'PENDING'
    assert run(None) == 'pending'
    fault = 'lost'
    assert run() == run() == 'present' and len(uploads) == 2
    state, fault = 'ABSENT', 'switched'
    with pytest.raises(AccessDenied):
        run()
    assert len(uploads) == 3
