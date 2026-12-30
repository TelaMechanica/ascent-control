"""Trusted startup, fixed folder ownership and real HTTP route refusal."""
import json
import http.client
import time
from pathlib import Path
import pytest
from test_service_local_http import app, server, request, TOKEN


@pytest.mark.parametrize('model,firmware,provider,change,error', [
    ('Ascent_VRX_Pro', '18.21.10', None, 'stable', None),
    ('Ascent_VRX', '19.2.14', 'classic', 'stable', None),
    ('Ascent_VRX_Max_WF', '19.2.14', 'max', 'stable', None),
    ('Ascent_VRX_Max_WF', '19.2.17', 'max', 'stable', None),
    ('Ascent_VRX_Max_HF', 'Ascent_VRX_Pro_18_21_10', None, 'stable', None),
    ('Unknown', '', None, 'stable', None),
    ('Ascent_VRX_Max', 'fixture', 'max', 'boot', 'WIDGET_BOOT_CHANGED'),
    ('Ascent_VRX_Max', 'fixture', 'max', 'binding', 'RECEIVER_BINDING_CHANGED'),
    ('Ascent_VRX_Max', 'fixture', 'max', 'missing', 'WIDGET_BOOT_UNVERIFIED'),
])
@pytest.mark.parametrize('path', ['/api/widgets/manager', '/api/widgets/manager/status'])
def test_manager_status_requires_one_verified_receiver_boot(path, server, monkeypatch, tmp_path,
                                                            model, firmware, provider, change, error):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from ascent_core.service_access import ReceiverBinding
    from ascent_core.service_receiver import ReceiverService

    boot = '12345678-1234-1234-1234-123456789abc'
    other = '87654321-1234-1234-1234-123456789abc'
    first = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                            device_name=model, serial_number='fixture',
                            hardware='fixture', firmware=firmware, host='fixture', source_ip=None)
    last = SimpleNamespace(**vars(first)) if change == 'binding' else first
    if change == 'binding':
        last.binding = ReceiverBinding(2, 'fixture', 'attached')
    targets = iter((first, first, last) if provider == 'classic' else (first, last))
    replies = iter((boot, {'boot': other, 'missing': 'unavailable'}.get(change, boot)))
    commands = []

    def read_boot(_lease, command, timeout):
        assert '/proc/sys/kernel/random/boot_id' in command and timeout == 5
        commands.append(command)
        return {'rc': 0, 'stdout': f'BOOT_ID {next(replies)}\n'}

    service = ReceiverService(selector=SimpleNamespace(capture=lambda: next(targets)),
                              credentials=None, enrollments=None,
                              transport=SimpleNamespace(_run_reviewed_widget_command=read_boot),
                              enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *_, **__: nullcontext(SimpleNamespace(check=lambda: None)))
    receiver = service._widget_target_document(first)
    monkeypatch.setattr(service, 'netrunner_widget_status', lambda **_: {'receiver': receiver})
    def mapster_inventory(*, reviewed_target, boot_id):
        assert reviewed_target == (first.binding, receiver) and boot_id == boot
        return dict(ok=True, files_present=True, runtime_verified=True, installed_version='1.2.3',
                    unload_available=False)
    monkeypatch.setattr(service, 'mapster_inventory', mapster_inventory)
    def tracker_inventory(*, reviewed_target, boot_id):
        assert reviewed_target == (first.binding, receiver) and boot_id == boot
        return dict(state='running', legacy=True, startup=True)
    monkeypatch.setattr(service, 'tracker_inventory', tracker_inventory)
    def storage(*, reviewed_target, boot_id):
        assert reviewed_target == (first.binding, receiver) and boot_id == boot
        return {'widgets_kib': {'picker': 432}}
    monkeypatch.setattr(service, 'receiver_storage', storage)
    observed = []
    def inventory(family, target):
        assert target == receiver
        observed.append(family)
        return {'state': 'Absent'}
    monkeypatch.setattr(service, 'picker_max_inventory', lambda reviewed_target: inventory('max', reviewed_target))
    monkeypatch.setattr(service, 'picker_classic_inventory',
                        lambda reviewed_target, **_: inventory('classic', reviewed_target[1]))
    monkeypatch.setattr(app, '_receiver_service', lambda: service)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: tmp_path)
    code, report = request(server, 'GET', path, token=TOKEN)

    assert observed == ([provider] if provider else [])
    if not error and provider == 'max':
        assert report['receiver_storage']['widgets_kib']['picker'] == 432
    if not error and provider == 'classic':
        assert 'load_available' not in report['picker_inventory']
    assert len(commands) == 2
    if error:
        assert (code, report) == (409, {'ok': False, 'error': error})
    else:
        assert code == 200 and report['ok'] is True
        assert report['receiver_session'] == report['lifecycle']['receiver_session']
        assert report['receiver_session']['boot_id'] == boot
        assert report['selection_epoch'] == first.binding.selection_epoch
        assert report['receiver_session']['receiver_id'] == receiver['device_id']
        if provider == 'max':
            tracker = report['lifecycle']['widgets']['tracker']
            assert tracker['receiver_state'] == 'running' and tracker['startup']
            assert tracker['receiver_payload_version'] is None
            assert not any(op['available'] for op in tracker['operations'].values())
            row = report['lifecycle']['widgets']['mapster']
            assert row['receiver_state'] == 'running'
            assert not any(operation['available'] for operation in row['operations'].values())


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


