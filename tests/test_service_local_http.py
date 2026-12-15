"""Actual HTTP handler guards local credential preparation; fixtures only."""
import http.client
import json
import sys
from pathlib import Path
from threading import Thread
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'runtime'))
import dev_harness as app

TOKEN = '7' * 64


@pytest.fixture(autouse=True)
def _acplus_edition(monkeypatch):
    # The local service-mode guards are AC+ behaviour; exercise them in the edition
    # that actually ships Service Mode. The base AC edition's 404 gate is asserted
    # separately by test_ac_edition_hides_service_mode_endpoints.
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', True)


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr(app, '_HOST_SESSION_TOKEN', TOKEN)
    instance = app.AscentHTTPServer(('localhost', 0), app.Handler)
    thread = Thread(target=instance.serve_forever, daemon=True)
    thread.start()
    yield instance
    instance.shutdown(); instance.server_close(); thread.join(timeout=5)


def request(server, method, path, *, token=None, body=None, origin=None):
    connection = http.client.HTTPConnection('localhost', server.server_address[1], timeout=3)
    headers = {'Content-Type': 'application/json'}
    if token is not None: headers['X-Ascent-Host-Token'] = token
    if origin is not None: headers['Origin'] = origin
    connection.request(method, path, json.dumps(body) if body is not None else None, headers)
    response = connection.getresponse()
    result = response.status, json.loads(response.read())
    connection.close()
    return result


@pytest.mark.parametrize('token', [None, '8'*64, 'bad', TOKEN + 'x'])
def test_native_client_without_host_secret_cannot_touch_store(server, monkeypatch, token):
    monkeypatch.setattr(app, '_host_credential_store', lambda: pytest.fail('unauthorized store access'))
    for method, path in [('GET', '/api/service-mode/local/status'), ('POST', '/api/service-mode/local/prepare')]:
        status, doc = request(server, method, path, token=token, body={'confirmed': True})
        assert status == 403 and doc['error'] == 'DESKTOP_HOST_SESSION_REQUIRED'


def test_confirmation_required_before_store_access(server, monkeypatch):
    monkeypatch.setattr(app, '_host_credential_store', lambda: pytest.fail('must not touch store'))
    status, doc = request(server, 'POST', '/api/service-mode/local/prepare', token=TOKEN, body={'confirmed': False})
    assert status == 409 and doc['error'] == 'LOCAL_PREPARATION_CONFIRMATION_REQUIRED'


def test_foreign_origin_with_token_still_refused(server, monkeypatch):
    monkeypatch.setattr(app, '_host_credential_store', lambda: pytest.fail('must not touch store'))
    assert request(server, 'POST', '/api/service-mode/local/prepare', token=TOKEN,
                   body={'confirmed': True}, origin='http://foreign.invalid')[0] == 403


def test_authorized_local_status_does_not_claim_receiver_access(server, monkeypatch):
    class Store:
        def status(self): return {'credential_present': False, 'receiver_access': False}
    monkeypatch.setattr(app, '_host_credential_store', Store)
    status, doc = request(server, 'GET', '/api/service-mode/local/status', token=TOKEN)
    assert status == 200 and doc['ok'] is True
    assert doc['receiver_access'] is False and doc['receiver_setup_available'] is False
    assert TOKEN not in json.dumps(doc)


def test_no_host_session_disables_even_matching_request(server, monkeypatch):
    monkeypatch.setattr(app, '_HOST_SESSION_TOKEN', '')
    monkeypatch.setattr(app, '_host_credential_store', lambda: pytest.fail('must not touch store'))
    assert request(server, 'GET', '/api/service-mode/local/status', token=TOKEN)[0] == 403


def test_host_proof_authenticates_backend_without_exposing_secret(server):
    import hmac, hashlib
    challenge = '9' * 64
    status, doc = request(server, 'GET', '/api/app/host-proof?challenge=' + challenge)
    assert status == 200
    assert doc == {'proof': hmac.new(TOKEN.encode(), ('ascent-host-proof:' + challenge).encode(), hashlib.sha256).hexdigest()}
    assert TOKEN not in json.dumps(doc)
    assert request(server, 'GET', '/api/app/host-proof?challenge=bad')[0] == 403


