"""Trusted startup, fixed folder ownership and real HTTP route refusal."""
import json
import http.client
import time
from pathlib import Path
import pytest
from test_service_local_http import app, server, request, TOKEN


def complete(instance):
    end = time.monotonic() + 2
    while time.monotonic() < end:
        doc = instance.widget_catalog_status()
        if doc and not doc['scan_in_progress']:
            return doc
        time.sleep(.005)
    pytest.fail('catalog did not finish')


def test_startup_is_explicit_idempotent_and_keeps_fixed_nonconfigurable_root(server, monkeypatch, tmp_path):
    first = tmp_path / 'first'
    monkeypatch.setattr(app.local_settings, 'config_root', lambda: first)
    monkeypatch.setattr(app.local_settings, 'save_root', lambda: pytest.fail('configurable save root used'))
    assert server.widget_catalog_status() is None
    server.start_widget_catalog()
    doc = complete(server)
    assert doc['result']['status'] == 'FOLDER_MISSING' and not first.exists()
    assert server._catalog.folder == first / 'Widgets'
    generation = doc['generation']
    monkeypatch.setattr(app.local_settings, 'config_root', lambda: tmp_path / 'other')
    server.start_widget_catalog()
    assert server.widget_catalog_status()['generation'] == generation
    assert server._catalog.folder == first / 'Widgets'
    assert str(tmp_path) not in json.dumps(doc) and TOKEN not in json.dumps(doc)


@pytest.mark.parametrize('method,path', [('GET', '/api/widgets/local/catalog'), ('POST', '/api/widgets/local/rescan'), ('POST', '/api/widgets/local/open-folder')])
@pytest.mark.parametrize('token', [None, '8' * 64, 'bad'])
def test_unauthorized_calls_cannot_reach_catalog(server, monkeypatch, method, path, token):
    monkeypatch.setattr(server, 'widget_catalog_status', lambda **kw: pytest.fail('unauthorized catalog'))
    code, body = request(server, method, path, token=token, body={})
    assert code == 403 and body['error'] == 'DESKTOP_HOST_SESSION_REQUIRED'


def test_absent_startup_is_not_implicitly_created_by_http(server, monkeypatch):
    monkeypatch.setattr(app.local_settings, 'config_root', lambda: pytest.fail('request chose folder'))
    for method, path in [('GET', '/api/widgets/local/catalog'), ('POST', '/api/widgets/local/rescan')]:
        code, body = request(server, method, path, token=TOKEN, body={} if method == 'POST' else None)
        assert code == 503 and body['error'] == 'CATALOG_NOT_STARTED'


@pytest.mark.parametrize('path,body', [('/api/widgets/local/rescan', {'folder': 'synthetic-root'}),
                                     ('/api/widgets/local/rescan', {'confirmed': True}),
                                     ('/api/widgets/local/rescan?folder=synthetic-root', {}),
                                     ('/api/widgets/local/rescan', []),
                                     ('/api/widgets/local/catalog?folder=synthetic-root', None)])
def test_path_and_body_parameters_are_refused_before_catalog_access(server, monkeypatch, path, body):
    monkeypatch.setattr(server, 'widget_catalog_status', lambda **kw: pytest.fail('parameter reached catalog'))
    method = 'GET' if '/catalog?' in path else 'POST'
    code, result = request(server, method, path, token=TOKEN, body=body)
    assert code == 400 and result['error'] == 'INVALID_CATALOG_REQUEST'


