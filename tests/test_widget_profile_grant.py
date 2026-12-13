"""Host profile grant with a real HTTP server and synthetic enrolled transport."""
from contextlib import nullcontext
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from ascent_core.service_access import ReceiverBinding
from ascent_core.service_receiver import ReceiverService
from docs.sdk.build_checklist import build
from test_service_local_http import app, request, server, TOKEN


PATH = '/api/widgets/packages/'
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def host(server, monkeypatch, tmp_path):
    library = tmp_path / 'library'
    library.mkdir()
    path = build(library, request_profile=True)
    epoch = SimpleNamespace(generation=7)
    state = SimpleNamespace(server=server, library=library, path=path, generation=epoch, calls=0,
                            boot='12345678-1234-1234-1234-123456789abc', during=None)
    target = SimpleNamespace(binding=ReceiverBinding(7, 'private-identity', 'private-transport'),
                             device_name='Ascent_VRX_Max_WF', serial_number='private-serial',
                             hardware='private-board', firmware='19.2.17',
                             host='private-endpoint', source_ip='private-source')
    state.target = target

    def run(enrollment, command, timeout):
        state.calls += 1
        assert command.startswith(':\nwidget_status_rc=') and timeout == 5
        assert '/proc/sys/kernel/random/boot_id' in command
        if state.during:
            state.during()
        return {'rc': 0, 'stdout': 'BOOT_ID ' + state.boot + '\n'}

    service = ReceiverService(selector=SimpleNamespace(capture=lambda: state.target),
                              credentials=None, enrollments=None,
                              transport=SimpleNamespace(_run_reviewed_widget_command=run),
                              enabled=lambda: app._SERVICE_MODE_ENABLED)
    service.enrolled = lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None))
    monkeypatch.setattr(app, 'ROOT', tmp_path)
    monkeypatch.setattr(app.Path, 'home', lambda: tmp_path)
    (tmp_path / 'netrunner-download-pins.json').write_text('{}')
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: library)
    monkeypatch.setattr(app, 'SESSION', epoch)
    monkeypatch.setattr(app, '_RECEIVER_SERVICE', service)
    monkeypatch.setattr(app, '_SERVICE_MODE_ENABLED', True)
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', True)
    state.service = service

    def status():
        code, found = request(server, 'GET', PATH + 'discover', token=TOKEN)
        assert code == 200
        return found['declarative'][0]

    def load(file=path, **extra):
        body = {'name': file.name, 'sha256': sha256(file.read_bytes()).hexdigest(), **extra}
        assert request(server, 'POST', PATH + 'load', token=TOKEN, body=body)[0] == 200
        return status()

    state.status, state.load = status, load
    state.view = load()
    return state


def profile(host, action, *, view=None, token=TOKEN, status=200, **extra):
    view = view or host.view
    body = {'id': view['id'], 'sha256': view['sha256'], 'action': action,
            'operation': 'receiver.profile.read', 'revision': view['access']['revision'], **extra}
    code, result = request(host.server, 'POST', PATH + 'profile', token=token, body=body)
    assert code == status, result
    assert 'private-' not in json.dumps(result) and host.boot not in json.dumps(result)
    if code == 200:
        host.view = {**view, 'access': result['access']}
    return result


def test_explicit_permission_and_revoke(host):
    assert not host.view['access']['granted']
    profile(host, 'read', status=409)
    profile(host, 'grant', token=None, status=403)
    profile(host, 'grant', status=409, operation='receiver.write')
    profile(host, 'grant', status=409, id='other-widget')
    profile(host, 'grant', status=409, sha256='0' * 64)
    profile(host, 'grant', status=409, command='unexpected')
    assert host.calls == 0
    pending = host.view
    reply = profile(host, 'grant')
    assert set(reply) == {'ok', 'access', 'profile'}
    assert set(reply['profile']) == {'family', 'variant', 'definition_revision', 'status', 'facts'}
    assert reply['profile']['family'] == 'max' and reply['profile']['variant'] == 'wf'
    assert any(row['kind'] == 'soc' for row in reply['profile']['facts'])
    assert all(set(fact) <= {'kind', 'value', 'role'} for fact in reply['profile']['facts'])
    profile(host, 'grant', view=pending, status=409)
    assert profile(host, 'read')['profile'] == reply['profile']
    old = host.view
    assert not profile(host, 'revoke')['access']['granted']
    profile(host, 'read', view=old, status=409)
    profile(host, 'read', status=409)
    assert host.calls == 2