def test_settings_render_truth_and_escaping():
    import subprocess
    source = Path(__file__).resolve().parents[1]
    result = subprocess.run(['node', 'tests/service_local_preparation_render.cjs'], cwd=source, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_backend_disables_persistent_bytecode():
    # The actual packaged Windows workflow additionally checks the on-disk tree.
    assert app.sys.dont_write_bytecode is True


@pytest.mark.parametrize('method,path', [('GET','/api/service-mode/local/status'),
                                        ('POST','/api/service-mode/local/receiver/inspect')])
def test_widget_origin_without_token_cannot_reach_privileged_adapters(server, monkeypatch, method, path):
    monkeypatch.setattr(app,'_host_credential_store',lambda:pytest.fail('widget touched credentials'))
    monkeypatch.setattr(app,'_receiver_service',lambda:pytest.fail('widget acquired controller'))
    status, body = request(server,method,path,body={},origin='https://widget.invalid')
    assert status == 403 and TOKEN not in json.dumps(body)


def test_existing_credential_action_adopts_only_selected_legacy_pair(server, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from ascent_core import service_credentials as credentials

    monkeypatch.setattr(app.local_settings, 'config_root', lambda: tmp_path)
    monkeypatch.setattr(app, 'SESSION', SimpleNamespace(device=SimpleNamespace(identity={
        'device_name': 'Ascent_VRX', 'firmware': 'Ascent_G_Gnd_19_2_14',
    })))
    private, public = app._legacy_credential_paths('ecdsa')
    private.parent.mkdir()
    private.write_bytes(b'fixture-protected-key')
    public.write_bytes(b'ecdsa-sha2-nistp256 fixture')
    store = SimpleNamespace(status=lambda: {'credential_present': False})
    monkeypatch.setattr(app, '_selected_service_credential', lambda kind: store)
    monkeypatch.setattr(credentials.CurrentUserDpapi, 'unprotect', lambda _, wrapped: b'fixture-raw-key')
    adopted = []

    def adopt(destination, credential, *, device_name, firmware):
        assert destination is store and device_name == 'Ascent_VRX'
        assert credential.public_key == 'ecdsa-sha2-nistp256 fixture'
        assert credential.private_key == b'fixture-raw-key'
        adopted.append(firmware)

    monkeypatch.setattr(credentials, 'adopt_windows_credential', adopt)
    path = '/api/service-mode/local/credential'
    body = {'action': 'adopt-legacy', 'key_type': 'ecdsa', 'confirmed': True}
    assert request(server, 'POST', path, body=body)[0] == 403
    assert request(server, 'POST', path, token=TOKEN, body={**body, 'confirmed': False})[0] == 409
    assert request(server, 'POST', path, token=TOKEN, body={**body, 'key_type': 'ed25519'})[0] == 409
    assert not adopted
    code, result = request(server, 'POST', path, token=TOKEN, body=body)
    assert code == 200 and result['receiver_access'] is False
    assert adopted == ['Ascent_G_Gnd_19_2_14']
    assert private.read_bytes() == b'fixture-protected-key'
    assert public.read_bytes() == b'ecdsa-sha2-nistp256 fixture'


def test_ac_edition_hides_service_mode_endpoints(server, monkeypatch):
    # In the base AC edition every local service-mode route answers 404 ahead of
    # the host-session check, so the receiver first-access path is unreachable even
    # with a valid host token. Enabling it requires the AC+ (acplus) edition.
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', False)
    for method, path in [('GET', '/api/service-mode/local/status'),
                         ('POST', '/api/service-mode/local/credential'),
                         ('POST', '/api/service-mode/local/receiver/inspect'),
                         ('POST', '/api/service-mode/local/prepare'),
                         ('POST', '/api/service-mode/local/enabled'),
                         ('POST', '/api/service-mode/local/activate')]:
        status, doc = request(server, method, path, token=TOKEN, body={'confirmed': True})
        assert status == 404 and doc['error'] == 'SERVICE_MODE_NOT_AVAILABLE'


@pytest.mark.parametrize('enrolled,authenticated', [(False, False), (True, False), (True, True), (True, None)])
def test_saved_enrollment_is_scoped_to_desktop_and_selected_receiver(server, monkeypatch, enrolled, authenticated):
    from contextlib import contextmanager
    from ascent_core.service_access import AccessDenied

    target = object()

    class Service:
        _selector = None

        def capture(self):
            return target

        @contextmanager
        def enrolled(self, selected, *, key_type):
            assert selected is target and key_type is None
            if not enrolled:
                raise AccessDenied('RECEIVER_ENROLLMENT_REQUIRED')
            yield

        def enrollment_authenticated(self):
            assert enrolled
            if authenticated is None:
                raise OSError('unavailable')
            return authenticated

        def check(self, selected):
            assert selected is target

    service = Service()
    service._selector = service
    monkeypatch.setattr(app, '_receiver_service', lambda: service)
    path = '/api/service-mode/local/status?view=enrollment'
    assert request(server, 'GET', path)[0] == 403
    assert request(server, 'GET', path, token=TOKEN) == (200, {
        'ok': True, 'enrolled': enrolled, 'authenticated': authenticated})
    if enrolled:
        def changed(selected):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        monkeypatch.setattr(service, 'check', changed)
        assert request(server, 'GET', path, token=TOKEN)[0] == 409


def test_desktop_disable_ends_bound_views_and_retires_service(server, monkeypatch, tmp_path):
    from ascent_core.service_access import AccessDenied

    path = '/api/service-mode/local/enabled'
    monkeypatch.setattr(app, '_SERVICE_MODE_ENABLED', True)
    monkeypatch.setattr(app, '_RECEIVER_SERVICE', None)
    monkeypatch.setattr(app.local_settings, 'config_root', lambda: tmp_path)
    monkeypatch.setattr(app, '_build_activation_orchestrator', lambda *_: pytest.fail('unexpected activation'))
    views = server.reviewed_widget_views
    active = [{'name': 'bound', 'receiver': {}}, {'name': 'local'}]
    monkeypatch.setattr(views, 'status', lambda: list(active))
    monkeypatch.setattr(views, 'unload', lambda name: active.remove({'name': name, 'receiver': {}}))

    off = {'enabled': False}
    assert request(server, 'POST', path, body=off)[0] == 403
    for body in ({}, {'enabled': 0}, {'enabled': 'false'}, {**off, 'receiver': 'unexpected'}):
        assert request(server, 'POST', path, token=TOKEN, body=body)[0] == 409
    with app.DEVICE_MUTATION_LOCK:
        assert request(server, 'POST', path, token=TOKEN, body=off)[1]['error'] == 'DEVICE_BUSY'
    assert app._SERVICE_MODE_ENABLED and len(active) == 2

    for _ in range(10):
        previous = app._receiver_service()
        assert request(server, 'POST', path, token=TOKEN, body=off) == (200, {'ok': True, **off})
        assert active == [{'name': 'local'}]
        assert request(server, 'GET', '/api/app')[1]['service_mode_enabled'] is False
        assert app.local_service_activate({})['error'] == 'SERVICE_MODE_DISABLED'
        assert app.receiver_readiness_request('inspect', {})['error'] == 'SERVICE_MODE_DISABLED'
        with pytest.raises(AccessDenied, match='SERVICE_MODE_DISABLED'):
            app._receiver_service()
        assert request(server, 'POST', path, token=TOKEN, body={'enabled': True}) == (
            200, {'ok': True, 'enabled': True})
        assert app._receiver_service() is not previous
        with pytest.raises(AccessDenied, match='SERVICE_MODE_PROVIDER_UNAVAILABLE'):
            previous._require()


def test_disable_preserves_off_state_if_a_bound_view_fails_to_stop(server, monkeypatch):
    monkeypatch.setattr(app, '_SERVICE_MODE_ENABLED', True)
    monkeypatch.setattr(app, '_RECEIVER_SERVICE', None)
    views = server.reviewed_widget_views
    monkeypatch.setattr(views, 'status', lambda: [{'name': name, 'receiver': {}} for name in ('first', 'second')])
    attempted = []

    def unload(name):
        attempted.append(name)
        if name == 'first':
            raise OSError('fixture')

    monkeypatch.setattr(views, 'unload', unload)
    status, doc = request(server, 'POST', '/api/service-mode/local/enabled', token=TOKEN, body={'enabled': False})
    assert status == 409 and doc == {'ok': False, 'enabled': False, 'error': 'WIDGET_STOP_UNCONFIRMED'}
    assert attempted == ['first', 'second']
    assert not app._SERVICE_MODE_ENABLED


def test_tracker_home_requires_edition_desktop_and_same_origin(server, monkeypatch):
    path = '/api/widgets/tracker/home'
    monkeypatch.setattr(app, '_tracker_home_request', lambda body: ({'ok': True}, 200))
    assert request(server, 'POST', path, body={'action':'read'})[0] == 403
    assert request(server, 'POST', path, token=TOKEN, origin='http://other.invalid', body={'action':'read'})[0] == 403
    assert request(server, 'POST', path, token=TOKEN, body={'action':'read'})[0] == 200
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', False)
    assert request(server, 'POST', path, token=TOKEN, body={'action':'read'})[0] == 404


def test_ownship_requires_acplus_and_host_session(server, monkeypatch):
    path = '/api/settings/ownship'
    monkeypatch.setattr(app, '_ownship_request', lambda body: ({'ok': True}, 200))
    assert request(server, 'POST', path, body={})[0] == 403
    assert request(server, 'POST', path, token=TOKEN, body={})[0] == 200
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', False)
    assert request(server, 'POST', path, token=TOKEN, body={})[0] == 404


def test_activation_log_records_only_failure_categories(server, monkeypatch, capsys):
    path = '/api/service-mode/local/activate'
    secret = 'synthetic-private-value'
    result = {'ok': False, 'stage': 'VERIFY', 'failure_class': 'AUTHENTICATION', 'detail': secret}
    monkeypatch.setattr(app, 'local_service_activate', lambda body: result)
    assert request(server, 'POST', path, token=TOKEN, body={})[0] == 409
    err = capsys.readouterr().err
    assert 'stage=VERIFY category=AUTHENTICATION' in err and secret not in err
    result.update(stage=secret, failure_class=secret)
    assert request(server, 'POST', path, token=TOKEN, body={})[0] == 409
    err = capsys.readouterr().err
    assert 'stage=HOST category=UNCONFIRMED' in err and secret not in err
    result.update(ok=True)
    assert request(server, 'POST', path, token=TOKEN, body={})[0] == 200
    assert 'Service Mode activation failed' not in capsys.readouterr().err


def test_restore_portable_only_accepts_native_selection(server, monkeypatch):
    url = '/api/service-mode/local/restore-portable'
    opened = []
    monkeypatch.setattr(app.local_settings, 'service_key_mode', lambda: 'portable')
    monkeypatch.setattr(app, 'firmware_browse', lambda *args: opened.append(True) or {'cancelled': True})
    for body in ({}, {'confirmed': False}, {'confirmed': 1}, {'confirmed': True, 'path': 'fixture'}):
        assert request(server, 'POST', url, token=TOKEN, body=body)[0] == 409
    body = {'confirmed': True}
    assert request(server, 'POST', url, body=body)[0] == 403
    assert request(server, 'POST', url, token=TOKEN, body=body, origin='http://foreign.invalid')[0] == 403
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', False)
    assert request(server, 'POST', url, token=TOKEN, body=body)[0] == 404
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', True)
    assert not opened
    assert request(server, 'POST', url, token=TOKEN, body=body) == (200, {'ok': True, 'cancelled': True})
    assert opened == [True]


def test_restore_rechecks_mode_after_picker(server, monkeypatch):
    modes = iter(['portable', 'windows_protected'])
    monkeypatch.setattr(app.local_settings, 'service_key_mode', lambda: next(modes))
    monkeypatch.setattr(app, 'firmware_browse', lambda *args: {'path': 'private-selection'})
    status, doc = request(server, 'POST', '/api/service-mode/local/restore-portable',
                          token=TOKEN, body={'confirmed': True})
    assert status == 409 and doc == {'ok': False, 'error': 'PORTABLE_MODE_REQUIRED'}
