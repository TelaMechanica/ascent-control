"""Picker placement requires its own live, boot-bound receiver capability."""
from contextlib import nullcontext
from types import SimpleNamespace
from pathlib import Path
import sys

import pytest
from ascent_core import mapster_status
from ascent_core.service_access import AccessDenied, ReceiverBinding
from ascent_core.service_receiver import ReceiverService

BOOT = '01234567-0123-0123-0123-0123456789ab'
G = {'x': 10, 'y': 20, 'w': 600, 'h': 90}


def make_service(monkeypatch):
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'binding'),
        device_name='Ascent_VRX_max_HF', serial_number='fixture', hardware='fixture',
        firmware='fixture', host='fixture', source_ip='fixture')
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
        enrollments=None, transport=None, enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *a, **k: nullcontext(SimpleNamespace(check=lambda: None)))
    monkeypatch.setattr(service, '_read_widget_session', lambda *a: ({'rc': 0}, {'boot_id': BOOT}))
    monkeypatch.setattr(service, '_picker_max_inventory', lambda e: {'state': 'Loaded'})
    return service, service.capture_mapster_view()[1]


def caps(targets=('map-main', 'picker')):
    return {'ok': True, 'cmd': 'get_capabilities', 'version': '0.2.0',
            'supports_custom_widgets': True, 'supports_widget_position': True,
            'supports_widget_resize': True, 'widget_geometry_targets': list(targets)}


@pytest.mark.parametrize('model,firmware', [
    ('Ascent_VRX', 'Ascent_G_Gnd_19_2_14'),
    ('Ascent_VRX', 'Ascent_G_Gnd_19_2_17'),
    ('Ascent_VRX_max_WF', 'Ascent_VRX_Max_19_2_17'),
    ('Ascent_VRX_max_HF', 'Ascent_VRX_Max_19_2_17'),
])
def test_picker_apply_only_addresses_picker_and_does_not_write_map_or_opacity(monkeypatch, model, firmware):
    service, target = make_service(monkeypatch)
    selected = service._selector.capture()
    selected.device_name, selected.firmware = model, firmware
    if model == 'Ascent_VRX':
        selected.hardware = 'FPV-Ascent-Gnd-485-V1.1-1.0'
        monkeypatch.setattr(service, '_picker_max_inventory', lambda *_: pytest.fail('wrong inventory'))
        def native(*, reviewed_target, expected_boot_id):
            assert reviewed_target == service.picker_view_binding()
            assert expected_boot_id == BOOT
            return {'state': 'Loaded', 'version': '1.2.0'}
        monkeypatch.setattr(service, 'picker_classic_runtime', native)
    target = service.capture_mapster_view()[1]
    seen=[]
    def bridge(receiver, check, body, *, timeout):
        seen.append(body)
        return caps() if body['cmd']=='get_capabilities' else {'ok': True, 'widget_id': 'picker'}
    monkeypatch.setattr(mapster_status, '_bridge_request', bridge)
    result=service.apply_picker_layout(reviewed_target=target, expected_boot_id=BOOT, geometry=G)
    assert list(result['acknowledged']) == ['geometry']
    assert seen == [{'cmd': 'get_capabilities'}, {'cmd': 'set_widget_geometry', 'widget_id': 'picker',
                    'x': 10, 'y': 20, 'width': 600, 'height': 90}]


def test_old_bridge_or_unloaded_picker_is_never_written(monkeypatch):
    service, target = make_service(monkeypatch)
    seen=[]
    def bridge(receiver, check, body, *, timeout):
        seen.append(body['cmd'])
        return caps(('map-main',))
    monkeypatch.setattr(mapster_status, '_bridge_request', bridge)
    with pytest.raises(AccessDenied, match='PICKER_GEOMETRY_UNAVAILABLE'):
        service.apply_picker_layout(reviewed_target=target, expected_boot_id=BOOT, geometry=G)
    assert seen == ['get_capabilities']
    monkeypatch.setattr(service, '_picker_max_inventory', lambda e: {'state': 'Runtime unavailable'})
    seen.clear()
    with pytest.raises(AccessDenied, match='PICKER_RUNTIME_UNAVAILABLE'):
        service.apply_picker_layout(reviewed_target=target, expected_boot_id=BOOT, geometry=G)
    assert not seen