@pytest.mark.parametrize('identity', ['netrunner', 'independent-demo'])
def test_catalog_preview_at_pinned_release_path_cannot_authorize_deployment(
        server, monkeypatch, tmp_path, identity):
    from types import SimpleNamespace

    from ascent_core.service_receiver import ReceiverService
    from test_widget_catalog import package

    release_id = 'netrunner-max-2.10.2'
    library = tmp_path / 'Widgets'
    library.mkdir()
    archive = library / (release_id + '.zip')
    package(archive, identity=identity)
    before = archive.read_bytes()

    target = SimpleNamespace(
        binding=SimpleNamespace(receiver_identity='fixture-receiver', selection_epoch=5),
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
    if identity == 'netrunner':
        assert entry['status'] == 'PACKAGE_REJECTED'
        assert not entry.get('package')
    else:
        assert entry['status'] == 'VALIDATED_PREVIEW'
        assert entry['package']['id'] == identity
        assert entry['package']['executable'] is False
        assert entry['package']['publisher_verified'] is False

    boot_id = '12345678-1234-1234-1234-123456789abc'
    monkeypatch.setattr(service, 'widget_manager_session', lambda **_: (target.binding, {'boot_id': boot_id}))
    action = {'widget_id': 'netrunner', 'action': 'install', 'confirm': True, 'expected_boot_id': boot_id,
              'expected_target': service._widget_target_document(target),
              'release_id': release_id, 'expected_selection_epoch': 5}
    endpoint = '/api/widgets/manager/action'
    assert request(server, 'POST', endpoint, body=action)[0] == 403
    assert request(server, 'POST', endpoint, token=TOKEN, body=action) == (
        409, {'ok': False, 'error': 'WIDGET_ARCHIVE_INVALID'})
    assert request(server, 'POST', endpoint, token=TOKEN,
                   body=action | {'archive': archive.name}) == (
        409, {'ok': False, 'error': 'WIDGET_REQUEST_INVALID'})
    assert archive.read_bytes() == before


def test_import_rechecks_discovered_archive_before_copying(server, monkeypatch, tmp_path):
    from test_widget_catalog import package
    from hashlib import sha256

    library = tmp_path / 'Widgets'
    downloads = tmp_path / 'Downloads'
    downloads.mkdir()
    archive = downloads / 'fixture.zip'
    package(archive, version='0.1.0')
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: library)
    monkeypatch.setattr(app, 'ROOT', tmp_path)
    (tmp_path / 'netrunner-download-pins.json').write_text('{}', encoding='utf-8')
    monkeypatch.setattr(app.Path, 'home', lambda: tmp_path)
    paths = '/api/widgets/packages/'
    code, result = request(server, 'GET', paths + 'discover', token=TOKEN)
    assert code == 200
    [item] = result['packages']
    body = {key: item[key] for key in ('name', 'source', 'sha256')}
    package(archive, version='0.2.0')
    assert request(server, 'POST', paths + 'import', token=TOKEN, body=body)[0] == 409
    assert not (library / archive.name).exists()
    body['sha256'] = sha256(archive.read_bytes()).hexdigest()
    assert request(server, 'POST', paths + 'import', token=TOKEN, body=body)[0] == 200
    assert (library / archive.name).read_bytes() == archive.read_bytes()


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
    package(file, version='0.4.0')
    latest = discover()['packages'][0]['sha256']
    replacement = {'name': name, 'sha256': latest, 'previous_sha256': selection['sha256']}
    assert action('load', replacement) == 409
    assert discover()['declarative'][0]['sha256'] == updated
    assert action('load', {**replacement, 'previous_sha256': updated}) == 200
    assert discover()['declarative'][0]['sha256'] == latest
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
    assert request(server, 'POST', paths + 'unload', token=TOKEN, body={'name': name})[0] == 200
    assert discover()['monitors'] == []


@pytest.mark.parametrize('action,version', [('install', '1.2.3'), ('unload', '1.2.3'),
                                            ('install', '1.2.4'), ('unload', '1.2.4'), ('update', '1.2.4'),
                                            ('rollback', '1.2.4'), ('update', '1.2.5'),
                                            ('rollback', '1.2.5'), ('update', '1.2.6')])
