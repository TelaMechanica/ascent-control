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
    network = {'receiver_session': session, 'observed_wifi_mode': 'CLIENT',
               'observed_wifi': {'associated': True}}
    result = capabilities(network)
    active_ap = {'state': 'enabled', 'interface': 'wlan0'}
    for mode in (None, 'CLIENT', 'AP'):
        observed = {**network, 'observed_wifi_mode': mode}
        assert capabilities({**observed, 'observed_access_point': active_ap}) == capabilities(observed)
    from ascent_core.receiver_profiles import receiver_profile_fields, resolve_receiver_profile
    fields = receiver_profile_fields(resolve_receiver_profile('Ascent_VRX_Pro', '18.21.10'), '18.21.10')
    assert capabilities({**network, **fields}) == {**result, **fields}
    wrong = {**fields['receiver_hardware'], 'definition_revision': 'another-revision'}
    assert 'receiver_hardware' not in capabilities({**network, **fields, 'receiver_hardware': wrong})
    assert 'receiver_profile' not in result
    profile = {'status': 'ambiguous'}
    assert capabilities({**network, 'receiver_profile': profile}) == {**result, 'receiver_profile': profile}
    for incomplete in (None, {**session, 'boot_id': None}, {**session, 'receiver_id': None}):
        assert 'receiver_profile' not in capabilities({**network, 'receiver_session': incomplete,
                                                       'receiver_profile': profile})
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


def test_picker_forwards_only_the_current_session_profile():
    from types import SimpleNamespace
    from ascent_core.reviewed_views import _PICKER_RUNTIME, _RUNTIME_CAPABILITIES

    session = {'receiver_id': 'fixture', 'boot_id': 'fixture-boot', 'observed_at_unix_ms': 42}
    observation = {'receiver_session': session, 'runtime_text': 'fixture'}
    bindings = {'read_picker': lambda _: observation, 'runtime_url': 'fixture',
                'caddx_picker_runtime': SimpleNamespace(parse=lambda _: {'result': 'status'}),
                'select_url': '', 'config_apply_url': ''}
    helpers = _PICKER_RUNTIME[_PICKER_RUNTIME.index('def picker_capabilities('):
                              _PICKER_RUNTIME.index('runtime_view = PickerRuntimeView()')]
    runtime = _PICKER_RUNTIME[_PICKER_RUNTIME.index('class PickerRuntimeView:'):
                              _PICKER_RUNTIME.index('def fleet_aliases(')]
    exec(_RUNTIME_CAPABILITIES + helpers + runtime, bindings)
    view = bindings['PickerRuntimeView']()

    def capabilities():
        document = bindings['picker_attach_capabilities']({'runtime': view.picker_status()})
        return document['runtime_capabilities']

    old = capabilities()
    from ascent_core.receiver_profiles import receiver_profile_fields, resolve_receiver_profile
    fields = receiver_profile_fields(resolve_receiver_profile('Ascent_VRX_Pro', '18.21.10'), '18.21.10')
    observation.update(fields)
    assert capabilities() == {**old, **fields}
    observation.pop('receiver_hardware')
    assert 'receiver_profile' not in old
    profile = {'status': 'unknown'}
    observation['receiver_profile'] = profile
    assert capabilities() == {**old, 'receiver_profile': profile}
    assert not any(operation['available'] for operation in old['operations'].values())
    for incomplete in (None, {**session, 'boot_id': None}, {**session, 'receiver_id': None}):
        observation['receiver_session'] = incomplete
        assert 'receiver_profile' not in capabilities()
    assert 'receiver_profile' not in bindings['picker_attach_capabilities']({})['runtime_capabilities']


