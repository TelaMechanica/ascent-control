"""First-generation Widget Manager routing. No network or hardware."""
import hashlib
import subprocess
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
        commands.append(ms.classic_boot_guard(BOOT) + mapster_shared.shared_pair().probe())
        responses.append(dict(rc=0, stdout='release absent\n'))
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


@pytest.mark.parametrize('state', ['legacy_stopped', 'migrated_stopped'])
def test_industrial_transition_requires_positive_readiness(state, tmp_path):
    service = Mock()
    for ready in (False, True):
        service.mapster_classic_inventory.return_value = dict(
            ok=True, state=state, runtime_active=False, industrial_ready=ready)
        inventory = ms.classic_manager_status(service, TARGET, BOOT, tmp_path)
        report = dict(receiver=TARGET, receiver_session=SESSION, mapster_inventory=inventory)
        row = tracker_bench.receiver_lifecycle(report, [])['widgets']['mapster']
        assert row['receiver_payload_version'] is None
        assert not row['operations']['unload']['available']
        assert row['operations']['load']['available'] is ready
        if ready:
            assert row['receiver_state'] == 'runtime_unavailable'
            assert row['operations']['load']['offers'] == [
                dict(release_id=ms.INDUSTRIAL_START, receiver_payload_version='1.2.6')]
    assert not tracker_bench.manager_release_supported('mapster', 'unload', ms.INDUSTRIAL_START)


def test_migration_verifies_before_write_and_stops_on_lost_reply(monkeypatch):
    stage = Mock(return_value=dict(rc=255, stdout=''))
    run = Mock()
    monkeypatch.setattr(ms, 'run_receiver_program', run)
    with pytest.raises(AccessDenied, match='PACKAGE_REQUIRED'):
        ms.run_industrial_start({}, run, stage)
    run.assert_not_called()
    from hashlib import sha256
    archives = {name: name.encode() for name in ms.INDUSTRIAL_ARCHIVES}
    monkeypatch.setattr(ms, 'INDUSTRIAL_ARCHIVES', {k: sha256(v).hexdigest() for k, v in archives.items()})
    archives[ms.CLASSIC_STATUS_ARCHIVE] = b'inventory'
    monkeypatch.setattr(ms, 'verify_release_payload', lambda *a, **kw: {k: b'' for k in ms._MIGRATION_FILES})
    monkeypatch.setattr(ms, '_MIGRATION_TRANSFER', sha256(ms._receiver_transfer(
        {k: b'' for k in ms._MIGRATION_FILES})).hexdigest())
    def execute(command, timeout):
        if command == ms.industrial_pair().probe():
            return dict(rc=0, stdout='release absent\n')
        assert command == ms.INDUSTRIAL_READY
        return dict(rc=0, stdout='MAPSTER_INDUSTRIAL_STOPPED\n')

    state = 'legacy_running'

    def worker(archive, program, dispatch):
        if program == ms._CLASSIC_STATUS_PROGRAM:
            return dict(ok=True, state=state)
        assert program == ms._MIGRATE_PROGRAM
        return dispatch('switch', 35)

    monkeypatch.setattr(ms, 'run_mapster_classic_inventory', lambda a, e: dict(ok=True, state=state))
    monkeypatch.setattr(ms, 'run_receiver_program', worker)
    with pytest.raises(AccessDenied, match='OWNERSHIP_UNVERIFIED'):
        ms.run_industrial_start(archives, execute, stage)
    stage.assert_not_called()
    state = 'legacy_stopped'
    with pytest.raises(AccessDenied, match='MIGRATION_UNCONFIRMED'):
        ms.run_industrial_start(archives, execute, stage)
    stage.assert_called_once()


def test_industrial_receipt_cannot_overwrite_or_hide_changed_files(tmp_path):
    import subprocess
    from hashlib import sha256
    from dataclasses import replace
    parent = tmp_path / 'ascent'
    root = parent / 'native-widgets-v1'
    root.mkdir(parents=True)
    engine = root / 'ascent_map_engine'
    engine.write_bytes(b'engine')
    pair = replace(ms.industrial_pair(), files={engine.name: sha256(engine.read_bytes()).hexdigest()})

    def run(script):
        return subprocess.run(['sh', '-c', script.replace('/usrdata/', str(tmp_path) + '/')],
                              capture_output=True, timeout=10)

    create = pair.commit(ms.INDUSTRIAL_ROOT, create_only=True)
    assert run(create).returncode == 0
    assert run(pair.verify(ms.INDUSTRIAL_ROOT)).returncode == 0
    assert run(create).returncode != 0
    engine.write_bytes(b'changed')
    assert run(pair.verify(ms.INDUSTRIAL_ROOT)).returncode != 0
    assert (parent / '.mapster-release-v1').read_text() == pair.document


