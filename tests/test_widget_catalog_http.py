"""Trusted startup, fixed folder ownership and real HTTP route refusal."""
import json
import http.client
import time
from pathlib import Path
import pytest
from test_service_local_http import app, server, request, TOKEN


def test_receiver_release_links_only_verified_library_package_for_target_profile():
    from ascent_core.tracker_bench import receiver_lifecycle
    target = {'device_id': 'fixture', 'device_name': 'Ascent_VRX_max_WF'}
    packages = [
        {'id': 'mapster', 'version': '1.2.11', 'kind': 'unified', 'source': 'library',
         'receiver_components': [{'profile': 'max', 'version': '1.2.2'}]},
        {'id': 'mapster', 'version': '1.2.99', 'kind': 'unified', 'source': 'downloads',
         'receiver_components': [{'profile': 'max', 'version': '9.9.9'}]},
    ]
    report = {'receiver': target, 'mapster_inventory': {'ok': True, 'files_present': True,
              'installed_version': '1.2.2', 'runtime_verified': True}}
    widget = receiver_lifecycle(report, packages)['widgets']['mapster']
    assert widget['available_receiver_release'] == {'package_version': '1.2.11', 'receiver_version': '1.2.2'}
    assert widget['operations']['update']['available'] is False
    report['receiver'] = {**target, 'device_name': 'Ascent_VRX_Pro'}
    assert receiver_lifecycle(report, packages)['widgets']['mapster']['available_receiver_release'] is None


@pytest.mark.parametrize('change,error', [
    ('stable', None), ('classic', None), ('classic_stock', None), ('classic_unverified', None), ('boot', 'WIDGET_BOOT_CHANGED'),
    ('binding', 'RECEIVER_BINDING_CHANGED'), ('missing', 'WIDGET_BOOT_UNVERIFIED'),
])
def test_manager_status_requires_one_verified_receiver_boot(server, monkeypatch, tmp_path, change, error):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from ascent_core.service_access import ReceiverBinding
    from ascent_core.service_receiver import ReceiverService

    boot = '12345678-1234-1234-1234-123456789abc'
    other = '87654321-1234-1234-1234-123456789abc'
    first = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                            device_name='Ascent_VRX' if change.startswith('classic') else 'Ascent_VRX_Pro',
                            serial_number='fixture',
                            hardware='fixture', firmware='fixture', host='fixture', source_ip=None)
    last = SimpleNamespace(**vars(first)) if change == 'binding' else first
    if change == 'binding':
        last.binding = ReceiverBinding(2, 'fixture', 'attached')
    targets = iter((first, first, last))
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
    monkeypatch.setattr(service, 'picker_max_inventory', lambda **_: None)
    if change.startswith('classic'):
        monkeypatch.setattr(service, 'picker_classic_runtime', lambda **_: {'state': 'Loaded'})
        monkeypatch.setattr(service, 'capture_mapster_view', lambda: (first.binding, receiver))
        inventory = {'ok': True, 'state': 'unloaded'} if change == 'classic' else {
            'ok': True, 'state': 'stock_absent', 'stock_kit_verified': change == 'classic_stock',
        }
        monkeypatch.setattr(service, 'mapster_classic_inventory', lambda **_: inventory)
    monkeypatch.setattr(app, '_receiver_service', lambda: service)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: tmp_path)
    code, report = request(server, 'GET', '/api/widgets/manager', token=TOKEN)

    assert len(commands) == 2
    if error:
        assert (code, report) == (409, {'ok': False, 'error': error})
    else:
        assert code == 200 and report['ok'] is True
        assert report['receiver_session'] == report['lifecycle']['receiver_session']
        assert report['receiver_session']['boot_id'] == boot
        assert report['receiver_session']['receiver_id'] == receiver['device_id']
        if change.startswith('classic'):
            widgets = report['lifecycle']['widgets']
            assert widgets['picker']['receiver_state'] == 'running'
            mapster = widgets['mapster']
            load = mapster['operations']['load']
            if change == 'classic_stock':
                assert mapster['receiver_state'] == 'absent'
                assert load['offers'] == [{'release_id': 'mapster-classic-stock-1.2.5',
                                           'receiver_payload_version': '1.2.5'}]
            elif change == 'classic_unverified':
                assert mapster['receiver_state'] == 'unknown'
                assert not load['available']
            else:
                assert mapster['receiver_state'] == 'absent'


