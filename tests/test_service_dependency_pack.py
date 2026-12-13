from contextlib import nullcontext
from hashlib import sha256
import mmap
import subprocess
from types import SimpleNamespace

import pytest

from ascent_core import service_dependencies as deps
from ascent_core.receiver_profiles import widget_dependency_plan
from ascent_core.service_access import AccessDenied
from ascent_core.service_receiver import ReceiverService


WF = 'Ascent_VRX_max_WF'
BOARD = 'Ascent-VRX-Max-V2.2-10.0'
HF = 'Ascent_VRX_max_HF'
HF_BOARD = 'Ascent-VRX-Max-V2.2-3.0'


@pytest.mark.parametrize('fw', ['19.2.14', 'Ascent_VRX_Max_19_2_17'])
def test_dependency_pack_requires_exact_board_and_release(fw):
    for name, board in ((WF, BOARD), (HF, HF_BOARD)):
        assert widget_dependency_plan(name, board, fw)['pack'] == 'max-uart2-v1'
    for name, board in ((WF, HF_BOARD), (HF, BOARD), ('Ascent_VRX_Max', BOARD),
                        ('Ascent VRX Max WF', BOARD), (WF, None)):
        assert widget_dependency_plan(name, board, fw) is None
    assert widget_dependency_plan(WF, BOARD, 'Ascent_VRX_Pro_19_2_14') is None
    assert widget_dependency_plan(WF, BOARD, '19.2.99') is None
    assert widget_dependency_plan('Ascent_VRX_pro', 'Ascent-VRX-Pro-V3.0-1.0', '18.21.10')['pack'] is None
    first = widget_dependency_plan('Ascent_VRX', 'FPV-Ascent-Gnd-485-V1.1-1.0', '19.2.14')
    assert first['netrunner_wifi'] == 'mounted_sd_with_verified_assets'
    assert first['pack'] is None


@pytest.mark.parametrize('sd,assets,expected', [
    (None, 'verified', 'check_mount'),
    ({'mounted': False}, 'verified', 'insert_sd'),
    ({'mounted': True, 'writable': True}, 'absent', 'check_wifi_assets'),
    ({'mounted': True, 'writable': False}, 'verified', 'verified'),
])
def test_card_presence_is_not_asset_or_map_capacity_evidence(sd, assets, expected):
    result = deps.storage_checks({'sd': sd, 'wifi_assets': assets})
    assert result['netrunner_wifi'] == expected
    assert result['mapster_maps'] == 'check_dataset_capacity'
    assert result['sd_writable'] == (sd or {}).get('writable')


@pytest.fixture
def installed(tmp_path):
    picker = tmp_path / 'widgets/picker'
    picker.mkdir(parents=True)
    old = picker / deps._TAP
    new = tmp_path / 'widget-deps-v1' / deps._TAP
    old.write_bytes(b'fixture library')
    original = picker / 'S99ar8030.orig'
    original.write_text('#!/bin/sh\nnice -n -6 /ar8030soc/ar_ldy_gnd &\n')
    init = tmp_path / 'S99ar8030'
    init.write_text(original.read_text().replace('nice', f'LD_PRELOAD={old} nice'))
    init.chmod(0o755)
    cmd = (deps.MAX_UART2.replace('/usrdata/ascent', str(tmp_path))
           .replace('/etc/init.d', str(tmp_path)).replace('/tmp/fpvdata', str(tmp_path / 'native'))
           .replace(deps._TAP_HASH, sha256(old.read_bytes()).hexdigest()))

    def run(prefix=''):
        return subprocess.run(['sh', '-c', 'sync() { :; }; ' + prefix + cmd],
                              capture_output=True, timeout=5, text=True)
    return old, new, init, run