def test_status_rescan_and_shutdown_do_not_touch_service_or_receiver(server, monkeypatch, tmp_path):
    monkeypatch.setattr(app.local_settings, 'config_root', lambda: tmp_path)
    monkeypatch.setattr(app, '_host_credential_store', lambda: pytest.fail('catalog touched credentials'))
    monkeypatch.setattr(app, '_receiver_service', lambda: pytest.fail('catalog touched receiver'))
    server.start_widget_catalog()
    first = complete(server)
    code, doc = request(server, 'GET', '/api/widgets/local/catalog', token=TOKEN)
    assert code == 200 and doc['generation'] == first['generation']
    code, doc = request(server, 'POST', '/api/widgets/local/rescan', token=TOKEN, body={})
    assert code == 202 and doc['generation'] == first['generation'] + 1
    last = complete(server)
    assert last['result']['status'] == 'FOLDER_MISSING' and not (tmp_path / 'Widgets').exists()
    assert not last['registration_performed'] and not last['activation_performed']
    server.server_close()
    assert server.widget_catalog_status()['phase'] == 'CLOSED'
    assert server.start_widget_catalog() is None


@pytest.mark.parametrize('method,path', [('POST', '/api/widgets/local/catalog'), ('GET', '/api/widgets/local/rescan')])
def test_wrong_method_cannot_reach_catalog(server, monkeypatch, method, path):
    monkeypatch.setattr(server, 'widget_catalog_status', lambda **kw: pytest.fail('wrong method reached catalog'))
    assert request(server, method, path, token=TOKEN, body={})[0] == 405


def test_foreign_origin_cannot_reach_catalog_even_with_token(server, monkeypatch):
    monkeypatch.setattr(server, 'widget_catalog_status', lambda **kw: pytest.fail('foreign origin reached catalog'))
    assert request(server, 'POST', '/api/widgets/local/rescan', token=TOKEN, body={}, origin='https://widget.invalid')[0] == 403


def test_no_native_session_disables_startup(server, monkeypatch):
    monkeypatch.setattr(app, '_HOST_SESSION_TOKEN', '')
    monkeypatch.setattr(app.local_settings, 'config_root', lambda: pytest.fail('untrusted startup'))
    assert server.start_widget_catalog() is None


def test_main_starts_catalog_and_closes_it_on_exit(monkeypatch):
    calls = []
    class OwnedServer:
        server_address = ('127.0.0.1', 40000)
        def __init__(self, *args): pass
        def start_widget_catalog(self): calls.append('start')
        def serve_forever(self): calls.append('serve'); raise KeyboardInterrupt
        def server_close(self): calls.append('close')
    monkeypatch.setattr(app, 'AscentHTTPServer', OwnedServer)
    monkeypatch.setattr(app.sys, 'argv', ['host', '--no-browser'])
    monkeypatch.setitem(app.SERVER_REF, 'server', None)
    app.main()
    assert calls == ['start', 'serve', 'close']


def test_boot_discovery_and_explicit_rescan_observe_only_current_package_metadata(server, monkeypatch, tmp_path):
    from test_widget_catalog import package, tree
    folder = tmp_path / 'Widgets'
    folder.mkdir()
    package(folder / 'fixture.zip', version='0.1.0', text='must not render this view')
    before = tree(folder)
    monkeypatch.setattr(app.local_settings, 'config_root', lambda: tmp_path)
    server.start_widget_catalog()
    first = complete(server)
    assert tree(folder) == before
    assert first['result']['entries'][0]['package']['version'] == '0.1.0'
    assert 'must not render this view' not in json.dumps(first)
    package(folder / 'fixture.zip', version='0.2.0')
    assert server.widget_catalog_status()['result']['entries'][0]['package']['version'] == '0.1.0'
    assert request(server, 'POST', '/api/widgets/local/rescan', token=TOKEN, body={})[0] == 202
    latest = complete(server)
    assert latest['result']['entries'][0]['package']['version'] == '0.2.0'
    assert not latest['result']['entries'][0]['package']['executable']


