"""Host-only compatibility checks for the widget's optional receiver profile."""
import json
from pathlib import Path
import runpy

from jsonschema import Draft202012Validator
import pytest

SDK_DIR = Path(__file__).resolve().parents[1] / 'docs/sdk'
SCHEMA = json.loads((SDK_DIR / 'runtime-capabilities.schema.json').read_text())
VALIDATOR = Draft202012Validator(SCHEMA)
REFERENCE = runpy.run_path(str(SDK_DIR / 'runtime_reference.py'))
CONTEXT = dict(request_generation=1, current_generation=1, receiver='fixture-unit', boot='fixture-boot')
MODEL = dict(family='future-family', definition_id='opaque-token', definition_revision='future-revision')


def observation(available=False):
    return {
        'schema': REFERENCE['SCHEMA'],
        'receiver_session': {'receiver_id': CONTEXT['receiver'], 'boot_id': CONTEXT['boot'],
                             'observed_at_unix_ms': 0},
        'operations': {REFERENCE['OPERATION']: {'available': available,
                                               'reason': None if available else 'fixture_unavailable'}},
    }


def test_legacy_host_and_widget_use_the_same_operation_contract():
    Draft202012Validator.check_schema(SCHEMA)
    for available in (False, True):
        legacy = observation(available)
        current = dict(legacy, receiver_profile={'status': 'unqualified_firmware', **MODEL})
        VALIDATOR.validate(legacy)
        VALIDATOR.validate(current)
        assert REFERENCE['receiver_profile'](legacy, **CONTEXT) is None
        expected = (available, None if available else 'fixture_unavailable')
        for reply in (legacy, current):
            assert REFERENCE['scan_control'](reply, **CONTEXT) == expected


@pytest.mark.parametrize('profile', [
    {'status': 'matched', **MODEL},
    {'status': 'matched', 'variant': 'future-variant', **MODEL},
    {'status': 'unqualified_firmware', 'variant': None, **MODEL},
    {'status': 'unknown'}, {'status': 'ambiguous'},
])
def test_profile_consumers_accept_opaque_ids_and_distinguish_resolution_outcomes(profile):
    reply = dict(observation(), receiver_profile=profile)
    VALIDATOR.validate(reply)
    assert REFERENCE['receiver_profile'](reply, **CONTEXT) == profile


@pytest.mark.parametrize('profile', [
    None,
    {'status': 'matched', 'family': 'fixture', 'definition_id': 'unversioned'},
    {'status': 'matched', 'variant': '', **MODEL},
    {'status': 'unqualified_firmware', **MODEL, 'definition_revision': ''},
    {'status': 'unknown', 'definition_id': 'stale-id'},
    {'status': 'ambiguous', 'family': 'conflicting-family'},
    {'status': 'matched', 'capabilities': ['invented'], **MODEL},
])
def test_producer_schema_rejects_incomplete_and_misleading_claims(profile):
    assert not VALIDATOR.is_valid(dict(observation(), receiver_profile=profile))


def test_new_widget_ignores_unreadable_or_future_profile_fields():
    reply = observation(True)
    for invalid in ({'status': 'future-outcome'}, {'status': 'matched', 'family': 'fixture'},
                    {'status': 'matched', 'variant': {}, **MODEL}):
        reply['receiver_profile'] = invalid
        assert REFERENCE['receiver_profile'](reply, **CONTEXT) is None
        assert REFERENCE['scan_control'](reply, **CONTEXT) == (True, None)
    reply['receiver_profile'] = {'status': 'matched', **MODEL, 'future-detail': 'extra'}
    assert REFERENCE['receiver_profile'](reply, **CONTEXT) == {'status': 'matched', **MODEL}


@pytest.mark.parametrize('session', [None, {'receiver_id': CONTEXT['receiver'], 'boot_id': None,
                                           'observed_at_unix_ms': 0}])
def test_unverified_session_omits_profile_and_suppresses_stale_model(session):
    reply = dict(observation(), receiver_session=session)
    VALIDATOR.validate(reply)
    reply['receiver_profile'] = {'status': 'matched', **MODEL}
    assert not VALIDATOR.is_valid(reply)
    assert REFERENCE['receiver_profile'](reply, **CONTEXT) is None
    assert REFERENCE['scan_control'](reply, **CONTEXT) == (False, 'receiver_session_unverified')


@pytest.mark.parametrize(('change', 'reason'), [
    ({'current_generation': 2}, 'selection_changed'),
    ({'receiver': 'other-unit'}, 'receiver_session_changed'),
    ({'boot': 'next-boot'}, 'receiver_session_changed'),
])
def test_widget_discards_profile_with_its_operation_on_stale_reply(change, reason):
    reply = dict(observation(True), receiver_profile={'status': 'matched', **MODEL})
    context = {**CONTEXT, **change}
    assert REFERENCE['receiver_profile'](reply, **context) is None
    assert REFERENCE['scan_control'](reply, **context) == (False, reason)
