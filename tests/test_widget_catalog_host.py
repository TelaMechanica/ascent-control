"""Trusted fixed-folder scans, bounded coalescing and stale-result invalidation."""
import json
import os
from threading import Event
import time

import pytest
from ascent_core.widget_catalog import _result
from ascent_core.widget_catalog_host import CatalogCoordinator


def wait_done(manager):
    end=time.monotonic()+2
    while manager.document()['scan_in_progress'] and time.monotonic()<end:
        time.sleep(.005)
    return manager.document()


def test_construction_does_not_scan_create_or_publish_a_folder(tmp_path):
    folder=tmp_path/'Widgets'
    manager=CatalogCoordinator(folder,scanner=lambda p:pytest.fail('not requested'))
    assert manager.folder==folder and not folder.exists()
    assert manager.document()['phase']=='NOT_STARTED'
    assert str(folder) not in json.dumps(manager.document())
    manager.close()


def test_actual_missing_folder_is_observed_without_installation_or_creation(tmp_path):
    folder=tmp_path/'missing';manager=CatalogCoordinator(folder)
    manager.request_scan();doc=wait_done(manager)
    assert doc['phase']=='COMPLETE' and doc['result']['status']=='FOLDER_MISSING'
    assert not folder.exists() and doc['observed_at']
    assert not doc['registration_performed'] and not doc['installation_checked']
    manager.close()


def test_queued_rescans_coalesce_and_never_publish_the_old_generation(tmp_path):
    entered=Event();release=Event();second=Event();finish=Event();calls=[]
    def scan(path):
        calls.append(path)
        if len(calls)==1:
            entered.set();assert release.wait(2)
        else:
            second.set();assert finish.wait(2)
        return _result('OK')
    manager=CatalogCoordinator(tmp_path,scanner=scan)
    try:
        manager.request_scan();assert entered.wait(1)
        for _ in range(100):manager.request_scan()
        assert manager.document()['rescan_queued']
        release.set();assert second.wait(1)
        assert manager.document()['result'] is None
        finish.set();doc=wait_done(manager)
        assert calls==[tmp_path,tmp_path] and doc['generation']==101
        assert doc['phase']=='COMPLETE' and doc['result']['complete']
    finally:
        release.set();finish.set();manager.close()


def test_close_invalidates_an_inflight_result_without_claiming_to_cancel_io(tmp_path):
    entered=Event();release=Event()
    def scan(path):entered.set();release.wait(2);return _result('OK')
    manager=CatalogCoordinator(tmp_path,scanner=scan)
    manager.request_scan();assert entered.wait(1)
    manager.close();doc=manager.document()
    assert doc['phase']=='CLOSED' and doc['scan_in_progress'] and doc['result'] is None
    generation=doc['generation'];manager.request_scan()
    assert manager.document()['generation']==generation
    release.set();assert wait_done(manager)['phase']=='CLOSED'
    assert manager.document()['result'] is None


def test_delayed_scan_is_not_a_terminal_failure_and_status_reads_do_not_wait(tmp_path):
    entered=Event();release=Event();clock=[0]
    def scan(path):entered.set();release.wait(2);return _result('OK')
    manager=CatalogCoordinator(tmp_path,scanner=scan,clock=lambda:clock[0])
    try:
        manager.request_scan();assert entered.wait(1);clock[0]=6
        doc=manager.document()
        assert doc['phase']=='SCAN_DELAYED' and doc['result'] is None
        release.set();assert wait_done(manager)['phase']=='COMPLETE'
    finally:release.set();manager.close()