@pytest.mark.parametrize('failure', ['unavailable', 'io', 'binding'])
def test_other_widget_inventories_survive_netrunner_failure(server, monkeypatch, tmp_path, failure):
    from types import SimpleNamespace
    from ascent_core.service_access import AccessDenied

    boot = '12345678-1234-1234-1234-123456789abc'
    target = {'device_id': 'synthetic-receiver', 'device_name': 'Ascent_VRX_Max',
              'serial_number': 'fixture', 'hardware': 'fixture', 'firmware': 'fixture',
              'host': '192.0.2.1', 'source_ip': '192.0.2.2'}
    session = {'receiver_id': target['device_id'], 'boot_id': boot}
    def netrunner(**_):
        if failure == 'io':
            raise OSError('fixture failed')
        raise AccessDenied('RECEIVER_BINDING_CHANGED' if failure == 'binding' else 'NETRUNNER_STATUS_UNAVAILABLE')
    service = SimpleNamespace(
        widget_manager_target=lambda: ('binding', target),
        widget_manager_session=lambda **_: ('binding', session),
        netrunner_widget_status=netrunner,
        picker_max_inventory=lambda **_: {'state': 'Loaded', 'version': '1.2.1'},
        picker_max_visibility=lambda **_: {},
        mapster_max_widget=lambda **_: {'ok': True, 'files_present': False},
    )
    monkeypatch.setattr(app, '_receiver_service', lambda: service)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: tmp_path)
    code, report = request(server, 'GET', '/api/widgets/manager', token=TOKEN)
    if failure == 'binding':
        assert (code, report) == (409, {'ok': False, 'error': 'RECEIVER_BINDING_CHANGED'})
    else:
        assert code == 200 and report['netrunner_status_error'] == 'NETRUNNER_STATUS_UNAVAILABLE'
        assert report['lifecycle']['widgets']['netrunner']['receiver_state'] == 'unknown'
        assert report['lifecycle']['widgets']['picker']['receiver_state'] == 'running'
        assert report['lifecycle']['widgets']['mapster']['receiver_state'] == 'absent'
@pytest.mark.parametrize('stock', [False, True])
def test_classic_mapster_manager_action_dispatch(server, monkeypatch, tmp_path, stock):
    from types import SimpleNamespace

    target = {'device_name': 'Ascent_VRX', 'serial_number': 'fixture'}
    binding = ('fixture-binding', target)
    boot = '12345678-1234-1234-1234-123456789abc'
    dispatched = []
    service = SimpleNamespace(
        widget_manager_session=lambda **_: (binding[0], {'boot_id': boot}),
        capture_mapster_view=lambda: binding,
        mapster_classic_inventory=lambda **kwargs: dispatched.append(kwargs) or {'reboot_required': stock},
    )
    monkeypatch.setattr(app, '_receiver_service', lambda: service)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: tmp_path)
    body = {'widget_id': 'mapster', 'action': 'install', 'confirm': True,
            'expected_target': target, 'expected_boot_id': boot,
            'release_id': 'mapster-classic-stock-1.2.5' if stock else 'mapster-classic-1.2.5'}
    endpoint = '/api/widgets/manager/action'
    wrong_boot = '87654321-1234-1234-1234-123456789abc'

    assert request(server, 'POST', endpoint, token=TOKEN,
                   body={**body, 'expected_boot_id': wrong_boot}) == (
        409, {'ok': False, 'error': 'WIDGET_BOOT_CHANGED'})
    assert dispatched == []
    assert request(server, 'POST', endpoint, token=TOKEN, body=body) == (
        200, {'ok': True, 'widget_id': 'mapster', 'action': 'install', 'reboot_required': stock})
    assert dispatched == [{'reviewed_target': binding, 'action': 'install',
                           'library': tmp_path, 'stock': stock}]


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

    boot_id = '12345678-1234-1234-1234-123456789abc'
    monkeypatch.setattr(service, 'widget_manager_session', lambda **_: (target.binding, {'boot_id': boot_id}))
    action = {'widget_id': 'netrunner', 'action': 'install', 'confirm': True, 'expected_boot_id': boot_id,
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
    assert request(server, 'POST', paths + 'unload', token=TOKEN, body={'name': name})[0] == 200
    assert discover()['monitors'] == []


def test_enroll_aircraft_requires_verified_selected_usb_and_reads_own_id(server, monkeypatch):
    bb_id = ":".join(("01", "23", "45", "67"))
    identity = {"device_name": "Ascent_GT", "serial_number": "fixture", "hardware": "fixture", "firmware": "fixture"}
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
        200, {"ok": True, "bb_id": bb_id, "model": "Ascent_GT"})
    assert switches == ["COM7"]
    assert not app.DEVICE_OPERATION_STATE["active"]


