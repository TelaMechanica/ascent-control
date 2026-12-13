from test_service_local_http import app, server, request, TOKEN


def test_map_status_requires_host_and_rejects_query_before_read(server, monkeypatch):
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', True)
    calls = []
    monkeypatch.setattr(app, 'widget_layout_map_status', lambda: calls.append(True) or {'ok': True, 'widgets': []})
    assert request(server, 'GET', '/api/widgets/layout/map-status')[0] == 403
    assert request(server, 'GET', '/api/widgets/layout/map-status?target=other', token=TOKEN)[0] == 400
    assert calls == []
    assert request(server, 'GET', '/api/widgets/layout/map-status', token=TOKEN) == (200, {'ok': True, 'widgets': []})
    assert calls == [True]


def test_map_status_is_unavailable_without_service_mode(server, monkeypatch):
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', False)
    monkeypatch.setattr(app, 'widget_layout_map_status', lambda: (_ for _ in ()).throw(AssertionError('must not read')))
    assert request(server, 'GET', '/api/widgets/layout/map-status', token=TOKEN)[0] == 404