def test_widget_lifecycle_reports_receiver_versions_and_only_reviewed_offers():
    from ascent_core.tracker_bench import receiver_lifecycle

    receiver = {'device_name': 'Ascent_VRX_Max_WF', 'firmware': '19.2.17', 'serial_number': 'fixture', 'device_id': 'fixture'}
    report = {
        'receiver': receiver, 'installed_version': '2.10.2',
        'receiver_session': {'receiver_id': 'fixture', 'boot_id': 'fixture-boot'},
        'available_releases': [{'id': 'netrunner-reviewed', 'version': '2.10.3', 'action': 'update'}],
        'picker_inventory': {'state': 'Loaded', 'version': '1.2.1'},
        'mapster_inventory': {'ok': True, 'lifecycle_release': 'mapster-max-1.2.3', 'files_present': False, 'load_available': True},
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
    assert not widgets['picker']['operations']['unload']['available']
    report['picker_inventory'].update(libraries_mapped=True, visible=True)
    blocked = receiver_lifecycle(report, [])['widgets']['picker']['operations']
    assert blocked['unload'] == {'available': False, 'reason': 'picker_libraries_in_use', 'offers': []}
    assert blocked['hide']['available']
    report['picker_inventory'].update(libraries_mapped=False, load_available=False)
    unavailable = receiver_lifecycle(report, [])['widgets']['picker']['operations']['unload']
    assert not unavailable['available'] and unavailable['reason'] == 'picker_package_required'
    report['picker_inventory']['load_available'] = True
    assert receiver_lifecycle(report, [])['widgets']['picker']['operations']['unload']['available']
    assert widgets['picker']['operations']['update']['reason'] == 'no_reviewed_update'
    assert widgets['mapster']['receiver_payload_version'] is None
    assert widgets['mapster']['operations']['load']['available']
    assert widgets['mapster']['operations']['load']['offers'][0]['receiver_payload_version'] == '1.2.3'
    report['picker_inventory'] = {'state': 'Unknown', 'version': '1.2.1'}
    assert all(not offer['available'] for offer in receiver_lifecycle(report, [])['widgets']['picker']['operations'].values())


@pytest.mark.parametrize('name,firmware,receiver_id,boot,family', [
    ('Ascent_VRX', '19.2.14', 'fixture', 'boot', 'classic'),
    ('Ascent_VRX', '19.2.17', 'fixture', 'boot', 'classic'),
    ('Ascent_VRX_Max', None, 'fixture', 'boot', 'max'),
    ('Ascent_VRX_Max_WF', '19.2.17', 'fixture', 'boot', 'max'),
    ('Ascent_VRX_MAX_WF', '19.2.4', 'fixture', 'boot', 'max'),
    ('Ascent_VRX_Max_HF', '18.21.7', 'fixture', 'boot', 'max'),
    ('Ascent_VRX_Pro', '18.21.10', 'fixture', 'boot', None),
    ('Unknown', None, 'fixture', 'boot', None),
    (None, '19.2.14', 'fixture', 'boot', None),
    ('Ascent_VRX_Max_HF', 'Ascent_VRX_Pro_18_21_10', 'fixture', 'boot', None),
    ('Ascent_VRX_Max_WF', None, 'another-unit', 'boot', None),
    ('Ascent_VRX_Max_WF', None, 'fixture', None, None),
    ('Ascent_VRX_Max_WF', None, None, None, None),
])
@pytest.mark.parametrize('action', ['load', 'unload'])
def test_widget_release_offers_match_receiver_profile_and_session(name, firmware, receiver_id, boot, family, action):
    from ascent_core.tracker_bench import receiver_lifecycle

    version = '1.2.5' if family == 'classic' else '1.2.2'
    loaded = action == 'unload'
    receiver = {'device_id': 'fixture', 'firmware': firmware}
    if name:
        receiver['device_name'] = name
    report = {
        'receiver': receiver,
        'receiver_session': {'receiver_id': receiver_id, 'boot_id': boot},
        'picker_inventory': {'state': 'Loaded' if loaded else 'Absent', 'version': '1.2.1', 'load_available': True,
                             'libraries_mapped': False},
        'mapster_inventory': {'ok': True, 'files_present': loaded, 'installed_version': version if loaded else None,
                              'load_available': True, 'unload_available': True},
    }
    def offers(widget):
        return receiver_lifecycle(report, [])['widgets'][widget]['operations'][action]['offers']

    if family == 'classic':
        report['picker_inventory'].update(version='1.2.15' if loaded else None, unload_available=loaded)
        assert offers('picker') == [
            {'release_id': 'picker-classic-1.2.15', 'receiver_payload_version': '1.2.15'}]
        report['picker_inventory'][action + '_available'] = False
        assert offers('picker') == []
        assert offers('mapster') == [
            {'release_id': 'mapster-classic-1.2.5', 'receiver_payload_version': '1.2.5'}]
        report['mapster_inventory']['stock'] = True
        assert offers('mapster') == [
            {'release_id': 'mapster-classic-stock-1.2.5', 'receiver_payload_version': '1.2.5'}]
        report['mapster_inventory'].pop('stock')
    else:
        picker_version = '1.2.1' if loaded else '1.2.9'
        assert offers('picker') == ([{'release_id': 'picker-max-' + picker_version,
                                      'receiver_payload_version': picker_version}] if family == 'max' else [])
        # Max legacy inventory has no action handler without a reviewed release.
        assert offers('mapster') == []
    inventory = receiver_lifecycle(report, [])['widgets']['mapster']
    assert inventory['receiver_payload_version'] == (version if loaded and family else None)
    report['mapster_inventory'].update(lifecycle_release='mapster-max-1.2.3',
                                       installed_version='1.2.3' if loaded else None)
    assert offers('mapster') == ([{'release_id': 'mapster-max-1.2.3', 'receiver_payload_version': '1.2.3'}]
                                 if family == 'max' and firmware == '19.2.17' else [])
    report['mapster_inventory'][action + '_available'] = False
    assert offers('mapster') == []
    report['mapster_inventory'].update(stock=True, load_available=True, unload_available=True)
    assert offers('mapster') == []


@pytest.mark.parametrize('model,firmware,bound,source,handoff', [
    ('Ascent_VRX', '19.2.14', True, 'receiver', 'present'),
    ('Ascent VRX Max WF', '19.2.14', True, 'receiver', 'unknown'),
    ('Ascent_VRX_Pro', '18.21.10', True, 'local_preview', 'unknown'),
    ('Unrecognized', '', True, 'local_preview', 'unknown'),
    ('Ascent_VRX', 'Ascent_VRX_Pro_18_21_10', True, None, 'unknown'),
    ('Ascent_VRX', '19.2.14', False, None, 'unknown'),
])
def test_widget_page_observations_require_their_provider_and_binding(model, firmware, bound, source, handoff):
    from ascent_core.tracker_bench import receiver_lifecycle

    report = {'receiver': {'device_name': model, 'firmware': firmware, 'device_id': 'fixture'},
              'receiver_session': {'receiver_id': 'fixture' if bound else 'other', 'boot_id': 'boot'},
              'classic_handoff_verified': True, 'picker_inventory': {'state': 'Loaded'}}
    widgets = receiver_lifecycle(report, [])['widgets']
    assert widgets['netrunner']['receiver_state'] == handoff
    assert widgets['picker'].get('page_source') == source
    assert widgets['picker']['receiver_state'] == ('running' if source == 'receiver' else 'unknown')


@pytest.mark.parametrize('model,state,version,visible,expected', [
    ('Ascent_VRX_Max_HF', 'Loaded', '1.2.1', False, 'show'),
    ('Ascent_VRX_Max_WF', 'Loaded', '1.2.1', True, 'hide'),
    ('Ascent_VRX_Max', 'Loaded', '1.2.1', None, None),
    ('Ascent_VRX_Max', 'Loaded', '1.2.1', 1, None),
    ('Ascent_VRX_Max', 'Loaded', '1.2.0', False, None),
    ('Ascent_VRX_Max', 'Runtime unavailable', '1.2.1', True, None),
    ('Ascent_VRX', 'Loaded', '1.2.1', True, None),
    ('Ascent_VRX_Pro', 'Loaded', '1.2.1', True, None),
])
def test_only_reviewed_max_visibility_observation_offers_overlay_change(model, state, version, visible, expected):
    from ascent_core.tracker_bench import receiver_lifecycle

    report = {'receiver': {'device_name': model, 'device_id': 'fixture'},
              'receiver_session': {'receiver_id': 'fixture', 'boot_id': 'boot'},
              'picker_inventory': {'state': state, 'version': version, 'visible': visible}}
    for bound in (True, False):
        if not bound:
            report['receiver_session']['boot_id'] = None
        operations = receiver_lifecycle(report, [])['widgets']['picker']['operations']
        for action in ('show', 'hide'):
            admitted = bound and expected == action
            assert operations[action]['available'] == admitted
            assert operations[action]['offers'] == ([{'release_id': 'picker-max-1.2.1', 'receiver_payload_version': version}]
                                                    if admitted else [])


@pytest.mark.parametrize('model,firmware,unit,boot', [
    ('Ascent_VRX_Max_WF', '19.2.17', 'other', 'boot'),
    ('Ascent_VRX_Max_WF', '19.2.17', 'fixture', None),
    ('Ascent_VRX_Max_WF', '19.2.17', 'fixture', '   '),
    ('Ascent_VRX_Max_WF', '19.2.17', 'fixture', True),
    ('Ascent_VRX_Max_WF', 'Ascent_VRX_Pro_18_21_10', 'fixture', 'boot'),
    ('Unknown', '19.2.17', 'fixture', 'boot'),
])
def test_unverified_session_or_model_cannot_supply_receiver_versions_or_actions(model, firmware, unit, boot):
    from ascent_core.tracker_bench import receiver_lifecycle

    report = {
        'receiver': {'device_id': 'fixture', 'device_name': model, 'firmware': firmware},
        'receiver_session': {'receiver_id': unit, 'boot_id': boot},
        'installed_version': '2.10.2',
        'available_releases': [{'action': 'unload', 'id': 'example', 'version': '2.10.2'}],
        'picker_inventory': {'state': 'Loaded', 'version': '1.2.1'},
        'mapster_inventory': {'installed_version': '1.2.3', 'ok': True,
                              'files_present': True, 'runtime_verified': True},
    }
    packages = [{'id': 'netrunner', 'kind': 'unified', 'version': '2.10.11'}]
    rows = receiver_lifecycle(report, packages)['widgets']
    assert rows['netrunner']['desktop_package_versions'] == ['2.10.11']
    for widget in ('netrunner', 'picker', 'mapster'):
        row = rows[widget]
        assert row['receiver_state'] == 'unknown'
        assert row['receiver_payload_version'] is None
        assert all(not op['available'] and not op['offers'] for op in row['operations'].values())


@pytest.mark.parametrize('case', ['save', 'closed', 'changed', 'timeout', 'busy'])
def test_startup_save_during_network_read(monkeypatch, case):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Lock
    from urllib.error import HTTPError
    from urllib.request import Request, build_opener, ProxyHandler
    from ascent_core import reviewed_views as views

    reading, waiting, release = Event(), Event(), Event()
    resume_save = Event()
    writes = []
    target = ['original']

    class Guard:
        def __init__(self):
            self.lock = Lock()

        def acquire(self, *args, **kwargs):
            if kwargs.get('timeout') == 20:
                waiting.set()
                if case == 'timeout':
                    return False
                if case == 'save':
                    assert resume_save.wait(6)
            return self.lock.acquire(*args, **kwargs)

        def release(self):
            self.lock.release()

    def read():
        reading.set()
        assert release.wait(6)
        return {'ok': True}

    def save(body, check):
        check()
        if target[0] != 'original':
            raise views.AccessDenied('RECEIVER_BINDING_CHANGED')
        if case == 'busy':
            raise views.AccessDenied('DEVICE_BUSY')
        writes.append(body)
        return {'ok': True}

    monkeypatch.setattr(views, 'Lock', Guard)
    bridge = views._NetRunnerNetwork(read, save_startup=save)

    def request(write=False):
        key = 'STARTUP_SAVE' if write else 'NETWORK'
        req = Request(bridge.env[f'ASCENT_NETRUNNER_{key}_URL'], b'{}' if write else None,
                      {'Content-Type': 'application/json',
                       'X-Ascent-Widget-Read': bridge.env['ASCENT_NETRUNNER_NETWORK_TOKEN']})
        try:
            with build_opener(ProxyHandler({})).open(req, timeout=8) as response:
                return response.status
        except HTTPError as error:
            return error.code

    try:
        with ThreadPoolExecutor(2) as pool:
            try:
                status = pool.submit(request)
                assert reading.wait(2)
                pending = pool.submit(request, True)
                assert waiting.wait(2)
                if case == 'closed':
                    bridge.closed.set()
                elif case == 'changed':
                    target[0] = 'other'
                elif case == 'save':
                    assert request(True) == 423
                    # Force a poll into the gap after the first read releases
                    # its lock, before the queued writer can acquire it.
                    release.set()
                    assert status.result() == 200
                    assert request() == 409
                assert not writes
            finally:
                release.set()
                resume_save.set()
            assert status.result() == (409 if case == 'closed' else 200)
            assert pending.result() == (200 if case == 'save' else 423 if case == 'timeout' else 409)
            assert writes == ([{}] if case == 'save' else [])
    finally:
        bridge.close()


@pytest.mark.parametrize('visibility', [None, True, False])
def test_reviewed_picker_forwards_only_explicit_visibility(monkeypatch, visibility):
    import sys
    from types import SimpleNamespace
    from ascent_core import reviewed_views as views

    received = []
    digest = 'a' * 64
    widget = SimpleNamespace(POST_ROUTES={}, GET_ROUTES={})

    def apply(body, receiver):
        return receiver.compare_and_swap('fixture', body['expected_digest'])

    monkeypatch.setitem(sys.modules, 'picker_app', SimpleNamespace(config_apply=apply))
    monkeypatch.setitem(sys.modules, 'caddx_picker_runtime', SimpleNamespace())
    bridge = views._NetRunnerNetwork(lambda: {}, picker_config=lambda data: received.append(data) or {'ok': True})
    try:
        exec(views._PICKER_RUNTIME, {'os': SimpleNamespace(environ=bridge.env.copy()), 'widget_server': widget})
        send = widget.POST_ROUTES['/api/picker/config/apply']
        body = dict(expected_digest=digest, target_powered=True)
        with pytest.raises(ValueError):
            send(dict(body, visible=1), None)
        expected = dict(configuration='fixture', expected_digest=digest)
        if visibility is not None:
            body['visible'] = expected['visible'] = visibility
        assert send(body, None).ok
        assert received == [expected]
    finally:
        bridge.close()