@pytest.mark.parametrize('kind',['exception','bad-shape','mutating','large','object'])
def test_failed_or_unbounded_results_cannot_be_published_or_echo_errors(tmp_path,kind):
    def scan(path):
        if kind=='exception':raise RuntimeError('synthetic-private-error')
        if kind=='bad-shape':return {'folder':str(tmp_path)}
        report=_result('OK')
        if kind=='mutating':report['registration_performed']=True
        elif kind=='large':report['entries']=['x'*(300*1024)]
        elif kind=='object':report['entries']=[object()]
        return report
    manager=CatalogCoordinator(tmp_path,scanner=scan)
    manager.request_scan();doc=wait_done(manager)
    assert doc['phase']=='FAILED' and doc['result'] is None
    assert doc['error']=='CATALOG_SCAN_FAILED'
    assert str(tmp_path) not in json.dumps(doc) and 'synthetic-private-error' not in json.dumps(doc)
    manager.close()


def test_status_is_a_copy_and_rescan_invalidates_prior_observation(tmp_path):
    manager=CatalogCoordinator(tmp_path,scanner=lambda p:_result('OK'))
    manager.request_scan();first=wait_done(manager)
    first['result']['entries'].append('not owned')
    assert manager.document()['result']['entries']==[]
    generation=manager.document()['generation'];manager.request_scan();last=wait_done(manager)
    assert last['generation']==generation+1 and last['result']['entries']==[]
    manager.close()


def test_worker_start_failure_is_visible_and_retryable(tmp_path, monkeypatch):
    import ascent_core.widget_catalog_host as host
    original = host.Thread
    class RefusedThread:
        def __init__(self, **kwargs):
            pass
        def start(self):
            raise RuntimeError('synthetic-start-error')
    monkeypatch.setattr(host, 'Thread', RefusedThread)
    manager = CatalogCoordinator(tmp_path, scanner=lambda p: _result('OK'))
    failed = manager.request_scan()
    assert failed['phase'] == 'FAILED' and not failed['scan_in_progress']
    assert failed['error'] == 'CATALOG_SCAN_START_FAILED'
    assert 'synthetic-start-error' not in json.dumps(failed)
    monkeypatch.setattr(host, 'Thread', original)
    manager.request_scan()
    recovered = wait_done(manager)
    assert recovered['phase'] == 'COMPLETE' and recovered['error'] is None
    manager.close()


def test_failure_from_obsolete_scan_is_discarded(tmp_path):
    entered = Event()
    release = Event()
    calls = []
    def scan(path):
        calls.append(path)
        if len(calls) == 1:
            entered.set()
            assert release.wait(2)
            raise ValueError('obsolete failure')
        return _result('OK')
    manager = CatalogCoordinator(tmp_path, scanner=scan)
    try:
        manager.request_scan()
        assert entered.wait(1)
        manager.request_scan()
        release.set()
        doc = wait_done(manager)
        assert len(calls) == 2 and doc['generation'] == 2
        assert doc['phase'] == 'COMPLETE' and doc['error'] is None
    finally:
        release.set()
        manager.close()


def test_folder_opening_is_explicit_fixed_leaf_and_does_not_open_package_files(tmp_path):
    from ascent_core.widget_catalog_host import open_catalog_folder
    folder = tmp_path / 'Widgets'
    calls = []
    assert open_catalog_folder(folder, platform='posix', opener=calls.append)['error'] == 'FOLDER_OPEN_UNSUPPORTED'
    assert not folder.exists() and not calls
    result = open_catalog_folder(folder, platform='nt', opener=calls.append)
    assert result == {'ok': True, 'open_requested': True}
    assert calls == [folder] and folder.is_dir() and list(folder.iterdir()) == []
    assert open_catalog_folder(tmp_path / 'other', platform='nt', opener=calls.append)['error'] == 'FOLDER_OPEN_REFUSED'
    assert not (tmp_path / 'other').exists()


def test_folder_opening_refuses_files_missing_parents_and_linked_parents(tmp_path):
    from ascent_core.widget_catalog_host import open_catalog_folder
    def forbidden(path):
        pytest.fail('unsafe folder reached opener')
    folder = tmp_path / 'Widgets'
    folder.write_text('retain this file')
    assert not open_catalog_folder(folder, platform='nt', opener=forbidden)['ok']
    assert folder.read_text() == 'retain this file'
    assert not open_catalog_folder(tmp_path / 'missing' / 'Widgets', platform='nt', opener=forbidden)['ok']
    assert not (tmp_path / 'missing').exists()
    if os.name != 'nt':
        actual = tmp_path / 'actual'
        actual.mkdir()
        linked = tmp_path / 'linked'
        linked.symlink_to(actual, target_is_directory=True)
        assert not open_catalog_folder(linked / 'Widgets', platform='nt', opener=forbidden)['ok']
        assert not (actual / 'Widgets').exists()