def test_manager_mapster_action_binding(server, monkeypatch, tmp_path, action, version):
    from types import SimpleNamespace

    boot = '12345678-1234-1234-1234-123456789abc'
    target = {'device_id': 'fixture'}
    calls = []
    binding = SimpleNamespace(selection_epoch=7)
    service = SimpleNamespace(widget_manager_session=lambda **_: (binding, {'boot_id': boot}),
                              mapster_max_operation=lambda **kw: calls.append(kw))
    monkeypatch.setattr(app, '_receiver_service', lambda: service)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: tmp_path)
    body = dict(widget_id='mapster', action=action, release_id='mapster-max-' + version,
                expected_target=target, expected_boot_id=boot, expected_selection_epoch=7, confirm=True)
    endpoint = '/api/widgets/manager/action'
    for invalid in [dict(expected_selection_epoch=6), dict(expected_selection_epoch=True),
                    dict(action='rollback', release_id='mapster-max-1.2.7'), dict(release_id='mapster-max-1.2.2'),
                    dict(expected_boot_id='22345678-1234-1234-1234-123456789abc'), dict(confirm=False)]:
        assert request(server, 'POST', endpoint, token=TOKEN, body=body | invalid)[0] == 409
    assert not calls
    assert request(server, 'POST', endpoint, token=TOKEN, body=body) == (
        200, dict(ok=True, widget_id='mapster', action=action))
    assert calls == [dict(reviewed_target=(binding, target), boot_id=boot, action=action, library=tmp_path, release_id=body['release_id'])]


def test_known_corrupt_widget_is_reported_but_never_admitted(server, monkeypatch, tmp_path):
    library = tmp_path / 'library'
    library.mkdir()
    name = 'ascent-mapster-1.2.3.zip'
    (library / name).write_bytes(b'invalid')
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: library)
    monkeypatch.setattr(app, 'ROOT', tmp_path)
    monkeypatch.setattr(app.Path, 'home', lambda: tmp_path)
    (tmp_path / 'netrunner-download-pins.json').write_text('{}', encoding='utf-8')
    code, reply = request(server, 'GET', '/api/widgets/packages/discover', token=TOKEN)
    assert code == 200 and not reply['packages']
    assert reply['incompatible'] == [dict(id='mapster', version='1.2.3', name=name, source='library',
                                         reason='package_verification_failed')]


@pytest.mark.parametrize('action', ['install', 'unload', 'recover'])
def test_tracker_station_http_contract(server, monkeypatch, tmp_path, action):
    from types import SimpleNamespace
    from ascent_core import tracker_station

    boot = '12345678-1234-1234-1234-123456789abc'
    binding = SimpleNamespace(selection_epoch=12)
    target = dict(device_id='fixture', device_name='Ascent_VRX_Max_WF', serial_number='fixture',
                  firmware='Ascent_VRX_Max_19_2_17', hardware='Ascent-VRX-Max-V2.2-10.0')
    service = SimpleNamespace(widget_manager_session=lambda **_: (binding, {'boot_id': boot}))
    monkeypatch.setattr(app, '_receiver_service', lambda: service)
    monkeypatch.setattr(app.local_settings, 'config_root', lambda: tmp_path)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: tmp_path/'widgets')
    calls = []
    monkeypatch.setattr(tracker_station, 'apply', lambda *args: calls.append(args))
    body = dict(widget_id='tracker', action=action, release_id='tracker-max-wf-station',
                expected_target=target, expected_boot_id=boot, expected_selection_epoch=12, confirm=True)
    endpoint = '/api/widgets/manager/action'
    for invalid in [dict(action='update'), dict(release_id='other'), dict(expected_selection_epoch=True),
                    dict(path='other'), dict(expected_selection_epoch=13), dict(confirm=False),
                    dict(expected_boot_id='22345678-1234-1234-1234-123456789abc')]:
        assert request(server, 'POST', endpoint, token=TOKEN, body=body | invalid)[0] == 409
    assert not calls
    assert request(server, 'POST', endpoint, token=TOKEN, body=body) == (
        200, dict(ok=True, widget_id='tracker', action=action))
    assert calls == [(service, (binding, target), boot, action, tmp_path/'widgets', tmp_path)]
    if action == 'unload':
        from ascent_core.service_access import AccessDenied
        def missing_panel(*args):
            raise AccessDenied('TRACKER_UNLOADED_PANEL_UNCONFIRMED')
        monkeypatch.setattr(tracker_station, 'apply', missing_panel)
        assert request(server, 'POST', endpoint, token=TOKEN, body=body) == (
            200, dict(ok=True, widget_id='tracker', action=action, warning='TRACKER_UNLOADED_PANEL_UNCONFIRMED'))



