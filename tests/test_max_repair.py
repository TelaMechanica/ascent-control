"""Run the exact retirement shell against a disposable, synthetic receiver."""
import hashlib
import os
import re
import shutil
import subprocess

import pytest

from ascent_core import mapster_lifecycle, max_repair as repair, picker_unload
from ascent_core.service_access import AccessDenied


BOOT = '10101010-2222-3333-4444-555555555555'
NEXT = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
TX = 'd' * 64


class Fixture:
    boot = BOOT
    cut = 0

    def __init__(self, base):
        self.base = base
        self.root = base / 'opt/ascent'
        self.hook = base / repair._HOOK[1:]
        self.mirror = base / repair._MIRROR[1:]
        self.held = base / ('opt/.ascent-max-recovery-' + TX + '-' + BOOT)
        self.snapshot = {}
        for name in repair._REQUIRED | repair._OPTIONAL:
            path = base / name[1:]
            if name in repair._OPTIONAL | {repair._TREE, repair._TREE + '/bin'}:
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('ascent-start.sh' if path == self.hook else path.name)
                path.chmod(0o755)
        (self.root / 'ascent.manifest').write_text(''.join(
            hashlib.sha256((self.root / name).read_bytes()).hexdigest() + '  ' + name + '\n'
            for name in repair._FILES if name != 'ascent.manifest'))
        for name in repair._REQUIRED | repair._OPTIONAL:
            self.record(name)
        self.data = self.root / 'var/widget_state/user'
        self.data.parent.mkdir()
        self.data.write_bytes(b'keep')
        (self.root / 'maps/map').write_bytes(b'preserve')
        (self.root / 'var/start.log').write_bytes(b'volatile')
        (base / 'proc/sys/kernel/random').mkdir(parents=True)
        (base / 'proc/self').mkdir()
        (base / 'proc/self/mountinfo').write_text(
            '1 1 1:1 / / rw - fixture disk rw\n2 1 8:1 / /usrdata/record rw - vfat disk rw\n')
        self.processes()

    def record(self, name):
        p = self.base / name[1:]
        self.snapshot[name] = dict(kind='file' if p.is_file() else 'dir',
            mode=p.stat().st_mode & 0o777, size=p.stat().st_size if p.is_file() else 0,
            sha256=hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else '')

    def processes(self, enabled=True):
        for i, name in enumerate(('ascent_runtime_bridge', 'ascent_map_engine', 'ascent_picker_overlay'), 10):
            proc = self.base / 'proc' / str(i)
            if enabled:
                proc.mkdir()
                (proc / 'exe').symlink_to(self.root / 'bin' / name)
            else:
                shutil.rmtree(proc)

    def execute(self, command, timeout):
        (self.base / 'proc/sys/kernel/random/boot_id').write_text(self.boot)
        for root in ('/opt', '/usrdata', '/etc', '/proc'):
            command = re.sub(r'(?<!\\)' + root, str(self.base) + root, command)
        # Fixture runs as the current user. Production requires UID/GID zero.
        command = command.replace('$3=="0" && $4=="0"', f'$3=="{os.getuid()}" && $4=="{os.getgid()}"')
        script = '''pidof() {
            for p in "$PWD"/proc/[0-9]*; do
                if [ -e "$p/exe" ] && [ "$(basename "$(readlink "$p/exe")")" = "$1" ]; then
                    echo "${p##*/}"; return
                fi
            done
            return 1
        }
        sync() {
            steps=$((steps+1))
            if [ "$steps" = "$cut" ]; then exit 7; fi
        }
        steps=0
        ''' + f'cut={self.cut}\n' + command
        result = subprocess.run(['sh', '-c', script], cwd=self.base, capture_output=True,
                                text=True, timeout=timeout)
        return dict(rc=result.returncode, stdout=result.stdout)

    def step(self, action, tx=TX):
        return repair.run(self.execute, action=action, boot_id=self.boot,
                          snapshot=self.snapshot, transaction_id=tx)['state']

    def disable(self):
        assert self.step('disable') == 'restart_required'
        assert not self.hook.exists() and self.mirror.is_file() and self.data.exists()
        self.processes(False)
        self.boot = NEXT
        assert self.step('status') == 'ready'


@pytest.fixture
def fx(tmp_path):
    if not all(shutil.which(name) for name in ('flock', 'sh', 'awk', 'sha256sum')):
        pytest.skip('POSIX shell fixture')
    return Fixture(tmp_path)


def test_operator_release_blocks_early_install_and_closes_rollback(fx):
    assert repair.journal_state(fx.execute) == 'none'
    assert fx.step('status') == 'original'
    fx.disable()
    assert repair.journal_state(fx.execute) == 'active'
    assert fx.step('quarantine') == fx.step('quarantine') == 'quarantined'
    assert not fx.root.exists() and not fx.mirror.exists()
    assert (fx.held / 'tree/maps/map').read_bytes() == b'preserve'
    for command in (mapster_lifecycle._platform_command(NEXT),
                    mapster_lifecycle._command(NEXT, 'load'),
                    picker_unload.acquire_lock('a' * 32, True),
                    picker_unload.reconcile_claim('a' * 32, True)):
        assert fx.execute(command, 5)['rc'] == 6
    assert fx.step('commit') == 'install'
    assert repair.journal_state(fx.execute) == 'install'
    assert fx.execute(repair.WRITE_GUARD, 5)['rc'] == 0
    fx.root.mkdir()
    assert fx.step('status') == 'install'
    with pytest.raises(AccessDenied, match='ACTION_UNAVAILABLE'):
        fx.step('rollback')


