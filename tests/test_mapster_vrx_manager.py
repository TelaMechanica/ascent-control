"""First-generation Widget Manager routing. No network or hardware."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ascent_core import mapster_shared, mapster_status as ms, tracker_bench
from ascent_core.receiver_ssh import ReadinessSsh
from ascent_core.service_access import AccessDenied
from ascent_core.service_receiver import ReceiverService
import runtime.dev_harness as app


BOOT = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
TARGET = dict(device_name='Ascent_VRX', hardware='FPV-Ascent-Gnd-485-V1.1-1.0',
              firmware='19.2.14', serial_number='fixture', device_id='fixture')
SESSION = dict(boot_id=BOOT, receiver_id='fixture')


@pytest.mark.parametrize('state,action,expected', [
    ('stock_absent', 'install', 'absent'), ('stock_unloaded', 'install', 'absent'),
    ('stock_staged', 'install', 'runtime_unavailable'), ('stock_loaded', 'unload', 'running'),
    ('unloaded', 'install', 'absent'), ('loaded', 'unload', 'running'),
    ('legacy_stopped', None, 'unknown'), ('absent', None, 'unknown'),
])
def test_first_generation_manager(monkeypatch, tmp_path, state, action, expected):
    binding = SimpleNamespace(selection_epoch=4)
    svc = Mock()
    svc.widget_manager_session.return_value = binding, SESSION
    svc.netrunner_widget_status.return_value = dict(receiver=TARGET)
    svc.picker_classic_inventory.return_value = None
    svc.mapster_classic_inventory.return_value = dict(
        ok=True, state=state, runtime_active=True, stock_kit_verified=True)
    svc.mapster_renderer_status.return_value = dict(connected=True, engine_publishing=True)
    monkeypatch.setattr(app, '_receiver_service', lambda: svc)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: tmp_path)
    monkeypatch.setattr(ms, 'mapster_classic_packages_available', lambda *a, **kw: True)
    report = app.netrunner_widget_status()
    row = report['lifecycle']['widgets']['mapster']
    assert row['receiver_state'] == expected
    offers = [v for v in row['operations'].values() if v['available']]
    if not action:
        assert offers == []
        return
    stock = state.startswith('stock_')
    release = 'mapster-classic-stock-1.2.5' if stock else 'mapster-classic-1.2.5'
    assert len(offers) == 1 and offers[0]['offers'][0]['release_id'] == release
    body = dict(widget_id='mapster', release_id=release, action=action, confirm=True,
                expected_selection_epoch=4, expected_boot_id=BOOT, expected_target=TARGET)
    svc.mapster_classic_inventory.reset_mock()
    for invalid in [dict(expected_selection_epoch=2), dict(expected_boot_id='0' * 8 + BOOT[8:]),
                    dict(action='update'), dict(release_id=release + '-unknown')]:
        assert app.netrunner_widget_action({**body, **invalid})['ok'] is False
    svc.mapster_classic_inventory.assert_not_called()
    svc.mapster_classic_inventory.return_value = dict(ok=True, reboot_required=stock)
    assert app.netrunner_widget_action(body) == dict(ok=True, widget_id='mapster', action=action,
                                                     reboot_required=stock)
    svc.mapster_classic_inventory.assert_called_once_with(
        reviewed_target=(binding, TARGET), boot_id=BOOT, library=tmp_path, action=action, stock=stock)
    svc.mapster_max_operation.assert_not_called()


@pytest.mark.parametrize('stock', [False, True])
def test_missing_recovery_assets_hide_unload_but_keep_status(monkeypatch, tmp_path, stock):
    svc = Mock()
    svc.mapster_classic_inventory.return_value = dict(
        ok=True, state='stock_loaded' if stock else 'loaded', runtime_active=True)
    svc.mapster_renderer_status.return_value = dict(connected=True, engine_publishing=False)
    observed = ms.classic_manager_status(svc, (None, TARGET), BOOT, tmp_path)
    row = tracker_bench.receiver_lifecycle(
        dict(receiver=TARGET, receiver_session=SESSION, mapster_inventory=observed), [])['widgets']['mapster']
    assert row['receiver_state'] == 'runtime_unavailable'
    assert not any(v['available'] for v in row['operations'].values())


@pytest.mark.parametrize('step', ['inventory', 'fallback', 'unload'])
def test_selected_generation_and_boot_guard_each_worker_step(monkeypatch, tmp_path, step):
    target = SimpleNamespace(binding=SimpleNamespace(receiver_identity='fixture', selection_epoch=7),
                             host='fixture', source_ip='fixture',
                             **{k: v for k, v in TARGET.items() if k != 'device_id'})
    transport = Mock()
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=transport, enabled=lambda: True)
    service.enrolled = lambda *a, **kw: nullcontext(Mock())
    monkeypatch.setattr(tracker_bench, 'verified_support_files', lambda *_: {ms.CLASSIC_STATUS_ARCHIVE: b'fixture'})
    monkeypatch.setattr(ms, 'run_mapster_classic_inventory', lambda data, execute: execute('fixture', 10))
    probe = dict(reviewed_target=service.capture_mapster_view(), library=tmp_path)
    with pytest.raises(AccessDenied, match='BOOT_UNVERIFIED'):
        service.mapster_classic_inventory(**probe, boot_id=BOOT+';')
    transport._run_reviewed_widget_command.assert_not_called()
    commands = [mapster_shared.inventory_command(BOOT)]
    responses = []
    if step == 'fallback':
        responses.append(dict(rc=3))
        commands.append(ms.classic_boot_guard(BOOT) + 'fixture')
    elif step == 'unload':
        probe.update(action='unload', stock=True)
        responses.append(dict(rc=0, stdout='MAPSTER_SHARED_RUNNING\n'))
        commands.append(mapster_shared.action_command(BOOT, 'unload'))
    run = transport._run_reviewed_widget_command
    run.side_effect = [*responses, dict(rc=87)]
    with pytest.raises(AccessDenied, match='BOOT_CHANGED'):
        service.mapster_classic_inventory(**probe, boot_id=BOOT)
    assert [call.args[1] for call in run.call_args_list] == commands
    assert all(ms.classic_boot_guard(BOOT) in command for command in commands)
    run.reset_mock()
    target.binding = SimpleNamespace(receiver_identity='fixture', selection_epoch=9)
    with pytest.raises(AccessDenied, match='BINDING_CHANGED'):
        service.mapster_classic_inventory(**probe, boot_id=BOOT)
    run.assert_not_called()


def test_unreviewed_transfers_never_open_a_channel():
    ssh = ReadinessSsh(channel=None, capture=lambda *a: pytest.fail())
    ssh._authenticated_args = lambda *a, **kw: pytest.fail()
    for program in (ms._CLASSIC_STOCK_INSTALL_PROGRAM, ms._CLASSIC_STOCK_RELOAD_PROGRAM,
                    ms._CLASSIC_STOCK_DETACH_PROGRAM):
        with pytest.raises(AccessDenied, match='TRANSFER_UNVERIFIED'):
            ssh._stage_stock_classic_mapster(None, program, b'wrong', 'fixture', 35, boot_id=BOOT)
    with pytest.raises(AccessDenied, match='TRANSFER_UNVERIFIED'):
        ssh._restore_reviewed_classic_mapster(None, b'wrong', 'fixture', 35, boot_id=BOOT)


def test_active_industrial_engine_visible_without_unload_authority(tmp_path):
    files = {**ms._CLASSIC_SHARED_FILES, **ms._CLASSIC_COMPONENTS,
             'native-start.sh': 'd8be723e98867b1bfbdde09817ca44de7b2fa577add6070634d5059cc3a2fde8'}
    raw = dict(ok=True, files=files, unload_marker=False, engine_running=True)
    svc = Mock()
    svc.mapster_classic_inventory.return_value = ms.classify_classic_inventory(raw)
    status = ms.classic_manager_status(svc, TARGET, BOOT, tmp_path)
    assert status['legacy'] and status['engine_running']
    report = dict(receiver=TARGET, receiver_session=SESSION, mapster_inventory=status)
    row = tracker_bench.receiver_lifecycle(report, [])['widgets']['mapster']
    assert row['receiver_state'] == 'running' and row['legacy']
    assert row['receiver_payload_version'] is None
    assert not any(op['available'] for op in row['operations'].values())
    for invalid in (dict(unload_marker=True), dict(files={**files, 'ascent_map_engine': None})):
        assert not ms.classify_classic_inventory({**raw, **invalid})['ok']
