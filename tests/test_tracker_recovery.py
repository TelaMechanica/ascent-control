"""Synthetic shell and transfer tests. No receiver or production credential."""
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
import os
import socket
import subprocess
from types import SimpleNamespace

import pytest
from ascent_core import tracker_recovery as tr


BOOT = '00000000-1111-2222-3333-444444444444'
pytestmark = pytest.mark.skipif(os.name != 'posix', reason='receiver shell fixture')


@pytest.fixture
def rig(tmp_path, monkeypatch):
    base = tmp_path / 'widgets'
    root = base / 'tracker'
    held = base / '.tracker-preserved'
    init = tmp_path / 'init'
    runtime = tmp_path / 'runtime'
    init.mkdir()
    runtime.mkdir()
    for name in ('station-lifecycle.lock', 'lifecycle.lock'):
        (runtime/name).touch()
    release = root / 'station-settings' / tr._CURRENT
    for dirname in ('receiver', 'host'):
        (release/dirname).mkdir(parents=True)
    (release/'host/station.py').write_bytes(b'synthetic')
    (root/'station-settings/current').symlink_to(tr._CURRENT)
    (root/'station-settings/install.lock').touch()
    (base/'.tracker-install.lock').touch()
    (root/'data').mkdir()
    (root/'data/egm96_15.gtx').write_bytes(b'grid')
    (root/'position.conf').write_bytes(b'never transfer')
    (root/'.old').mkdir()
    (root/'.old/history').write_bytes(b'preserved')
    rtc = init/'S99y-ascent-rtc'
    rtc.write_bytes(b'rtc')
    bridge = root/'S99ztracker'
    settings = release/'receiver/S99ztracker-settings'
    for hook, name in ((bridge, 'bridge'), (settings, 'settings')):
        hook.write_text(f'''#!/bin/sh
test ! -f "{tmp_path}/{name}-fail-$1" || exit 2
echo "{name} $1" >> "{tmp_path}/log"
echo hook-output
case "$1" in
start) touch "{runtime}/{name}";;
stop) rm -f "{runtime}/{name}";;
esac
''')
        hook.chmod(0o700)
        (runtime/name).touch()
    (init/bridge.name).symlink_to(bridge)
    (init/settings.name).symlink_to(root/'station-settings/current/receiver'/settings.name)
    for name in ('tracker-ingress','uart-session','python/bin/python3.11','python/lib/a.py','deps/a.py','host/b.py'):
        path = root/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(b'synthetic')
        path.chmod(0o700)
    cache = root/'python/lib/__pycache__/a.cpython-311.pyc'
    cache.parent.mkdir(parents=True)
    cache.write_bytes(b'discarded cache')
    manifest = sorted((p.relative_to(root).as_posix(),sha256(p.read_bytes()).hexdigest())
                      for p in root.rglob('*') if p.is_file() and p != cache
                      and p.relative_to(root).parts[0] in tr._ROOTS.split())
    tree = sha256(''.join(f'{value}  {name}\n' for name,value in manifest).encode()).hexdigest()
    monkeypatch.setattr(tr,'_TREE',tree)
    folders = sorted(p.relative_to(root).as_posix() for p in root.rglob('*')
                     if p.is_dir() and not p.is_symlink() and p.name != '__pycache__'
                     and p.relative_to(root).parts[0] in tr._ROOTS.split())
    monkeypatch.setattr(tr,'_DIRECTORIES',sha256(''.join(k+'\n' for k in folders).encode()).hexdigest())
    monkeypatch.setattr(tr,'_LINKS',{'station-settings/current':tr._CURRENT})
    def command(boot,action,data=None):
        return adapt(tr._command(boot, action, data))

    def adapt(raw):
        text = raw[raw.index('set -eu'):]
        if raw.startswith('set -e\n(\n'):
            text = 'set -e\n(\n' + text
        text = text[:text.index('check_system()')] + '''
check_system() { test "$(cat "$init/S99y-ascent-rtc")" = rtc; }
check_data() { test "$(cat "$1/position.conf")" = "never transfer"; }
''' + text[text.index('links()'):]
        text = text[:text.index('healthy()')] + '''
uart_released() { seen=yes; }
healthy() { test -f "$run/bridge" && test -f "$run/settings"; }
idle() { test ! -f "$run/bridge" && test ! -f "$run/settings" && test ! -e "$run/foreign"; }
''' + text[text.index('unbound_socket()'):]
        return (text.replace('/usrdata/ascent/widgets',str(base)).replace('/etc/init.d',str(init))
                .replace('/tmp/ascent-tracker',str(runtime)).replace(' -eq 6\n',' -eq 1\n')
                .replace(' -eq 701\n',f' -eq {len(manifest)}\n')
                .replace('$3!=0',f'$3!={os.getuid()}').replace('sync\n',':\n'))
    def execute(action,data=None):
        script=command(BOOT, action, data)
        return subprocess.run(['sh','-c',script],input=data,capture_output=True,timeout=8)
    return SimpleNamespace(**locals())


def _backup(rig):
    result = rig.execute('backup')
    assert result.returncode == 0, result.stderr
    archive=tr._bundle(result.stdout)
    path=tr._persist(rig.tmp_path,archive)
    assert tr._load(path)==archive
    raw=tr.gzip.decompress(archive)
    assert b'never transfer' not in raw and b'discarded cache' not in raw and b'preserved' not in raw
    return archive


def test_repeated_true_removal_and_independent_restore(rig):
    for _ in range(3):
        archive=_backup(rig)
        removed=rig.execute('unload')
        assert removed.returncode == 0 and removed.stdout == b'TRACKER_UNLOADED\n',removed.stderr
        assert not rig.root.exists() and not list(rig.init.glob('S99ztracker*'))
        assert not any((rig.held/k).exists() for k in tr._ROOTS.split())
        assert (rig.held/'position.conf').read_bytes()==b'never transfer'
        assert (rig.held/'.old/history').read_bytes()==b'preserved'
        restored=rig.execute('restore',archive)
        assert restored.returncode == 0 and restored.stdout==b'TRACKER_RESTORED\n',restored.stderr
        assert not rig.cache.exists() and not rig.held.exists()
        assert (rig.root/'data/egm96_15.gtx').read_bytes()==b'grid'
        assert rig.rtc.read_bytes()==b'rtc'
    assert (rig.tmp_path/'log').read_text().splitlines()==[
        'settings stop','bridge stop','bridge start','settings start']*3


def test_modified_runtime_rejected_before_stopping(rig):
    (rig.root/'deps/unknown').touch()
    assert rig.execute('unload').returncode
    assert not (rig.tmp_path/'log').exists()


def test_altered_live_symlink_rejected(rig):
    link=rig.root/'station-settings/current'
    link.unlink()
    link.symlink_to(rig.release)
    assert rig.execute('backup').returncode
    assert not (rig.tmp_path/'log').exists()


def test_failed_stop_restarts_both_without_deleting(rig):
    (rig.tmp_path/'bridge-fail-stop').touch()
    result = rig.execute('unload')
    assert result.returncode == 75 and result.stdout == b'TRACKER_ROLLED_BACK:bridge\n'
    assert rig.bridge.exists() and (rig.runtime/'bridge').exists() and (rig.runtime/'settings').exists()
    assert (rig.init/rig.settings.name).exists()


def test_foreign_uart_and_tampered_archive_cannot_restore(rig):
    data=_backup(rig)
    assert rig.execute('unload').returncode==0
    (rig.runtime/'foreign').touch()
    assert rig.execute('restore',data).returncode
    assert not rig.root.exists()
    (rig.runtime/'foreign').unlink()
    result=subprocess.run(['sh','-c',rig.command(BOOT,'restore',data)],input=data[:-2],capture_output=True)
    assert result.returncode and not rig.root.exists()
    assert rig.execute('restore',data).returncode==0