def test_folder_open_action_uses_captured_root_and_schedules_observation(server, monkeypatch, tmp_path):
    import ascent_core.widget_catalog_host as host
    calls = []
    monkeypatch.setattr(app.local_settings, 'config_root', lambda: tmp_path)
    monkeypatch.setattr(host, 'open_catalog_folder', lambda path: calls.append(path) or {'ok': True, 'open_requested': True})
    server.start_widget_catalog()
    generation = complete(server)['generation']
    monkeypatch.setattr(app.local_settings, 'config_root', lambda: tmp_path / 'other')
    code, result = request(server, 'POST', '/api/widgets/local/open-folder', token=TOKEN, body={'path': 'synthetic-other'})
    assert code == 400 and not calls
    code, result = request(server, 'POST', '/api/widgets/local/open-folder', token=TOKEN, body={})
    assert code == 200 and result == {'ok': True, 'open_requested': True}
    assert calls == [tmp_path / 'Widgets']
    assert complete(server)['generation'] == generation + 1
    assert request(server, 'GET', '/api/widgets/local/open-folder', token=TOKEN)[0] == 405
    assert str(tmp_path) not in json.dumps(result)


@pytest.mark.parametrize('method,path,body', [
    ('GET', '/api/widgets/local/catalog', {'folder': 'synthetic-other'}),
    ('POST', '/api/widgets/local/rescan', {'padding': 'x' * 100}),
    ('POST', '/api/widgets/local/open-folder', {'padding': 'x' * 100}),
])
def test_catalog_body_parameters_and_oversize_are_refused_before_adapters(server, monkeypatch, method, path, body):
    monkeypatch.setattr(server, 'widget_catalog_status', lambda **kw: pytest.fail('body reached catalog'))
    monkeypatch.setattr(server, 'open_widget_catalog_folder', lambda: pytest.fail('body reached opener'))
    assert request(server, method, path, token=TOKEN, body=body)[0] == 400


@pytest.mark.parametrize('header', ['duplicate-length', 'transfer-coding'])
def test_ambiguous_catalog_body_framing_is_refused_before_adapters(server, monkeypatch, header):
    monkeypatch.setattr(server, 'widget_catalog_status', lambda **kw: pytest.fail('framing reached catalog'))
    connection = http.client.HTTPConnection('localhost', server.server_address[1], timeout=3)
    connection.putrequest('POST', '/api/widgets/local/rescan')
    connection.putheader('X-Ascent-Host-Token', TOKEN)
    connection.putheader('Content-Length', '0')
    if header == 'duplicate-length':
        connection.putheader('Content-Length', '0')
    else:
        connection.putheader('Transfer-Encoding', 'chunked')
    connection.endheaders()
    response = connection.getresponse()
    assert response.status == 400
    assert json.loads(response.read())['error'] == 'INVALID_CATALOG_REQUEST'
    connection.close()


@pytest.mark.parametrize('method,path', [
    ('GET', '/api/widgets/local/catalog;folder=synthetic-other'),
    ('POST', '/api/widgets/local/rescan;folder=synthetic-other'),
    ('POST', '/api/widgets/local/open-folder;folder=synthetic-other'),
])
def test_semicolon_parameters_cannot_reach_catalog_or_folder_adapters(server, monkeypatch, method, path):
    calls = []
    monkeypatch.setattr(server, 'widget_catalog_status', lambda **kw: calls.append('catalog') or {'ok': True})
    monkeypatch.setattr(server, 'open_widget_catalog_folder', lambda: calls.append('folder') or {'ok': True, 'open_requested': True})
    code, result = request(server, method, path, token=TOKEN, body={} if method == 'POST' else None)
    assert code == 400 and result['error'] == 'INVALID_CATALOG_REQUEST'
    assert calls == []


