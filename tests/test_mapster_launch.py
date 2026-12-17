"""The embedded page must use the same boot and inventory as the manager."""
import pytest
from ascent_core.service_access import AccessDenied
from test_service_local_http import app


class Service:
    generation = 1
    boot = '12345678-1234-1234-1234-123456789abc'
    running = True
    target = dict(device_id='fixture', device_name='Ascent_VRX_max_WF',
                  firmware='Ascent_VRX_Max_19_2_17')

    def capture_mapster_view(self):
        return self.generation, self.target

    def widget_manager_session(self, *, reviewed_target):
        assert reviewed_target == self.target
        return self.generation, dict(receiver_id='fixture', boot_id=self.boot)

    def mapster_inventory(self, *, reviewed_target, boot_id):
        assert reviewed_target == self.capture_mapster_view()
        if boot_id != self.boot:
            raise AccessDenied('WIDGET_BOOT_CHANGED')
        return dict(ok=True, installed_version='1.2.3', runtime_verified=self.running)

    def mapster_renderer_status(self, *, reviewed_target):
        assert reviewed_target == self.capture_mapster_view()
        return dict(connected=True, renderer='ACTIVE')


def test_live_mapster_view_rechecks_receiver_boot_and_runtime():
    service = Service()
    options = app._mapster_receiver_reads(service)
    assert options['binding'] == (1, service.target, service.boot)
    current, session, status = options['mapster_reads']
    assert current() == {} and session()['boot_id'] == service.boot
    assert status()['renderer'] == 'ACTIVE'
    # A missing map / idle engine / failed overlay (runtime_verified False) must
    # NOT prevent opening the view or reading live status -- only receiver-
    # mutating or render-dependent operations require an actively rendering engine.
    service.running = False
    assert app._mapster_receiver_reads(service)['binding'] == (1, service.target, service.boot)
    assert session()['boot_id'] == service.boot
    assert status()['renderer'] == 'ACTIVE'
    with pytest.raises(AccessDenied, match='MAPSTER_RUNTIME_UNAVAILABLE'):
        options['mapster_operations']['mapster_catalog']()
    service.running = True
    service.boot = '87654321-1234-1234-1234-123456789abc'
    for operation in (status, session):
        with pytest.raises(AccessDenied, match='WIDGET_BOOT_CHANGED'):
            operation()
    service.generation += 2
    for operation in (current, status, session):
        with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
            operation()


def test_mapster_opens_and_reports_status_when_the_map_is_missing():
    # Regression for "Could not open Mapster": an installed, owned Mapster on the
    # selected receiver and boot must open (yield a binding so the discovery
    # monitor carries receiver_boot_id/selection_epoch) even when no map is
    # published and the display overlay has failed. The degraded state is
    # reported, and only live operations are refused.
    service = Service()
    service.running = False  # runtime_verified False: idle engine, map missing

    def degraded(*, reviewed_target):
        assert reviewed_target == service.capture_mapster_view()
        return dict(connected=True, renderer='IDLE', map=None,
                    map_file_missing=True, overlay_failed=True, overlay_attached=False)

    service.mapster_renderer_status = degraded
    options = app._mapster_receiver_reads(service)
    assert options['binding'] == (1, service.target, service.boot)
    current, session, status = options['mapster_reads']
    report = status()
    assert report['renderer'] == 'IDLE' and report['map_file_missing'] and report['overlay_failed']
    assert session()['boot_id'] == service.boot
    # Live, render-dependent operations are still refused until the engine renders.
    with pytest.raises(AccessDenied, match='MAPSTER_RUNTIME_UNAVAILABLE'):
        options['mapster_operations']['mapster_catalog']()