def test_preserves_mapped_inode_across_interruption_retry_and_picker_removal(installed):
    old, new, init, run = installed
    before = init.read_text()
    with old.open('rb') as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as mapping:
        assert run('mv() { return 7; }; ').returncode != 0
        assert init.read_text() == before and old.samefile(new)
        assert run().stdout == 'PACK_ADOPTED\n'
        assert init.read_text() == before.replace(str(old), str(new))
        assert init.stat().st_mode & 0o777 == 0o755
        previous = init.stat().st_ino
        old.unlink()
        assert mapping[:] == new.read_bytes()
        assert run().stdout == 'PACK_VERIFIED\n'
        assert init.stat().st_ino == previous


@pytest.mark.parametrize('case', ['lock', 'changed', 'digest', 'symlink', 'native', 'unrelated'])
def test_unsafe_pack_never_replaces_boot_hook(installed, case):
    old, new, init, run = installed
    if case == 'lock':
        (old.parent / '.install-lock').mkdir()
    elif case == 'changed':
        init.write_text(init.read_text() + 'echo changed\n')
    elif case == 'digest':
        old.write_bytes(b'unreviewed')
    elif case == 'symlink':
        new.parent.mkdir()
        new.symlink_to(old)
    elif case == 'native':
        native = init.parent / 'native-widgets-v1'
        native.mkdir()
        (native / 'native-start.sh').touch()
    else:
        new.parent.mkdir()
        new.write_bytes(old.read_bytes())
    before = init.read_bytes()
    assert run().returncode != 0
    assert init.read_bytes() == before and old.exists()


def test_bound_pack_rejects_changed_generation_and_missing_boot(monkeypatch):
    target = SimpleNamespace(device_name=WF, hardware=BOARD, firmware='19.2.17',
                             binding=SimpleNamespace(selection_epoch=5), serial_number='fixture')
    identity = dict(device_id='fixture', device_name=WF, hardware=BOARD, firmware=target.firmware)
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=None, enabled=lambda: True)
    calls = []
    monkeypatch.setattr(service, 'enrolled', lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)))
    def execute(enrollment, current, command, timeout):
        calls.append(command)
        return {'rc': 0, 'stdout': 'PACK_VERIFIED\n'}, {'boot_id': None}
    monkeypatch.setattr(service, '_read_widget_session', execute)
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        service.prepare_widget_dependencies(3, identity)
    assert calls == []
    assert service.prepare_widget_dependencies(5, identity)['status'] == 'unconfirmed'
    assert calls == [deps.MAX_UART2]


@pytest.mark.parametrize('loading', [True, False])
def test_picker_lock_recovers_only_expired_known_owner(tmp_path, loading):
    from ascent_core import picker_unload as picker

    root = tmp_path / 'picker'
    root.mkdir()
    uptime = tmp_path / 'uptime'
    uptime.write_text('100.20 0.0\n')

    def run(command):
        script = command.replace(picker._LOCK_ROOT, str(root)).replace('/proc/uptime', str(uptime))
        return subprocess.run(['sh', '-c', script], text=True, capture_output=True, timeout=5)

    first, second = 'a' * 32, 'b' * 32
    claim = run(picker.acquire_lock(first, loading))
    assert claim.returncode == 0
    guard, release = picker.lock_commands(claim.stdout.strip(), first)
    lock = root / '.install-lock'
    assert run(guard + 'echo ready').stdout == 'ready\n'
    # Simulated host termination leaves the operation directory on the receiver.
    uptime.write_text('459.99 0.0\n')
    assert run(picker.acquire_lock(second, loading)).returncode == 8
    uptime.write_text('461.01 0.0\n')
    retry = run(picker.acquire_lock(second, loading))
    assert retry.returncode == 0
    assert run(guard + 'echo unsafe').returncode != 0
    assert run(release).returncode != 0
    assert lock.is_dir()
    assert run(picker.lock_commands(retry.stdout.strip(), second)[1]).stdout == 'PICKER_RELEASED\n'
    assert not lock.exists()
    lock.mkdir()
    assert run(picker.acquire_lock(second, loading)).returncode == 8
    assert lock.is_dir()
