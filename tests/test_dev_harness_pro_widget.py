from test_service_local_http import app


BOOT = '00000000-0000-0000-0000-000000000001'


def _body(action='install'):
    return {'widget_id': 'picker', 'release_id': 'pro-widgets-1.0.0', 'action': action,
            'confirm': True, 'expected_target': {'serial_number': '1234'},
            'expected_boot_id': BOOT}


def test_pro_widget_dispatch_is_bench_gated(monkeypatch):
    class Receiver:
        def widget_manager_session(self, *, reviewed_target):
            return None, {'boot_id': BOOT}

        def apply_pro_widget_action(self, **kwargs):
            raise AssertionError('deploy must not run while the feature is bench-gated')

    monkeypatch.setattr(app, '_receiver_service', lambda: Receiver())
    # The release validates and reaches the gate, which refuses: FEATURE_BLOCKED,
    # never a simulated success and never the apply path.
    assert app.netrunner_widget_action(_body('install')) == {'ok': False, 'error': 'FEATURE_BLOCKED'}
    assert app.netrunner_widget_action(_body('unload')) == {'ok': False, 'error': 'FEATURE_BLOCKED'}


def test_pro_widget_rejects_an_action_outside_its_table():
    # 'show'/'hide' are not Pro actions; refused at validation before any device work.
    assert app.netrunner_widget_action(_body('show')) == {'ok': False, 'error': 'WIDGET_REQUEST_INVALID'}