def test_mapster_sidebar_discovery_monitor_carries_binding_for_app_match():
    # The sidebar (app.js) opens a Mapster view only if the discovery monitor it
    # gets back matches view.boot / view.epoch, i.e. carries receiver_boot_id and
    # selection_epoch. Those come from view.binding, which the host sets only when
    # _mapster_receiver_reads returns (the view opened). Prove the monitor exposes
    # them, so a map-less, idle-but-reachable Mapster is matchable and opens.
    from types import SimpleNamespace
    from ascent_core.reviewed_views import ReviewedViews, REVIEWS, VRX_MAPSTER

    name = next(n for n, r in REVIEWS.items() if r is VRX_MAPSTER)
    binding = SimpleNamespace(selection_epoch=7)
    view = SimpleNamespace(url='http://127.0.0.1:5000/', release={'release_sha256': 'a' * 64},
                           binding=(binding, {'device_id': 'fixture'}, 'boot-xyz'),
                           process=SimpleNamespace(poll=lambda: None))
    views = ReviewedViews()
    views._running[name] = view
    [monitor] = views.status()
    assert monitor['id'] == 'mapster'
    assert monitor['receiver_boot_id'] == 'boot-xyz' and monitor['selection_epoch'] == 7
    assert monitor['receiver'] == {'device_id': 'fixture'}
    assert monitor['url'] == 'http://127.0.0.1:5000/'


def test_mapster_discards_renderer_reply_after_reboot():
    service = Service()
    status = app._mapster_receiver_reads(service)['mapster_reads'][2]
    original = service.mapster_renderer_status
    def changing(**kwargs):
        observed = original(**kwargs)
        service.boot = '87654321-1234-1234-1234-123456789abc'
        return observed
    service.mapster_renderer_status = changing
    with pytest.raises(AccessDenied, match='WIDGET_BOOT_CHANGED'):
        status()


def test_renderer_uses_the_real_source_bound_connector():
    from types import SimpleNamespace
    from unittest.mock import Mock
    from ascent_core import mapster_status, service_channel

    target = SimpleNamespace(interface_index=3, host='fixture', source_ip='fixture-source')
    stream = Mock()
    stream.recv.return_value = b'{"ok":true,"cmd":"get_map_status","renderer":"ACTIVE"}\n'

    def connect(target, check, *, port):
        return service_channel.windows_source_socket(
            target, check, port=port, socket_factory=lambda *a: stream)

    status = mapster_status.read_mapster_renderer(target, lambda: None, connect=connect)
    assert status['renderer'] == 'ACTIVE'
    stream.bind.assert_called_once_with(('fixture-source', 0))
    stream.connect.assert_called_once_with(('fixture', 50140))
    stream.close.assert_called_once_with()
    with pytest.raises(AccessDenied, match='RECEIVER_SERVICE_UNSUPPORTED'):
        connect(target, lambda: None, port=12345)


def test_mapster_controls_use_pinned_target_and_host_library(tmp_path):
    from unittest.mock import Mock

    service = Service()
    options = app._mapster_receiver_reads(service, tmp_path)
    actions = options['mapster_operations']
    service.mapster_catalog = Mock(return_value={'maps': []})
    service.mapster_select_stored = Mock(return_value={'ok': True})
    service.mapster_set_visibility = Mock(return_value={'ok': True})
    service.mapster_deploy_package = Mock(return_value={'ok': True})
    assert actions['mapster_catalog']() == {'maps': []}
    service.mapster_catalog.assert_called_once_with(reviewed_target=service.capture_mapster_view())
    view = Mock()
    assert actions['mapster_select']({'slot_id': '2', 'token': '1-2'}, view)['ok']
    assert actions['mapster_visibility']({}, view, visible=False)['ok']
    data = dict(filename='sample.sqlite', digest='a' * 64, projection='EPSG:4326', tile_count=10, centre=None)
    assert actions['mapster_deploy'](data, view)['ok']
    assert service.mapster_deploy_package.call_args.kwargs['library'] == tmp_path / 'Mapster' / 'maps'
    for operation in (service.mapster_select_stored, service.mapster_set_visibility, service.mapster_deploy_package):
        assert operation.call_args.kwargs['reviewed_target'] == service.capture_mapster_view()
        operation.call_args.kwargs['check_view']()
    assert view.called
    assert 'mapster_deploy' not in app._mapster_receiver_reads(service)['mapster_operations']