@pytest.mark.parametrize('action', ['install', 'update', 'recover', 'rollback', 'unload'])
def test_unified_tracker_requires_matching_boot_and_generation(server, monkeypatch, tmp_path, action):
    from types import SimpleNamespace
    from ascent_core import tracker_station, tracker_bench

    boot = '12345678-1234-1234-1234-123456789abc'
    binding = SimpleNamespace(selection_epoch=7)
    target = dict(device_id='fixture', device_name='Ascent_VRX_Max_WF', serial_number='fixture',
                  firmware='Ascent_VRX_Max_19_2_17', hardware='Ascent-VRX-Max-V2.2-10.0')
    service = SimpleNamespace(widget_manager_session=lambda **_: (binding, {'boot_id': boot}))
    monkeypatch.setattr(app, '_receiver_service', lambda: service)
    monkeypatch.setattr(app.local_settings, 'config_root', lambda: tmp_path)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: tmp_path/'widgets')
    calls = []
    monkeypatch.setattr(tracker_station, 'apply_package', lambda *args: calls.append(args))
    monkeypatch.setattr(tracker_station, 'apply', lambda *args: pytest.fail('legacy dispatch'))
    body = dict(widget_id='tracker', release_id=tracker_bench.STATION_RELEASE, action=action,
                expected_target=target, expected_boot_id=boot, expected_selection_epoch=7, confirm=True)
    endpoint = '/api/widgets/manager/action'
    for invalid in [dict(expected_selection_epoch=6), dict(release_id=[]), dict(confirm=False),
                    dict(expected_boot_id='22345678-1234-1234-1234-123456789abc')]:
        assert request(server, 'POST', endpoint, token=TOKEN, body=body | invalid)[0] == 409
    assert not calls
    assert request(server, 'POST', endpoint, token=TOKEN, body=body)[0] == 200
    assert calls == [(service, (binding, target), boot, action, tmp_path/'widgets', tmp_path, tracker_bench.STATION_VERSION)]


@pytest.mark.parametrize('path,detail', [
    ('/api/widgets/manager/status', False),
    ('/api/widgets/manager', True),
])
def test_manager_read_scope_is_selected_by_host_route(server, monkeypatch, path, detail):
    calls = []

    def observe(*, include_panel):
        calls.append(include_panel)
        return {'ok': True}

    monkeypatch.setattr(app, 'netrunner_widget_status', observe)
    assert request(server, 'GET', path, token=None)[0] == 403
    assert request(server, 'GET', path + '?panel=1', token=TOKEN)[0] == 400
    assert not calls
    assert request(server, 'GET', path, token=TOKEN) == (200, {'ok': True})
    assert calls == [detail]


def test_picker_upgrade_rejects_reselection_and_missing_generation(server, monkeypatch, tmp_path):
    from types import SimpleNamespace

    boot = '12345678-1234-1234-1234-123456789abc'
    target = {'device_id': 'fixture'}
    binding = SimpleNamespace(selection_epoch=9)
    calls = []
    service = SimpleNamespace(widget_manager_session=lambda **_: (binding, {'boot_id': boot}),
                              apply_picker_max_action=lambda **kw: calls.append(kw))
    monkeypatch.setattr(app, '_receiver_service', lambda: service)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: tmp_path)
    body = dict(widget_id='picker', action='update', release_id='picker-max-1.2.9',
                expected_target=target, expected_boot_id=boot, confirm=True)
    endpoint = '/api/widgets/manager/action'
    for extra in [{}, dict(expected_selection_epoch=7), dict(expected_selection_epoch=True)]:
        assert request(server, 'POST', endpoint, token=TOKEN, body=body | extra)[0] == 409
    assert not calls
    body.update(expected_selection_epoch=9)
    assert request(server, 'POST', endpoint, token=TOKEN, body=body)[0] == 200
    assert calls == [dict(reviewed_target=(binding, target), expected_boot_id=boot, action='update',
                          library=tmp_path, release_id=body['release_id'])]