def test_industrial_migration_transport_pins_every_input():
    ssh = ReadinessSsh(channel=None, capture=Mock())
    with pytest.raises(AccessDenied, match='TRANSFER_UNVERIFIED'):
        ssh._migrate_classic_mapster(None, b'unreviewed', 'switch', 35, boot_id=BOOT)
    ssh._capture.assert_not_called()


def test_legacy_running_requires_idle_proof_for_explicit_upgrade(tmp_path):
    service = Mock()
    for ready in (None, False, True):
        service.mapster_classic_inventory.return_value = dict(
            ok=True, state='legacy_running', runtime_active=True, industrial_upgrade_ready=ready)
        inventory = ms.classic_manager_status(service, TARGET, BOOT, tmp_path)
        report = dict(receiver=TARGET, receiver_session=SESSION, mapster_inventory=inventory)
        row = tracker_bench.receiver_lifecycle(report, [])['widgets']['mapster']
        assert row['legacy'] and row['receiver_payload_version'] is None
        assert not row['operations']['load']['available']
        assert not row['operations']['unload']['available']
        assert row['operations']['update']['available'] == (ready is True)


@pytest.mark.parametrize('change', ['', 'busy=1', 'faulted=1', 'lifecycle=0', 'loaded=0', 'result=busy',
                                    'busy=0 busy=0', 'busy=', 'bad'])
def test_industrial_picker_pause_fence(tmp_path, change):
    import subprocess
    # Exercise the actual parser without using any device or issuer credentials.
    reply = 'STATUS busy=0 faulted=0 lifecycle=1 loaded=1 result=status'
    if change:
        key = change.split('=')[0]
        reply = ' '.join(change if token.startswith(key + '=') else token for token in reply.split())
        if change == 'bad':
            reply += ' bad'
    client = tmp_path / 'ascent_picker_ipc_client'
    client.write_text('#!/bin/sh\nread cmd\necho "$cmd" >> calls\n'
                      'if [ "$cmd" = STATUS ]; then echo "' + reply + '"; else\n'
                      'echo "STATUS busy=0 faulted=0 lifecycle=1 loaded=0 result=quiesced"; fi\n')
    client.chmod(0o700)
    script = 'set -eu\n' + ms._INDUSTRIAL_STOP[ms._INDUSTRIAL_STOP.index('picker_check()'):].split('/bin/sh')[0]
    code = subprocess.run(['sh','-c',script], cwd=tmp_path).returncode
    assert (code == 0) == (change == '')
    assert (tmp_path / 'calls').read_text().splitlines() == (['STATUS'] if change else ['STATUS','QUIESCE'])


def test_shared_upgrade_pins_program_payload_and_never_replays(monkeypatch):
    from hashlib import sha256
    import subprocess
    data = b'z' * 235520
    monkeypatch.setattr(mapster_shared, 'HOST_TRANSFER', sha256(data).hexdigest())
    command = mapster_shared.upgrade_command(BOOT)
    subprocess.run(['sh', '-n'], input=command, text=True, check=True)
    assert mapster_shared.verified_upgrade(command, data)
    assert not mapster_shared.verified_upgrade(command+'\ntrue', data)
    assert not mapster_shared.verified_upgrade(command, data[:-1])
    assert command.index('tar -xf') < command.index('picker_check QUIESCE') < command.index('mv "$root" "$prior"')
    assert '/usrdata/record' not in command
    dispatch = Mock(return_value=dict(rc=255, stdout=''))
    with pytest.raises(AccessDenied, match='MIGRATION_UNCONFIRMED'):
        mapster_shared.upgrade(BOOT, data, dispatch)
    dispatch.assert_called_once_with(command, data)
    with pytest.raises(AccessDenied, match='TRANSFER_UNVERIFIED'):
        mapster_shared.upgrade(BOOT, data[:-1], dispatch)
    assert dispatch.call_count == 1


