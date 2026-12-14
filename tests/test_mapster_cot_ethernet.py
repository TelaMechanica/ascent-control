"""Ethernet CoT uses only the selected endpoint; no receiver I/O in fixtures."""
import base64
import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'runtime'))
import dev_harness as host
from ascent_core import mapster_status, reviewed_views
from ascent_core.service_access import AccessDenied


def test_ethernet_forward_rechecks_selection_route_and_view(monkeypatch):
    changed = []
    calls = []
    target = {'if_index': 17, 'source_ip': '192.0.2.10', 'device_ip': '192.0.2.11'}
    def check(*, route=False):
        assert route is True
        if changed:
            raise host.maxeth.EthernetError('MAX_ETH_TARGET_CHANGED', 'changed')
        calls.append('route')
    monkeypatch.setattr(host, '_max_eth_context', lambda: (target, None, check))
    def send(endpoint, guard, data):
        guard()
        calls.append((endpoint.host, endpoint.source_ip, endpoint.interface_index, data))
        guard()
        return {'ok': True, 'sent': len(data)}
    monkeypatch.setattr(mapster_status, 'forward_mapster_cot', send)
    binding, forward = host._ethernet_cot_capability()
    payload = {'payload': base64.b64encode(b'fixture').decode()}
    assert binding() == {}
    assert forward(payload, lambda: None) == {'ok': True, 'sent': 7}
    assert ('192.0.2.11', '192.0.2.10', 17, b'fixture') in calls
    before = len(calls)
    changed.append(True)
    assert forward(payload, lambda: None)['ok'] is False
    assert len(calls) == before
    try:
        binding()
        assert False, 'changed selection must be refused'
    except AccessDenied:
        pass


def test_ethernet_capability_cannot_accept_an_endpoint_or_closed_view(monkeypatch):
    target = {'if_index': 17, 'source_ip': '192.0.2.10', 'device_ip': '192.0.2.11'}
    monkeypatch.setattr(host, '_max_eth_context', lambda: (target, None, lambda **_: None))
    def send(endpoint, guard, data):
        guard()
        raise AssertionError('must not send after the view closes')
    monkeypatch.setattr(mapster_status, 'forward_mapster_cot', send)
    _, forward = host._ethernet_cot_capability()
    assert forward({'payload': 'bad!', 'host': '192.0.2.99'}, lambda: None)['ok'] is False
    assert forward({'payload': 'bad!'}, lambda: None)['ok'] is False
    assert forward({'payload': 'Zml4dHVyZQ=='},
                   lambda: (_ for _ in ()).throw(AccessDenied('WIDGET_VIEW_CLOSED')))['ok'] is False


def test_ethernet_view_binding_does_not_assert_receiver_identity():
    source = reviewed_views._MAPSTER_HOST_ONLY
    code = source[source.index('def cot_forward_bound():'):source.index('def status_snapshot():')]
    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
    context = {'cot_forward_url': 'local', 'cot_binding_url': 'local', 'status_token': 'fixture',
               'Request': lambda *a, **k: None, 'status_client': SimpleNamespace(open=lambda *a, **k: Response()),
               'receiver_bound': lambda: False}
    exec(code, context)
    assert context['cot_forward_bound']() is True
    assert context['receiver_bound']() is False


def test_real_ethernet_selection_token_and_route_guard(monkeypatch):
    target = {'id': 'network:max_eth', 'kind': 'vrx', 'device_ip': '192.0.2.11',
              'source_ip': '192.0.2.10', 'if_index': 17, 'connection_token': 'synthetic-token'}
    session = SimpleNamespace(device=SimpleNamespace(network_target=target), generation=7)
    route = {'source_ip': '192.0.2.10', 'if_index': 17}
    monkeypatch.setattr(host, 'SESSION', session)
    monkeypatch.setattr(host.maxeth, 'fast_route', lambda _: dict(route))
    calls = []
    def send(endpoint, guard, data):
        guard()
        calls.append(data)
        return {'ok': True, 'sent': len(data)}
    monkeypatch.setattr(mapster_status, 'forward_mapster_cot', send)
    binding, forward = host._ethernet_cot_capability()
    body = {'payload': 'Zml4dHVyZQ=='}
    assert forward(body, lambda: None)['ok']
    target['connection_token'] = 'different-token'
    assert not forward(body, lambda: None)['ok']
    target['connection_token'] = 'synthetic-token'
    route['if_index'] = 18
    assert not forward(body, lambda: None)['ok']
    assert calls == [b'fixture']


def test_pc_forward_capability_does_not_enable_receiver_page():
    source = reviewed_views._MAPSTER_HOST_ONLY
    code = source[source.index('def map_document(query):'):source.index("widget_server.GET_HANDLERS['/api/maps']")]
    context = {'receiver_bound': lambda: False, 'cot_forward_bound': lambda: True,
               'map_service': SimpleNamespace(maps_document=lambda **kwargs: {'host_only': kwargs['host_only']}),
               'mapster_capabilities': lambda _: {}, 'status_url': '', 'catalog_url': '',
               'deploy_url': '', 'show_url': '', 'hide_url': '', 'rc_url': 'fixture'}
    exec(code, context)
    report = context['map_document']({'host_only': ['1']})
    assert report['receiver_bound'] is False
    assert report['embedded_receiver_actions'] == ['cot_forward']


def test_endpoint_binding_broker_is_token_scoped():
    calls = []
    broker = reviewed_views._NetRunnerNetwork(lambda: {},
        mapster_cot_binding=lambda: calls.append('binding') or {},
        mapster_cot_forward=lambda body, check: {'ok': True, 'sent': 1})
    try:
        url = broker.env['ASCENT_MAPSTER_COT_BINDING_URL']
        with pytest.raises(HTTPError) as denied:
            urlopen(Request(url), timeout=2)
        assert denied.value.code == 403
        assert calls == []
        token = broker.env['ASCENT_NETRUNNER_NETWORK_TOKEN']
        with urlopen(Request(url, headers={'X-Ascent-Widget-Read': token}), timeout=2) as response:
            assert response.status == 200
        assert calls == ['binding']
    finally:
        broker.close()