def test_folder_open_errors_never_echo_paths_or_exception_text(tmp_path):
    from ascent_core.widget_catalog_host import open_catalog_folder
    def refused(path):
        raise OSError('synthetic-private-opener-detail')
    result = open_catalog_folder(tmp_path / 'Widgets', platform='nt', opener=refused)
    assert result == {'ok': False, 'error': 'FOLDER_OPEN_REFUSED'}
    assert str(tmp_path) not in json.dumps(result)


def test_reviewed_picker_queues_fleet_read_while_runtime_busy_and_refuses_write():
    from concurrent.futures import ThreadPoolExecutor
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen
    from ascent_core.reviewed_views import _NetRunnerNetwork

    runtime_entered, release_runtime, fleet_entered = Event(), Event(), Event()

    def read_runtime():
        runtime_entered.set()
        assert release_runtime.wait(3)
        return {'ok': True}

    def read_fleet():
        fleet_entered.set()
        return {'ok': True, 'candidates': []}

    def config(change):
        pytest.fail('write must be refused during the runtime read')

    bridge = _NetRunnerNetwork(read_runtime, picker_fleet=read_fleet, picker_config=config)

    def response(variable, body=None):
        headers = {'X-Ascent-Widget-Read': bridge.env['ASCENT_NETRUNNER_NETWORK_TOKEN']}
        if body is not None:
            headers['Content-Type'] = 'application/json'
        try:
            with urlopen(Request(bridge.env[variable], data=body, headers=headers), timeout=4) as reply:
                return reply.status, json.load(reply)
        except HTTPError as error:
            return error.code, None

    try:
        with ThreadPoolExecutor() as executor:
            runtime = executor.submit(response, 'ASCENT_NETRUNNER_NETWORK_URL')
            assert runtime_entered.wait(2)
            fleet = executor.submit(response, 'ASCENT_PICKER_FLEET_URL')
            try:
                assert not fleet.done()
                assert response('ASCENT_PICKER_CONFIG_APPLY_URL', b'{}') == (409, None)
                assert not fleet_entered.is_set()
            finally:
                release_runtime.set()
            assert runtime.result(timeout=2) == (200, {'ok': True})
            assert fleet.result(timeout=2) == (200, {'ok': True, 'candidates': []})
    finally:
        bridge.close()


def test_migrate_picker_preferences_uses_isolated_store_without_overwrite(tmp_path):
    from ascent_core.reviewed_views import migrate_picker_preferences

    source = tmp_path / 'ascent_picker.json'
    root = tmp_path / 'WidgetViewData'
    target = root / 'Ascent Control' / source.name
    source.write_bytes(b'{"schema":"some-other-widget","config":{}}')
    migrate_picker_preferences(root)
    assert not target.exists()
    old = b'{"schema":"ascent.picker.v1","config":{"acknowledged":true}}'
    source.write_bytes(old)
    migrate_picker_preferences(root)
    assert source.read_bytes() == target.read_bytes() == old
    target.write_bytes(b'new embedded settings')
    migrate_picker_preferences(root)
    assert target.read_bytes() == b'new embedded settings'
    assert source.read_bytes() == old
    assert list(target.parent.iterdir()) == [target]


