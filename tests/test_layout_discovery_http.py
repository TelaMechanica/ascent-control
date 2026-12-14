from test_service_local_http import app, server, request, TOKEN


def test_discovery_requires_host_and_rejects_query_before_read(server, monkeypatch):
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', True)
    calls = []
    monkeypatch.setattr(app, 'widget_layout_discovery', lambda: calls.append(True) or {'ok': True, 'widgets': []})
    assert request(server, 'GET', '/api/widgets/layout/discovery')[0] == 403
    assert request(server, 'GET', '/api/widgets/layout/discovery?target=other', token=TOKEN)[0] == 400
    assert calls == []
    assert request(server, 'GET', '/api/widgets/layout/discovery', token=TOKEN) == (200, {'ok': True, 'widgets': []})
    assert calls == [True]


def test_discovery_is_unavailable_without_service_mode(server, monkeypatch):
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', False)
    monkeypatch.setattr(app, 'widget_layout_discovery', lambda: (_ for _ in ()).throw(AssertionError('must not read')))
    assert request(server, 'GET', '/api/widgets/layout/discovery', token=TOKEN)[0] == 404