@pytest.mark.parametrize('event', ['boot', 'selection', 'package', 'unload', 'replace', 'disabled',
                                   'revoke-during', 'selection-during', 'package-during', 'scope'])
def test_stale_grant_cannot_return_hardware(host, event):
    profile(host, 'grant')
    granted = host.view
    if event == 'boot':
        host.boot = '87654321-1234-1234-1234-123456789abc'
    if event == 'selection':
        host.generation.generation += 2
    if event == 'package':
        host.path.write_bytes(b'changed')
    if event == 'unload':
        body = {key: granted[key] for key in ('id', 'sha256')}
        assert request(host.server, 'POST', PATH + 'unload', token=TOKEN, body=body)[0] == 200
        host.load()
    if event == 'replace':
        host.load(build(host.library, '1.1.0', request_profile=True), previous_sha256=granted['sha256'])
    if event == 'disabled':
        for enabled in (False, True):
            assert request(host.server, 'POST', '/api/service-mode/local/enabled',
                           token=TOKEN, body={'enabled': enabled})[0] == 200
        app._RECEIVER_SERVICE = host.service
    if event == 'revoke-during':
        host.during = lambda: profile(host, 'revoke')
    if event == 'selection-during':
        host.during = lambda: setattr(host, 'target', SimpleNamespace(
            **{**vars(host.target), 'binding': ReceiverBinding(9, 'private-identity', 'private-transport')}))
    if event == 'package-during':
        host.during = lambda: host.path.write_bytes(b'changed')
    if event == 'scope':
        host.target.binding = ReceiverBinding(7, 'private-identity', 'private-changed')
    assert 'profile' not in profile(host, 'read', view=granted, status=409)
    assert not host.status()['access']['granted']


def test_ac_and_legacy_forms_get_no_receiver_access(host, monkeypatch):
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', False)
    profile(host, 'grant', status=404)
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', True)
    legacy = host.load(build(host.library, '2.0.0'), previous_sha256=host.view['sha256'])
    assert 'access' not in legacy
    profile(host, 'grant', status=409, sha256=legacy['sha256'])
    assert host.calls == 0


def test_render_permission_with_real_handler(host):
    result = subprocess.run(['node', 'tests/widget_local_form.cjs'], cwd=ROOT, timeout=20,
                            input=json.dumps({'port': host.server.server_address[1],
                                              'token': TOKEN, 'profile': True}),
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert host.calls == 3
    assert not host.status()['access']['granted']


def test_unknown_firmware_omits_hardware_facts(host):
    host.target.firmware = '99.9.9'
    fields = profile(host, 'grant')['profile']
    assert fields['status'] == 'unqualified_firmware'
    assert fields['facts'] == []


def test_discovery_rotation_drops_claim_before_new_selection(host):
    old = host.view
    host.generation.generation += 2
    host.target.binding = ReceiverBinding(9, 'private-identity', 'private-transport')
    host.view = host.status()
    assert host.view['access']['revision'] != old['access']['revision']
    profile(host, 'grant', view=old, status=409)
    assert not host.calls
    assert profile(host, 'grant')['access']['granted']


def test_profile_grant_requires_correct_enrollment_and_enabled_service(host, monkeypatch):
    monkeypatch.setattr(app, '_SERVICE_MODE_ENABLED', False)
    profile(host, 'grant', status=409)
    assert not host.calls
    monkeypatch.setattr(app, '_SERVICE_MODE_ENABLED', True)
    host.view = host.status()
    from ascent_core.service_access import AccessDenied
    def unavailable(*args, **kwargs):
        raise AccessDenied('private-enrollment-error')
    host.service.enrolled = unavailable
    profile(host, 'grant', status=409)
    assert not host.calls


@pytest.mark.parametrize('sdk,caps', [
    ('0.2', ['receiver.profile.read']), ('0.3', []), ('0.3', ['receiver.write']),
    ('0.3', ['receiver.profile.read', 'host.version.read']),
])
def test_capabilities_are_not_interchangeable(tmp_path, sdk, caps):
    from zipfile import ZipFile
    from ascent_core.widget_sdk import PackageInvalid, inspect_package

    path = build(tmp_path, request_profile=True)
    with ZipFile(path) as original:
        manifest = json.loads(original.read('widget.json'))
        definition = original.read('view.json')
    with ZipFile(path, 'w') as changed:
        changed.writestr('view.json', definition)
        changed.writestr('widget.json', json.dumps({**manifest, 'sdk': sdk, 'capabilities': caps}))
    with pytest.raises(PackageInvalid):
        inspect_package(path)
