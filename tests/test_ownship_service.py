from contextlib import nullcontext
from types import SimpleNamespace
import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from ascent_core import ownship_control, reviewed_views
from ascent_core.service_access import AccessDenied, ReceiverBinding
from ascent_core.service_receiver import ReceiverService


def make_service(monkeypatch):
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'fixture'),
        device_name='Ascent_VRX_max_HF', serial_number='synthetic', hardware='synthetic',
        firmware='synthetic', host='synthetic', source_ip='synthetic')
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target),
        credentials=None, enrollments=None, transport=None, enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)))
    return service, target


def test_capture_is_bound_and_profile_gated(monkeypatch):
    service, target = make_service(monkeypatch)
    assert service.capture_ownship_view()[0] == target.binding
    target.device_name = 'Ascent_VRX'
    with pytest.raises(AccessDenied, match='OWNSHIP_PROFILE_UNSUPPORTED'):
        service.capture_ownship_view()
    target.device_name = 'Ascent_VRX_pro'
    target.firmware = 'Ascent_VRX_Pro_18_21_10'
    target.hardware = 'Ascent-VRX-Pro-V3.0-6.0'
    assert service.capture_ownship_view()[0] == target.binding
    target.hardware = 'unknown'
    with pytest.raises(AccessDenied, match='OWNSHIP_PROFILE_UNSUPPORTED'):
        service.capture_ownship_view()


def test_status_requires_bound_open_view_and_valid_session(monkeypatch):
    service, target = make_service(monkeypatch)
    binding = service.capture_ownship_view()
    monkeypatch.setattr(service, '_read_widget_session', lambda *a: ({'rc': 0, 'stdout': 'synthetic'}, {'boot_id': 'boot'}))
    monkeypatch.setattr(ownship_control, 'parse_status', lambda stdout, serial: {'state': 'selection-unqualified'})
    result = service.ownship_configuration(reviewed_target=binding, check_view=lambda: None)
    assert result['state'] == 'selection-unqualified'
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        service.ownship_configuration(reviewed_target=None, check_view=lambda: None)
    with pytest.raises(AccessDenied, match='WIDGET_VIEW_CLOSED'):
        service.ownship_configuration(reviewed_target=binding,
            check_view=lambda: (_ for _ in ()).throw(AccessDenied('WIDGET_VIEW_CLOSED')))


def test_config_rejects_unknown_fields_and_changed_boot(monkeypatch):
    service, target = make_service(monkeypatch)
    binding = service.capture_ownship_view()
    with pytest.raises(AccessDenied, match='OWNSHIP_CONFIG_INVALID'):
        service.ownship_configuration(reviewed_target=binding, check_view=lambda: None, configuration={'extra': 1})
    monkeypatch.setattr(service, '_read_widget_session', lambda *a: ({'rc': 0}, {'boot_id': 'new-boot'}))
    config = {'enabled': True, 'callsign': '', 'stale_seconds': 20, 'ring': 'tx',
              'revision': 'absent', 'expected_boot_id': 'old-boot'}
    with pytest.raises(AccessDenied, match='WIDGET_BOOT_CHANGED'):
        service.ownship_configuration(reviewed_target=binding, check_view=lambda: None, configuration=config)


def test_ownship_broker_requires_view_token_and_revokes_on_close():
    calls = []
    def callback(body, check):
        check()
        calls.append(body)
        return {'ok': True}
    broker = reviewed_views._NetRunnerNetwork(lambda: {}, mapster_ownship=callback)
    url = broker.env['ASCENT_MAPSTER_OWNSHIP_URL']
    token = broker.env['ASCENT_NETRUNNER_NETWORK_TOKEN']
    try:
        with pytest.raises(HTTPError) as denied:
            urlopen(url, timeout=2)
        assert denied.value.code == 403
        with urlopen(Request(url, headers={'X-Ascent-Widget-Read': token}), timeout=2) as response:
            assert json.load(response) == {'ok': True}
        request = Request(url, data=b'{}', headers={'X-Ascent-Widget-Read': token, 'Content-Type': 'application/json'})
        with urlopen(request, timeout=2) as response:
            assert json.load(response) == {'ok': True}
        assert calls == [None, {}]
    finally:
        broker.close()