def test_mapster_binding_read_remains_available_during_deployment():
    from concurrent.futures import ThreadPoolExecutor
    from urllib.request import Request, urlopen
    from ascent_core.reviewed_views import _NetRunnerNetwork

    entered, finish = Event(), Event()

    def deploy(body, check_view):
        check_view()
        assert body == {}
        entered.set()
        assert finish.wait(3)
        return {'ok': True}

    bridge = _NetRunnerNetwork(lambda: {}, mapster_binding=lambda: {}, mapster_deploy=deploy)

    def request(variable, body=None):
        headers = {'X-Ascent-Widget-Read': bridge.env['ASCENT_NETRUNNER_NETWORK_TOKEN']}
        if body is not None:
            headers['Content-Type'] = 'application/json'
        with urlopen(Request(bridge.env[variable], data=body, headers=headers), timeout=3) as response:
            return json.load(response)

    try:
        with ThreadPoolExecutor() as executor:
            delivery = executor.submit(request, 'ASCENT_MAPSTER_DEPLOY_URL', b'{}')
            try:
                assert entered.wait(2)
                assert request('ASCENT_MAPSTER_BINDING_URL') == {}
                assert not delivery.done()
            finally:
                finish.set()
            assert delivery.result(timeout=2) == {'ok': True}
    finally:
        bridge.close()


def test_mapster_capabilities_require_receiver_boot_and_host_routes():
    from types import SimpleNamespace
    from ascent_core.reviewed_views import _MAPSTER_HOST_ONLY, _RUNTIME_CAPABILITIES

    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def read(self, limit):
            return json.dumps(session).encode()[:limit]

    session = {'receiver_id': 'fixture', 'boot_id': 'fixture-boot', 'observed_at_unix_ms': 42}
    requests = []
    bindings = dict(session_url='bound', status_token='fixture', status_url='bound',
                    catalog_url='bound', deploy_url='', show_url='bound', hide_url='', rc_url='',
                    json=json, Request=lambda *args, **kwargs: requests.append(args),
                    status_client=SimpleNamespace(open=lambda *_args, **_kwargs: Reply()))
    code = _MAPSTER_HOST_ONLY.split('def mapster_capabilities', 1)[1].split('def map_document', 1)[0]
    exec(_RUNTIME_CAPABILITIES + 'def mapster_capabilities' + code, bindings)
    report = bindings['mapster_capabilities']
    assert not requests
    assert not any(value['available'] for value in report(False)['operations'].values())
    assert not requests
    observed = report(True)
    assert observed['receiver_session'] == session
    assert observed['operations']['mapster.status']['available']
    assert observed['operations']['mapster.deploy']['reason'] == 'host_binding_unavailable'
    assert observed['operations']['mapster.visibility']['reason'] == 'host_binding_unavailable'
    session['boot_id'] = None
    assert all(x['reason'] == 'receiver_boot_unverified' for x in report(True)['operations'].values())


def test_widget_lifecycle_reports_receiver_versions_and_only_reviewed_offers():
    from ascent_core.tracker_bench import receiver_lifecycle

    receiver = {'device_name': 'Ascent_VRX_max_WF', 'serial_number': 'fixture'}
    report = {
        'receiver': receiver, 'installed_version': '2.10.2',
        'available_releases': [{'id': 'netrunner-reviewed', 'version': '2.10.3', 'action': 'update'}],
        'picker_inventory': {'state': 'Loaded', 'version': '1.2.1', 'unload_available': True},
        'mapster_inventory': {'ok': True, 'files_present': False, 'load_available': True},
    }
    view = receiver_lifecycle(report, [
        {'id': 'netrunner', 'kind': 'unified', 'version': '2.10.9'},
        {'id': 'picker', 'kind': 'unified', 'version': '1.2.6'},
        {'id': 'mapster', 'kind': 'unified', 'version': '1.2.7'},
    ])
    assert view['schema'] == 'ascent.widget.lifecycle.v1'
    assert view['receiver'] == receiver
    widgets = view['widgets']
    assert widgets['netrunner']['desktop_package_versions'] == ['2.10.9']
    assert widgets['netrunner']['receiver_payload_version'] == '2.10.2'
    assert widgets['netrunner']['operations']['update']['offers'] == [
        {'release_id': 'netrunner-reviewed', 'receiver_payload_version': '2.10.3'},
    ]
    report['available_releases'].append({'id': 'netrunner-reviewed', 'version': '2.10.2', 'action': 'unload'})
    blocked_netrunner = receiver_lifecycle(report, [])['widgets']['netrunner']['operations']['unload']
    assert blocked_netrunner == {'available': False, 'reason': 'netrunner_unload_not_safe', 'offers': []}
    assert not widgets['picker']['operations']['unload']['available']
    assert widgets['picker']['operations']['unload']['reason'] == 'picker_unload_not_safe'
    report['picker_inventory'] = {'state': 'Loaded', 'version': '1.2.1',
                                  'unload_available': False, 'unload_reason': 'picker_unload_not_safe'}
    blocked = receiver_lifecycle(report, [])['widgets']['picker']['operations']['unload']
    assert not blocked['available'] and blocked['reason'] == 'picker_unload_not_safe'
    assert widgets['picker']['operations']['update']['reason'] == 'no_reviewed_update'
    assert widgets['mapster']['receiver_payload_version'] is None
    assert widgets['mapster']['operations']['load']['available']
    assert widgets['mapster']['operations']['load']['offers'][0]['receiver_payload_version'] == '1.2.2'
    report['picker_inventory'] = {'state': 'Unknown', 'version': '1.2.1'}
    assert all(not offer['available'] for offer in receiver_lifecycle(report, [])['widgets']['picker']['operations'].values())


