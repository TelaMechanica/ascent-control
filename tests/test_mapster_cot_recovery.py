"""Receiver CoT observations stay bounded and tied to the reviewed receiver."""
from contextlib import nullcontext
from textwrap import dedent
from types import SimpleNamespace
from base64 import b64encode
import socket
import struct
import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from ascent_core import mapster_status, reviewed_views
from ascent_core.service_access import AccessDenied, ReceiverBinding
from ascent_core.service_receiver import ReceiverService


def service_with_report(monkeypatch, cot):
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'fixture'),
        device_name='Ascent_VRX_max_HF', serial_number='synthetic', hardware='synthetic',
        firmware='synthetic', host='synthetic', source_ip='synthetic')
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target),
        credentials=None, enrollments=None, transport=None, enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)))
    monkeypatch.setattr(mapster_status, 'read_mapster_renderer',
        lambda receiver, check: {'renderer': 'ACTIVE', 'cot': cot})
    return service, service.capture_mapster_view()


def test_cot_status_reaches_view_without_raw_receiver_fields(monkeypatch):
    service, binding = service_with_report(monkeypatch, {'observed': True, 'joined_interfaces': 2,
        'mesh_datagrams': 12, 'contacts': 3, 'publisher_pid': 123, 'extra': 'private'})
    status = service.mapster_renderer_status(reviewed_target=binding)
    assert status['cot'] == {'observed': True, 'joined_interfaces': 2, 'mesh_datagrams': 12, 'contacts': 3}
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        service.mapster_renderer_status(reviewed_target=None)


@pytest.mark.parametrize('cot', [None, {}, {'observed': True, 'joined_interfaces': True,
    'mesh_datagrams': 0, 'contacts': 0}, {'observed': True, 'joined_interfaces': 0,
    'mesh_datagrams': -1, 'contacts': 0}])
def test_missing_or_invalid_cot_status_is_unknown(monkeypatch, cot):
    service, binding = service_with_report(monkeypatch, cot)
    assert service.mapster_renderer_status(reviewed_target=binding)['cot'] is None


def test_cot_refresh_uses_fresh_bound_status_callback():
    code = reviewed_views._MAPSTER_HOST_ONLY
    section = code.split('if status_url:', 1)[1].split('if clear_markers_url:', 1)[0]
    calls = []
    server = SimpleNamespace(GET_HANDLERS={}, POST_HANDLERS={})
    ns = {'map_service': SimpleNamespace(), 'status_snapshot': lambda: None,
          'widget_server': server, 'check_vrx': lambda body: calls.append(body) or {'ok': True}}
    exec(dedent(section), ns)
    assert server.GET_HANDLERS['/api/cot/receiver']({}) == {'ok': True}
    assert calls == [{}]


def test_marker_clear_requires_receiver_acknowledgment(monkeypatch):
    seen = []
    def bridge(target, check, request, **kwargs):
        check()
        seen.append(request)
        return {'scope': 'markers', 'engine_running': True}
    monkeypatch.setattr(mapster_status, '_bridge_request', bridge)
    assert mapster_status.clear_mapster_markers(None, lambda: None)['ok']
    assert seen == [{'cmd': 'clear_cot', 'scope': 'markers'}]
    monkeypatch.setattr(mapster_status, '_bridge_request', lambda *a, **k: {'scope': 'markers'})
    with pytest.raises(AccessDenied, match='MAPSTER_MARKER_CLEAR_UNCONFIRMED'):
        mapster_status.clear_mapster_markers(None, lambda: None)


def test_clear_all_forwards_only_explicit_scope_and_checks_ack(monkeypatch):
    seen = []
    def bridge(target, check, request, **kwargs):
        check()
        seen.append(request)
        return {'scope': request['scope'], 'engine_running': True}
    monkeypatch.setattr(mapster_status, '_bridge_request', bridge)
    result = mapster_status.clear_mapster_markers(None, lambda: None, scope='all')
    assert seen == [{'cmd': 'clear_cot', 'scope': 'all'}]
    assert result['scope'] == 'all'
    assert 'not confirmed' in result['note']
    with pytest.raises(AccessDenied, match='MAPSTER_REQUEST_INVALID'):
        mapster_status.clear_mapster_markers(None, lambda: None, scope='contacts')
    assert len(seen) == 1
    monkeypatch.setattr(mapster_status, '_bridge_request', lambda *a, **k: {'scope': 'markers', 'engine_running': True})
    with pytest.raises(AccessDenied, match='MAPSTER_MARKER_CLEAR_UNCONFIRMED'):
        mapster_status.clear_mapster_markers(None, lambda: None, scope='all')