@pytest.mark.parametrize('loaded', [True, False])
def test_shared_import_and_receipt_offer_only_current_pair(tmp_path, loaded):
    service = Mock()
    service.mapster_classic_inventory.return_value = dict(
        ok=True, shared_release=True, stock_kit_verified=True,
        state='stock_loaded' if loaded else 'stock_unloaded', runtime_active=loaded)
    service.mapster_renderer_status.return_value = dict(connected=True, engine_publishing=True)
    inventory = ms.classic_manager_status(service, TARGET, BOOT, tmp_path)
    row = tracker_bench.receiver_lifecycle(dict(receiver=TARGET, receiver_session=SESSION,
                                                 mapster_inventory=inventory), [])['widgets']['mapster']
    assert row['receiver_payload_version'] == ('1.2.10' if loaded else None)
    assert row['operations']['unload' if loaded else 'load']['offers'] == [
        dict(release_id=ms.SHARED_RELEASE, receiver_payload_version='1.2.10')]
    assert not row['operations']['load' if loaded else 'unload']['available']


def test_shared_upload_checks_both_parts_before_execution(tmp_path):
    import subprocess
    from ascent_core.receiver_ssh import _WidgetUpload
    script = b'# fixed program\n' * 1500 + b'cat > received\n'
    payload = bytes(range(256)) * 880
    upload = _WidgetUpload(script, payload, lambda: None)
    launcher = upload.launcher()
    assert len(launcher) < 1024
    target = tmp_path / 'received'
    for damaged in (b'', upload.payload[:-1], b'!' + upload.payload[1:], upload.payload + b'x'):
        r = subprocess.run(['sh','-c',launcher], input=damaged, cwd=tmp_path, capture_output=True)
        assert r.returncode == 79 and not target.exists()
    r = subprocess.run(['sh','-c',launcher], input=upload.payload, cwd=tmp_path, capture_output=True)
    assert r.returncode == 0 and r.stdout == b'AC_WIDGET_READY_V1\n'
    assert target.read_bytes() == payload


@pytest.mark.parametrize('case', [
    'current', 'retained', 'deleted', 'stale', 'hidden', 'unloaded',
    'unrelated', 'wrong_inode', 'changed_prior', 'changed_current', 'symlink',
    'missing_prior', 'missing_current', 'current_only', 'failed', 'linked_failure',
])
def test_overlay_attachment_after_directory_move(tmp_path, case):
    base = tmp_path / 'usrdata/ascent'
    current = base / 'native-widgets-v1'
    prior = base / '.industrial-before-shared'
    proc = tmp_path / 'proc/123'
    temp = tmp_path / 'tmp'
    for folder in (current, prior, proc, temp, base / 'widget_state'):
        folder.mkdir(parents=True)
    lib = 'libascent_native_qt_overlay.so'
    (current / '.enabled').touch()
    (temp / 'ascent_native_widgets.enable').touch()
    (proc.parent / 'uptime').write_text('100 0\n')
    (proc / 'exe').write_bytes(b'fixture')
    (temp / 'ascent_native_overlay_bridge_status').write_text(
        f'pid=123\nnative_overlay_ms={90000 if case == "stale" else 99900}\n'
        f'attached=1\nmap_hidden={int(case == "hidden")}\n')
    if case == 'unloaded':
        (base / 'widget_state/mapster.unloaded').touch()
    for folder in (current, prior):
        (folder / lib).write_bytes(b'overlay')
    mapped = (current if case in ('current', 'current_only') else prior) / lib
    if case == 'symlink':
        mapped.unlink()
        mapped.symlink_to(current / lib)
    if case in ('changed_prior', 'changed_current'):
        ((prior if case == 'changed_prior' else current) / lib).write_bytes(b'other')
    inode = mapped.stat().st_ino + int(case == 'wrong_inode')
    if case in ('current_only', 'missing_prior'):
        (prior / lib).unlink()
    if case == 'missing_current':
        (current / lib).unlink()
    suffix = {'deleted': ' (deleted)', 'unrelated': '.backup'}.get(case, '')
    (proc / 'maps').write_text(f'1000-2000 r-xp 00000000 08:01 {inode} {mapped}{suffix}\n')
    if case in ('failed', 'linked_failure'):
        (temp / 'ascent_native_overlay_bridge_status').unlink()
        marker = temp / 'ascent_native_overlay_failed'
        if case == 'failed':
            marker.touch()
        else:
            marker.symlink_to(current / '.enabled')
    command = ms.CLASSIC_OVERLAY_STATUS_COMMAND
    for path in ('/tmp/', '/proc/', '/usrdata/'):
        command = command.replace(path, str(tmp_path) + path)
    command = command.replace('4da6a97374139187246fd7b0869720ccafb5c8cf531951d72a5c1c03b5022b06',
                              hashlib.sha256(b'fixture').hexdigest())
    command = command.replace(ms.CLASSIC_STOCK_FILES[lib], hashlib.sha256(b'overlay').hexdigest())
    result = subprocess.check_output(['sh', '-c', command], text=True)
    expected = 'ATTACHED' if case in ('current', 'current_only', 'retained') else 'UNVERIFIED'
    if case == 'failed':
        expected = 'FAILED'
    assert result == f'MAPSTER_OVERLAY_{expected}\n'


