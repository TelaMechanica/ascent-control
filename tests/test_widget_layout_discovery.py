import pytest

from ascent_core.service_access import AccessDenied
from ascent_core.widget_layout_discovery import discover_layout, observe_layout_lifecycle, project_layout_widgets


RECEIVER = {'device_id': 'receiver-a', 'device_name': 'Ascent_VRX_Max',
            'serial_number': 'synthetic', 'hardware': 'test', 'firmware': 'test',
            'host': '192.0.2.1', 'source_ip': '192.0.2.2'}
BOOT = 'fixture-boot'


def project(mapster='running', picker='running', bridge=None, **kwargs):
    lifecycle = {'schema': 'ascent.widget.lifecycle.v1', 'receiver': dict(RECEIVER),
                 'receiver_session': {'receiver_id': 'receiver-a', 'boot_id': BOOT},
                 'widgets': {'mapster': {'receiver_state': mapster},
                             'picker': {'receiver_state': picker},
                             'netrunner': {'receiver_state': 'running'}}}
    binding = {'receiver': RECEIVER, 'boot_id': BOOT}
    if bridge is not None:
        binding.update(bridge_receiver=RECEIVER, bridge_boot_id=BOOT)
    binding.update(kwargs)
    return project_layout_widgets(lifecycle, bridge, **binding)


def caps(**kw):
    return {'ok': True, 'cmd': 'get_capabilities', 'supports_widget_position': True,
            'supports_widget_resize': True, 'supports_opacity': True,
            'widget_geometry_targets': ['map-main', 'picker'], **kw}


def by_id(result):
    return {row['id']: row for row in result['widgets']}


def test_running_widgets_have_separate_targets_and_actions():
    rows = by_id(project(bridge=caps()))
    assert set(rows) == {'mapster', 'picker'}
    assert rows['mapster']['target'] == 'map-main'
    assert rows['picker']['target'] == 'picker'
    assert all(a['available'] for row in rows.values() for a in row['actions'].values())
    assert 'opacity' not in rows['picker']['actions']


def test_an_installed_but_unavailable_runtime_is_not_eligible():
    rows = by_id(project(mapster='runtime_unavailable', picker='absent', bridge=caps()))
    assert all(a['state'] == 'widget_not_running' for row in rows.values() for a in row['actions'].values())


def test_missing_or_unrecognized_runtime_and_capabilities_are_unknown():
    rows = by_id(project(mapster='present', bridge=None))
    assert rows['mapster']['receiver_state'] == 'unknown'
    assert all(a['state'] == 'unknown' for row in rows.values() for a in row['actions'].values())


def test_global_geometry_flags_do_not_grant_picker_routing():
    rows = by_id(project(bridge=caps(widget_geometry_targets=['map-main'])))
    assert rows['mapster']['actions']['move']['available'] is True
    assert rows['picker']['actions']['move']['state'] == 'not_advertised'
    rows = by_id(project(bridge=caps(widget_geometry_targets=None)))
    assert rows['mapster']['actions']['resize']['state'] == 'unknown'
    assert rows['picker']['actions']['resize']['state'] == 'unknown'
    assert rows['mapster']['actions']['opacity']['available'] is True


def test_wrong_or_stale_bridge_binding_is_refused():
    with pytest.raises(ValueError, match='LAYOUT_BRIDGE_BINDING_CHANGED'):
        project(bridge=caps(), bridge_receiver={**RECEIVER, 'device_id': 'receiver-b'})
    with pytest.raises(ValueError, match='LAYOUT_BRIDGE_BINDING_CHANGED'):
        project(bridge=caps(), bridge_boot_id='previous-boot')


def test_lifecycle_binding_and_boot_are_required():
    with pytest.raises(ValueError, match='LAYOUT_LIFECYCLE_BINDING_INVALID'):
        project(boot_id='previous-boot')
    with pytest.raises(ValueError, match='LAYOUT_LIFECYCLE_BINDING_INVALID'):
        project(receiver={**RECEIVER, 'device_id': 'receiver-b'})


def test_unadvertised_and_non_boolean_capability_do_not_grant_action():
    rows = by_id(project(bridge=caps(supports_opacity=False, supports_widget_position=1)))
    assert rows['mapster']['actions']['opacity']['state'] == 'not_advertised'
    assert rows['mapster']['actions']['move']['state'] == 'unknown'


