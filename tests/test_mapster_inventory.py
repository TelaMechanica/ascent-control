"""MAX Mapster file and runtime evidence must describe the same receiver."""
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from ascent_core.mapster_inventory import READ_STATUS, RELEASES, classify
from ascent_core.service_access import AccessDenied, ReceiverBinding
from ascent_core.service_receiver import ReceiverService
from ascent_core.tracker_bench import receiver_lifecycle

WF = dict(device_name='Ascent_VRX_max_WF', firmware='Ascent_VRX_Max_19_2_17', device_id='fixture')
BOOT = '12345678-1234-1234-1234-123456789abc'


def reply(version, *, engine=None, missing='0', rc=0):
    files = RELEASES[version]
    return dict(rc=rc, stdout='\n'.join((*files, engine or files[0], missing)) + '\n')


@pytest.mark.parametrize('version', ['1.2.2', '1.2.3'])
def test_complete_release_without_other_widgets(version):
    inventory = classify(WF, reply(version, missing='1'))
    assert inventory['installed_version'] == version and inventory['runtime_verified']
    assert inventory['map_file_missing'] is True
    report = dict(receiver=WF, receiver_session=dict(receiver_id='fixture', boot_id=BOOT),
                  mapster_inventory=inventory)
    row = receiver_lifecycle(report, [])['widgets']['mapster']
    assert row['receiver_state'] == 'running' and row['receiver_payload_version'] == version
    assert not any(op['available'] for op in row['operations'].values())


@pytest.mark.parametrize('field', range(5))
def test_reject_mixed_files(field):
    result = reply('1.2.3')
    result['stdout'] = result['stdout'].replace(RELEASES['1.2.3'][field], '0' * 64, 1)
    assert not classify(WF, result)['ok']


def test_renderer_and_execution_are_separate_from_files():
    assert not classify(WF, reply('1.2.3', rc=1))['ok']
    for report in (reply('1.2.3', engine=RELEASES['1.2.2'][0]), reply('1.2.3', engine='stopped'),
                   reply('1.2.3', missing='unknown')):
        inventory = classify(WF, report)
        assert inventory['ok'] and not inventory['runtime_verified']
        assert inventory['map_file_missing'] is None


def test_current_evidence_is_scoped_to_qualified_profile():
    for model in ('Ascent_VRX_Max_HF', 'Ascent_VRX_Max_WF'):
        for firmware in ('19.2.14', '19.2.17'):
            target = dict(device_name=model, firmware=firmware)
            assert classify(target, reply('1.2.3'))['ok']
            assert classify(target, reply('1.2.2'))['ok']
        assert not classify(dict(device_name=model, firmware='19.2.13'), reply('1.2.3'))['ok']
    assert not classify(dict(device_name='Ascent_VRX_Pro', firmware='18.21.10'), reply('1.2.2'))['ok']


@pytest.mark.parametrize('change', ['stable', 'selection', 'boot', 'missing'])
def test_session_bound_inventory(change):
    binding = ReceiverBinding(1, 'fixture', 'attached')
    first = SimpleNamespace(**WF, serial_number='fixture', binding=binding, hardware='fixture',
                            host='fixture', source_ip=None)
    last = SimpleNamespace(binding=ReceiverBinding(3, 'fixture', 'attached')) if change == 'selection' else first
    targets = iter([first, last])

    def execute(lease, command, timeout):
        assert command.startswith(READ_STATUS) and timeout == 10
        response = reply('1.2.3')
        boot = {'boot': BOOT[::-1], 'missing': 'unavailable'}.get(change, BOOT)
        response['stdout'] += 'BOOT_ID ' + boot + '\n'
        return response

    service = ReceiverService(selector=SimpleNamespace(capture=lambda: next(targets)), credentials=None,
                              enrollments=None, enabled=lambda: True,
                              transport=SimpleNamespace(_run_reviewed_widget_command=execute))
    service.enrolled = lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None))
    args = dict(reviewed_target=(binding, service._widget_target_document(first)), boot_id=BOOT)
    if change == 'stable':
        assert service.mapster_inventory(**args)['runtime_verified']
    else:
        error = 'RECEIVER_BINDING_CHANGED' if change == 'selection' else 'WIDGET_BOOT_CHANGED'
        with pytest.raises(AccessDenied, match=error):
            service.mapster_inventory(**args)