@pytest.mark.parametrize('cut', range(1, 6))
def test_rollback_interrupted_after_each_durable_change(fx, cut):
    fx.disable()
    fx.step('quarantine')
    fx.cut = cut
    with pytest.raises(AccessDenied, match='UNCONFIRMED'):
        fx.step('rollback')
    fx.cut = 0
    assert fx.step('status') == ('restoring' if cut < 5 else 'restored_restart_required')
    assert fx.step('rollback') == 'restored_restart_required'
    assert fx.hook.exists() and fx.data.read_bytes() == b'keep'
    assert (fx.root / 'maps/map').read_bytes() == b'preserve'
    fx.boot = BOOT
    fx.processes()
    assert fx.step('status') == 'restored'


@pytest.mark.parametrize('action,cut,expected', [
    ('disable', 1, 'original'), ('disable', 2, 'restart_required'),
    ('quarantine', 1, 'partial'), ('quarantine', 2, 'quarantined'), ('commit', 1, 'install')])
def test_lost_response_can_be_reconciled(fx, action, cut, expected):
    if action != 'disable':
        fx.disable()
    if action == 'commit':
        fx.step('quarantine')
    fx.cut = cut
    with pytest.raises(AccessDenied, match='UNCONFIRMED'):
        fx.step(action)
    fx.cut = 0
    assert fx.step('status') == expected
    assert fx.step(action) in ('restart_required', 'quarantined', 'install')


@pytest.mark.parametrize('condition', ['wrong_bytes', 'mode', 'new_file', 'links', 'startup', 'manifest', 'mount'])
def test_foreign_changes_block_retirement(fx, condition):
    if condition == 'wrong_bytes':
        fx.mirror.write_bytes(b'changed')
    if condition == 'mode':
        fx.hook.chmod(0o700)
    if condition == 'new_file':
        (fx.root / 'bin/unknown').touch()
    if condition == 'links':
        fx.mirror.unlink()
        fx.mirror.symlink_to(fx.root / repair._BRIDGE)
    if condition == 'startup':
        (fx.hook.parent / 'S98foreign').write_text('/opt/ascent/ascent-start.sh')
    if condition == 'manifest':
        (fx.root / 'ascent.manifest').write_text('corrupt')
        fx.record('/opt/ascent/ascent.manifest')
    if condition == 'mount':
        (fx.base / 'proc/self/mountinfo').write_text('1 1 1:1 / /opt/ascent/maps rw - fixture disk rw')
    with pytest.raises(AccessDenied):
        fx.step('disable')
    assert not fx.held.exists() and fx.hook.is_file()


def test_new_boot_quiescence_and_destination_conflicts(fx):
    fx.step('disable')
    with pytest.raises(AccessDenied):
        fx.step('quarantine')
    fx.boot = NEXT
    with pytest.raises(AccessDenied):
        fx.step('quarantine')
    fx.processes(False)
    fx.step('quarantine')
    fx.hook.write_text('new owner')
    with pytest.raises(AccessDenied):
        fx.step('rollback')
    assert fx.hook.read_text() == 'new owner'
    fx.hook.unlink()
    with pytest.raises(AccessDenied):
        fx.step('rollback', 'c' * 64)


def test_malformed_journal_denies_install(fx):
    fx.held.mkdir()
    (fx.held / 'install').mkdir()
    with pytest.raises(AccessDenied):
        repair.journal_state(fx.execute)
    assert fx.execute(repair.WRITE_GUARD, 5)['rc'] == 6


def test_invalid_request_cannot_reach_transport():
    with pytest.raises(AccessDenied, match='INVALID'):
        repair.run(None, action='rollback', snapshot={}, boot_id=BOOT, transaction_id=TX)


def test_interrupted_reservation_rechecks_restart_boundary(fx):
    fx.cut = 1
    with pytest.raises(AccessDenied):
        fx.step('disable')
    fx.cut = 0
    fx.boot = NEXT
    assert fx.step('disable') == 'restart_required'
    assert fx.step('status') == 'restart_required'


@pytest.mark.parametrize('consumer', ['mapping', 'descriptor'])
def test_unrelated_process_still_using_legacy_files(fx, consumer):
    fx.disable()
    proc = fx.base / 'proc/44'
    (proc / 'fd').mkdir(parents=True)
    (proc / 'exe').write_bytes(b'unrelated')
    (proc / 'cwd').symlink_to(fx.base)
    maps = proc / 'maps'
    maps.touch()
    if consumer == 'mapping':
        maps.write_text(f'example {fx.root}/bin/libascent_frame_overlay.so\n')
    else:
        (proc / 'fd/3').symlink_to(fx.data)
    with pytest.raises(AccessDenied):
        fx.step('quarantine')
    assert fx.root.exists() and fx.mirror.exists()