@pytest.mark.parametrize('action,layout,final,success', [
    ('install', 'PICKER_CLASSIC_ABSENT', 'PICKER_CLASSIC_ENABLED', True),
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
                             serial_number='fixture', firmware='fixture', host='fixture', source_ip=None,
                             binding=ReceiverBinding(1, 'fixture', 'attached'))
    calls = []

    def run(_enrollment, kit, operation, observed_boot):
        assert kit == b'reviewed' and observed_boot == boot
        calls.append(operation)
        if operation == 'status':
            state = layout if len(calls) == 1 else final
            return {'rc': 0 if state else 3, 'stdout': state or ''}
        return {'rc': 0, 'stdout': {'load': 'PICKER_CLASSIC_LOAD_STAGED', 'unload': 'PICKER_CLASSIC_UNLOADED'}[operation]}

    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None, enrollments=None,
                              transport=SimpleNamespace(_classic_picker_step=run), enabled=lambda: True)
    identity = service._widget_target_document(target)
    monkeypatch.setattr(service, 'widget_manager_session', lambda **_: (target.binding, {'boot_id': boot}))
    monkeypatch.setattr(service, 'enrolled', lambda *_, **__: nullcontext(SimpleNamespace(check=lambda: None)))
    monkeypatch.setattr(service, 'picker_classic_runtime', lambda **_: {'state': 'Loaded', 'version': '1.2.0'})
    monkeypatch.setattr(picker_unload, 'read_classic_picker_kit', lambda _library: b'reviewed')
    monkeypatch.setattr(app, '_receiver_service', lambda: service)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: tmp_path)

    inventory = service.picker_classic_inventory(reviewed_target=identity, boot_id=boot, library=tmp_path)
    operations = receiver_lifecycle({'receiver': identity, 'picker_inventory': inventory}, [])['widgets']['picker']['operations']
    offered = operations['load' if action == 'install' else 'unload']
    assert offered['available'] == bool(layout)
    if layout:
        assert offered['offers'] == [{'release_id': picker_unload.CLASSIC_PICKER_RELEASE, 'receiver_payload_version': '1.2.0'}]
    calls.clear()
    code, response = request(server, 'POST', '/api/widgets/manager/action', token=TOKEN, body={
        'widget_id': 'picker', 'action': action, 'confirm': True, 'release_id': picker_unload.CLASSIC_PICKER_RELEASE,
        'expected_target': identity, 'expected_boot_id': boot,
    })
    assert (code, response['ok']) == ((200, True) if success else (409, False))
    assert calls == (['status', 'load' if action == 'install' else 'unload', 'status'] if layout else ['status'])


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
    lifecycle = receiver_lifecycle({'receiver': target, 'picker_inventory': inventory}, [])
    assert lifecycle['widgets']['picker']['operations']['load'] == {'available': False, 'reason': reason, 'offers': []}


def test_latest_picker_page_receives_selected_receiver_callbacks(server, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from ascent_core import reviewed_views
    from ascent_core.service_access import ReceiverBinding

    bound = (ReceiverBinding(1, 'fixture', 'attached'), {'device_name': 'Ascent_VRX'})
    service = SimpleNamespace(picker_view_binding=lambda: bound,
                              picker_view_fleet=lambda *, reviewed_target: {'candidates': []} if reviewed_target == bound else None)
    captured = {}
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', True)
    monkeypatch.setattr(app, '_receiver_service', lambda: service)
    monkeypatch.setattr(app.local_settings, 'config_root', lambda: tmp_path)
    monkeypatch.setattr(reviewed_views, 'migrate_picker_preferences', lambda _: None)
    def capture(self, *args, **options):
        captured.update(options)
        return {}
    monkeypatch.setattr(reviewed_views.ReviewedViews, 'load', capture)
    page = reviewed_views.FLEET_PREVIEW_PICKER
    name = next(name for name, review in reviewed_views.REVIEWS.items() if review is page)
    code, reply = request(server, 'POST', '/api/widgets/packages/load', token=TOKEN, body={'name': name})
    assert code == 200 and reply['ok']
    assert captured['binding'] == bound
    assert captured['picker_fleet']() == {'candidates': []}
    assert all(callable(captured[key]) for key in ('picker_runtime', 'picker_config', 'picker_select', 'picker_aliases'))