def test_picker_swapped_boot_or_receiver_is_refused_before_bridge(monkeypatch):
    service, target = make_service(monkeypatch)
    monkeypatch.setattr(mapster_status, '_bridge_request', lambda *a, **k: pytest.fail('unexpected write'))
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        service.apply_picker_layout(reviewed_target={}, expected_boot_id=BOOT, geometry=G)
    monkeypatch.setattr(service, '_read_widget_session', lambda *a: ({'rc': 0}, {'boot_id': 'other'}))
    with pytest.raises(AccessDenied, match='WIDGET_BOOT_CHANGED'):
        service.apply_picker_layout(reviewed_target=target, expected_boot_id=BOOT, geometry=G)


def test_geometry_failure_reports_unknown_and_does_not_retry(monkeypatch):
    service, target = make_service(monkeypatch)
    seen=[]
    def bridge(receiver, check, body, *, timeout):
        seen.append(body['cmd'])
        if body['cmd']=='get_capabilities': return caps()
        raise TimeoutError()
    monkeypatch.setattr(mapster_status, '_bridge_request', bridge)
    result=service.apply_picker_layout(reviewed_target=target, expected_boot_id=BOOT, geometry=G)
    assert result['effects']=='unknown' and result['failed_action']=='geometry'
    assert seen == ['get_capabilities', 'set_widget_geometry']


def test_confirmed_endpoint_dispatches_only_selected_picker(monkeypatch):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'runtime'))
    import dev_harness as host
    geometry = SimpleNamespace(as_dict=lambda: G)
    widget = SimpleNamespace(id='picker', type='picker', enabled=True, geometry=geometry)
    monkeypatch.setattr(host.layoutstore, 'load', lambda: {'layout': SimpleNamespace(widgets=[widget]), 'custom_profiles': []})
    monkeypatch.setattr(host, '_layout_profile', lambda *a: SimpleNamespace(usable=True))
    monkeypatch.setattr(host.dispprof, 'validate_geometry', lambda *a: {'ok': True})
    calls=[]
    service=SimpleNamespace(apply_picker_layout=lambda **kw: calls.append(kw) or
        {'acknowledged': {'geometry': {'widget_id': 'picker'}}},
        apply_mapster_layout=lambda **kw: pytest.fail('Mapster must not be written'))
    monkeypatch.setattr(host, '_receiver_service', lambda: service)
    target={'device_id':'fixture'}
    result=host.widget_layout_apply({'confirm': True, 'widget_id':'picker',
        'expected_target':target, 'expected_boot_id':BOOT})
    assert result['results'][0]['widget']=='picker'
    assert result['results'][0]['applied']==['move','resize']
    assert calls==[{'reviewed_target':target,'expected_boot_id':BOOT,'geometry':G}]


@pytest.mark.parametrize('inventory', [None, {'state': 'Loaded'}, {'state': 'Absent'}])
def test_native_layout_requires_current_owner_before_geometry(monkeypatch, inventory):
    service, _ = make_service(monkeypatch)
    selected = service._selector.capture()
    selected.device_name = 'Ascent_VRX'
    selected.hardware = 'FPV-Ascent-Gnd-485-V1.1-1.0'
    selected.firmware = 'Ascent_G_Gnd_19_2_17'
    monkeypatch.setattr(service, 'picker_classic_runtime', lambda **kw: inventory)
    monkeypatch.setattr(mapster_status, '_bridge_request', lambda *a, **kw: pytest.fail('unexpected bridge call'))
    with pytest.raises(AccessDenied, match='PICKER_RUNTIME_UNAVAILABLE'):
        service.apply_picker_layout(reviewed_target=service.capture_mapster_view()[1],
                                    expected_boot_id=BOOT, geometry=G)