@pytest.mark.parametrize('present', [True, False])
def test_manager_offers_current_engine_only_with_verified_lifecycle(present):
    inventory = dict(ok=True, files_present=present, load_available=not present, unload_available=present,
                     installed_version='1.2.3' if present else None, runtime_verified=present,
                     lifecycle_release='mapster-max-1.2.3')
    report = dict(receiver=WF, receiver_session=dict(receiver_id='fixture', boot_id=BOOT),
                  mapster_inventory=inventory)
    row = receiver_lifecycle(report, [])['widgets']['mapster']
    assert row['receiver_state'] == ('running' if present else 'absent')
    assert row['operations']['unload' if present else 'load']['offers'] == [
        dict(release_id='mapster-max-1.2.3', receiver_payload_version='1.2.3')]
    report['receiver'] = dict(WF, firmware='19.2.13')
    row = receiver_lifecycle(report, [])['widgets']['mapster']
    assert not any(op['available'] for op in row['operations'].values())


@pytest.mark.parametrize('change', ['stable', 'selection', 'boot'])
def test_engine_observation_checks_generation_and_boot(change):
    binding = ReceiverBinding(1, 'fixture', 'attached')
    first = SimpleNamespace(**WF, serial_number='fixture', binding=binding, hardware='fixture',
                            host='fixture', source_ip=None)
    current = [first]

    def execute(lease, command, timeout):
        assert BOOT in command and timeout == 15
        if change == 'selection':
            current[0] = SimpleNamespace(binding=ReceiverBinding(3, 'fixture', 'attached'))
        if change == 'boot':
            return dict(rc=7, stdout='WIDGET_BOOT_CHANGED\n')
        return dict(rc=0, stdout='ABSENT\n')

    service = ReceiverService(selector=SimpleNamespace(capture=lambda: current[0]), credentials=None,
                              enrollments=None, enabled=lambda: True,
                              transport=SimpleNamespace(_run_reviewed_widget_command=execute))
    service.enrolled = lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None))
    kwargs = dict(reviewed_target=(binding, service._widget_target_document(first)), boot_id=BOOT, library=None)
    if change == 'stable':
        assert service.mapster_max_operation(**kwargs)['load_available']
    else:
        error = 'RECEIVER_BINDING_CHANGED' if change == 'selection' else 'WIDGET_BOOT_CHANGED'
        with pytest.raises(AccessDenied, match=error):
            service.mapster_max_operation(**kwargs)


@pytest.mark.parametrize('stamp, floor, valid', [
    (100009, 100001, True), (100010, 0, False), (100000, 100001, False),
    (97000, 0, True), (96999, 0, False), ('invalid', 0, False),
])
def test_real_status_clock_in_manager_and_engine(tmp_path, stamp, floor, valid):
    import shutil
    import subprocess
    from ascent_core.mapster_lifecycle import _CHECK

    if not shutil.which('awk'):
        pytest.skip('requires awk')
    status = tmp_path / 'status'
    status.write_text(f'published_ms={stamp}\nmap_file_missing=0\n')
    uptime = tmp_path / 'uptime'
    uptime.write_text('100.00 81.74\n')
    for script in (READ_STATUS, _CHECK):
        fragment = script.split("'FILENAME==ARGV[1]", 1)[1].split("' \"$status\" /proc/uptime", 1)[0]
        result = subprocess.run(['awk', '-F=', '-v', f'floor={floor}', 'FILENAME==ARGV[1]' + fragment,
                                 str(status), str(uptime)], capture_output=True, text=True)
        assert not result.stderr
        if script == READ_STATUS:
            assert result.returncode == 0
            assert result.stdout.strip() == ('0' if valid or stamp == 100000 else 'unknown')
        else:
            assert result.returncode == (0 if valid else 1)
            assert result.stdout.strip() == ('0' if valid else '')


def test_read_only_status_verifies_pair_and_rejects_unknown_receipts():
    from ascent_core.mapster_lifecycle import paired_release
    result = reply('1.2.3')
    result['stdout'] = result['stdout'].rstrip() + '\n' + paired_release().digest + '\n'
    assert classify(WF, result)['installed_version'] == '1.2.4'
    result['stdout'] = result['stdout'].replace(paired_release().digest, '0' * 64)
    assert not classify(WF, result)['ok']