def test_catalog_preview_at_pinned_release_path_cannot_authorize_deployment(
        server, monkeypatch, tmp_path):
    from types import SimpleNamespace

    from ascent_core.service_receiver import ReceiverService
    from test_widget_catalog import package

    release_id = 'netrunner-max-2.10.2'
    library = tmp_path / 'Widgets'
    library.mkdir()
    archive = library / (release_id + '.zip')
    package(archive, identity='netrunner')
    before = archive.read_bytes()

    target = SimpleNamespace(
        binding=SimpleNamespace(receiver_identity='fixture-receiver'),
        device_name='Ascent_VRX_max_WF', serial_number='fixture-serial',
        hardware='fixture-hardware', firmware='fixture-firmware',
        host='127.0.0.1', source_ip='127.0.0.1',
    )
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target),
        enrollments=None, credentials=None, transport=None, enabled=lambda: True)

    def unexpected_enrollment(*args, **kwargs):
        pytest.fail('An unverified catalog archive reached receiver enrollment')

    monkeypatch.setattr(service, 'enrolled', unexpected_enrollment)
    monkeypatch.setattr(app, '_receiver_service', lambda: service)
    monkeypatch.setattr(app.local_settings, 'config_root', lambda: tmp_path)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: library)

    server.start_widget_catalog()
    catalog = complete(server)
    assert len(catalog['result']['entries']) == 1
    entry = catalog['result']['entries'][0]
    assert entry['status'] == 'VALIDATED_PREVIEW'
    assert entry['package']['id'] == 'netrunner'
    assert entry['package']['executable'] is False
    assert entry['package']['publisher_verified'] is False

    action = {'widget_id': 'netrunner', 'action': 'install', 'confirm': True,
              'expected_target': service._widget_target_document(target),
              'release_id': release_id}
    endpoint = '/api/widgets/manager/action'
    assert request(server, 'POST', endpoint, body=action)[0] == 403
    assert request(server, 'POST', endpoint, token=TOKEN, body=action) == (
        409, {'ok': False, 'error': 'WIDGET_ARCHIVE_INVALID'})
    assert request(server, 'POST', endpoint, token=TOKEN,
                   body=action | {'archive': archive.name}) == (
        409, {'ok': False, 'error': 'WIDGET_REQUEST_INVALID'})
    assert archive.read_bytes() == before


def test_declarative_view_load_checks_exact_library_snapshot(server, monkeypatch, tmp_path):
    from test_widget_catalog import package, tree

    library = tmp_path / 'Widgets'
    library.mkdir()
    name = 'fixture.zip'
    file = library / name
    view_text = '<script>synthetic()</script>'
    package(file, text=view_text)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: library)
    monkeypatch.setattr(app, 'ROOT', tmp_path)
    (tmp_path / 'netrunner-download-pins.json').write_text('{}', encoding='utf-8')
    monkeypatch.setattr(app.Path, 'home', lambda: tmp_path)
    monkeypatch.setattr(app.local_settings, 'save_root', lambda: pytest.fail('declarative view touched save root'))
    monkeypatch.setattr(app, '_receiver_service', lambda: pytest.fail('declarative view touched receiver'))

    paths = '/api/widgets/packages/'
    def discover():
        code, result = request(server, 'GET', paths + 'discover', token=TOKEN)
        assert code == 200
        return result

    def action(verb, body, token=TOKEN):
        return request(server, 'POST', paths + verb, token=token, body=body)[0]

    first = discover()
    assert first['declarative'] == [] and view_text not in json.dumps(first)
    [row] = first['packages']
    selection = {'name': name, 'sha256': row['sha256']}
    assert action('load', selection, token=None) == 403
    assert action('load', {**selection, 'name': '../outside.zip'}) == 409
    package(file, version='0.2.0', text=view_text)
    assert action('load', selection) == 409

    selection['sha256'] = discover()['packages'][0]['sha256']
    before = tree(tmp_path)
    assert action('load', selection) == 200
    assert action('load', selection) == 200
    [loaded] = discover()['declarative']
    assert loaded == {'id': 'example-hello', **selection, 'version': '0.2.0',
                      'text': view_text, 'display_name': 'Synthetic widget'}
    assert tree(tmp_path) == before

    package(file, version='0.3.0')
    updated = discover()['packages'][0]['sha256']
    assert action('load', {'name': name, 'sha256': updated}) == 409
    assert action('unload', {'id': loaded['id'], 'sha256': updated}) == 409
    assert discover()['declarative'] == [loaded]
    assert action('unload', {'id': loaded['id'], 'sha256': selection['sha256']}) == 200
    assert discover()['declarative'] == []
    assert action('load', {'name': name, 'sha256': updated}) == 200
    server.server_close()
    assert server.declarative_widget_views.status() == []