def test_wifi_capabilities_require_a_boot_and_actual_operation_binding():
    from ascent_core.reviewed_views import _NETRUNNER_NETWORK, _RUNTIME_CAPABILITIES

    start = _NETRUNNER_NETWORK.index('def wifi_capabilities(')
    end = _NETRUNNER_NETWORK.index('def network_document(', start)
    bindings = dict.fromkeys(('prepare_url', 'scan_url', 'join_url', 'disconnect_url', 'reconnect_url', 'ap_channels_url',
                              'ap_start_url', 'ap_update_url', 'ap_stop_url'), 'bound')
    bindings['ap_channels_url'] = ''
    exec(_RUNTIME_CAPABILITIES + _NETRUNNER_NETWORK[start:end], bindings)
    capabilities = bindings['wifi_capabilities']
    assert not any(op['available'] for op in capabilities({})['operations'].values())
    session = {'receiver_id': 'fixture', 'boot_id': 'fixture-boot', 'observed_at_unix_ms': 42}
    result = capabilities({'receiver_session': session, 'observed_wifi_mode': 'CLIENT',
                           'observed_wifi': {'associated': True}})
    assert result['receiver_session'] == session
    ops = result['operations']
    assert ops['wifi.client.scan']['available']
    assert ops['wifi.client.disconnect']['available']
    assert ops['wifi.client.reconnect']['reason'] == 'idle_client_required'
    idle = capabilities({'receiver_session': session, 'observed_wifi_mode': 'CLIENT',
                         'observed_wifi': {'associated': False}})['operations']
    assert idle['wifi.client.reconnect']['available']
    assert idle['wifi.client.disconnect']['reason'] == 'active_client_required'
    assert ops['wifi.client.join']['reason'] == 'idle_client_required'
    assert ops['wifi.ap.channels']['reason'] == 'host_binding_unavailable'
    assert ops['wifi.ap.start']['reason'] == 'wifi_session_active'



def test_classic_picker_does_not_offer_the_max_payload():
    from ascent_core.tracker_bench import receiver_lifecycle

    receiver = {'device_name': 'Ascent_VRX', 'serial_number': 'fixture'}
    for inventory in (
        {'state': 'Absent', 'load_available': True},
        {'state': 'Loaded', 'version': '1.2.1'},
    ):
        report = receiver_lifecycle({'receiver': receiver, 'picker_inventory': inventory}, [])
        actions = report['widgets']['picker']['operations']
        for action in ('load', 'unload', 'update', 'rollback'):
            assert actions[action] == {
                'available': False, 'reason': 'classic_picker_lifecycle_unavailable', 'offers': [],
            }