@pytest.mark.parametrize('action,layout,final,success', [
    ('install', 'PICKER_CLASSIC_ABSENT', 'PICKER_CLASSIC_PAIRED', True),
    ('install', 'PICKER_LEGACY_BOOT\nPICKER_CLASSIC_ABSENT', 'PICKER_CLASSIC_PAIRED', True),
    ('update', 'PICKER_CLASSIC_ENABLED', 'PICKER_CLASSIC_PAIRED', True),
    ('unload', 'PICKER_CLASSIC_ENABLED', 'PICKER_CLASSIC_ABSENT', True),
    ('unload', 'PICKER_CLASSIC_ENABLED', 'PICKER_CLASSIC_PARTIAL', False),
    ('install', None, None, False),
])
def test_classic_picker_manager_verifies_lifecycle(server, monkeypatch, tmp_path, action, layout, final, success):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from ascent_core import picker_unload
    from ascent_core.service_access import ReceiverBinding
    from ascent_core.service_receiver import ReceiverService
    from ascent_core.tracker_bench import receiver_lifecycle

    boot = '12345678-1234-1234-1234-123456789abc'
    target = SimpleNamespace(device_name='Ascent_VRX', hardware='FPV-Ascent-Gnd-485-V1.1-1.0',
                             serial_number='fixture', firmware='19.2.14', host='fixture', source_ip=None,
                             binding=ReceiverBinding(1, 'fixture', 'attached'))
    calls = []

    def run(_enrollment, kit, operation, observed_boot):
        assert kit == b'reviewed' and observed_boot == boot
        calls.append(operation)
        if operation == 'status':
            state = layout if len(calls) == 1 else final
            return {'rc': 0 if state else 3, 'stdout': state or ''}
        return {'rc': 0, 'stdout': {'load': 'PICKER_CLASSIC_LOAD_STAGED', 'unload': 'PICKER_CLASSIC_UNLOADED'}[operation]}

    def provision(_enrollment, startup, observed_boot, *, transition):
        assert startup == (b'osd' if 'upgrade' in calls else b'host', b'worker') and observed_boot == boot
        assert transition == 'upgrade'
        calls.append(transition)
        return dict(rc=0, stdout='CLASSIC_WIDGET_STARTUP_VERIFIED')

    transport = SimpleNamespace(_classic_picker_step=run, _provision_classic_widget_host=provision,
                                _classic_startup_version=lambda _enrollment, observed_boot: '1.2.11')
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None, enrollments=None,
                              transport=transport, enabled=lambda: True)
    identity = service._widget_target_document(target)
    monkeypatch.setattr(service, 'widget_manager_session', lambda **_: (target.binding, {'boot_id': boot}))
    monkeypatch.setattr(service, 'enrolled', lambda *_, **__: nullcontext(SimpleNamespace(check=lambda: None)))
    monkeypatch.setattr(service, 'picker_classic_runtime', lambda **_: {'state': 'Loaded', 'version': '1.2.0'})
    monkeypatch.setattr(picker_unload, 'read_classic_picker_kit', lambda _library: b'reviewed')
    monkeypatch.setattr(picker_unload, 'read_classic_picker_startup', lambda _library: (b'host', b'worker'))
    # From a 1.2.11 host the display worker runs before the Picker supervisor upgrade.
    monkeypatch.setattr(picker_unload, 'read_classic_picker_transitions',
                        lambda _library: {'osd': (b'osd', b'worker'), 'kit': {'1.2.10': b'k10', '1.2.11': b'k11', '1.2.12': b'host'},
                                          'stage': {'1.2.11': b's11', '1.2.12': b'worker'}})
    monkeypatch.setattr(app, '_receiver_service', lambda: service)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: tmp_path)

    inventory = service.picker_classic_inventory(reviewed_target=(target.binding, identity), boot_id=boot, library=tmp_path)
    operations = receiver_lifecycle({'receiver': identity, 'picker_inventory': inventory,
                                     'receiver_session': {'boot_id': boot, 'receiver_id': identity['device_id']}}, [])['widgets']['picker']['operations']
    offered = operations['load' if action == 'install' else action]
    assert offered['available'] == bool(layout)
    if layout:
        assert offered['offers'] == [{'release_id': picker_unload.CLASSIC_PICKER_RELEASE, 'receiver_payload_version': picker_unload.CLASSIC_VERSION}]
    calls.clear()
    code, response = request(server, 'POST', '/api/widgets/manager/action', token=TOKEN, body={
        'widget_id': 'picker', 'action': action, 'confirm': True, 'release_id': picker_unload.CLASSIC_PICKER_RELEASE,
        'expected_target': identity, 'expected_boot_id': boot, 'expected_selection_epoch': 1,
    })
    assert (code, response['ok']) == ((200, True) if success else (409, False))
    steps = ['upgrade', 'upgrade', 'load'] if action != 'unload' else ['unload']
    if layout and layout.startswith('PICKER_LEGACY_BOOT'):
        steps = ['load']
    assert calls == (['status', *steps, 'status'] if layout else ['status'])
    calls.clear()
    for field, stale in (('expected_selection_epoch', 0), ('expected_boot_id', '87654321' + boot[8:])):
        code, result = request(server, 'POST', '/api/widgets/manager/action', token=TOKEN, body={
            'widget_id': 'picker', 'action': action, 'confirm': True, 'release_id': picker_unload.CLASSIC_PICKER_RELEASE,
            'expected_target': identity, 'expected_boot_id': boot, 'expected_selection_epoch': 1, field: stale,
        })
        assert code == 409 and result['error'] in ('WIDGET_BOOT_CHANGED', 'RECEIVER_BINDING_CHANGED')
    assert calls == []