def test_host_rejects_unapproved_backup_and_stale_boot(rig):
    data=_backup(rig)
    with pytest.raises(tr.AccessDenied):
        tr._command(None,'unload')
    with pytest.raises(tr.AccessDenied):
        tr._command(BOOT+'; false','unload')
    (rig.root/'deps/a.py').write_bytes(b'changed')
    other=subprocess.check_output(['tar','czf','-',*tr._ROOTS.split()],cwd=rig.root)
    with pytest.raises(tr.AccessDenied):
        tr._bundle(other)
    path=tr._persist(rig.tmp_path,data)
    path.write_bytes(b'corrupt')
    with pytest.raises(tr.AccessDenied):
        tr._load(path)


def test_interrupted_before_and_during_directory_moves(rig):
    data = _backup(rig)
    for boundary in ('rm "$settings"', 'mv -T "$root" "$held"', 'mv -T "$held/$file" "$retired/$file"'):
        script = rig.command(BOOT, 'unload', None).replace(boundary, boundary + '; kill -KILL $$', 1)
        result = subprocess.run(['sh', '-c', script],capture_output=True)
        assert result.returncode != 0
        result = rig.execute('restore',data)
        assert result.returncode == 0, result.stderr
        assert rig.settings.exists() and rig.bridge.exists()
        assert (rig.root/'position.conf').read_bytes()==b'never transfer'


def test_interrupted_restore_never_executes_mixed_tree(rig):
    data = _backup(rig)
    assert rig.execute('unload').returncode == 0
    (rig.held/'tracker-ingress').write_bytes(b'unverified')
    assert rig.execute('restore',data).returncode
    assert not rig.root.exists() and not (rig.init/rig.bridge.name).exists()
    assert (rig.held/'tracker-ingress').read_bytes()==b'unverified'


def test_rejected_start_keeps_recoverable_settings(rig):
    data = _backup(rig)
    assert rig.execute('unload').returncode == 0
    marker=rig.tmp_path/'settings-fail-start'
    marker.touch()
    assert rig.execute('restore',data).returncode
    assert (rig.held/'position.conf').read_bytes()==b'never transfer'
    marker.unlink()
    assert rig.execute('restore',data).returncode==0


def _fixture_request(command, data):
    # The Max SSH server rejects the full inline unload before it can run.
    assert len(command.encode("ascii")) < 512 and data
    if data:
        # Only adapt a validated script, keeping the binary archive intact.
        size = int(command.split('count=')[1].split()[0])
        script, archive = data[:size].decode('ascii'), data[size:]
        assert len(command) < 512 and BOOT in script
        assert tr._restore_stream(script, archive) == (command, data)
        return script, archive
    return command, data


def test_framed_script_preserves_binary_payload_and_rejects_changed_prefix():
    command = 'set -eu\n' + '# verified script\n' * 900 + 'cat\n\n'
    archive = bytes(range(256)) * 40
    launcher, data = tr._restore_stream(command, archive)
    assert len(launcher) < 512 and len(command) > 12458

    def run(payload):
        return subprocess.run(['sh', '-c', launcher], input=payload, capture_output=True, timeout=8)

    result = run(data)
    assert result.returncode == 0 and result.stdout == archive
    for bad in (data[:15], b'x' + data[1:], data[:2] + b'\x00' + data[3:]):
        result = run(bad)
        assert result.returncode != 0 and not result.stdout


def test_host_transfer_rechecks_receiver_and_receipt(rig,monkeypatch):
    from unittest.mock import Mock
    target=SimpleNamespace(device_name='Ascent_VRX_max_WF',serial_number='fixture',binding='test',
                           hardware='Ascent-VRX-Max-V2.2-10.0',firmware='Ascent_VRX_Max_19_2_17')
    service=Mock()
    service._selector.capture.return_value=target
    service._widget_target_document.return_value='approved'
    @contextmanager
    def session(*args,**kwargs):
        yield Mock()
    service.enrolled=session
    @contextmanager
    def channel(*args,**kwargs):
        assert kwargs["channel_timeout"] == 70
        yield ['ssh'], {}
    service._transport._authenticated_args=channel
    calls=[]
    def transfer(args,env,source,timeout,limit):
        script, payload = _fixture_request(args[-1], source.read() or None)
        assert BOOT in script and timeout == 65
        action='restore' if payload else 'unload' if 'TRACKER_UNLOADED' in script else 'backup'
        if 'TRACKER_REHEARSED' in script:
            action='rehearse'
        calls.append(action)
        result=rig.execute(action,payload or None)
        assert len(result.stdout) < limit
        receipt = script.splitlines()[-1].removeprefix('echo ')
        suffix = (receipt + '\n').encode() if receipt.startswith('AC_TRACKER_DONE_') else b''
        return result.returncode, result.stdout + suffix
    monkeypatch.setattr(tr, '_capture_keyscan',transfer)
    reviewed=('test','approved')
    path=tr.run(service,reviewed,BOOT,'unload',rig.tmp_path)
    assert path.is_file() and calls==['backup','rehearse','unload']
    tr.run(service,reviewed,BOOT,'restore',path)
    assert calls[-1]=='restore' and rig.bridge.exists()
    target.firmware='unknown'
    with pytest.raises(tr.AccessDenied):
        tr.run(service,reviewed,BOOT,'unload',rig.tmp_path)
    assert calls==['backup','rehearse','unload','restore']


def test_rehearsal_checks_extraction_before_live_stop(rig):
    data = _backup(rig)
    result = rig.execute('rehearse', data)
    assert result.returncode == 0 and result.stdout == b'TRACKER_REHEARSED\n', result.stderr
    command = rig.command(BOOT, 'rehearse', data)
    for script, payload in ((command, data[:-1]), (command.replace('tar xzf', 'false'), data),
                            (command.replace('test "$available" -ge 4096', 'false'), data)):
        result = subprocess.run(['sh', '-c', script], input=payload, capture_output=True)
        assert result.returncode != 0 and not result.stdout
        assert rig.bridge.exists() and rig.settings.exists() and not rig.held.exists()
        assert not list(rig.base.glob('.restore-tracker.*'))


def test_rehearsal_accounts_for_reclaimed_space_before_unload(rig):
    data = _backup(rig)
    command = rig.command(BOOT, 'rehearse', data)
    command = command.replace('available=$(free_kib "$base")', 'available=7664')
    command = command.replace('reclaimed=$(cd "$root" && du -sk $files', 'reclaimed=$(echo 35500')
    result = subprocess.run(['sh', '-c', command], input=data, capture_output=True)
    assert result.returncode == 0, result.stderr
    result = subprocess.run(['sh', '-c', command.replace('echo 35500', 'echo 4000')],
                            input=data, capture_output=True)
    assert result.returncode and rig.bridge.exists()
    assert rig.execute('unload').returncode == 0
    restore = rig.command(BOOT, 'restore', data).replace('$(free_kib "$base")', '38000')
    assert subprocess.run(['sh', '-c', restore], input=data, capture_output=True).returncode
    assert rig.held.exists() and not rig.root.exists()
    assert rig.execute('restore', data).returncode == 0


def _interrupted_retirement(rig, boundary):
    archive = _backup(rig)
    script = rig.command(BOOT, 'unload').replace(boundary, boundary + '; kill -KILL $$', 1)
    assert subprocess.run(['sh', '-c', script], capture_output=True).returncode != 0
    return archive


@pytest.mark.parametrize('boundary', [
    'mv -T "$held/$file" "$retired/$file"', 'verify "$retired"', 'rm -rf "$retired/$file"'])
