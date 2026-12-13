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