@pytest.mark.parametrize('kit,startup,reason', [
    (False, False, 'classic_picker_package_missing'),
    (True, False, 'classic_picker_startup_package_missing'),
    (True, True, 'classic_picker_startup_unverified'),
])
def test_classic_first_load_reports_missing_prerequisite(monkeypatch, tmp_path, kit, startup, reason):
    from ascent_core import picker_unload
    from ascent_core.service_access import AccessDenied
    from ascent_core.service_receiver import ReceiverService
    from ascent_core.tracker_bench import receiver_lifecycle

    def missing(*_args, **_kwargs):
        raise FileNotFoundError()

    def offline(**_kwargs):
        raise AccessDenied('PICKER_RUNTIME_UNAVAILABLE')

    service = ReceiverService(selector=None, credentials=None, enrollments=None, transport=None, enabled=lambda: True)
    monkeypatch.setattr(picker_unload, 'read_classic_picker_kit', (lambda _: b'kit') if kit else missing)
    monkeypatch.setattr(picker_unload, 'read_classic_picker_startup', (lambda _: (b'startup', b'worker')) if startup else missing)
    monkeypatch.setattr(service, '_classic_picker_step', lambda *_: None)
    monkeypatch.setattr(service, 'picker_classic_runtime', offline)
    target = {'device_name': 'Ascent_VRX'}
    inventory = service.picker_classic_inventory(reviewed_target=target, boot_id='boot', library=tmp_path)
    assert inventory == {'state': 'Unknown', 'lifecycle_reason': reason}
    report = dict(receiver=dict(target, device_id='fixture', firmware='19.2.17'),
                  receiver_session=dict(receiver_id='fixture', boot_id='boot'),
                  picker_inventory=inventory)
    row = receiver_lifecycle(report, [])['widgets']['picker']
    assert row['receiver_state'] == 'unknown'
    assert row['operations']['load']['reason'] == reason
    assert row.get('required_package_version') == (
        picker_unload.CLASSIC_VERSION if not kit or not startup else None)
    assert all(not op['offers'] and not op['available'] for op in row['operations'].values())
    report['receiver_session']['receiver_id'] = 'another-unit'
    stale = receiver_lifecycle(report, [])['widgets']['picker']
    assert 'required_package_version' not in stale
    assert stale['operations']['load']['reason'] == 'receiver_state_unverified'



@pytest.mark.parametrize('variant,board', [('HF', '3.0'), ('WF', '10.0')])
@pytest.mark.parametrize('fw', ['14', '17'])
def test_tracker_dual_profile_offers_match_dispatch(server, monkeypatch, tmp_path, variant, board, fw):
    from types import SimpleNamespace
    from ascent_core import tracker_station as station, tracker_bench as bench

    version = '0.2.1'
    name = 'ascent-tracker-0.2.1.zip'
    target = dict(device_id='fixture', device_name='Ascent_VRX_Max_' + variant,
                  hardware='Ascent-VRX-Max-V2.2-' + board, serial_number='fixture',
                  firmware='Ascent_VRX_Max_19_2_' + fw)
    boot = '12345678-1234-1234-1234-123456789abc'
    session = {'boot_id': boot, 'receiver_id': 'fixture'}
    binding = SimpleNamespace(selection_epoch=7)
    service = SimpleNamespace(widget_manager_session=lambda **_: (binding, session))
    monkeypatch.setattr(app, '_receiver_service', lambda: service)
    monkeypatch.setattr(app.local_settings, 'config_root', lambda: tmp_path)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: tmp_path/'widgets')
    calls = []
    monkeypatch.setattr(station, 'apply_package', lambda *args: calls.append(args[-1]))
    monkeypatch.setattr(station, 'apply', lambda *args: pytest.fail('Legacy route called'))
    rows = list(bench._catalog_rows(bench.manager_catalog()))
    rows.append(dict(widget='tracker', version=version, package=dict(name=name)))
    monkeypatch.setattr(bench, '_catalog_rows', lambda _: rows)
    monkeypatch.setitem(bench.STATION_PACKAGES, version, name)
    monkeypatch.setitem(station.EXTRA_INVENTORIES, version, object())
    monkeypatch.setitem(station.EXTRA_PROFILES, version, frozenset({'vrx.max.hf', 'vrx.max.wf'}))
    report = dict(receiver=target, receiver_session=session,
                  tracker_inventory=dict(state='running', version=version, startup=True,
                                         package_version=version, package_action='unload',
                                         alternatives=['0.2.0']))
    missing = dict(report, tracker_inventory=dict(state='running', version=version, startup=True,
                                                   station_reason='tracker_package_required'))
    observed = bench.receiver_lifecycle(missing, [])['widgets']['tracker']
    assert observed['receiver_payload_version'] == version
    assert not observed['operations']['unload']['available']
    assert not observed.get('importable_upgrades')
    operations = bench.receiver_lifecycle(report, [])['widgets']['tracker']['operations']
    expected = 'tracker-max-' + variant.lower() + '-' + version
    assert operations['unload']['offers'] == [dict(release_id=expected, receiver_payload_version=version)]
    assert operations['rollback']['available'] == (variant == 'WF' and fw == '17')
    body = dict(widget_id='tracker', action='unload', expected_target=target, confirm=True,
                expected_boot_id=boot, expected_selection_epoch=7, release_id=expected)
    endpoint = '/api/widgets/manager/action'
    other = 'wf' if variant == 'HF' else 'hf'
    invalid = ['tracker-max-' + other + '-' + version, 'tracker-max-hf-0.2.0']
    if variant == 'HF' or fw == '14':
        invalid.extend([bench.STATION_RELEASE, station.RELEASE])
    for bad in invalid:
        assert request(server, 'POST', endpoint, token=TOKEN, body=dict(body, release_id=bad))[0] == 409
    assert not calls
    assert request(server, 'POST', endpoint, token=TOKEN, body=body)[0] == 200
    assert calls == [version]