def test_retired_survivors_are_checked_and_next_unload_remains_possible(rig, boundary):
    archive = _interrupted_retirement(rig, boundary)
    retired = rig.base/'.tracker-retired'
    assert retired.is_dir()
    restored = rig.execute('restore', archive)
    assert not restored.returncode, restored.stderr
    assert not retired.exists()
    assert (rig.root/'position.conf').read_bytes() == b'never transfer'
    assert (rig.root/'.old/history').read_bytes() == b'preserved'
    assert (rig.root/'data/egm96_15.gtx').read_bytes() == b'grid'
    assert rig.execute('unload').returncode == 0
    assert rig.execute('restore', archive).returncode == 0


def test_foreign_retired_fragments_and_uart_owner_are_preserved(rig):
    archive = _interrupted_retirement(rig, 'verify "$retired"')
    retired = rig.base/'.tracker-retired'
    for path in (retired/'extra', retired/'deps/extra', retired/'python/lib/__pycache__/user.cpython-311.pyc',
                 rig.runtime/'foreign',
                 rig.init/'.acplus-tracker-paused', rig.held/'host'):
        path.write_bytes(b'private')
        assert rig.execute('restore', archive).returncode != 0
        assert path.read_bytes() == b'private'
        assert (retired/'S99ztracker').exists() and not rig.root.exists()
        path.unlink()
    link = retired/'host/link'
    link.symlink_to(rig.held)
    assert rig.execute('restore', archive).returncode != 0 and link.is_symlink()
    link.unlink()
    (retired/'host/b.py').write_bytes(b'modified')
    assert rig.execute('restore', archive).returncode != 0
    assert (retired/'host/b.py').read_bytes() == b'modified'
    assert (rig.held/'position.conf').read_bytes() == b'never transfer'
    assert not (rig.init/rig.bridge.name).exists()


def test_already_running_with_retired_bytes_does_not_restart_station(rig):
    archive = _backup(rig)
    retired = rig.base/'.tracker-retired'
    retired.mkdir()
    (retired/'tracker-ingress').write_bytes((rig.root/'tracker-ingress').read_bytes())
    assert rig.execute('restore', archive).returncode == 0
    assert not retired.exists() and not (rig.tmp_path/'log').exists()
    assert rig.execute('unload').returncode == 0


@pytest.mark.parametrize('boundary', [
    None, 'mv -T "$root" "$held"', 'mv -T "$held/$file" "$retired/$file"',
    'verify "$retired"', 'rm -rf "$retired/$file"'])
def test_manager_observes_real_interrupted_shell_then_recovers_and_unloads(rig, monkeypatch, boundary):
    from contextlib import nullcontext
    from unittest.mock import Mock
    from ascent_core import tracker_station as station

    receiver = dict(device_name='Ascent_VRX_Max_WF', firmware='Ascent_VRX_Max_19_2_17',
                    hardware='Ascent-VRX-Max-V2.2-10.0', serial_number='fixture-only', device_id='local')
    target = SimpleNamespace(binding=7, **receiver)
    reviewed = (target.binding, receiver)
    service = Mock()
    service._selector.capture.return_value = target
    service._widget_target_document.return_value = receiver
    service.enrolled.return_value = nullcontext(Mock())
    service._transport._authenticated_args.side_effect = lambda *args, **kwargs: nullcontext((['ssh'], {}))

    def read(enrollment, target, body, timeout):
        assert BOOT in body
        result = subprocess.run(['sh', '-c', '(\n' + rig.adapt(body)], text=True,
                                capture_output=True, timeout=8)
        return {'rc': result.returncode, 'stdout': result.stdout}, {'boot_id': BOOT}

    def transfer(args, env, source, timeout, limit):
        script, payload = _fixture_request(args[-1], source.read())
        assert BOOT in script
        result = subprocess.run(['sh', '-c', rig.adapt(script)], input=payload,
                                capture_output=True, timeout=8)
        return result.returncode, result.stdout

    service._read_widget_session.side_effect = read
    monkeypatch.setattr(tr, '_capture_keyscan', transfer)
    monkeypatch.setattr(station, '_desktop', lambda library: True)
    if boundary is not None:
        from ascent_core import tracker_payload as stage
        monkeypatch.setattr(stage, '_LINKS', tr._LINKS)
        expected, _ = _candidate(rig, _backup(rig))
        monkeypatch.setattr(station, 'PACKAGED', expected)
        # A registered newer package must not hide legacy retirement recovery.
        monkeypatch.setattr(station, 'EXTRA_INVENTORIES', {'0.2.1': expected})
        monkeypatch.setattr(station, '_imported', lambda library, version=None: None if version else b'approved')
    else:
        boundary = 'mv -T "$held/$file" "$retired/$file"'
    data = _interrupted_retirement(rig, boundary)
    tr._persist(station._private(rig.tmp_path, receiver, create=True), data)

    def observe(state):
        return station.observation(service, reviewed, BOOT, state, rig.tmp_path, rig.tmp_path)

    def apply(action):
        station.apply(service, reviewed, BOOT, action, rig.tmp_path, rig.tmp_path)

    absent = {'state': 'absent'}
    assert observe(absent) == {'state': 'interrupted', 'station_action': 'recover'}
    (rig.runtime/'foreign').touch()
    assert observe(absent) == absent
    with pytest.raises(tr.AccessDenied):
        apply('recover')
    (rig.runtime/'foreign').unlink()
    apply('recover')
    assert observe(dict(state='running', legacy=True, startup=True))['station_action'] == 'unload'
    apply('unload')
    assert observe(absent)['station_action'] == 'install'
    apply('install')
    assert (rig.root/'position.conf').read_bytes() == b'never transfer'


def test_uart_owner_is_checked_even_without_lockfile(tmp_path):
    uart = tmp_path/'tty'
    uart.touch()
    owner = tmp_path/'proc/111/fd/4'
    owner.parent.mkdir(parents=True)
    owner.symlink_to(uart)
    code = tr._COMMON[tr._COMMON.index('exclusive_uart()'):tr._COMMON.index('idle()')]
    code = code.replace('/proc/', str(tmp_path/'proc')+'/').replace('/dev/ttyS0', str(uart))

    def exclusive(path):
        return subprocess.run(['sh', '-c', code + 'exclusive_uart "$1"', 'sh', str(path)]).returncode == 0

    assert exclusive(owner) and not exclusive('')
    (owner.parent/'5').symlink_to(uart)
    assert not exclusive(owner)


def test_only_closed_panel_sockets_can_be_cleaned(tmp_path):
    path = tmp_path/'panel-reply.sock'
    code = tr._COMMON[tr._COMMON.index('unbound_socket()'):tr._COMMON.index('start()')]

    def allowed():
        return subprocess.run(['sh', '-c', code + 'run=$1; unbound_socket "$2"',
                               'sh', str(tmp_path), str(path)]).returncode == 0

    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as server:
        server.bind(str(path))
        assert not allowed()
    assert allowed()
    code = code.replace('/proc/net/unix', '/dev/null')
    assert not allowed()
    code = code.replace('/dev/null', '/proc/net/unix')
    path.rename(tmp_path/'other')
    path.symlink_to(tmp_path/'other')
    assert not allowed()
    path.unlink()
    path.touch()
    assert not allowed()