def test_reviewed_desktop_widget_lifecycle_keeps_receiver_and_secrets_out(server, monkeypatch, tmp_path):
    from hashlib import sha256
    from urllib.request import urlopen
    from zipfile import ZipFile
    from ascent_core import reviewed_views

    library = tmp_path / 'Widgets'
    library.mkdir()
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: library)
    monkeypatch.setattr(app.local_settings, 'config_root', lambda: tmp_path)
    monkeypatch.setattr(app, '_receiver_service', lambda: pytest.fail('widget accessed receiver'))
    monkeypatch.setenv('ASCENT_HOST_SESSION_TOKEN', 'synthetic-secret')
    name = 'reviewed-view-test.zip'
    entry = 'host/widget_server.py'
    code = """import os, sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
assert sys.argv[1:] == ['--parent-pipe']
assert 'ASCENT_HOST_SESSION_TOKEN' not in os.environ
with ThreadingHTTPServer(('127.0.0.1', 0), SimpleHTTPRequestHandler) as server:
    Thread(target=lambda: (sys.stdin.buffer.read(), server.shutdown()), daemon=True).start()
    print(f'http://127.0.0.1:{server.server_port}/', flush=True)
    server.serve_forever()
"""
    archive = library / name
    with ZipFile(archive, 'w') as bundle:
        bundle.writestr(entry, code)
        bundle.writestr('index.html', 'Reviewed test GUI')
    approved = archive.read_bytes()
    review = reviewed_views.Review('picker', 'e37f654-test', sha256(approved).hexdigest(),
                                   (entry, 'index.html'))
    monkeypatch.setitem(reviewed_views.REVIEWS, name, review)
    paths = '/api/widgets/packages/'
    assert request(server, 'POST', paths + 'load', token=None, body={'name': name})[0] == 403
    assert request(server, 'POST', paths + 'load', token=TOKEN,
                   body={'name': name, 'receiver': 'synthetic'})[0] == 409
    archive.write_bytes(b'tampered')
    assert request(server, 'POST', paths + 'load', token=TOKEN, body={'name': name})[0] == 409
    archive.write_bytes(approved)
    assert request(server, 'POST', paths + 'load', token=TOKEN, body={'name': name})[0] == 200

    def discover():
        status, doc = request(server, 'GET', paths + 'discover', token=TOKEN)
        assert status == 200
        return doc

    assert any(row['kind'] == 'monitor' and row['name'] == name for row in discover()['packages'])
    [running] = discover()['monitors']
    with urlopen(running['url'], timeout=3) as response:
        assert response.read() == b'Reviewed test GUI'
    alternate = 'ascent-picker-bench-123abcd.zip'
    (library / alternate).write_bytes(approved)
    monkeypatch.setitem(reviewed_views.REVIEWS, alternate,
                       reviewed_views.Review('picker', '123abcd-test', review.digest, review.files))
    assert request(server, 'POST', paths + 'load', token=TOKEN, body={'name': alternate})[0] == 200
    [replacement] = discover()['monitors']
    assert replacement['name'] == alternate
    assert replacement['url'] != running['url']
    assert request(server, 'POST', paths + 'unload', token=TOKEN, body={'name': alternate})[0] == 200
    assert discover()['monitors'] == []