@pytest.mark.parametrize('action', ['review-update', 'approve-update'])
def test_signed_update_requires_desktop_session(server, tmp_path, monkeypatch, action):
    from ascent_core import widget_update_review
    calls = []
    def review(directory, downloads, body, *, approve):
        calls.append((directory, downloads, body, approve))
        return {'ok': True}
    monkeypatch.setattr(widget_update_review, 'review', review)
    monkeypatch.setattr(app.local_settings, 'config_root', lambda: tmp_path)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: tmp_path/'library')
    path = '/api/widgets/packages/' + action
    body = {'name': 'candidate.zip'}
    assert request(server, 'POST', path, body=body)[0] == 403
    assert not calls
    assert request(server, 'POST', path, token=TOKEN, body=body)[0] == 200
    assert calls == [(tmp_path/'OfficialWidgetUpdates', Path.home()/'Downloads', body, action == 'approve-update')]


def test_automatic_imports_only_newest_verified_download_without_conflicts():
    from ascent_core import tracker_bench as bench

    rows = [dict(id=row['widget'], version=row['version'], kind='unified', source='downloads',
                 name=row['package']['name'], sha256=row['package']['sha256'])
            for row in json.loads(bench.station_catalog())['releases']]
    newest = {widget: max((r for r in rows if r['id'] == widget),
                          key=lambda r: bench.station_version_key(r['version']))
              for widget in bench.widget_release_catalog.WIDGETS}
    plan = bench.automatic_imports(rows[::-1] + rows, [])
    assert {'picker', 'tracker', 'mapster', 'netrunner'} <= newest.keys()
    assert len(plan) == len(newest)
    assert {r['name'] for r in plan} == {r['name'] for r in newest.values()}
    for row in newest.values():
        assert {k: row[k] for k in ('name', 'source', 'sha256')} in plan
        for change in (dict(kind='loose'), dict(source='application'), dict(sha256='0' * 64),
                       dict(version='999.1.1'), dict(name='other.zip')):
            assert not bench.automatic_imports([dict(row, **change)], [])
        assert not bench.automatic_imports([row], [dict(row, source='library')])
    library = [dict(row, source='library') for row in newest.values()]
    assert not bench.automatic_imports(rows + library, [])


def test_enroll_aircraft_requires_verified_selected_usb_and_reads_own_id(server, monkeypatch, tmp_path):
    bb_id = ":".join(("01", "23", "45", "67"))
    identity = {"device_name": "Ascent_GT_pro", "serial_number": "fixture", "hardware": "fixture", "firmware": "fixture"}
    target = {"port": "COM7", "identity": identity}
    monkeypatch.setattr(app, "_device_config_target", lambda: target)
    monkeypatch.setattr(app, "_sky_candidate_count", lambda: 1)
    monkeypatch.setattr(app, "serial_identity", lambda port: identity)
    switches = []
    monkeypatch.setattr(app, "switch_fleet_aircraft_usb_mode", switches.append)
    monkeypatch.setattr(app, "_sky_rndis_transport", lambda: (
        {"state": "resolved", "binding": {"source_ip": "127.0.0.1", "ifindex": 1}}
        if switches else {"state": "no_adapter"}))
    monkeypatch.setattr(app, "sky_rndis_identity", lambda **kwargs: {
        "ok": True, "aircraft_bb_id": bb_id})
    path = "/api/fleet/aircraft-identity"
    assert request(server, "POST", path, body={"port": "COM7"})[0] == 403
    assert request(server, "POST", path, token=TOKEN, body={"port": "COM8"})[0] == 409
    assert switches == []
    assert request(server, "POST", path, token=TOKEN, body={"port": "COM7"}) == (
        200, {"ok": True, "bb_id": bb_id, "model": "Ascent_GT_pro"})
    assert switches == ["COM7"]
    assert not app.DEVICE_OPERATION_STATE["active"]
    from ascent_core import reviewed_views
    monkeypatch.setattr(app.local_settings, 'config_root', lambda: tmp_path)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: tmp_path / 'Widgets')
    monkeypatch.setattr(reviewed_views, 'migrate_picker_preferences', lambda *_: None)
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', False)
    callbacks = {}
    monkeypatch.setattr(server.reviewed_widget_views, 'load', lambda *args, **kw: callbacks.update(kw))
    name = next(n for n, r in reviewed_views.REVIEWS.items() if r == reviewed_views.PROFILE_PICKER)
    assert request(server, 'POST', '/api/widgets/packages/load', token=TOKEN,
                   body={'name': name, 'source': 'library'})[0] == 200
    assert callbacks['picker_aliases']() == {'entries': []}
    body = dict(bb_id=bb_id, nickname='Test aircraft', identity='aircraft_vtx')
    status, saved = request(server, 'POST', '/api/vtx-nicknames', token=TOKEN, body=body)
    assert status == 200 and saved['store']['entries'][bb_id]['nickname'] == body['nickname']
    assert callbacks['picker_aliases']() == {'entries': [dict(bb_id=bb_id, nickname=body['nickname'])]}
    assert switches == ['COM7']


