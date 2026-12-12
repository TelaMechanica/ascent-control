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


@pytest.mark.parametrize('status', ['matched', 'unqualified_firmware'])
@pytest.mark.parametrize('algorithm', ['ecdsa', 'ed25519'])
def test_service_algorithm_round_trips_without_offering_an_operation(status, algorithm):
    profile = {'status': status, **MODEL, 'service_client_key_type': algorithm}
    reply = dict(observation(), receiver_profile=profile)
    VALIDATOR.validate(reply)
    assert REFERENCE['receiver_profile'](reply, **CONTEXT) == profile
    assert REFERENCE['scan_control'](reply, **CONTEXT) == (False, 'fixture_unavailable')


@pytest.mark.parametrize('value', [None, {}, 'future-algorithm'])
def test_widget_ignores_an_unrecognized_algorithm_and_preserves_model(value):
    profile = {'status': 'matched', **MODEL}
    reply = dict(observation(), receiver_profile=dict(profile, service_client_key_type=value))
    assert not VALIDATOR.is_valid(reply)
    assert REFERENCE['receiver_profile'](reply, **CONTEXT) == profile


@pytest.mark.parametrize('status', ['unknown', 'ambiguous'])
def test_unresolved_profile_cannot_recommend_a_client_key_type(status):
    reply = dict(observation(), receiver_profile={'status': status, 'service_client_key_type': 'ecdsa'})
    assert not VALIDATOR.is_valid(reply)
    assert REFERENCE['receiver_profile'](reply, **CONTEXT) == {'status': status}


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


FACT = {'kind': 'fixture.future_kind', 'value': 'fixture-value',
        'basis': 'recorded', 'evidence': 'opaque-evidence-reference'}


def hardware_observation(*, available=False, status='matched'):
    reply = observation(available)
    reply['receiver_profile'] = {'status': status, **MODEL}
    reply['receiver_hardware'] = {
        'schema': REFERENCE['HARDWARE_SCHEMA'], 'definition_id': MODEL['definition_id'],
        'definition_revision': MODEL['definition_revision'],
        'facts': [dict(FACT, firmware='fixture-firmware', board='fixture-board', role='fixture-role')],
    }
    return reply


@pytest.mark.parametrize('status', ['matched', 'unqualified_firmware'])
def test_scoped_inventory_keeps_future_kinds_and_leaves_operation_independent(status):
    reply = hardware_observation(status=status)
    VALIDATOR.validate(reply)
    assert REFERENCE['receiver_hardware'](reply, **CONTEXT) == reply['receiver_hardware']
    assert REFERENCE['scan_control'](reply, **CONTEXT) == (False, 'fixture_unavailable')
    reply['receiver_hardware']['facts'] = []
    VALIDATOR.validate(reply)
    assert REFERENCE['receiver_hardware'](reply, **CONTEXT)['facts'] == []


@pytest.mark.parametrize('profile', [None, {'status': 'ambiguous'}, {'status': 'unknown'}])
def test_hardware_needs_an_identified_profile(profile):
    reply = hardware_observation(available=True)
    if profile is None:
        del reply['receiver_profile']
    else:
        reply['receiver_profile'] = profile
    assert not VALIDATOR.is_valid(reply)
    assert REFERENCE['receiver_hardware'](reply, **CONTEXT) is None
    assert REFERENCE['scan_control'](reply, **CONTEXT) == (True, None)


@pytest.mark.parametrize('change', [
    {'schema': 'future-document'}, {'facts': None}, {'facts': [None]},
    {'facts': [{'kind': 'fixture.future_kind'}]}, {'facts': [{**FACT, 'basis': ''}]},
    {'facts': [{**FACT, 'board': 1}]}, {'facts': [{**FACT, 'role': ''}]},
    {'facts': [{**FACT, 'firmware': None}]},
])
def test_invalid_hardware_record_leaves_available_operation_intact(change):
    reply = hardware_observation(available=True)
    reply['receiver_hardware'].update(change)
    assert not VALIDATOR.is_valid(reply)
    assert REFERENCE['receiver_hardware'](reply, **CONTEXT) is None
    assert REFERENCE['scan_control'](reply, **CONTEXT) == (True, None)


@pytest.mark.parametrize('field', ['definition_id', 'definition_revision'])
def test_hardware_requires_exact_agreement_with_opaque_profile_tokens(field):
    reply = hardware_observation()
    reply['receiver_hardware'][field] += '-different'
    assert REFERENCE['receiver_hardware'](reply, **CONTEXT) is None


@pytest.mark.parametrize('change', [
    {'current_generation': 2}, {'receiver': 'different'}, {'boot': 'next-boot'},
])
def test_reference_discards_hardware_on_late_reply_receiver_swap_or_reboot(change):
    reply = hardware_observation()
    assert REFERENCE['receiver_hardware'](reply, **{**CONTEXT, **change}) is None


def test_older_hosts_can_omit_inventory_and_unbound_hosts_must_withhold_it():
    reply = hardware_observation(available=True)
    legacy = dict(reply)
    del legacy['receiver_hardware']
    VALIDATOR.validate(legacy)
    assert REFERENCE['receiver_hardware'](legacy, **CONTEXT) is None
    assert REFERENCE['scan_control'](legacy, **CONTEXT) == (True, None)
    reply['receiver_session']['boot_id'] = None
    reply['operations'] = {}
    assert not VALIDATOR.is_valid(reply)
    assert REFERENCE['receiver_hardware'](reply, **CONTEXT) is None