def test_idle_accepts_only_stock_display_handback(tmp_path):
    uart = tmp_path/'tty'
    uart.touch()
    gui = tmp_path/'GlassesUI'
    gui.touch(mode=0o755)
    proc = tmp_path/'proc/111'
    owner = proc/'fd/4'
    owner.parent.mkdir(parents=True)
    code = tr._COMMON[tr._COMMON.index('uart_released()'):tr._COMMON.index('idle()')]
    code = code.replace('/proc/', str(tmp_path/'proc')+'/').replace('/dev/ttyS0', str(uart))
    code = code.replace('/ar8030soc/GlassesUI', str(gui))

    def released():
        return subprocess.run(['sh', '-c', code + 'uart_released']).returncode == 0

    assert released()
    owner.symlink_to(uart)
    assert not released()
    foreign = tmp_path/'other/GlassesUI'
    foreign.parent.mkdir()
    foreign.touch(mode=0o755)
    (proc/'exe').symlink_to(foreign)
    assert not released()
    (proc/'exe').unlink()
    (proc/'exe').symlink_to(gui)
    assert released()
    (owner.parent/'5').symlink_to(uart)
    assert not released()
    (owner.parent/'5').unlink()
    gui.unlink()
    gui.symlink_to(foreign)
    assert not released()


def test_compressed_volume_restore_checks_mount_and_actual_free_space(rig):
    data = _backup(rig)
    assert rig.execute('unload').returncode == 0
    mounts = rig.tmp_path/'mounts'
    script = rig.command(BOOT, 'restore', data).replace('/proc/mounts', str(mounts))
    script = script.replace('$(free_kib "$base")', '27860')

    def attempt(text):
        return subprocess.run(['sh', '-c', text], input=data, capture_output=True)

    mounts.write_text(f'ubi / ubifs rw 0 0\nvol {rig.base} ext4 rw 0 0\n')
    assert attempt(script).returncode
    mounts.write_text('ubi / ubifs rw 0 0\n')
    assert attempt(script.replace('27860', '24000')).returncode
    assert attempt(script.replace('test "27860"', 'test "3000"')).returncode
    assert not rig.root.exists() and not (rig.held/'S99ztracker').exists()
    assert attempt(script).returncode == 0
    assert rig.root.exists()


def _candidate(rig, legacy):
    """A changed settings release plus changed runtime, with no operator data."""
    from ascent_core import tracker_payload as stage
    current = 'c' * 64
    files = {}
    with tr.tarfile.open(fileobj=tr.io.BytesIO(legacy), mode='r:gz') as tar:
        for info in tar:
            if info.isfile():
                files[info.name.replace(tr._CURRENT, current)] = tar.extractfile(info).read(), info.mode
    files['host/b.py'] = b'changed runtime', 0o600
    files['host/new.py'] = b'new file', 0o600
    links = {'station-settings/current': current}
    return stage._inventory(files, links, current), stage._encode(files, links)


def _candidate_step(rig, action, candidate, *, interrupt=None):
    inventory, archive = candidate
    if action == 'rehearse':
        script = tr._command(BOOT, action, archive, incoming=inventory)
    else:
        if action != 'restore':
            archive = None
        script = tr._command(BOOT, action, archive, inventory=inventory)
    if interrupt:
        assert script.count(interrupt) == 1
        script = script.replace(interrupt, interrupt + '\nexit 91')
    return subprocess.run(['sh', '-ec', rig.adapt(script)], input=archive, capture_output=True, timeout=10)


def test_migration_rehearsal_preservation_and_rollback(rig, monkeypatch):
    from ascent_core import tracker_payload as stage
    monkeypatch.setattr(stage, '_LINKS', tr._LINKS)
    original = _backup(rig)
    candidate = _candidate(rig, original)
    neighbours = [rig.base / name for name in ('netrunner', 'picker', 'mapster', 'widget-deps', 'panel-provider')]
    for neighbour in neighbours:
        neighbour.write_bytes(b'neighbour')
    assert _candidate_step(rig, 'rehearse', candidate).returncode == 0
    assert not (rig.tmp_path / 'log').exists()
    assert rig.execute('unload').returncode == 0
    assert _candidate_step(rig, 'restore', candidate).returncode == 0
    assert (rig.root / 'position.conf').read_bytes() == b'never transfer'
    assert (rig.root / 'data/egm96_15.gtx').read_bytes() == b'grid'
    assert (rig.root / 'host/b.py').read_bytes() == b'changed runtime'
    assert (rig.root / 'station-settings/current').readlink().name == candidate[0].current
    assert rig.execute('unload').returncode != 0
    assert _candidate_step(rig, 'unload', candidate).returncode == 0
    assert rig.execute('restore', original).returncode == 0
    assert (rig.root / 'position.conf').read_bytes() == b'never transfer'
    assert (rig.root / 'host/b.py').read_bytes() == b'synthetic'
    assert not (rig.root / 'host/new.py').exists()
    assert all(n.read_bytes() == b'neighbour' for n in neighbours)


@pytest.mark.parametrize('boundary', ['mv -T "$stage/$file" "$held/$file"', 'mv -T "$held" "$root"',
                                     'ln -s "$root/S99ztracker" "$main"\nln -s "$target" "$settings"\nsync',
                                     'mv -T "$held" "$root"\nln -s "$root/S99ztracker" "$main"'])
def test_candidate_interruption_recovers_only_matching_tree(rig, monkeypatch, boundary):
    from ascent_core import tracker_payload as stage
    monkeypatch.setattr(stage, '_LINKS', tr._LINKS)
    original = _backup(rig)
    candidate = _candidate(rig, original)
    assert rig.execute('unload').returncode == 0
    assert _candidate_step(rig, 'restore', candidate, interrupt=boundary).returncode == 91
    assert not (rig.runtime / 'bridge').exists()
    assert _candidate_step(rig, 'restore', candidate).returncode == 0
    assert (rig.root / 'position.conf').read_bytes() == b'never transfer'
    assert (rig.root / 'host/new.py').read_bytes() == b'new file'


def test_empty_station_seed_and_install_keeps_elevation_unset(rig, monkeypatch):
    from ascent_core import tracker_payload as stage
    monkeypatch.setattr(stage, '_LINKS', tr._LINKS)
    monkeypatch.setattr(tr, '_GRID', sha256(b'grid').hexdigest())
    candidate = _candidate(rig, _backup(rig))
    assert rig.execute('unload').returncode == 0
    # Retain the fixture outside the simulated target to model a clean install.
    rig.held.rename(rig.tmp_path / 'original')

    def fresh(script, data):
        check = script[script.index('check_data()'):script.index('links()')]
        adapted = rig.adapt(script)
        adapted = adapted[:adapted.index('check_data()')] + check + adapted[adapted.index('links()'):]
        return subprocess.run(['sh', '-ec', adapted], input=data, capture_output=True, timeout=10)

    seed = tr._seed_command(BOOT, candidate[0], b'grid')
    assert fresh(seed.replace('-ge 45056', '-ge 999999999999'), b'grid').returncode
    assert fresh(seed, b'wrong grid').returncode
    assert not rig.held.exists()
    assert fresh(seed, b'grid').returncode == 0
    assert fresh(seed, b'grid').returncode
    assert not (rig.held / 'position.conf').exists()
    install = tr._command(BOOT, 'restore', candidate[1], inventory=candidate[0])
    result = fresh(install, candidate[1])
    assert result.returncode == 0, result.stderr
    assert not (rig.root / 'position.conf').exists()
    assert (rig.root / 'data/egm96_15.gtx').read_bytes() == b'grid'
    assert (rig.runtime / 'bridge').exists() and (rig.runtime / 'settings').exists()
    assert fresh(seed, b'grid').returncode


