from test_service_local_http import app
import experimental


BOOT = '00000000-0000-0000-0000-000000000001'


def _body(action='install'):
    return {'widget_id': 'picker', 'release_id': 'pro-widgets-1.0.0', 'action': action,
            'confirm': True, 'expected_target': {'serial_number': '1234'},
            'expected_boot_id': BOOT}


class _Receiver:
    def __init__(self, calls):
        self._calls = calls

    def widget_manager_session(self, *, reviewed_target):
        return None, {'boot_id': BOOT}

    def apply_pro_widget_action(self, **kwargs):
        self._calls.append(kwargs)
        return {'request_outcome': 'installed'}


def test_pro_widget_dispatch_requires_risk_acknowledgement(monkeypatch):
    experimental.withdraw({'feature': 'pro_widget_deploy'})
    calls = []

    class Deny(_Receiver):
        def apply_pro_widget_action(self, **kwargs):
            raise AssertionError('deploy must not run until the risk is acknowledged')

    monkeypatch.setattr(app, '_receiver_service', lambda: Deny(calls))
    assert app.netrunner_widget_action(_body('install')) == {'ok': False, 'error': 'RISK_NOT_ACKNOWLEDGED'}
    assert app.netrunner_widget_action(_body('unload')) == {'ok': False, 'error': 'RISK_NOT_ACKNOWLEDGED'}


def test_pro_widget_dispatch_runs_after_acknowledgement(monkeypatch):
    experimental.acknowledge({'feature': 'pro_widget_deploy', 'accept': True})
    try:
        calls = []
        monkeypatch.setattr(app, '_receiver_service', lambda: _Receiver(calls))
        out = app.netrunner_widget_action(_body('install'))
        assert out == {'ok': True, 'widget_id': 'picker', 'action': 'install',
                       'request_outcome': 'installed'}
        assert calls and calls[0]['action'] == 'install'
    finally:
        experimental.withdraw({'feature': 'pro_widget_deploy'})


def test_pro_widget_rejects_an_action_outside_its_table():
    # 'show'/'hide' are not Pro actions; refused at validation before any device work.
    assert app.netrunner_widget_action(_body('show')) == {'ok': False, 'error': 'WIDGET_REQUEST_INVALID'}