def test_observation_keeps_one_failed_widget_independent():
    def mapster(_receiver, _boot):
        raise AccessDenied('MAPSTER_STATUS_UNAVAILABLE')
    snapshot = observe_layout_lifecycle(
        capture=lambda: ('binding', RECEIVER),
        read_session=lambda _: ('binding', {'receiver_id': 'receiver-a', 'boot_id': BOOT}),
        observe_mapster=mapster, observe_picker=lambda *_: 'running')
    assert snapshot['widgets'] == {'mapster': {'receiver_state': 'unknown'},
                                   'picker': {'receiver_state': 'running'}}


def test_observation_rejects_a_reboot_mid_inventory():
    sessions = iter([('binding', {'receiver_id': 'receiver-a', 'boot_id': BOOT}),
                     ('binding', {'receiver_id': 'receiver-a', 'boot_id': 'new-boot'})])
    with pytest.raises(AccessDenied, match='WIDGET_BOOT_CHANGED'):
        observe_layout_lifecycle(capture=lambda: ('binding', RECEIVER),
            read_session=lambda _: next(sessions), observe_mapster=lambda *_: 'running',
            observe_picker=lambda *_: 'running')


def test_observation_does_not_swallow_binding_loss():
    def changed(*_):
        raise AccessDenied('RECEIVER_BINDING_CHANGED')
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        observe_layout_lifecycle(capture=lambda: ('binding', RECEIVER),
            read_session=lambda _: ('binding', {'receiver_id': 'receiver-a', 'boot_id': BOOT}),
            observe_mapster=changed, observe_picker=lambda *_: 'running')


def test_real_service_adapter_observes_picker_when_mapster_package_is_missing():
    class Service:
        def capture_mapster_view(self): return ('binding', dict(RECEIVER))
        def widget_manager_session(self, *, reviewed_target):
            assert reviewed_target == RECEIVER
            return 'binding', {'receiver_id': 'receiver-a', 'boot_id': BOOT}
        def mapster_max_operation(self, **_): raise AccessDenied('MAPSTER_PROVIDER_REQUIRED')
        def picker_max_inventory(self, **_): return {'state': 'Loaded'}
        def layout_bridge_capabilities(self, **_): return caps()

    rows = by_id(discover_layout(Service(), library='unused'))
    assert rows['mapster']['receiver_state'] == 'unknown'
    assert rows['picker']['receiver_state'] == 'running'
    assert rows['picker']['actions']['move']['available'] is True


def test_unavailable_bridge_does_not_hide_running_picker():
    class Service:
        def capture_mapster_view(self): return ('binding', dict(RECEIVER))
        def widget_manager_session(self, *, reviewed_target):
            return 'binding', {'receiver_id': 'receiver-a', 'boot_id': BOOT}
        def mapster_max_operation(self, **_): return {'ok': True, 'files_present': False}
        def picker_max_inventory(self, **_): return {'state': 'Loaded'}
        def layout_bridge_capabilities(self, **_): raise OSError('offline')

    rows = by_id(discover_layout(Service(), library='unused'))
    assert rows['mapster']['receiver_state'] == 'absent'
    assert rows['picker']['receiver_state'] == 'running'
    assert rows['picker']['actions']['move']['state'] == 'unknown'


@pytest.mark.parametrize('version', ['1.2.2', '1.2.3'])
def test_layout_uses_boot_bound_verified_engine_without_netrunner(version):
    class Service:
        def capture_mapster_view(self):
            return 'binding', dict(RECEIVER)
        def widget_manager_session(self, *, reviewed_target):
            return 'binding', {'receiver_id': RECEIVER['device_id'], 'boot_id': BOOT}
        def picker_max_inventory(self, **_):
            return {'state': 'Absent'}
        def layout_bridge_capabilities(self, **_):
            return caps()
        def mapster_max_operation(self, *, reviewed_target, boot_id, library):
            assert reviewed_target == self.capture_mapster_view() and boot_id == BOOT
            if version == '1.2.2':
                raise AccessDenied('MAPSTER_OWNERSHIP_UNVERIFIED')
            return dict(ok=True, files_present=True, installed_version=version, runtime_verified=True)
        def mapster_inventory(self, *, reviewed_target, boot_id):
            assert version == '1.2.2' and boot_id == BOOT
            return dict(ok=True, files_present=True, installed_version=version, runtime_verified=True)

    rows = by_id(discover_layout(Service(), library='unused'))
    assert rows['mapster']['receiver_state'] == 'running'
    assert rows['picker']['receiver_state'] == 'absent'
