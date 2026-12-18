"""Read-only storage observations are optional and bound to one Max session."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock
import os
import subprocess

import pytest

from ascent_core.service_access import AccessDenied
from ascent_core.service_receiver import ReceiverService, _MAX_STORAGE_READ, _max_storage_report
import test_widget_manager_combinations as manager


def test_storage_parser_rejects_ambiguous_or_non_numeric_data():
    def parse(stdout):
        return _max_storage_report(dict(rc=0, stdout=stdout))

    assert parse('internal 1 1 0\n') is None
    assert parse('ram 1 0\nram 2 1\nSTORAGE_END\n') is None
    assert parse('unknown 42\nSTORAGE_END\n') is None
    assert parse('x' * 1024 + 'STORAGE_END\n') is None
    bad = parse('internal 10 8 9\nsd 100 101 0\nram 1 2\ntracker -1\npicker 9999999999999\nSTORAGE_END\n')
    assert bad['internal'] is bad['sd'] is bad['ram'] is None
    assert set(bad['widgets_kib'].values()) == {None}


@pytest.mark.skipif(os.name != 'posix', reason='receiver shell')
@pytest.mark.parametrize('mount,device,expected', [
    ('', 'ubi0:rootfs', {'mounted': False}),
    ('/dev/mmcblk0p1', '/dev/mmcblk0p1',
     dict(mounted=True, total_kib=1000000, used_kib=300000, available_kib=698000)),
    ('/dev/mmcblk2p1', 'ubi0:rootfs', None),
    ('/dev/foreign', '/dev/foreign', None),
])
def test_fixed_paths_and_card_mount(tmp_path, mount, device, expected):
    (tmp_path / 'mounts').write_text(f'{mount} /usrdata/record ext4 rw 0 0\n' if mount else '')
    (tmp_path / 'meminfo').write_text('MemTotal: 785000 kB\nMemAvailable: 598744 kB\n')
    paths = ['/usrdata/ascent/widgets/.tracker-preserved', '/usrdata/ascent/widgets/picker',
             '/opt/ascent', '/usrdata/ascent/netrunner', '/usrdata/ascent/panel-service-v1']
    for path in paths:
        (tmp_path / path.lstrip('/')).mkdir(parents=True)
    (tmp_path/'usrdata/ascent/widgets/tracker').symlink_to(tmp_path)
    # Only allow these fixed locations. The card gets a filesystem query, never a du walk.
    script = _MAX_STORAGE_READ.replace('/proc/mounts', str(tmp_path / 'mounts'))
    script = script.replace('/proc/meminfo', str(tmp_path / 'meminfo'))
    script = script.replace(' /usrdata/ascent/', f' {tmp_path}/usrdata/ascent/')
    script = script.replace(' /opt/ascent', f' {tmp_path}/opt/ascent')
    fixture = f'''
df() {{
    echo 'Filesystem blocks Used Available Capacity Mounted'
    case "$2" in
        /usrdata) echo 'ubi0:rootfs 144732 122060 22672 84% /';;
        /usrdata/record) echo '{device} 1000000 300000 698000 30% /usrdata/record';;
        *) exit 31;;
    esac
}}
du() {{
    case "$2" in
        {'|'.join(str(tmp_path) + p for p in paths)}) printf '91\\t%s\\n' "$2";;
        *) exit 32;;
    esac
}}
'''
    run = subprocess.run(['sh', '-c', fixture + script], capture_output=True, text=True, check=True)
    data = _max_storage_report(dict(rc=0, stdout=run.stdout))
    assert data['internal'] == dict(total_kib=144732, used_kib=122060, available_kib=22672)
    assert data['ram'] == dict(total_kib=785000, available_kib=598744)
    assert data['sd'] == expected
    assert data['widgets_kib'] == dict(tracker=None, tracker_preserved=91, picker=91,
                                       mapster=91, netrunner=91, panel=91)


@pytest.mark.parametrize('variant', ['wf', 'hf'])
@pytest.mark.parametrize('change', ['', 'boot', 'binding'])
def test_storage_snapshot_is_bound_to_boot_and_selection(variant, change):
    service = Mock()
    target = SimpleNamespace(binding='selection', device_name='ascent_vrx_max_' + variant,
                             serial_number='fixture', firmware='Ascent_VRX_Max_19_2_17')
    service._selector.capture.side_effect = [target, SimpleNamespace(
        binding='different' if change == 'binding' else target.binding)]
    service._widget_target_document.return_value = {'device_name': target.device_name}
    service.enrolled.return_value = nullcontext(Mock())
    service._read_widget_session.return_value = (
        dict(rc=0, stdout='sd absent\nSTORAGE_END\n'),
        dict(boot_id='different' if change == 'boot' else manager.BOOT))

    def read():
        return ReceiverService.receiver_storage(
            service, reviewed_target=(target.binding, service._widget_target_document.return_value),
            boot_id=manager.BOOT)

    if change:
        with pytest.raises(AccessDenied, match='WIDGET_BOOT_CHANGED' if change == 'boot' else 'RECEIVER_BINDING_CHANGED'):
            read()
    else:
        assert read()['sd'] == {'mounted': False}
    assert service._read_widget_session.call_count == 1


@pytest.mark.parametrize('available', [True, False])
def test_manager_storage_is_optional_and_does_not_replace_netrunner(monkeypatch, tmp_path, available):
    real = manager._service
    storage = {'sd': {'mounted': False}}

    def fixture(*args, **kwargs):
        svc, binding = real(*args, **kwargs)
        svc.netrunner_widget_status.return_value['widget_storage'] = {'existing': True}
        if available:
            svc.receiver_storage.return_value = storage
        else:
            svc.receiver_storage.side_effect = subprocess.TimeoutExpired('read', 5)
        return svc, binding

    monkeypatch.setattr(manager, '_service', fixture)
    result = manager.run_assembly(monkeypatch, tmp_path, True, False, False, False, include_panel=False)
    assert result['ok'] and result['widget_storage'] == {'existing': True}
    assert result.get('receiver_storage') == (storage if available else None)