def test_candidate_space_and_failed_start_preserve_the_original(rig, monkeypatch):
    from ascent_core import tracker_payload as stage
    monkeypatch.setattr(stage, '_LINKS', tr._LINKS)
    original = _backup(rig)
    inventory, archive = candidate = _candidate(rig, original)
    cmd = tr._command(BOOT, 'rehearse', archive, incoming=inventory)
    low = rig.adapt(cmd).replace('available=$(free_kib "$base")', 'available=4095')
    assert subprocess.run(['sh', '-ec', low], input=archive, capture_output=True).returncode
    assert not (rig.tmp_path / 'log').exists()
    assert _backup(rig) == original
    assert rig.execute('unload').returncode == 0
    failure = rig.tmp_path / 'settings-fail-start'
    failure.touch()
    assert _candidate_step(rig, 'restore', candidate).returncode != 0
    assert (rig.held / 'position.conf').read_bytes() == b'never transfer'
    assert not rig.root.exists()
    assert rig.execute('restore', original).returncode != 0
    assert (rig.held / 'host/new.py').read_bytes() == b'new file'
    rollback = rig.adapt(tr._rollback_parked(BOOT, inventory, original))
    assert subprocess.run(['sh', '-ec', rollback], input=original[:-30], capture_output=True).returncode
    assert (rig.held / 'host/new.py').read_bytes() == b'new file'
    (rig.held / 'host/foreign').touch()
    assert subprocess.run(['sh', '-ec', rollback], input=original, capture_output=True).returncode
    assert (rig.held / 'host/foreign').exists()
    (rig.held / 'host/foreign').unlink()
    failure.unlink()
    result = subprocess.run(['sh', '-ec', rollback], input=original, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout == b'TRACKER_RESTORED\n'
    assert _backup(rig) == original
    assert (rig.root / 'position.conf').read_bytes() == b'never transfer'


def _manager_shell(rig, monkeypatch, receiver):
    from contextlib import nullcontext
    from unittest.mock import Mock
    from ascent_core import tracker_station as station
    target = SimpleNamespace(binding=7, **receiver)
    reviewed = (target.binding, receiver)
    service = Mock()
    service._selector.capture.return_value = target
    service._widget_target_document.return_value = receiver
    service.enrolled.return_value = nullcontext(Mock())
    service._transport._authenticated_args.side_effect = lambda *args, **kwargs: nullcontext((['ssh'], {}))

    def read(enrollment, target, body, timeout):
        assert BOOT in body
        result = subprocess.run(['sh', '-c', '(\n' + rig.adapt(body)], text=True,
                                capture_output=True, timeout=8)
        return {'rc': result.returncode, 'stdout': result.stdout}, {'boot_id': BOOT}

    def transfer(args, env, source, timeout, limit):
        script, payload = _fixture_request(args[-1], source.read())
        assert BOOT in script
        result = subprocess.run(['sh', '-c', rig.adapt(script)], input=payload,
                                capture_output=True, timeout=8)
        return result.returncode, result.stdout

    service._read_widget_session.side_effect = read
    monkeypatch.setattr(tr, '_capture_keyscan', transfer)
    monkeypatch.setattr(station, '_desktop', lambda library: True)
    return service, reviewed, transfer


@pytest.mark.parametrize('fault', ['none', 'reset_complete', 'timeout_unload', 'reset_partial', 'reset_stale', 'lost_unload', 'lost_restore', 'startup_failure', 'partial_removal'])
def test_package_manager_real_shell_boundary(rig, monkeypatch, fault):
    from ascent_core import tracker_station as station
    receiver = dict(device_name='Ascent_VRX_Max_WF', firmware='Ascent_VRX_Max_19_2_17',
                    hardware='Ascent-VRX-Max-V2.2-10.0', serial_number='fixture-only', device_id='local')
    service, reviewed, transfer = _manager_shell(rig, monkeypatch, receiver)
    from ascent_core import tracker_payload as stage, tracker_bench as bench
    monkeypatch.setattr(stage, '_LINKS', tr._LINKS)
    inventory, archive = _candidate(rig, _backup(rig))
    package = SimpleNamespace(inventory=inventory, application=archive, version=bench.STATION_VERSION,
                              profile='vrx.max.wf')
    monkeypatch.setattr(station, 'PACKAGED', inventory)
    monkeypatch.setattr(station, '_imported', lambda library, version=None: None if version else b'approved')
    monkeypatch.setattr(stage, 'prepare', lambda *a, **kw: package)
    original = transfer
    delivered = []

    def capture(args, env, source, timeout, limit):
        code, output = original(args, env, source, timeout, limit)
        if output.startswith(b'TRACKER_'):
            delivered.append(output.splitlines()[0])
        if output.startswith((b'TRACKER_REHEARSED', b'TRACKER_UNLOADED')):
            assert output.splitlines()[-1].startswith(b'AC_TRACKER_DONE_')
            if fault == 'reset_complete':
                return 255, output
            if output.startswith(b'TRACKER_UNLOADED'):
                if fault == 'timeout_unload':
                    raise tr.AccessDenied('SSH_OBSERVATION_TIMEOUT')
                if fault == 'reset_partial':
                    return 255, output[:-1]
                if fault == 'reset_stale':
                    return 255, output.splitlines()[0] + b'\nAC_TRACKER_DONE_' + b'0'*32 + b'\n'
        if (fault, output.partition(b'\n')[0]) in [('lost_unload', b'TRACKER_UNLOADED'),
                                      ('lost_restore', b'TRACKER_RESTORED')]:
            return 255, b''
        return code, output

    monkeypatch.setattr(tr, '_capture_keyscan', capture)
    root = rig.tmp_path

    def apply(action):
        station.apply_package(service, reviewed, BOOT, action, root, root)

    def observe(state):
        observed = station.observation(service, reviewed, BOOT, state, root, root)
        report = dict(receiver=receiver, receiver_session={'boot_id': BOOT, 'receiver_id': 'local'},
                      tracker_inventory=observed)
        return bench.receiver_lifecycle(report, [])['widgets']['tracker']

    live = dict(state='running', startup=True, legacy=True)
    assert observe(live)['operations']['update']['available']
    if fault == 'startup_failure':
        # Simulate the receiver parking an exact candidate after startup failure.
        marker = 'if ! start; then'
        assert marker in tr._RESTORE
        monkeypatch.setattr(tr, '_RESTORE', tr._RESTORE.replace(marker, 'if true; then'))
    fault_was_partial = fault == 'partial_removal'
    if fault in ('none', 'reset_complete') or fault_was_partial:
        apply('update')
    else:
        with pytest.raises(tr.AccessDenied) as failure:
            apply('update')
        if fault in ('timeout_unload', 'reset_partial', 'reset_stale', 'lost_unload'):
            assert 'TRACKER_UNLOAD_UNCONFIRMED' in str(failure.value)
    assert delivered.count(b'TRACKER_UNLOADED') == 1
    assert station._retained(station._private(root, receiver)).is_file()
    if fault == 'startup_failure':
        monkeypatch.setattr(tr, '_RESTORE', tr._RESTORE.replace('if true; then', marker))
        assert observe({'state': 'absent'})['operations']['rollback']['available']
        apply('rollback')
        assert (rig.root/'host/b.py').read_bytes() == b'synthetic'
        assert (rig.root/'position.conf').read_bytes() == b'never transfer'
        return
    if fault in ('lost_unload', 'timeout_unload', 'reset_partial', 'reset_stale'):
        assert not rig.root.exists()
        assert observe({'state': 'absent'})['operations']['load']['available']
        fault = 'none'
        apply('install')
    assert delivered.count(b'TRACKER_RESTORED') == 1
    fault = 'none'
    current = observe({'state': 'unknown'})
    assert current['receiver_payload_version'] == bench.STATION_VERSION
    assert current['operations']['unload']['available']
    assert not current['operations']['update']['available']
    if fault_was_partial:
        orig = tr._DETACH
        boundary = 'mv -T "$held/$file" "$retired/$file"'
        monkeypatch.setattr(tr, '_DETACH', orig.replace(boundary, boundary + '; exit 91', 1))
        with pytest.raises(tr.AccessDenied):
            apply('unload')
        monkeypatch.setattr(tr, '_DETACH', orig)
        assert (rig.base/'.tracker-package-retired').is_dir()
        interrupted = observe({'state': 'absent'})
        [offer] = interrupted['operations']['recover']['offers']
        assert offer['release_id'] == bench.STATION_RELEASE
        with pytest.raises(tr.AccessDenied):
            station.apply(service, reviewed, BOOT, 'recover', root, root)
        apply('recover')
        assert not (rig.base/'.tracker-package-retired').exists()
        assert (rig.root/'host/b.py').read_bytes() == b'changed runtime'
    apply('unload')
    assert not rig.root.exists() and (rig.held/'position.conf').read_bytes() == b'never transfer'
    apply('install')
    assert (rig.root/'host/b.py').read_bytes() == b'changed runtime'
    assert (rig.root/'position.conf').read_bytes() == b'never transfer'
    assert (rig.root/'.old/history').read_bytes() == b'preserved'
    assert rig.rtc.read_bytes() == b'rtc'


def test_wf_17_accepts_all_packaged_releases_for_rollback(tmp_path):
    from ascent_core import tracker_station as station, tracker_bench as bench
    receiver = dict(device_name='Ascent_VRX_max_WF', firmware='Ascent_VRX_Max_19_2_17',
                    hardware='Ascent-VRX-Max-V2.2-10.0', serial_number='fixture-only')
    assert station.legacy_supported(receiver)
    for version in ('0.2.0', '0.2.1', '0.2.2', '0.2.3'):
        assert station.package_supported(version, station.receiver_profile(receiver), receiver['firmware'])
        assert bench.manager_release_supported('tracker', 'install', 'tracker-max-wf-' + version)
        assert station._imported(tmp_path, version) is None


# Only these combinations need the additional dual-profile declaration.
@pytest.mark.parametrize('variant,board,release', [
    ('HF', 'V2.1-3.0', '14'), ('HF', 'V2.1-3.0', '17'),
    ('HF', 'V2.2-3.0', '14'), ('HF', 'V2.2-3.0', '17'),
    ('WF', 'V2.2-10.0', '14'),
])
def test_dual_profile_station_requires_signed_coverage(rig, monkeypatch, variant, board, release):
    from ascent_core import tracker_station as station, tracker_bench as bench, tracker_payload as stage

    receiver = dict(device_name='Ascent_VRX_Max_' + variant, firmware='Ascent_VRX_Max_19_2_' + release,
                    hardware='Ascent-VRX-Max-' + board, serial_number='fixture-only', device_id='local')
    profile = 'vrx.max.' + variant.lower()
    service, reviewed, _ = _manager_shell(rig, monkeypatch, receiver)
    assert station.receiver_profile(receiver) == profile
    wrong = '10.0' if variant == 'HF' else '3.0'
    assert station.receiver_profile(dict(receiver, hardware='Ascent-VRX-Max-V2.2-' + wrong)) is None
    assert station.receiver_profile(dict(receiver, device_name='Ascent_VRX_Max')) is None
    assert station.receiver_profile(dict(receiver, firmware='Ascent_VRX_Max_18_21_7')) is None
    root = rig.tmp_path
    version = '0.2.1'
    monkeypatch.setattr(stage, '_LINKS', tr._LINKS)
    inventory, archive = _candidate(rig, _backup(rig))
    monkeypatch.setattr(station, 'EXTRA_INVENTORIES', {version: inventory})
    monkeypatch.setitem(bench.STATION_PACKAGES, version, 'test.zip')
    release_row = dict(widget='tracker', version=version, package={'name': 'test.zip'})
    monkeypatch.setattr(bench, '_catalog_rows', lambda catalog: [release_row])
    monkeypatch.setattr(station, 'EXTRA_PROFILES', {version: frozenset({'vrx.max.wf'})})

    def observe(state):
        return station.observation(service, reviewed, BOOT, state, root, root)

    def apply(action, selected=version):
        station.apply_package(service, reviewed, BOOT, action, root, root, selected)

    absent = {'state': 'absent'}
    assert observe(absent) == absent
    for unsupported in (version, bench.STATION_VERSION):
        with pytest.raises(tr.AccessDenied, match='TRACKER_PROFILE_UNSUPPORTED'):
            apply('install', unsupported)
    with pytest.raises(tr.AccessDenied):
        station.apply(service, reviewed, BOOT, 'unload', root, root)
    with pytest.raises(tr.AccessDenied):
        tr.run(service, reviewed, BOOT, 'unload', root)
    wrong_package = SimpleNamespace(profile=profile, profiles=frozenset({'vrx.max.wf'}), inventory=inventory)
    with pytest.raises(tr.AccessDenied):
        tr.run(service, reviewed, BOOT, 'restore', None, station=wrong_package, before_unload=lambda _: None)
    service.enrolled.assert_not_called()

    monkeypatch.setitem(station.EXTRA_PROFILES, version, frozenset({'vrx.max.wf', 'vrx.max.hf'}))

    def imported(library, selected):
        assert selected == version
        return b'approved'

    def prepared(catalog, name, data, **kwargs):
        assert kwargs == {'profile': profile}
        return SimpleNamespace(inventory=inventory, application=archive, version=version,
                               profile=profile, profiles=station.EXTRA_PROFILES[version])

    monkeypatch.setattr(station, '_imported', imported)
    monkeypatch.setattr(stage, 'prepare', prepared)
    live = dict(state='running', startup=True, legacy=True)
    assert observe(live) == live
    with pytest.raises(tr.AccessDenied, match='TRACKER_PROFILE_UNSUPPORTED'):
        apply('update')
    assert rig.root.exists()
    # Start from a retained settings directory, with no installed release.
    assert rig.execute('unload').returncode == 0
    for _ in range(2):
        offered = observe(absent)
        assert offered['package_action'] == 'install' and offered['package_version'] == version
        report = dict(receiver=receiver, receiver_session={'boot_id': BOOT, 'receiver_id': 'local'},
                      tracker_inventory=offered)
        widget = bench.receiver_lifecycle(report, [])['widgets']['tracker']
        [load] = widget['operations']['load']['offers']
        assert load['release_id'] == 'tracker-max-' + variant.lower() + '-' + version
        apply('install')
        row = observe({'state': 'unknown'})
        assert row['version'] == version and row['alternatives'] == [version]
        with pytest.raises(tr.AccessDenied, match='TRACKER_PROFILE_UNSUPPORTED'):
            apply('rollback', bench.STATION_VERSION)
        apply('unload')
        assert (rig.held / 'position.conf').read_bytes() == b'never transfer'
        assert rig.rtc.read_bytes() == b'rtc'


@pytest.mark.skipif(not Path('/proc/self/fd').exists(), reason='Linux descriptor fixture')
@pytest.mark.parametrize('case', ['return', 'unknown', 'wrong_parent', 'other_owner',
                                  'wrong_stock', 'no_ack', 'timeout', 'replaced', 'late_replacement', 'wrong_bridge', 'bad_ack'])
def test_panel_status_handoff(tmp_path, case):
    import fcntl
    import time
    from ascent_core import tracker_station as station
    uart, gui, port = (tmp_path/name for name in ('tty', 'GlassesUI', 'lock'))
    uart.touch()
    gui.touch(mode=0o755)
    proc = tmp_path/'proc'
    for pid in ('21', '22', '23', '24'):
        (proc/pid/'fd').mkdir(parents=True)
    bridge = proc/'22'
    (bridge/'exe').write_bytes(b'other' if case == 'wrong_bridge' else b'bridge')
    (bridge/'status').write_text('PPid: 99\n' if case == 'wrong_parent' else 'PPid: 21\n')
    (bridge/'fd/5').symlink_to(uart)
    (proc/'21/fd/3').symlink_to(port)
    if case == 'other_owner':
        (proc/'24/fd/5').symlink_to(uart)
    # Use real lease descriptors and locks, with synthetic process identities.
    raw = station._package_probe(BOOT)
    assert 'panel_mode=observe' in raw
    assert 'panel_mode=restore' not in raw
    code = raw[raw.index('base=/usrdata'):raw.index('check_system()')]
    code += raw[raw.index('uart_released()'):raw.index('unbound_socket()')]
    code = (code.replace('/proc/', str(proc)+'/').replace(str(proc)+'/self/', '/proc/self/')
            .replace('/dev/ttyS0', str(uart)).replace('/ar8030soc/GlassesUI', str(gui))
            .replace('/tmp/esp/lock', str(port)).replace('/usrdata/ascent/widgets', str(tmp_path/'widgets'))
            .replace('/etc/init.d', str(tmp_path/'init')).replace('/tmp/ascent-tracker', str(tmp_path/'run'))
            .replace('42c3e80cf633d5918de717482d7124eca1523469e70b9e638dfa91df2e6714b0',
                     sha256(b'bridge').hexdigest()).replace('sleep 1', 'sleep .05'))
    if case == 'late_replacement':
        # Recreate the lease after the ACK has been read and before the
        # descriptor check completes. No reliance on process scheduling.
        edge = 'uart_released || return 1'
        assert code.count(edge) == 1
        code = code.replace(edge, edge + """
    echo foreign > "$port" """)
    # Observe the successful acquisition before probing it. Polling with a
    # shared lock can otherwise cause the real nonblocking writer to fail.
    lock = 'flock -nx 4 || return 1'
    assert code.count(lock) == 1
    code = code.replace(lock, lock + '\n    touch "$port.ready"')
    ready = port.with_suffix('.ready')
    # The independent service is absent in this synthetic handoff.
    code += '\nindependent_panel() { return 1; }\n'
    command = ['sh', '-ec', code + 'panel_mode=$1; idle', 'sh']
    with port.open('xb', buffering=0) as owner:
        owner.write(b'foreign\n' if case == 'unknown' else b'panel-status-v1:21:23\n')
        allowed = case not in ('unknown', 'wrong_parent', 'other_owner', 'wrong_bridge')
        assert (subprocess.run([*command, 'observe']).returncode == 0) == allowed
        assert subprocess.run([*command, 'closed']).returncode != 0
        if not allowed:
            assert subprocess.run([*command, 'restore']).returncode != 0
            return
        with subprocess.Popen([*command, 'restore']) as client:
            until = time.monotonic() + 3
            while not ready.exists():
                assert client.poll() is None and time.monotonic() < until
                time.sleep(.005)
            with pytest.raises(BlockingIOError):
                fcntl.flock(owner, fcntl.LOCK_SH | fcntl.LOCK_NB)
            if case != 'timeout':
                (bridge/'fd/5').unlink()
                port.unlink()
                stock = proc/('24' if case == 'wrong_stock' else '23')
                (stock/'exe').symlink_to(gui)
                (stock/'fd/5').symlink_to(uart)
                if case == 'replaced':
                    port.write_bytes(b'foreign\n')
                if case != 'no_ack':
                    if case == 'bad_ack':
                        owner.write(b'changed\n')
                    owner.write(b'stock-returned\n')
            assert (client.wait(timeout=3) == 0) == (case == 'return')
            if case in ('replaced', 'late_replacement'):
                assert port.read_bytes() == b'foreign\n'


def test_panel_signal_only_for_explicit_unload():
    service = SimpleNamespace(panel_status_enabled=lambda: True)
    for operation in ('update', 'switch', 'restore', 'rollback', 'seed'):
        assert not tr._after_unload(service, operation, 'unload', BOOT)
    assert not tr._after_unload(service, 'unload', 'backup', BOOT)
    for value in (False, None, 1):
        check = tr._after_unload(SimpleNamespace(panel_status_enabled=lambda: value), 'unload', 'unload', BOOT)
        assert 'resume_panel' not in check and 'flock' not in check
    for boot in (None, 'invalid'):
        with pytest.raises(tr.AccessDenied):
            tr._after_unload(service, 'unload', 'unload', boot)


@pytest.mark.parametrize('arm', ['missing', 'stale', 'foreign', 'link'])
def test_unload_preserves_receipt_with_no_valid_panel_session(rig, arm):
    service = SimpleNamespace(panel_status_enabled=lambda: True)
    path = rig.tmp_path / 'after-unload'
    if arm == 'link':
        path.symlink_to(rig.rtc)
    elif arm != 'missing':
        path.write_text(f"panel-wait-v1:{BOOT if arm == 'foreign' else 'old'}:99999999\n")
    signal = tr._after_unload(service, 'unload', 'unload', BOOT)
    script = rig.command(BOOT, 'unload') + signal.replace('/tmp/ascent-panel/after-unload', str(path))
    result = subprocess.run(['sh', '-c', script], capture_output=True, timeout=6, check=True)
    assert result.stdout == b'TRACKER_UNLOADED\n' + (b'' if arm == 'missing' else b'PANEL_UNCONFIRMED\n')
    assert rig.rtc.read_bytes() == b'rtc' and not rig.root.exists()
    assert (rig.held/'position.conf').read_bytes() == b'never transfer'


def test_stock_max_first_use_without_preinstalled_dependencies(tmp_path, monkeypatch):
    """Use actual status and seed shell including the RTC, directory and lock checks."""
    from ascent_core import tracker_station as station
    base = tmp_path/'widgets'
    init = tmp_path/'init'
    init.mkdir()
    hook = init/'S99y-ascent-rtc'
    version = '0.2.1'
    monkeypatch.setattr(tr, '_GRID', sha256(b'grid').hexdigest())
    probe = station._package_probe(BOOT, version)
    seed = tr._seed_command(BOOT, station._inventory(version), b'grid')

    def run(script, fs='ubifs', free=34084):
        body = script[script.index('set -eu'):]
        body = body[:body.index('idle()')] + 'idle() { :; }\n' + body[body.index('unbound_socket()'):]
        body = (body.replace('/usrdata/ascent/widgets', str(base)).replace('/etc/init.d', str(init))
                .replace('/proc/mounts', str(tmp_path/'mounts')).replace('sync\n', ':\n'))
        (tmp_path/'mounts').write_text(f'device / {fs} rw 0 0\n')
        preamble = f'uname() {{ echo aarch64; }}\ndf() {{ echo device 1 1 {free}; }}\n'
        return subprocess.run(['sh', '-ec', preamble+body], input=b'grid', capture_output=True, timeout=5)

    assert run(probe).stdout == b'TRACKER_BLANK\n'
    assert not base.exists() and not hook.exists()
    for script in (probe, seed):
        assert run(script, 'ext4').returncode
        assert run(script, free=30719).returncode
        hook.write_bytes(b'unrecognized')
        assert run(script).returncode
        hook.unlink()
    assert not base.exists()
    base.mkdir()
    lock = base/'.tracker-install.lock'
    lock.symlink_to(tmp_path/'missing')
    assert run(seed).returncode
    lock.unlink()
    (base/'tracker').mkdir()
    assert run(seed).returncode and not lock.exists()
    (base/'tracker').rmdir()
    base.rmdir()
    result = run(seed)
    assert result.stdout == b'TRACKER_SEEDED\n', result.stderr
    assert lock.is_file() and not hook.exists()
    assert run(seed).returncode
    assert (base/'.tracker-preserved/data/egm96_15.gtx').read_bytes() == b'grid'


def test_stock_panel_station_health_is_bound_to_verified_release(tmp_path):
    import socket
    import subprocess
    from ascent_core import tracker_recovery as recovery, tracker_station as station

    root = tmp_path / 'tracker'
    run = tmp_path / 'run'
    run.mkdir()
    (run / 'bridge.pid').write_text('101')
    (run / 'settings.pid').write_text('102')
    (run / 'status.json').write_text('{}')
    for pid, exe, args in [
            ('101', 'python/bin/python3.11', 'host/receiver_ingress.py'),
            ('102', 'python/bin/python3.11', 'station-settings/current/host/station_supervisor.py'),
            ('103', 'tracker-ingress', '--no-panel')]:
        proc = tmp_path / 'proc' / pid
        proc.mkdir(parents=True)
        (proc / 'exe').symlink_to(root / exe)
        argument = args if args.startswith('--') else str(root / args)
        (proc / 'cmdline').write_bytes(f'{root / exe}\0{argument}\0'.encode())
    parent = proc / 'status'
    parent.write_text('PPid: 101\n')

    def healthy(inventory):
        text = recovery._verification_script(inventory)
        functions = text[text.index('absent()'):text.index('digest()')]
        functions += text[text.index('healthy()'):text.index('panel_handoff()')]
        script = 'run=run; port=lease; root="$PWD/tracker"\n' + functions.replace('/proc/', './proc/')
        return subprocess.run(['sh', '-c', script + '\nhealthy'], cwd=tmp_path).returncode == 0

    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as station_socket:
        station_socket.bind(str(run / 'panel-station.sock'))
        from dataclasses import replace
        assert healthy(recovery.OPTIONAL_STATION)
        next_release = replace(recovery.OPTIONAL_STATION, tree='a' * 64)
        assert healthy(next_release)
        assert not healthy(replace(next_release, optional_panel=False))
        assert not healthy(station.DUAL_STATION)
        assert not healthy(station.PACKAGED)
        parent.write_text('PPid: 999\n')
        assert not healthy(recovery.OPTIONAL_STATION)
        parent.write_text('PPid: 101\n')
        (run / 'panel-reply.sock').touch()
        assert not healthy(recovery.OPTIONAL_STATION)
        (run / 'panel-reply.sock').unlink()
        (proc / 'cmdline').write_bytes(b'other\0--no-panel\0')
        assert not healthy(recovery.OPTIONAL_STATION)


def test_station_rehearsal_uses_restore_floor_only_for_packaged_ubifs(rig):
    data = _backup(rig)
    legacy = rig.command(BOOT, 'rehearse', data)
    inventory = tr.StationInventory(tr._TREE, tr._DIRECTORIES, tr._CURRENT, len(rig.manifest))
    legacy_data = data
    data = tr._bundle(data, inventory=inventory)
    packaged = rig.adapt(tr._command(BOOT, 'rehearse', data, inventory=inventory))
    mounts = rig.tmp_path / 'simulated-mounts'

    def run(script, filesystem, available):
        payload = legacy_data if script == legacy else data
        mounts.write_text(f'ubi / {filesystem} rw 0 0\\n')
        script = script.replace('/proc/mounts', str(mounts))
        script = script.replace('available=$(free_kib "$base")', f'available={available}')
        script = script.replace('reclaimed=$(cd "$root" && du -sk $files', 'reclaimed=$(echo 20480')
        return subprocess.run(['sh', '-c', script], input=payload, capture_output=True)

    assert run(legacy, 'ubifs', 7664).returncode == 81
    assert run(packaged, 'ext4', 7664).returncode == 81
    assert run(packaged, 'ubifs', 4095).returncode == 81
    checked = run(packaged, 'ubifs', 7664)
    assert checked.returncode == 0, checked.stderr
    assert checked.stdout == b'TRACKER_REHEARSED\n'
    assert rig.bridge.exists() and rig.settings.exists() and not rig.held.exists()

@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("owner", ["stock", "delayed", "none", "foreign", "double", "locked"])
def test_standalone_unload_checks_stock_return_without_replaying(rig, enabled, owner):
    """No independent display request. An empty UART is safe to retire but proves no handback."""
    tmp = rig.tmp_path
    gui = tmp / "GlassesUI"
    gui.touch(mode=0o700)
    port = tmp / "ttyS0"
    port.touch()
    proc = tmp / "proc/123"
    (proc / "fd").mkdir(parents=True)
    (proc / "exe").symlink_to(gui if owner != "foreign" else tmp / "other")
    if owner not in ("none", "delayed"):
        (proc / "fd/4").symlink_to(port)
    if owner == "double":
        (proc / "fd/5").symlink_to(port)
    if owner == "locked":
        (tmp / "lease").touch()
    service = SimpleNamespace(panel_status_enabled=lambda: enabled)
    check = tr._after_unload(service, "unload", "unload", BOOT)
    text = tr._verification_script()
    functions = text[text.index("uart_released()"):text.index("panel_handoff()")]
    delay = 'ln -s "$PWD/ttyS0" proc/123/fd/4' if owner == "delayed" else ':'
    tail = functions + '\nport="$PWD/lease"\nsleep() { ' + delay + '; }\n' + check
    tail = (tail.replace('/proc/', './proc/').replace('/ar8030soc/GlassesUI', str(gui))
                .replace('/dev/ttyS0', str(port)).replace('/tmp/ascent-panel/after-unload', './missing'))
    result = subprocess.run(['sh', '-ec', rig.command(BOOT, 'unload') + tail],
                            cwd=tmp, capture_output=True, timeout=6, check=True)
    expected = b'TRACKER_UNLOADED\n'
    if owner not in ('stock', 'delayed'):
        expected += b'PANEL_UNCONFIRMED\n'
    assert result.stdout == expected
    assert not rig.root.exists() and (rig.held/'position.conf').read_bytes() == b'never transfer'


def test_fields_ubifs_stages_before_touching_preserved_station(rig, monkeypatch):
    from ascent_core import tracker_payload as stage
    monkeypatch.setattr(stage, '_LINKS', tr._LINKS)
    old = tr.StationInventory(tr._TREE, tr._DIRECTORIES, tr._CURRENT, len(rig.manifest))
    candidate, data = _candidate(rig, _backup(rig))
    monkeypatch.setattr(tr, '_FIELDS_TREE', candidate.tree)
    monkeypatch.setattr(tr, '_WF_020_TREE', old.tree)
    mounts = rig.tmp_path / 'mounts'

    def attempt(raw, available, reserve=5000, filesystem='ubifs'):
        mounts.write_text(f'ubi / {filesystem} rw 0 0\n')
        script = rig.adapt(raw).replace('/proc/mounts', str(mounts))
        script = script.replace('available=$(free_kib "$base")', f'available={available}')
        script = script.replace('$(free_kib "$base")', str(reserve))
        script = script.replace('reclaimed=$(cd "$root" && du -sk $files', 'reclaimed=$(echo 32000')
        return subprocess.run(['sh', '-c', script], input=data, capture_output=True)

    check = tr._command(BOOT, 'rehearse', data, inventory=old, incoming=candidate)
    assert attempt(check, 5550).returncode == 81
    assert attempt(check, 5950).returncode == 0
    assert not (rig.tmp_path / 'log').exists()
    assert rig.execute('unload').returncode == 0
    before = set(rig.held.iterdir())
    restore = tr._command(BOOT, 'restore', data, inventory=candidate)
    assert attempt(restore, 22672, filesystem='ext4').returncode == 81
    assert attempt(restore, 21503).returncode == 81
    assert attempt(restore, 22672, reserve=4095).returncode == 81
    assert set(rig.held.iterdir()) == before
    assert not list(rig.base.glob('.restore-tracker.*'))
    assert attempt(restore, 22672).returncode == 0
    assert (rig.root / 'host/new.py').read_bytes() == b'new file'
    assert (rig.root / 'position.conf').read_bytes() == b'never transfer'