def test_vrx_mapster_sidebar_load_threads_binding_when_runtime_is_idle(server, monkeypatch, tmp_path):
    # Actual sidebar open: when the Mapster runtime is idle / map-missing -- so
    # _mapster_receiver_reads returns a binding under the fix instead of raising --
    # the load handler must thread that binding into the opened view. Only then does
    # the discovery monitor carry receiver_boot_id/selection_epoch and app.js match
    # it (instead of "Could not open Mapster").
    from ascent_core import mapster_lifecycle, reviewed_views

    monkeypatch.setattr(app.local_settings, 'config_root', lambda: tmp_path)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: tmp_path / 'library')
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', True)
    monkeypatch.setattr(app, '_receiver_service', lambda: object())
    monkeypatch.setattr(app, '_ethernet_cot_capability',
                        lambda: (_ for _ in ()).throw(OSError('no ethernet in test')))
    monkeypatch.setattr(mapster_lifecycle, 'version_for_digest', lambda digest: '1.2.7')

    binding = (1, {'device_id': 'fixture', 'device_name': 'Ascent_VRX'}, 'boot-xyz')
    reads = {'binding': binding, 'mapster_operations': {},
             'mapster_reads': (lambda: {}, lambda: {'boot_id': 'boot-xyz'}, lambda: {'renderer': 'IDLE'})}
    seen = {}

    def receiver_reads(service, config_root=None, *, expected_release=None):
        seen['expected_release'] = expected_release
        return reads

    monkeypatch.setattr(app, '_mapster_receiver_reads', receiver_reads)
    captured = {}
    monkeypatch.setattr(server.reviewed_widget_views, 'load', lambda *a, **kw: captured.update(kw))

    name = next(n for n, r in reviewed_views.REVIEWS.items() if r is reviewed_views.VRX_MAPSTER)
    status, doc = request(server, 'POST', '/api/widgets/packages/load', token=TOKEN,
                          body={'name': name, 'source': 'library'})
    assert (status, doc) == (200, {'ok': True})
    # The idle-but-reachable receiver binding was threaded into the opened view.
    assert captured['binding'] == binding
    assert 'mapster_reads' in captured and 'mapster_operations' in captured
    assert seen['expected_release'] == '1.2.7'


@pytest.mark.parametrize('reason', ['other_device', 'second_port', 'existing_adapter', 'wrong_role'])
def test_enrollment_rechecks_before_usb_switch(monkeypatch, reason):
    identity = dict(device_name='Ascent_GT_pro', hardware='fixture', firmware='fixture', serial_number='one')
    if reason == 'wrong_role':
        identity['device_name'] = 'Ascent_VRX'
    monkeypatch.setattr(app, '_device_config_target', lambda: {'port': 'COM7', 'identity': identity})
    monkeypatch.setattr(app, '_sky_candidate_count', lambda: 2 if reason == 'second_port' else 1)
    monkeypatch.setattr(app, '_sky_rndis_transport', lambda: {
        'state': 'resolved' if reason == 'existing_adapter' else 'no_adapter'})
    monkeypatch.setattr(app, 'serial_identity', lambda port: dict(identity, serial_number='two')
                        if reason == 'other_device' else identity)
    monkeypatch.setattr(app, 'switch_fleet_aircraft_usb_mode', lambda *_: pytest.fail('unexpected switch'))
    with pytest.raises(ValueError):
        app.read_fleet_aircraft_identity({'port': 'COM7'})
    assert not app.DEVICE_OPERATION_STATE['active']
