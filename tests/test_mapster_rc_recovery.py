"""The reviewed RC capability is bound, revisioned and read back."""
import json
from contextlib import nullcontext
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from ascent_core import mapster_status, reviewed_views
from ascent_core.service_access import AccessDenied, ReceiverBinding
from ascent_core.service_receiver import ReceiverService


def test_rc_revision_and_exact_readback(monkeypatch):
    values = [1, 2, 6, *([0] * 32)]
    stored = [1, 8, *values]
    calls = []
    def bridge(target, check, request, **kwargs):
        check()
        calls.append(request)
        if request['cmd'] == 'configure_map_rc':
            assert request['expected_revision'] == 7
            assert [request[f'field_{i}'] for i in range(2, 37)] == values
            return {'revision': 8}
        return {'owner': 'vrx_map_engine', 'config': stored, 'observation': None}
    monkeypatch.setattr(mapster_status, '_bridge_request', bridge)
    with pytest.raises(AccessDenied, match='MAP_RC_BAD_CONFIG'):
        mapster_status.apply_mapster_rc_control(None, lambda: None, revision=True, values=values)
    assert calls == []
    assert mapster_status.apply_mapster_rc_control(None, lambda: None, revision=7, values=values)['config'] == stored
    stored[4] = 7
    with pytest.raises(AccessDenied, match='MAP_RC_READBACK_MISMATCH'):
        mapster_status.apply_mapster_rc_control(None, lambda: None, revision=7, values=values)


def test_rc_lease_checks_view_and_target_before_dispatch(monkeypatch):
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'fixture'),
        device_name='Ascent_VRX_max_HF', serial_number='synthetic', hardware='synthetic',
        firmware='synthetic', host='synthetic', source_ip='synthetic')
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target),
        credentials=None, enrollments=None, transport=None, enabled=lambda: True)
    checks = []
    monkeypatch.setattr(service, 'enrolled', lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: checks.append('enrollment'))))
    monkeypatch.setattr(mapster_status, 'read_mapster_rc_control', lambda t, check: (check(), {'config': None})[1])
    binding = service.capture_mapster_view()
    assert service.mapster_rc_control(reviewed_target=binding, check_view=lambda: checks.append('view')) == {'config': None}
    assert checks.count('view') >= 3 and checks.count('enrollment') >= 3
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        service.mapster_rc_control(reviewed_target=None, check_view=lambda: None)


def test_rc_broker_requires_view_token_and_refuses_after_close():
    calls = []
    broker = reviewed_views._NetRunnerNetwork(lambda: {},
        mapster_rc_read=lambda check: (check(), {'config': None})[1],
        mapster_rc_apply=lambda body, check: (check(), calls.append(body), {'ok': True})[2])
    try:
        url = broker.env['ASCENT_MAPSTER_RC_URL']
        token = broker.env['ASCENT_NETRUNNER_NETWORK_TOKEN']
        headers = {'X-Ascent-Widget-Read': token, 'Content-Type': 'application/json'}
        body = json.dumps({'revision': 0, 'values': []}).encode()
        with pytest.raises(HTTPError) as denied:
            urlopen(Request(url, data=body, headers={'Content-Type': 'application/json'}), timeout=2)
        assert denied.value.code == 403
        with urlopen(Request(url, headers=headers), timeout=2) as response:
            assert json.load(response) == {'config': None}
        with urlopen(Request(url, data=body, headers=headers), timeout=2) as response:
            assert json.load(response) == {'ok': True}
        assert calls == [{'revision': 0, 'values': []}]
    finally:
        broker.close()


def test_embedded_rc_adapter_requires_reviewed_target_and_posts_revision():
    code = reviewed_views._MAPSTER_HOST_ONLY.split('if rc_url:', 1)[1].split('if select_url:', 1)[0]
    from textwrap import dedent

    class RcError(ValueError):
        def __init__(self, code, message):
            self.code = code
            super().__init__(message)

    class Reply:
        def __enter__(self): return self
        def __exit__(self, *_args): pass
        def read(self, _limit): return json.dumps({'config': [1, 8]}).encode()

    requests = []
    client = SimpleNamespace(open=lambda request, timeout: (requests.append(request), Reply())[1])
    server = SimpleNamespace(GET_HANDLERS={}, POST_HANDLERS={})
    rcact = SimpleNamespace(RcActionError=RcError, ZoomBinding=SimpleNamespace(
        from_dict=lambda value: SimpleNamespace(source=value['source'], enabled=value['enabled'])))
    service = SimpleNamespace(rcact=rcact, RC_ZOOM=SimpleNamespace(),
        rc_zoom_state=lambda: {'target': ['placeholder', 7],
                               'bridge_result': {'reply': {'config': [1, 8]}}})
    fields = {f'field_{i}': 0 for i in range(2, 37)}
    ns = {'receiver_bound': lambda: True, 'token_hex': lambda _: 'bound-token',
          'map_service': service, 'AIRCRAFT': {'aircraft_crsf'}, 'encode': lambda _: dict(fields),
          'status_client': client, 'rc_url': 'http://127.0.0.1:1/rc', 'status_token': 'secret',
          'Request': Request, 'json': json, 'widget_server': server}
    exec(dedent(code), ns)
    apply = server.POST_HANDLERS['/api/rc-zoom']
    body = {'action': 'apply', 'binding': {'source': 'aircraft_crsf', 'enabled': True},
            'expected_target': ['wrong-token', 7]}
    with pytest.raises(RcError, match='selected receiver'):
        apply(body)
    assert requests == []
    body['expected_target'] = ['bound-token', 7]
    assert apply(body)['target'] == ['bound-token', 8]
    sent = json.loads(requests[0].data)
    assert sent['revision'] == 7 and sent['values'][0] == 1 and len(sent['values']) == 35
