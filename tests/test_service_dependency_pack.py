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
    for name, board in ((WF, BOARD), (HF, HF_BOARD), (HF, 'Ascent-VRX-Max-V2.1-3.0')):
        assert widget_dependency_plan(name, board, fw)['pack'] == 'max-uart2-v1'
    for name, board in ((WF, HF_BOARD), (WF, 'Ascent-VRX-Max-V2.1-3.0'), (HF, BOARD), ('Ascent_VRX_Max', BOARD),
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


@pytest.mark.parametrize('loading', [True, False])
def test_provider_lock_protocol_matches_pinned_commands(loading):
    from ascent_core import picker_unload as picker
    program = picker.PICKER_MAX_LOAD if loading else picker.PICKER_MAX_UNLOAD
    for command in (picker.provider_claim(loading), picker.RELEASE_LOCK):
        assert program.command_timeouts[sha256(command.encode()).hexdigest()] == 12


def test_legacy_lock_requires_observation_and_reboot(tmp_path):
    import os
    from ascent_core import picker_unload as picker
    root = tmp_path / 'picker'
    lock = root / '.install-lock'
    lock.mkdir(parents=True)
    os.utime(lock, (1, 1))
    boot = tmp_path / 'boot'
    boot.write_text('12345678-1234-1234-1234-123456789abc\n')
    script = (picker.acquire_lock('a' * 32, True).replace(picker._LOCK_ROOT, str(root))
              .replace('/proc/sys/kernel/random/boot_id', str(boot)))

    def run():
        return subprocess.run(['sh', '-c', script], capture_output=True, text=True, timeout=5)

    assert run().returncode == 8
    assert run().returncode == 8
    assert lock.is_dir() and not list(lock.iterdir())
    boot.write_text('22345678-1234-1234-1234-123456789abc\n')
    claim = run()
    assert claim.returncode == 0, claim.stderr
    assert (lock / claim.stdout.strip()).is_dir()
    assert not list(tmp_path.glob('picker.legacy-lock-*'))


@pytest.mark.parametrize('change', ['content', 'symlink', 'modified'])
def test_legacy_observation_never_owns_changed_lock(tmp_path, change):
    import os
    from ascent_core import picker_unload as picker
    root = tmp_path / 'picker'
    lock = root / '.install-lock'
    lock.mkdir(parents=True)
    os.utime(lock, (1, 1))
    boot = tmp_path / 'boot'
    boot.write_text('12345678-1234-1234-1234-123456789abc\n')
    script = (picker.acquire_lock('a' * 32, True).replace(picker._LOCK_ROOT, str(root))
              .replace('/proc/sys/kernel/random/boot_id', str(boot)))
    assert subprocess.run(['sh', '-c', script], timeout=5).returncode == 8
    boot.write_text('22345678-1234-1234-1234-123456789abc\n')
    if change == 'content':
        (lock / '.foreign').touch()
    elif change == 'symlink':
        lock.rename(root / 'other')
        lock.symlink_to(root / 'other')
    else:
        os.utime(lock, (2000000000, 2000000000))
    assert subprocess.run(['sh', '-c', script], timeout=5).returncode != 0
    assert lock.is_dir()
    assert not list(lock.glob('ac1_*'))


def test_terminated_inline_writer_can_be_replaced_after_expiry(tmp_path):
    from ascent_core import picker_unload as picker
    root = tmp_path / 'picker'
    root.mkdir()
    uptime = tmp_path / 'uptime'
    uptime.write_text('10.0 0.0\n')

    def run(command):
        script = command.replace(picker._LOCK_ROOT, str(root)).replace('/proc/uptime', str(uptime))
        return subprocess.run(['sh', '-c', script], text=True, capture_output=True, timeout=5)

    assert run(picker.inline_claim() + 'trap - EXIT; exit 1').returncode == 1
    assert run(picker.acquire_lock('b' * 32, False)).returncode == 8
    uptime.write_text('371.0 0.0\n')
    assert run(picker.inline_claim() + 'echo done').stdout == 'done\n'
    assert not (root / '.install-lock').exists()


@pytest.mark.parametrize('takeover', [False, True])
def test_upload_checks_ownership_after_stdin(tmp_path, monkeypatch, takeover):
    from contextlib import contextmanager
    from ascent_core import picker_unload as picker
    from ascent_core.receiver_ssh import ReadinessSsh

    root = tmp_path / 'picker'
    root.mkdir()
    token = 'a' * 32
    claim = picker.acquire_lock(token, False).replace(picker._LOCK_ROOT, str(root))
    owner = subprocess.check_output(['sh', '-c', claim], text=True, timeout=5).strip()
    payload = b'fixture engine'
    monkeypatch.setitem(picker.PICKER_MAX_FILES, 'ascent_picker_rt', sha256(payload).hexdigest())
    filename = 'picker-ascent_picker_rt'

    @contextmanager
    def authenticated(*args, **kwargs):
        yield ['test-ssh'], {}

    def capture(args, env, *, source, timeout):
        command = args[-1].replace('/tmp/picker-', str(tmp_path / 'picker-')).replace(picker._LOCK_ROOT, str(root))
        if takeover:
            # Transfer finishes after the previous owner has been replaced.
            path = root / '.install-lock' / owner
            command = command.replace('cat > "$stage"', f'cat > "$stage"; mv {path} {path.parent}/successor')
        result = subprocess.run(['sh', '-c', command], stdin=source, capture_output=True, timeout=5)
        return result.returncode, result.stdout

    transport = ReadinessSsh(channel=None, capture=capture)
    monkeypatch.setattr(transport, '_authenticated_args', authenticated)
    enrolled = SimpleNamespace(target=None, host_public_key=None, credential=None, check=None)

    def upload():
        return transport._upload_reviewed_picker_asset(enrolled, filename, payload, owner=owner, token=token)

    if takeover:
        with pytest.raises(AccessDenied, match='PICKER_RECEIVER_LOCK_HELD'):
            upload()
        assert (root / '.install-lock/successor').is_dir()
        assert not (tmp_path / filename).exists()
    else:
        assert upload() == {'remote_path': '/tmp/' + filename}
        assert (tmp_path / filename).read_bytes() == payload
    assert not list(tmp_path.glob(filename + '.*'))


@pytest.mark.parametrize('loading', [True, False])
def test_lost_picker_claim_only_recovers_same_live_receipt_or_free_path(tmp_path, loading):
    from ascent_core import picker_unload as picker

    root = tmp_path / 'picker'
    if not loading:
        root.mkdir()
    lock = root / '.install-lock'
    uptime = tmp_path / 'uptime'
    uptime.write_text('100.25 0\n')
    token = 'a' * 32

    def run(command):
        script = command.replace(picker._LOCK_ROOT, str(root)).replace('/proc/uptime', str(uptime))
        return subprocess.run(['sh', '-c', script], text=True, capture_output=True, timeout=5)

    resolve = picker.reconcile_claim(token, loading)
    first = run(resolve)
    assert first.returncode == 0
    owner = first.stdout.strip()
    assert run(resolve).stdout.strip() == owner
    assert run(picker.reconcile_claim('b' * 32, loading)).returncode == 8
    assert run(picker.lock_commands(owner, token)[1]).returncode == 0
    claimed = run(picker.acquire_lock(token, loading))
    assert claimed.returncode == 0
    assert run(resolve).stdout == claimed.stdout
    (lock / 'extra').mkdir()
    assert run(resolve).returncode == 8
    (lock / 'extra').rmdir()
    for now in (400, 461):
        uptime.write_text(f'{now}.1 0\n')
        assert run(resolve).returncode == 8
        assert (lock / owner).is_dir()
    (lock / owner).rmdir()
    assert run(resolve).returncode == 8
    assert lock.is_dir()
    lock.rmdir()
    lock.symlink_to(tmp_path)
    assert run(resolve).returncode == 8
    assert lock.is_symlink()


@pytest.mark.parametrize('mount,free,expected', [
    ('vfat:ro', 'FREE_KIB 5120\n', 5),
    ('exfat:rw', 'FREE_KIB 0\n', 0),
    ('vfat:rw', '', None),
    ('vfat:ro', 'FREE_KIB -12\n', None),
    ('vfat:rw', 'FREE_KIB 1234\nFREE_KIB 5678\n', None),
    ('', 'FREE_KIB 8192\n', None),
])
def test_capacity_is_bound_to_one_card_and_independent_of_wifi_files(mount, free, expected):
    report = ('\n__CLASSIC_SD__\n' + (mount+'\n' if mount else '') + 'END\n' + free
              + '__CLASSIC_STREAM__\nEND\n__CLASSIC_WIFI_ASSETS__\nABSENT\nEND\n')
    evidence = ReceiverService._netrunner_classic_handoff(dict(rc=0, stdout=report))
    result = deps.storage_checks(evidence)
    assert result['sd_free_mib'] == expected
    if mount:
        assert result['sd_mounted'] is True
        assert result['sd_writable'] == mount.endswith(':rw')
        assert result['wifi_assets'] == 'absent'
        assert result['netrunner_wifi'] == 'check_wifi_assets'
    else:
        assert result['wifi_assets'] != 'verified'


@pytest.mark.parametrize('source,mount,space', [
    ('/dev/mmcblk2p1', '/usrdata/record', 123),
    ('/dev/mmcblk2p1', '/other', None),
    ('/dev/other', '/usrdata/record', None),
    ('/dev/other', '/usrdata', None),
])
def test_free_space_ignores_other_devices_and_parent_mounts(tmp_path, source, mount, space):
    from ascent_core.service_receiver import _NETRUNNER_CLASSIC_HANDOFF
    mounts = tmp_path / 'mounts'
    mounts.write_text('/dev/mmcblk2p1 /usrdata/record vfat ro 0 0\n')
    fixture = f'{source} 999999 10 125952 1% {mount}'
    command = _NETRUNNER_CLASSIC_HANDOFF.split("printf '__CLASSIC_STREAM__")[0]
    command = command.replace('/proc/mounts', str(mounts)).replace('df -k /usrdata/record', f"echo '{fixture}'")
    raw = subprocess.check_output(['sh', '-c', command], text=True)
    evidence = ReceiverService._netrunner_classic_handoff(
        dict(rc=0, stdout=raw+'__CLASSIC_STREAM__\nEND\n__CLASSIC_WIFI_ASSETS__\nABSENT\nEND\n'))
    report = deps.storage_checks(evidence)
    assert report['sd_free_mib'] == space
    assert report['sd_writable'] is False