def test_clear_view_allowlists_scopes_and_requires_bound_receiver():
    from io import BytesIO
    from urllib.request import Request
    code = reviewed_views._MAPSTER_HOST_ONLY
    section = code.split('if clear_markers_url:', 1)[1].split('if ownship_url:', 1)[0]
    seen = []
    class MapTileError(Exception):
        pass
    class Client:
        def open(self, request, timeout):
            seen.append(json.loads(request.data))
            return BytesIO(b'{"ok": true}')
    bound = [True]
    server = SimpleNamespace(POST_HANDLERS={})
    ns = {'map_service': SimpleNamespace(maptiles=SimpleNamespace(MapTileError=MapTileError)),
          'widget_server': server, 'receiver_bound': lambda: bound[0],
          'clear_markers_url': 'http://localhost/clear', 'status_token': 'fixture',
          'status_client': Client(), 'Request': Request, 'json': json}
    exec(dedent(section), ns)
    handler = server.POST_HANDLERS['/api/maps/clear-cot']
    assert handler({'scope': 'markers'})['ok']
    assert handler({'scope': 'all'})['ok']
    for invalid in ({'scope': 'contacts'}, {'scope': 'all', 'extra': True}, None):
        with pytest.raises(MapTileError):
            handler(invalid)
    bound[0] = False
    with pytest.raises(MapTileError):
        handler({'scope': 'all'})
    assert seen == [{'scope': 'markers'}, {'scope': 'all'}]


def test_cot_forward_binds_only_selected_interface_and_target():
    calls = []
    class Socket:
        def setsockopt(self, *args): calls.append(('option', args))
        def bind(self, address): calls.append(('bind', address))
        def settimeout(self, timeout): calls.append(('timeout', timeout))
        def sendto(self, data, target): calls.append(('send', data, target)); return len(data)
        def close(self): calls.append(('close',))
    target = SimpleNamespace(interface_index=17, source_ip='192.0.2.10', host='192.0.2.11')
    def factory(family, kind):
        assert (family, kind) == (socket.AF_INET, socket.SOCK_DGRAM)
        return Socket()
    result = mapster_status.forward_mapster_cot(target, lambda: calls.append(('check',)), b'fixture', socket_factory=factory)
    assert result == {'ok': True, 'sent': 7}
    assert ('option', (socket.IPPROTO_IP, mapster_status.IP_UNICAST_IF, struct.pack('!I', 17))) in calls
    assert ('bind', ('192.0.2.10', 0)) in calls
    assert ('send', b'fixture', ('192.0.2.11', 4242)) in calls
    assert calls[-1] == ('close',)
    with pytest.raises(AccessDenied, match='MAPSTER_COT_PACKET_INVALID'):
        mapster_status.forward_mapster_cot(target, lambda: None, b'x' * 32769, socket_factory=factory)


def test_cot_forward_rejects_changed_receiver_and_closed_view(monkeypatch):
    service, binding = service_with_report(monkeypatch, None)
    calls = []
    monkeypatch.setattr(mapster_status, 'forward_mapster_cot', lambda target, check, data: (check(), calls.append(data), {'ok': True})[2])
    payload = b64encode(b'fixture').decode()
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        service.mapster_forward_cot(reviewed_target=None, check_view=lambda: None, payload=payload)
    with pytest.raises(AccessDenied, match='WIDGET_VIEW_CLOSED'):
        service.mapster_forward_cot(reviewed_target=binding,
            check_view=lambda: (_ for _ in ()).throw(AccessDenied('WIDGET_VIEW_CLOSED')), payload=payload)
    assert not calls
    assert service.mapster_forward_cot(reviewed_target=binding, check_view=lambda: None, payload=payload)['ok']
    assert calls == [b'fixture']


def test_cot_forward_and_clear_broker_require_view_token():
    calls = []
    broker = reviewed_views._NetRunnerNetwork(lambda: {},
        mapster_cot_forward=lambda body, check: (check(), calls.append(('forward', body)), {'ok': True})[2],
        mapster_clear_markers=lambda body, check: (check(), calls.append(('clear', body)), {'ok': True})[2])
    try:
        token = broker.env['ASCENT_NETRUNNER_NETWORK_TOKEN']
        headers = {'X-Ascent-Widget-Read': token, 'Content-Type': 'application/json'}
        for env, body in [('ASCENT_MAPSTER_COT_FORWARD_URL', {'payload': 'Zml4dHVyZQ=='}),
                          ('ASCENT_MAPSTER_CLEAR_MARKERS_URL', {'scope': 'markers'})]:
            url = broker.env[env]
            data = json.dumps(body).encode()
            with pytest.raises(HTTPError) as denied:
                urlopen(Request(url, data=data, headers={'Content-Type': 'application/json'}), timeout=2)
            assert denied.value.code == 403
            with urlopen(Request(url, data=data, headers=headers), timeout=2) as response:
                assert json.load(response) == {'ok': True}
        assert [x[0] for x in calls] == ['forward', 'clear']
    finally:
        broker.close()