@pytest.mark.parametrize('change', ['generation', 'boot', 'runtime', 'closed', 'busy'])
def test_mapster_control_fails_before_dispatch_after_change(change, monkeypatch):
    from unittest.mock import Mock

    service = Service()
    select = app._mapster_receiver_reads(service)['mapster_operations']['mapster_select']
    service.mapster_select_stored = Mock()
    check = Mock()
    if change == 'generation':
        service.generation += 2
    elif change == 'boot':
        service.boot = 'new-boot'
    elif change == 'runtime':
        service.running = False
    elif change == 'closed':
        check.side_effect = AccessDenied('VIEW_CLOSED')
    else:
        monkeypatch.setitem(app.DEVICE_OPERATION_STATE, 'active', True)
    with pytest.raises(AccessDenied):
        select({'slot_id': '2', 'token': '1-2'}, check)
    service.mapster_select_stored.assert_not_called()


def test_mapster_catalog_discards_stale_reply():
    service = Service()
    actions = app._mapster_receiver_reads(service)['mapster_operations']

    def catalog(**kwargs):
        service.boot = 'another'
        return {'maps': []}

    service.mapster_catalog = catalog
    with pytest.raises(AccessDenied, match='WIDGET_BOOT_CHANGED'):
        actions['mapster_catalog']()


@pytest.mark.parametrize('filename', ['../map.sqlite', 'a:b.sqlite', r'a\b.sqlite', 'file.exe', '..x.sqlite'])
def test_invalid_deploy_filename_never_reaches_receiver(tmp_path, filename):
    from ascent_core.service_receiver import ReceiverService

    with pytest.raises(AccessDenied, match='MAPSTER_DATASET_INVALID'):
        ReceiverService.mapster_deploy_package(None, reviewed_target=None, library=tmp_path, filename=filename,
                                               digest='', projection='', tile_count=0, centre=None, check_view=None)


def test_mapster_zoom_session_callbacks_and_replacement():
    from unittest.mock import Mock

    service = Service()
    service.mapster_rc_control = Mock(return_value={'config': None})
    actions = app._mapster_receiver_reads(service)['mapster_operations']
    view = Mock()
    assert actions['mapster_rc_read'](view) == {'config': None}
    assert view.called
    config = {'revision': 1, 'values': [1, 2] + [0] * 33}
    actions['mapster_rc_apply'](config, view)
    args = service.mapster_rc_control.call_args.kwargs
    assert args['configuration'] == config
    assert args['reviewed_target'] == service.capture_mapster_view()
    service.mapster_inventory = Mock(return_value=dict(ok=True, installed_version='1.2.2', runtime_verified=True))
    with pytest.raises(AccessDenied, match='MAPSTER_RUNTIME_UNAVAILABLE'):
        actions['mapster_rc_apply'](config, view)
    assert service.mapster_rc_control.call_count == 2
    legacy = app._mapster_receiver_reads(service)['mapster_operations']
    assert not {'mapster_rc_read', 'mapster_rc_apply'}.intersection(legacy)


@pytest.mark.parametrize('change', ['generation', 'boot', 'runtime', 'closed', 'invalid'])
def test_mapster_zoom_rejects_stale_write(change):
    from unittest.mock import Mock

    service = Service()
    service.mapster_rc_control = Mock()
    apply = app._mapster_receiver_reads(service)['mapster_operations']['mapster_rc_apply']
    view = Mock()
    config = {'revision': 1, 'values': [1, 2] + [0] * 33}
    if change == 'generation':
        service.generation += 2
    elif change == 'boot':
        service.boot = 'other'
    elif change == 'runtime':
        service.running = False
    elif change == 'closed':
        view.side_effect = AccessDenied('VIEW_CLOSED')
    else:
        config = None
    with pytest.raises(AccessDenied):
        apply(config, view)
    service.mapster_rc_control.assert_not_called()