@pytest.mark.parametrize('previous', ['absent', 'unexpected'])
def test_empty_receiver_uses_current_mapster_and_creates_receipt(monkeypatch, tmp_path, previous):
    from ascent_core import picker_unload as picker
    target = SimpleNamespace(binding=SimpleNamespace(receiver_identity='fixture', selection_epoch=7),
                             host='fixture', source_ip='fixture',
                             **{k: v for k, v in TARGET.items() if k != 'device_id'})
    transport = Mock()
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=transport, enabled=lambda: True)
    service.enrolled = lambda *a, **kw: nullcontext(Mock())
    (tmp_path / ms.INDUSTRIAL_PACKAGE).touch()
    archives = {ms.CLASSIC_STATUS_ARCHIVE: b'fixture', picker.CLASSIC_STARTUP_KIT: b'kit',
                picker.CLASSIC_STARTUP_WORKER: b'worker'}
    monkeypatch.setattr(tracker_bench, 'verified_support_files', lambda *_: archives)
    monkeypatch.setattr(ms, 'run_mapster_classic_inventory', lambda *_: dict(error='MAPSTER_CLASSIC_INVENTORY_UNVERIFIED'))
    monkeypatch.setattr(ms, 'shared_engine_transfer', lambda _: b'payload')
    monkeypatch.setattr(mapster_shared, 'verified_engine_transfer', lambda cmd, data: data == b'payload')
    pair = mapster_shared.shared_pair()
    guard = ms.classic_boot_guard(BOOT)
    steps = []
    def run(enrollment, cmd, timeout, **kwargs):
        steps.append(cmd)
        if cmd == mapster_shared.inventory_command(BOOT):
            return dict(rc=3)
        reply = {guard + ms.CLASSIC_STOCK_ABSENCE_COMMAND: 'MAPSTER_CLASSIC_RUNTIME_ABSENT',
                 guard + pair.probe(): 'release ' + previous,
                 mapster_shared.boot_command(BOOT): 'SHARED_WIDGET_BOOT_ATTACHED',
                 mapster_shared.action_command(BOOT, 'install'): 'MAPSTER_SHARED_RUNNING',
                 guard + pair.commit(mapster_shared.ROOT, create_only=True): 'RELEASE_COMMITTED'}
        return dict(rc=0, stdout=reply[cmd] + '\n')
    transport._run_reviewed_widget_command.side_effect = run
    transport._provision_classic_widget_host.return_value = dict(rc=0, stdout='CLASSIC_WIDGET_HOST_READY\n')
    binding = service.capture_mapster_view()
    inventory = ms.classic_manager_status(service, binding, BOOT, tmp_path)
    row = tracker_bench.receiver_lifecycle(dict(receiver=TARGET, receiver_session=SESSION,
                                                 mapster_inventory=inventory), [])['widgets']['mapster']
    assert row['operations']['load']['offers'] == [
        dict(release_id=ms.SHARED_RELEASE, receiver_payload_version='1.2.10')]
    args = dict(reviewed_target=binding, boot_id=BOOT, library=tmp_path, action='install',
                stock=True, industrial_release=ms.SHARED_RELEASE)
    if previous != 'absent':
        with pytest.raises(AccessDenied, match='MAPSTER_PAIR_MISMATCH'):
            service.mapster_classic_inventory(**args)
        transport._provision_classic_widget_host.assert_not_called()
        return
    assert service.mapster_classic_inventory(**args)['state'] == 'stock_loaded'
    transport._provision_classic_widget_host.assert_called_once()
    assert steps[-1] == guard + pair.commit(mapster_shared.ROOT, create_only=True)


