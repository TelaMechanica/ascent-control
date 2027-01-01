"""Synthetic manager requests and recovery sequencing. No receiver access."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from test_service_local_http import app, server, request, TOKEN
from ascent_core import max_recovery as flow
from ascent_core.service_access import AccessDenied

BOOT = '12345678-1234-1234-1234-123456789abc'
TARGET = {'device_name': 'Ascent_VRX_Max_WF', 'serial_number': 'synthetic',
          'hardware': 'fixture', 'firmware': 'Ascent_VRX_Max_19_2_14'}
BODY = dict(action='retire', expected_state='original', confirm=True, expected_target=TARGET,
            expected_boot_id=BOOT, expected_selection_epoch=17)
ROUTE = '/api/widgets/manager/repair'


@pytest.fixture
def bound(monkeypatch, tmp_path):
    svc = Mock()
    binding = SimpleNamespace(selection_epoch=17)
    svc.widget_manager_session.return_value = (binding, {'boot_id':BOOT})
    svc.legacy_max_inventory.return_value = dict(state='legacy')
    monkeypatch.setattr(app, '_receiver_service', lambda: svc)
    monkeypatch.setattr(app, 'APP_EDITION', app.EDITION_ACPLUS)
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', True)
    monkeypatch.setattr(app.local_settings, 'config_root', lambda:tmp_path)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda:tmp_path)
    return svc


def test_repair_requires_host_and_confirmed_request(server, bound, monkeypatch):
    apply = Mock(return_value=flow.summary('restart_required', True))
    monkeypatch.setattr(flow, 'apply', apply)
    def post(doc=BODY, token=TOKEN):
        return request(server, 'POST', ROUTE, body=doc, token=token)
    assert post(token=None)[0] == 403
    for change in [dict(confirm=False), dict(confirm=1), dict(path='fixture'),
                   dict(expected_selection_epoch=True), dict(expected_state='install'),
                   dict(expected_boot_id=''), dict(action='exec')]:
        assert post({**BODY, **change})[0] == 409
    assert not bound.widget_manager_session.called
    for change in [dict(expected_boot_id='a'*8 + BOOT[8:]),dict(expected_selection_epoch=20)]:
        assert post({**BODY, **change})[0] == 409
    assert not apply.called
    code, result = post()
    assert code == 200 and result['backup_verified'] and result['reboot_required']
    apply.assert_called_once()
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', False)
    assert post()[0] == 404


def test_busy_or_changed_session_does_not_confirm(bound, monkeypatch):
    apply = Mock(return_value=flow.summary('ready',True))
    monkeypatch.setattr(flow, 'apply', apply)
    monkeypatch.setitem(app.DEVICE_OPERATION_STATE, 'active', True)
    assert app.max_widget_repair(BODY)['error']=='DEVICE_BUSY'
    assert not apply.called
    monkeypatch.setitem(app.DEVICE_OPERATION_STATE, 'active', False)
    binding,session=bound.widget_manager_session.return_value
    bound.widget_manager_session.side_effect=[(binding, session),(binding,{'boot_id':'other'})]
    assert app.max_widget_repair(BODY)['error']=='WIDGET_BOOT_CHANGED'


@pytest.mark.parametrize('state,action,expected',[
    ('original','retire','disable'), ('ready','continue','quarantine'),
    ('partial','continue','quarantine'), ('quarantined','continue','commit'),
    ('ready','rollback','rollback'), ('restoring','rollback','rollback'),
    ('install','rollback',None), ('restart_required','continue',None)])
def test_flow_checks_backup_and_stage(bound, tmp_path, monkeypatch, state, action, expected):
    audit=[]
    evidence={'snapshot':{}, 'transaction_id':'a'*64}
    monkeypatch.setattr(flow,'_inspect',lambda *a:(flow.summary(state,state!='original'),
                                                    None if state=='original' else evidence))
    monkeypatch.setattr(flow,'_packages',lambda *a: audit.append('packages'))
    monkeypatch.setattr(flow,'_commands',lambda *a:nullcontext(None))
    def backup(*a,**kw):
        audit.append('save')
        return dict(verified=True,transaction_id='a'*64)
    def read(*a,**kw):
        audit.append('verify')
        return {}
    monkeypatch.setattr(flow.max_backup,'create_backup',backup)
    monkeypatch.setattr(flow.max_backup,'load_backup',read)
    def run(execute, **kw):
        assert kw['snapshot']=={} and kw['transaction_id']=='a'*64
        audit.append(kw['action'])
        return {'state':'restart_required'}
    monkeypatch.setattr(flow.max_repair,'run',run)
    bound.mapster_max_operation.return_value=dict(ok=True,platform_required=True)
    bound.picker_max_inventory.return_value=dict(state='Absent')
    def apply(reviewed):
        return flow.apply(bound,(object(),TARGET),BOOT,tmp_path,tmp_path,action,reviewed)
    with pytest.raises(AccessDenied):
        apply('blocked')
    assert not audit
    if expected is None:
        with pytest.raises(AccessDenied):
            apply(state)
        assert not audit
    else:
        apply(state)
        assert audit[-1]==expected
        if expected=='disable':
            assert audit==['packages','save','verify','disable']
        if expected=='commit':
            bound.picker_max_inventory.return_value={'state':'Unknown'}
            with pytest.raises(AccessDenied):
                apply(state)
            assert audit.count('commit')==1


def test_failed_backup_never_disables(bound, monkeypatch, tmp_path):
    monkeypatch.setattr(flow,'_inspect',lambda *a:(flow.summary('original'),None))
    monkeypatch.setattr(flow,'_packages',lambda *a:None)
    monkeypatch.setattr(flow.max_backup,'create_backup',lambda *a,**kw:dict(verified=False))
    run=Mock()
    monkeypatch.setattr(flow.max_repair,'run',run)
    with pytest.raises(AccessDenied,match='MAX_BACKUP_UNVERIFIED'):
        flow.apply(bound,(object(),TARGET),BOOT,tmp_path,tmp_path,'retire','original')
    assert not run.called


def test_one_touch_restart_and_resume(bound, tmp_path, monkeypatch):
    monkeypatch.setattr(flow, '_pending', None)
    state = 'restart_required'
    evidence = dict(transaction_id='a'*64, snapshot={})
    monkeypatch.setattr(flow, '_inspect', lambda *a: (flow.summary(state, True), evidence))
    monkeypatch.setattr(flow, '_packages', lambda *a: None)
    execute = Mock(return_value=dict(rc=0, stdout='REBOOTING\n'))
    monkeypatch.setattr(flow, '_commands', lambda *a: nullcontext(execute))
    assert not flow.status(bound, TARGET, BOOT, tmp_path, {}).get('automatic')
    body = dict(BODY, action='repair', expected_state=state)
    assert app.max_widget_repair(body)['automatic']
    bound.widget_manager_session.assert_called_once()
    assert not app.max_widget_repair(body)['ok']
    execute.assert_called_once_with(flow._RESTART, 15)
    state = 'ready'
    fresh = 'a' + BOOT[1:]
    assert not flow.status(bound, TARGET, BOOT, tmp_path, {})['automatic']
    evidence['transaction_id'] = 'b'*64
    assert not flow.status(bound, TARGET, fresh, tmp_path, {}).get('automatic')
    evidence['transaction_id'] = 'a'*64
    assert flow.status(bound, TARGET, fresh, tmp_path, {})['automatic']
    bound.picker_max_inventory.return_value = dict(state='Absent')
    bound.mapster_max_operation.return_value = dict(ok=True, platform_required=True)
    def run(execute, action, **kwargs):
        nonlocal state
        state = {'quarantine':'quarantined', 'commit':'install'}[action]
        return dict(state=state)
    monkeypatch.setattr(flow.max_repair, 'run', run)
    assert flow.apply(bound, (object(), TARGET), fresh, tmp_path, tmp_path, 'repair', state)['state'] == 'install'
    assert flow._pending is None


def test_committed_repair_returns_normal_controls(bound, tmp_path, monkeypatch):
    monkeypatch.setattr(flow, '_commands', lambda *a: nullcontext(None))
    monkeypatch.setattr(flow.max_repair, 'journal_state', lambda execute: 'install')
    backup = Mock()
    monkeypatch.setattr(flow.max_backup, 'backup_status', backup)
    assert flow.status(bound, TARGET, BOOT, tmp_path, {}) is None
    backup.assert_not_called()
