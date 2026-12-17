"""Synthetic tests for selected-receiver Mapster layout commands."""
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from ascent_core import mapster_status
from ascent_core.service_access import AccessDenied, ReceiverBinding
from ascent_core.service_receiver import ReceiverService

BOOT = '01234567-0123-0123-0123-0123456789ab'

def fixture(monkeypatch):
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'binding'), device_name='Ascent_VRX_max_HF',
                             serial_number='fixture', hardware='fixture', firmware='fixture',
                             host='fixture', source_ip='fixture')
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=None, enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *a, **k: nullcontext(SimpleNamespace(check=lambda: None)))
    monkeypatch.setattr(service, '_read_widget_session', lambda *a: ({'rc': 0}, {'boot_id': BOOT}))
    monkeypatch.setattr(mapster_status, 'read_mapster_renderer', lambda *a, **k: {'renderer': 'ACTIVE'})
    reviewed = service.capture_mapster_view()[1]
    return service, reviewed


@pytest.mark.parametrize('model,firmware', [
    ('Ascent_VRX', 'Ascent_G_Gnd_19_2_14'),
    ('Ascent_VRX', 'Ascent_G_Gnd_19_2_17'),
    ('Ascent_VRX_max_WF', 'Ascent_VRX_Max_19_2_17'),
    ('Ascent_VRX_max_HF', 'Ascent_VRX_Max_19_2_17'),
])
def test_mapster_layout_acknowledges_separate_geometry_and_opacity(monkeypatch, model, firmware):
    service, reviewed = fixture(monkeypatch)
    selected = service._selector.capture()
    selected.device_name, selected.firmware = model, firmware
    if model == 'Ascent_VRX':
        selected.hardware = 'FPV-Ascent-Gnd-485-V1.1-1.0'
    reviewed = service.capture_mapster_view()[1]
    requests = []
    def bridge(target, check, request, *, timeout):
        requests.append(request)
        if request['cmd'] == 'get_capabilities':
            return {'version': '0.2.0', 'supports_custom_widgets': True,
                    'supports_widget_position': True, 'supports_widget_resize': True,
                    'supports_opacity': True, 'widget_geometry_targets': ['map-main']}
        return {'ok': True, 'cmd': request['cmd'], 'widget_id': 'map-main'}
    monkeypatch.setattr(mapster_status, '_bridge_request', bridge)
    result = service.apply_mapster_layout(reviewed_target=reviewed, expected_boot_id=BOOT,
        geometry={'x': 10, 'y': 20, 'w': 640, 'h': 360}, opacity=.5)
    assert list(result['acknowledged']) == ['geometry', 'opacity']
    assert requests[-1]['opacity'] == 128
    assert all(r.get('widget_id', 'map-main') == 'map-main' for r in requests)


def test_mapster_layout_refuses_unqualified_or_changed_target_before_writes(monkeypatch):
    service, reviewed = fixture(monkeypatch)
    requests = []
    def bridge(target, check, request, *, timeout):
        requests.append(request['cmd'])
        return {'version': '0.2.0', 'supports_custom_widgets': True,
                'supports_widget_position': True, 'supports_widget_resize': True,
                'supports_opacity': True, 'widget_geometry_targets': ['picker']}
    monkeypatch.setattr(mapster_status, '_bridge_request', bridge)
    args = dict(expected_boot_id=BOOT, geometry={'x': 0, 'y': 0, 'w': 640, 'h': 360}, opacity=1)
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        service.apply_mapster_layout(reviewed_target={}, **args)
    with pytest.raises(AccessDenied, match='MAPSTER_GEOMETRY_UNAVAILABLE'):
        service.apply_mapster_layout(reviewed_target=reviewed, **args)
    assert requests == ['get_capabilities']