@pytest.mark.parametrize('firmware', ['19.2.14', '19.2.17'])
@pytest.mark.parametrize('change,verified', [
    ({}, True), ({'renderer': 'ACTIVE'}, False), ({'connected': False}, False),
    ({'engine_publishing': None}, False), ({'map_file_missing': False}, False),
])
def test_idle_mapster_requires_live_engine_and_explained_idle(tmp_path, firmware, change, verified):
    svc = Mock()
    receiver = dict(TARGET, firmware=firmware)
    svc.mapster_classic_inventory.return_value = dict(
        ok=True, state='stock_loaded', runtime_active=True, stock_kit_verified=True, shared_release=True)
    svc.mapster_renderer_status.return_value = dict(
        connected=True, renderer='IDLE', engine_publishing=False, map_file_missing=True,
        overlay_attached=False, overlay_failed=True) | change
    result = ms.classic_manager_status(svc, (None, receiver), BOOT, tmp_path)
    assert result['runtime_verified'] is verified
    assert result['installed_version'] == '1.2.10'
    row = tracker_bench.receiver_lifecycle(
        dict(receiver=receiver, receiver_session=SESSION, mapster_inventory=result), [])['widgets']['mapster']
    assert row['receiver_state'] == ('running' if verified else 'runtime_unavailable')
    if verified:
        assert result['map_file_missing'] and result['overlay_failed'] and not result['overlay_attached']
        assert row['operations']['unload']['available']
    svc.mapster_classic_inventory.return_value['runtime_active'] = False
    assert not ms.classic_manager_status(svc, (None, receiver), BOOT, tmp_path)['runtime_verified']


def test_interrupted_shared_startup_only_offers_recovery(monkeypatch, tmp_path):
    from ascent_core.picker_unload import CLASSIC_PICKER_RELEASE
    svc = Mock()
    svc.apply_picker_classic_action.return_value = None
    svc.widget_manager_session.return_value = SimpleNamespace(selection_epoch=4), SESSION
    svc.netrunner_widget_status.return_value = dict(receiver=TARGET)
    svc.picker_classic_inventory.return_value = dict(state='Interrupted', startup_interrupted=True)
    svc.mapster_classic_inventory.return_value = dict(ok=True, state='startup_interrupted')
    monkeypatch.setattr(app, '_receiver_service', lambda: svc)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: tmp_path)
    widgets = app.netrunner_widget_status()['lifecycle']['widgets']
    for name, release in [('picker', CLASSIC_PICKER_RELEASE), ('mapster', ms.SHARED_RELEASE)]:
        row = widgets[name]
        assert row['receiver_state'] == 'interrupted'
        active = {k: v for k, v in row['operations'].items() if v['available']}
        assert list(active) == ['recover']
        assert active['recover']['offers'][0]['release_id'] == release
        request = dict(widget_id=name, release_id=release, action='recover', confirm=True,
                       expected_selection_epoch=4, expected_boot_id=BOOT, expected_target=TARGET)
        assert app.netrunner_widget_action(request)['ok']
    svc.apply_picker_classic_action.assert_called_once()
    assert svc.mapster_classic_inventory.call_args.kwargs['action'] == 'recover'


@pytest.mark.parametrize('migration_available', [False, True])
@pytest.mark.parametrize('prior_version', ['1.2.6', '1.2.7', '1.2.8', '1.2.9'])
def test_shared_prior_receipt_needs_new_support_before_upgrade(tmp_path, migration_available, prior_version):
    # The retained Industrial 1.2.6 and the prior shared 1.2.7 are each reported
    # by their own receipt and both offer an upgrade to the current 1.2.10.
    service = Mock()
    service.mapster_classic_inventory.return_value = dict(
        ok=True, shared_release=True, shared_version=prior_version, stock_kit_verified=True,
        startup_update_supported=migration_available, state='stock_loaded', runtime_active=True)
    service.mapster_renderer_status.return_value = dict(connected=True, engine_publishing=True)
    inventory = ms.classic_manager_status(service, TARGET, BOOT, tmp_path)
    report = dict(receiver=TARGET, receiver_session=SESSION, mapster_inventory=inventory)
    row = tracker_bench.receiver_lifecycle(report, [])['widgets']['mapster']
    assert row['receiver_payload_version'] == prior_version
    assert row['operations']['unload']['available']
    assert row['operations']['update']['available'] is migration_available
    if migration_available:
        assert row['operations']['update']['offers'] == [
            dict(release_id=ms.SHARED_RELEASE, receiver_payload_version='1.2.10')]