def test_new_mapster_release_preserves_rc_and_rejects_desktop_drift():
    service = Service()
    with pytest.raises(AccessDenied, match='RELEASE_CHANGED'):
        app._mapster_receiver_reads(service, expected_release='1.2.4')
    service.mapster_inventory = lambda **kw: dict(ok=True, installed_version='1.2.4', runtime_verified=True)
    with pytest.raises(AccessDenied, match='RELEASE_CHANGED'):
        app._mapster_receiver_reads(service, expected_release='1.2.3')
    options = app._mapster_receiver_reads(service, expected_release='1.2.4')
    assert {'mapster_rc_read', 'mapster_rc_apply', 'mapster_select', 'mapster_visibility'} <= set(options['mapster_operations'])


@pytest.mark.parametrize('build', ['14', '17'])
@pytest.mark.parametrize('version', ['1.2.6', '1.2.8'])
def test_vrx_sidebar_uses_manager_evidence_when_waiting_for_first_map(tmp_path, monkeypatch, build, version):
    from ascent_core.mapster_lifecycle import version_for_digest
    from ascent_core.reviewed_views import INDUSTRIAL_MAPSTER, SHARED_MAPSTER

    service = Service()
    service.target = dict(device_id='fixture', device_name='Ascent_VRX',
                          hardware='FPV-Ascent-Gnd-485-V1.1-1.0', firmware='Ascent_G_Gnd_19_2_' + build)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: tmp_path)

    def inventory(*, reviewed_target, boot_id, library):
        assert reviewed_target == service.capture_mapster_view() and library == tmp_path
        if boot_id != service.boot:
            raise AccessDenied('WIDGET_BOOT_CHANGED')
        return dict(ok=True, state='stock_loaded', shared_release=True, shared_version=version,
                    stock_kit_verified=True, runtime_active=service.running)

    service.mapster_classic_inventory = inventory
    service.mapster_inventory = lambda **kw: pytest.fail('Max inventory used on Ascent VRX')
    service.mapster_renderer_status = lambda **kw: dict(
        connected=True, renderer='IDLE', engine_publishing=False,
        map_file_missing=True, overlay_failed=True, overlay_attached=False)
    service.mapster_catalog = lambda **kw: {'maps': []}
    review = INDUSTRIAL_MAPSTER if version == '1.2.6' else SHARED_MAPSTER
    assert version_for_digest(review.digest) == version
    service.mapster_deploy_package = lambda **kw: {'ok': True, 'installed': True}
    options = app._mapster_receiver_reads(service, tmp_path, expected_release=version)
    assert options['binding'] == (1, service.target, service.boot)
    assert options['mapster_operations']['mapster_catalog']() == {'maps': []}
    assert options['mapster_reads'][2]()['overlay_failed'] is True
    if version == '1.2.8':
        calls = []

        def zoom(*, reviewed_target, check_view, configuration=None):
            assert reviewed_target == service.capture_mapster_view()
            check_view()
            calls.append(configuration)
            return {'owner': 'vrx_map_engine', 'config': None}

        service.mapster_rc_control = zoom
        ops = options['mapster_operations']
        assert ops['mapster_rc_read'](lambda: None)['owner'] == 'vrx_map_engine'
        config = {'revision': 0, 'values': [0] * 35}
        ops['mapster_rc_apply'](config, lambda: None)
        service.generation += 1
        with pytest.raises(AccessDenied):
            ops['mapster_rc_apply'](config, lambda: None)
        service.generation -= 1
        assert calls == [None, config]
    # First-map installation is permitted while the engine runs with no map yet.
    first_map = dict(filename='first.sqlite', digest='b' * 64, projection='EPSG:4326', tile_count=4, centre=None)
    assert options['mapster_operations']['mapster_deploy'](first_map, lambda: None)['installed'] is True
    with pytest.raises(AccessDenied, match='MAPSTER_RELEASE_CHANGED'):
        app._mapster_receiver_reads(service, expected_release='1.2.5')
    service.running = False
    with pytest.raises(AccessDenied, match='MAPSTER_RUNTIME_UNAVAILABLE'):
        options['mapster_operations']['mapster_catalog']()
    service.running = True
    service.boot = '87654321-1234-1234-1234-123456789abc'
    with pytest.raises(AccessDenied, match='WIDGET_BOOT_CHANGED'):
        options['mapster_reads'][2]()