def test_widget_unload_through_http_removes_receiver_files_and_keeps_zip(server, monkeypatch, tmp_path):
    from contextlib import contextmanager
    from hashlib import sha256
    import subprocess
    from types import SimpleNamespace
    from zipfile import ZipFile

    from ascent_core import receiver_ssh
    from ascent_core.service_access import ReceiverBinding
    from ascent_core.service_receiver import ReceiverService

    tools = tmp_path / 'remote-tools'
    library = tmp_path / 'library'
    tools.mkdir()
    library.mkdir()
    release_id = 'netrunner-max-2.10.2'
    archive = library / (release_id + '.zip')
    digests = {}
    with ZipFile(archive, 'w') as bundle:
        for name in receiver_ssh._NETRUNNER_TOOLS:
            data = name.encode()
            bundle.writestr(name, data)
            (tools / name).write_bytes(data)
            digests[name] = sha256(data).hexdigest()
    archive_bytes = archive.read_bytes()
    pins = {release_id: {'widget_id': 'netrunner', 'version': '2.10.2',
                         'sha256': sha256(archive_bytes).hexdigest(), 'files': digests,
                         'receiver_lifecycle': {op: 'netrunner-' + op
                                                for op in ('load', 'update', 'unload', 'status')}}}
    (tmp_path / 'netrunner-download-pins.json').write_text(json.dumps(pins))

    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture-receiver', 'fixture-transport'),
                             device_name='Ascent_VRX_max_WF', serial_number='0001',
                             hardware='fixture-board', firmware='fixture-firmware',
                             host='127.0.0.1', source_ip='127.0.0.1')

    @contextmanager
    def enrolled(current, *, key_type):
        assert current is target
        yield SimpleNamespace(target=current, host_public_key=None, credential=None, check=lambda: None)

    @contextmanager
    def authenticated(*_, **options):
        yield ['local test shell'], {}

    def capture(args, env, *, timeout=5):
        result = subprocess.run(['sh', '-c', 'pidof() { return 1; }; ' + args[-1]],
                                capture_output=True, timeout=10)
        return result.returncode, result.stdout

    ssh = receiver_ssh.ReadinessSsh(channel=None, capture=capture)
    monkeypatch.setattr(ssh, '_authenticated_args', authenticated)
    monkeypatch.setattr(receiver_ssh, '_NETRUNNER_ROOT', str(tools))
    monkeypatch.setattr(receiver_ssh, '_NETRUNNER_STARTUP', str(tmp_path / 'fixture-startup'))
    monkeypatch.setattr(receiver_ssh, '_NETRUNNER_TEMP_FILES', (str(tmp_path / 'fixture-log'),))
    monkeypatch.setattr(receiver_ssh, '_NETRUNNER_AP_CONFIG_FILES', (str(tmp_path / 'fixture-ap'),))
    monkeypatch.setattr(receiver_ssh, '_NETRUNNER_CONTROL_DIR', str(tmp_path / 'fixture-control'))
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, enabled=lambda: True, transport=ssh)
    monkeypatch.setattr(service, 'enrolled', enrolled)
    monkeypatch.setattr(app, '_receiver_service', lambda: service)
    monkeypatch.setattr(app, 'ROOT', tmp_path)
    monkeypatch.setattr(app.local_settings, 'config_root', lambda: tmp_path)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: library)

    code, status = request(server, 'GET', '/api/widgets/manager', token=TOKEN)
    assert code == 200
    assert status['installed_version'] == '2.10.2'
    assert status['available_releases'] == [{'id': release_id, 'version': '2.10.2', 'action': 'unload'}]
    body = {'widget_id': 'netrunner', 'action': 'unload', 'confirm': True, 'release_id': release_id,
            'expected_target': status['receiver']}
    endpoint = '/api/widgets/manager/action'
    wrong_receiver = {**status['receiver'], 'serial_number': '0002'}
    assert request(server, 'POST', endpoint, token=TOKEN, body={**body, 'expected_target': wrong_receiver})[0] == 409
    assert tools.is_dir()
    assert request(server, 'POST', endpoint, token=TOKEN, body=body)[0] == 200
    assert not tools.exists()
    assert archive.read_bytes() == archive_bytes
    code, status = request(server, 'GET', '/api/widgets/manager', token=TOKEN)
    assert code == 200
    assert status['files_present'] is False
    assert status['unloaded_version'] == '2.10.2'