def test_partial_geometry_failure_stops_before_opacity(monkeypatch):
    service, reviewed = fixture(monkeypatch)
    requests = []
    def bridge(target, check, request, *, timeout):
        requests.append(request['cmd'])
        if request['cmd'] == 'get_capabilities':
            return {'version': '0.2.0', 'supports_custom_widgets': True,
                    'supports_widget_position': True, 'supports_widget_resize': True,
                    'supports_opacity': True, 'widget_geometry_targets': ['map-main']}
        raise AccessDenied('MAPSTER_BRIDGE_REPLY_INVALID')
    monkeypatch.setattr(mapster_status, '_bridge_request', bridge)
    result = service.apply_mapster_layout(reviewed_target=reviewed, expected_boot_id=BOOT,
        geometry={'x': 0, 'y': 0, 'w': 640, 'h': 360}, opacity=1)
    assert result['effects'] == 'unknown' and result['failed_action'] == 'geometry'
    assert requests == ['get_capabilities', 'set_widget_geometry']


def test_changed_boot_refuses_before_bridge_access(monkeypatch):
    service, reviewed = fixture(monkeypatch)
    monkeypatch.setattr(service, '_read_widget_session', lambda *a: ({'rc': 0}, {'boot_id': 'changed'}))
    def forbidden(*args, **kwargs):
        pytest.fail('bridge contacted after a boot change')
    monkeypatch.setattr(mapster_status, '_bridge_request', forbidden)
    with pytest.raises(AccessDenied, match='WIDGET_BOOT_CHANGED'):
        service.apply_mapster_layout(reviewed_target=reviewed, expected_boot_id=BOOT,
            geometry={'x': 0, 'y': 0, 'w': 640, 'h': 360}, opacity=1)


def test_opacity_failure_preserves_geometry_acknowledgement(monkeypatch):
    service, reviewed = fixture(monkeypatch)
    def bridge(target, check, request, *, timeout):
        if request['cmd'] == 'get_capabilities':
            return {'version': '0.2.0', 'supports_custom_widgets': True,
                    'supports_widget_position': True, 'supports_widget_resize': True,
                    'supports_opacity': True, 'widget_geometry_targets': ['map-main']}
        if request['cmd'] == 'set_map_opacity':
            raise TimeoutError()
        return {'ok': True, 'cmd': request['cmd'], 'widget_id': 'map-main'}
    monkeypatch.setattr(mapster_status, '_bridge_request', bridge)
    result = service.apply_mapster_layout(reviewed_target=reviewed, expected_boot_id=BOOT,
        geometry={'x': 0, 'y': 0, 'w': 640, 'h': 360}, opacity=.5)
    assert list(result['acknowledged']) == ['geometry']
    assert result['failed_action'] == 'opacity' and result['effects'] == 'unknown'


def test_reboot_after_geometry_does_not_send_opacity(monkeypatch):
    service, reviewed = fixture(monkeypatch)
    sessions = iter([BOOT, BOOT, 'different'])
    monkeypatch.setattr(service, '_read_widget_session',
                        lambda *a: ({'rc': 0}, {'boot_id': next(sessions)}))
    commands = []
    def bridge(target, check, request, *, timeout):
        commands.append(request['cmd'])
        if request['cmd'] == 'get_capabilities':
            return {'version': '0.2.0', 'supports_custom_widgets': True,
                    'supports_widget_position': True, 'supports_widget_resize': True,
                    'supports_opacity': True, 'widget_geometry_targets': ['map-main']}
        return {'ok': True, 'cmd': request['cmd'], 'widget_id': 'map-main'}
    monkeypatch.setattr(mapster_status, '_bridge_request', bridge)
    result = service.apply_mapster_layout(reviewed_target=reviewed, expected_boot_id=BOOT,
        geometry={'x': 0, 'y': 0, 'w': 640, 'h': 360}, opacity=.5)
    assert result['error'] == 'WIDGET_BOOT_CHANGED'
    assert list(result['acknowledged']) == ['geometry']
    assert commands == ['get_capabilities', 'set_widget_geometry']
