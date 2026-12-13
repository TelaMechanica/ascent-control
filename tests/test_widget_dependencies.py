import pytest

from ascent_core.widget_sdk import PackageInvalid, plan_dependencies


A, B = 'a' * 64, 'b' * 64


def actions(plan):
    return {change['component']: change['action'] for change in plan['changes']}


def test_load_preserves_system_ownership_and_adds_missing_files():
    required = {'system': A, 'private': B}
    plan = plan_dependencies({}, {'system': A}, {}, 'picker', required)
    assert actions(plan) == {'system': 'reuse', 'private': 'install'}
    assert actions(plan_dependencies({'picker': required}, required, {'private': B},
                                     'picker', None)) == {'system': 'retain', 'private': 'remove'}


def test_upgrade_replaces_private_files_and_preserves_other_widget():
    observed = {'common': A, 'private': A, 'old': B}
    owners = {'tracker': observed, 'mapster': {'common': A}}
    plan = plan_dependencies(owners, observed, observed, 'tracker', {'private': B, 'new': B})
    assert actions(plan) == {'common': 'retain', 'private': 'update', 'new': 'install', 'old': 'remove'}
    assert observed['private'] == A
    with pytest.raises(PackageInvalid, match='mapster'):
        plan_dependencies(owners, observed, observed, 'tracker', {'common': B})


def test_only_last_owner_removes_shared_component():
    files = {'shared': B}
    owners = {'tracker': files, 'mapster': files}
    assert actions(plan_dependencies(owners, files, files, 'tracker', None)) == {'shared': 'retain'}
    del owners['tracker']
    assert actions(plan_dependencies(owners, files, files, 'mapster', None)) == {'shared': 'remove'}


@pytest.mark.parametrize('observed,managed,requested', [
    ({'lib': B}, {'lib': A}, None),
    ({'lib': A}, {'lib': B}, None),
    ({'lib': A}, {}, {'lib': B}),
    ({'lib': A}, {}, {'../lib': A}),
    ({'lib': A}, {}, {'lib': 'invalid'}),
    (None, {}, None),
])
def test_refuse_drift_unowned_replacement_and_invalid_metadata(observed, managed, requested):
    with pytest.raises(PackageInvalid):
        plan_dependencies({'picker': {'lib': A}}, observed, managed, 'picker', requested)


@pytest.mark.parametrize('rollback', [False, True])
def test_interrupted_upgrade_reconciles_every_partial_inventory(rollback):
    from ascent_core.widget_sdk import recover_dependencies

    old = {'old': A, 'replace': A, 'shared': B, 'system': A}
    requested = {'new': B, 'replace': B, 'system': A}
    owners = {'picker': old, 'tracker': {'shared': B}}
    managed = {k: v for k, v in old.items() if k != 'system'}
    final = {**requested, 'shared': B}
    for mask in range(8):
        sample = old.copy()
        if mask & 1:
            del sample['old']
        if mask & 2:
            sample['replace'] = B
        if mask & 4:
            sample['new'] = B

        def recover():
            return recover_dependencies(owners, old, managed, 'picker', requested, sample, rollback=rollback)

        result = recover()
        if result['changes']:
            assert result['ownership'] is None
        for step in result['changes']:
            key = step['component']
            assert key not in ('system', 'shared') and sample.get(key) == step['before']
            if step['action'] == 'remove':
                del sample[key]
            else:
                sample[key] = step['after']
        assert sample == (old if rollback else final)
        confirmed = recover()
        assert confirmed['changes'] == []
        assert confirmed['ownership']['installed'] == (owners if rollback else {**owners, 'picker': requested})
        assert confirmed['ownership']['managed'] == {k: v for k, v in sample.items() if k != 'system'}
        assert owners['picker'] == old and managed['replace'] == A


@pytest.mark.parametrize('corrupt', [{'private': 'c' * 64}, {'sibling': A}, {'new': None}])
def test_recovery_rejects_unexpected_state_even_on_rollback(corrupt):
    from ascent_core.widget_sdk import recover_dependencies

    owners = {'tracker': {'private': A}, 'netrunner': {'sibling': B}}
    previous = {'private': A, 'sibling': B}
    for rollback in (True, False):
        with pytest.raises(PackageInvalid, match='Recheck'):
            recover_dependencies(owners, previous, previous, 'tracker', {'private': B, 'new': A},
                                 {**previous, **corrupt}, rollback=rollback)


def test_recovery_load_then_unload_releases_only_managed_dependencies():
    from ascent_core.widget_sdk import recover_dependencies

    system = {'system': A}
    loaded = dict(system, shared=B)
    first = recover_dependencies({}, system, {}, 'mapster', loaded, loaded)['ownership']
    assert first['managed'] == {'shared': B}
    last = recover_dependencies(first['installed'], loaded, first['managed'], 'mapster', None, system)
    assert last == {'changes': [], 'ownership': {'installed': {}, 'managed': {}}}
