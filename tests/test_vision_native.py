"""Exercise the compiled display consumer and the restricted local endpoint."""
from hashlib import sha256
import os
import select
from threading import Event, Thread
from pathlib import Path
import shutil
import struct
import subprocess
import time

import pytest

from vision_native import Host, PROFILE, compile_host, until
from tools.widget_sources.vision import build


@pytest.fixture(scope='module')
def compiled(tmp_path_factory):
    folder = tmp_path_factory.mktemp('native')
    return folder, compile_host(folder)


@pytest.fixture
def host(compiled, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path('usrdata').mkdir(mode=0o700)
    return Host(tmp_path, *compiled)


def test_empty_registry_cannot_build_a_host():
    with pytest.raises(ValueError):
        build.header([])


@pytest.fixture(scope='module')
def selectable(tmp_path_factory):
    folder = tmp_path_factory.mktemp('selector')
    return folder, compile_host(folder, channels=(8, 11, 16))


def test_channel_is_confirmed_on_worker_start_and_survives_restart(selectable, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path('usrdata').mkdir(mode=0o700)
    h = Host(tmp_path, *selectable)
    one, two, _ = h.payloads

    def apply(rev, channel, **kw):
        h.tick()
        return h.call('selector', '0.1.0', '0.1.0', extra=(str(rev),str(channel)), **kw)

    with h.running():
        h.tick()
        assert h.call('install', '0.1.0', data=one)[10:] == ['aux-v1','0','0','0']
        assert apply(0, 8)[10:] == ['aux-v1','1','8','1500']
        prefs = h.store.parent / 'vision-switch-v1'
        original = prefs.read_bytes()
        for rev, ch in ((0,11), (1,3), ('01',16), (1,12), (1,8), (1,'16x'), (1,'+8'), (1,17)):
            apply(rev, ch, check=False)
            assert prefs.read_bytes() == original
        h.call('selector','0.1.0','0.1.0', check=False)
        h.call('status', extra=('1','8'), check=False)
    with h.running():
        h.tick()
        until(lambda: h.call()[3] == 'running')
        assert h.call()[10:] == ['aux-v1','1','8','1500']
        assert apply(1,16)[10:] == ['aux-v1','2','16','1500']
        h.tick()
        assert h.call('update','0.2.0','0.1.0',data=two)[10:] == []
        h.call('selector','0.2.0','0.2.0',extra=('2','16'),check=False)
        h.tick()
        assert h.call('rollback','0.1.0','0.2.0',data=one)[10:] == ['aux-v1','2','16','1500']
        assert apply(2,0)[10:] == ['aux-v1','3','0','0']
        assert h.call('unload','0.1.0','0.1.0')[3] == 'absent'
        assert prefs.is_file()


def test_channel_config_corruption_or_unconfirmed_launch(selectable, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path('usrdata').mkdir(mode=0o700)
    h = Host(tmp_path, *selectable)
    with h.running():
        h.tick()
        h.call('install', '0.1.0', data=h.payloads[0])
        (h.runtime / 'wrong-channel').touch()
        h.call('selector','0.1.0','0.1.0',extra=('0','11'),check=False)
        assert not h.lease.exists()
        cfg = h.store.parent / 'vision-switch-v1'
        raw = cfg.read_bytes()
        assert raw.endswith(b' 11 05\n')
        cfg.write_bytes(raw.replace(b' 11 05', b' 16 05'))
        assert h.call()[10:] == ['aux-v1', 'invalid']
        cfg.unlink()
        cfg.symlink_to('other')
        result = h.call()
        assert result[3] == 'runtime_unavailable' and result[10:] == ['aux-v1', 'invalid']
        h.call('recover', '0.1.0', '0.1.0', check=False)
        assert not h.lease.exists()
        assert h.call('unload', '0.1.0', '0.1.0')[3] == 'absent'
        assert cfg.is_symlink()


def test_changed_switch_ends_drawing_and_preserves_evidence(selectable, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path('usrdata').mkdir(mode=0o700)
    h = Host(tmp_path, *selectable)
    with h.running():
        h.tick()
        h.call('install', '0.1.0', data=h.payloads[0])
        h.call('selector', '0.1.0', '0.1.0', extra=('0', '11'))
        assert h.lease.exists()
        cfg = h.store.parent / 'vision-switch-v1'
        cfg.write_bytes(b'bad\n')
        until(lambda: not h.lease.exists())
        assert h.call()[10:] == ['aux-v1', 'invalid']
        assert h.call('unload', '0.1.0', '0.1.0')[3] == 'absent'
        assert cfg.read_bytes() == b'bad\n'


def test_atomic_replacement_during_read_and_liveness_deadline(compiled, tmp_path):
    subprocess.run([compiled[0]/'publication'],cwd=tmp_path,timeout=5,check=True)


def test_independent_lifecycle(host):
    one, two, unusable = host.payloads
    with host.running():
        assert host.call()[3:] == ['absent','-','-','missing','-','0','0']
        host.call('install', '0.1.0', data=one, check=False)
        assert not host.store.exists()
        host.tick()
        assert host.call()[6] == 'ready'
        host.call(profile='vrx.max.hf', check=False)
        host.call('install','0.1.0',data=b'wrong',check=False)
        host.call('install','0.1.0',data=one + b'x',check=False)
        host.call('install','0.1.0',data=one[:-1]+bytes([one[-1]^1]),check=False)
        assert host.call()[3] == 'absent'
        assert not (host.store / 'transition').exists()
        host.tick()
        reply = host.call('install','0.1.0',data=one)
        assert reply[3:] == ['running',sha256(one).hexdigest(),'-','ready','centered','3','1']
        assert (host.store / 'worker').read_bytes() == one
        assert not (host.store.parent / 'settings').exists()
        (host.store.parent / 'settings').write_bytes(b'keep')
        host.call('install', '0.1.0', data=one, check=False)
        host.call('unload', '0.2.0', '0.2.0', check=False)
        host.call('recover','0.1.0','0.1.0',check=False)
        host.call('rollback', '0.2.0', '0.1.0', data=two, check=False)
        host.tick()
        host.call('update','0.2.0','0.1.0',data=two[:10],check=False)
        assert host.call()[4] == sha256(one).hexdigest()
        assert host.call('update','0.2.0','0.1.0',data=two)[4] == sha256(two).hexdigest()
        host.tick()
        host.call('update','0.3.0','0.2.0',data=unusable,check=False)
        assert host.call()[3:6] == ['running',sha256(two).hexdigest(),'-']
        assert host.call('rollback','0.1.0','0.2.0',data=one)[4] == sha256(one).hexdigest()
    assert not host.lease.exists()
    with host.running():
        assert host.call()[3] == 'runtime_unavailable'
        host.tick()
        until(lambda: host.call()[3] == 'running')
        instance, = struct.unpack('<Q',host.lease.read_bytes())
        host.publish(instance=instance)
        assert host.compose() == 1 and host.present()
        assert host.call()[6] == 'submitted'
        time.sleep(.1)
        assert host.call()[6] == 'ready'
        assert host.call('unload','0.1.0','0.1.0')[3] == 'absent'
        assert not host.lease.exists() and not any(host.store.iterdir())
        assert (host.store.parent / 'settings').read_bytes() == b'keep'


def test_visibility_is_independent_and_survives_unload(host):
    with host.running():
        host.call()
        host.tick()
        host.call('install', '0.1.0', data=host.payloads[0])
        assert host.lease.exists()
        assert host.call('hide','0.1.0','0.1.0')[6:8] == ['hidden','centered']
        assert not host.lease.exists()
        host.call('hide','0.1.0','0.1.0', check=False)
        host.call('unload','0.1.0','0.1.0')
        host.tick()
        assert host.call('install','0.1.0',data=host.payloads[0])[6] == 'hidden'
        assert not host.lease.exists()
        assert host.call('show','0.1.0','0.1.0')[6:8] == ['ready','centered']
        assert host.lease.exists()
        host.call('unload','0.1.0','0.1.0')


def test_service_interruption_before_upload_completion(host):
    """No unreviewed partial file may strand this widget on the next boot."""
    with subprocess.Popen([host.manager, 'serve', PROFILE], cwd=host.root,
                          stdin=subprocess.DEVNULL) as daemon:
        try:
            until(lambda: (host.root / 'run/manager.sock').exists())
            host.tick()
            with subprocess.Popen([host.manager, 'outline', PROFILE, 'install', '0.1.0', '-', '-'],
                                  cwd=host.root, stdin=subprocess.PIPE) as job:
                try:
                    job.stdin.write(host.payloads[0][:128])
                    job.stdin.flush()
                    # Reaching the store proves the manager accepted this request.
                    until(lambda: host.store.is_dir())
                    assert job.poll() is None
                    daemon.kill()
                    daemon.wait(timeout=4)
                finally:
                    job.stdin.close()
                assert job.wait(timeout=4)
        finally:
            if daemon.poll() is None:
                daemon.kill()
                daemon.wait(timeout=4)
    assert list(host.store.iterdir()) == []
    with host.running():
        assert host.call()[3] == 'absent'
        host.tick()
        assert host.call('install','0.1.0',data=host.payloads[0])[3] == 'running'
        host.call('unload','0.1.0','0.1.0')


def test_recovery_requires_exact_bytes_and_observation(host):
    one, two, _ = host.payloads
    with host.running():
        host.call()
        host.tick()
        host.call('install','0.1.0',data=one)
        interrupted = host.store / 'transition'
        interrupted.write_bytes(two)
        interrupted.chmod(0o500)
        assert host.call()[3:6] == ['interrupted',sha256(one).hexdigest(),sha256(two).hexdigest()]
        host.call('unload','0.1.0','0.1.0',check=False)
        host.call('recover','0.1.0','0.1.0','0.1.0',check=False)
        assert host.call('recover','0.2.0','0.1.0','0.2.0')[3] == 'running'
        foreign = host.store / 'unrelated'
        foreign.write_bytes(b'keep')
        host.call(check=False)
        host.call('unload','0.1.0','0.1.0',check=False)
        assert foreign.read_bytes() == b'keep'
        foreign.unlink()
        interrupted.symlink_to(host.store / 'worker')
        host.call(check=False)
        interrupted.unlink()
        interrupted.write_bytes(b'unknown')
        host.call('recover','0.2.0','0.1.0','0.2.0',check=False)
        assert interrupted.read_bytes() == b'unknown'


def test_lost_renderer_and_failed_heartbeat(host):
    with host.running():
        host.call()
        host.tick()
        host.call('install','0.1.0',data=host.payloads[0])
        until(lambda: not host.lease.exists())
        assert host.call()[3:7:3] == ['runtime_unavailable','missing']
        host.call('recover','0.1.0','0.1.0',check=False)
        host.tick()
        assert host.call('recover','0.1.0','0.1.0')[3] == 'running'
        (host.runtime / 'stalled').touch()
        deadline = time.monotonic() + 4
        while host.lease.exists() and time.monotonic() < deadline:
            host.tick()
            time.sleep(.04)
        assert not host.lease.exists()
        assert host.call()[3] == 'runtime_unavailable'
        assert host.call('unload','0.1.0','0.1.0')[3] == 'absent'


def worker_id(host):
    return int((host.runtime / 'status').read_text().split()[1])


def test_transient_missing_evidence_does_not_stop_or_reuse_pixels(host):
    with host.running():
        host.tick()
        host.call('install','0.1.0',data=host.payloads[0])
        pid = worker_id(host)
        instance, = struct.unpack('<Q',host.lease.read_bytes())
        host.publish(instance=instance)
        assert host.compose() == 1
        ack = host.ack.read_bytes()
        time.sleep(.09)
        assert not host.present() and host.ack.read_bytes() == ack
        assert host.call()[3:7:3] == ['running','ready']
        host.publish(instance=instance,sequence=2)
        assert host.compose() == 1
        assert host.call('hide','0.1.0','0.1.0')[6] == 'hidden'
        assert not host.present()
        assert host.call()[3:7:3] == ['running','hidden']
        host.call('show','0.1.0','0.1.0')
        host.ack.unlink()
        assert host.call()[3:7:3] == ['running','ready']
        host.tick()
        pause = host.runtime / 'stalled'
        pause.touch()
        time.sleep(.06)
        (host.runtime / 'status').unlink()
        assert host.call()[3] == 'running'
        assert not host.lease.exists() and host.compose() == 0
        pause.unlink()
        until(lambda: host.lease.exists())
        assert worker_id(host) == pid
        host.call('unload','0.1.0','0.1.0')


@pytest.fixture
def continuous_display(host):
    done, failed = Event(), []

    def present():
        try:
            while not done.is_set():
                host.tick()
                done.wait(.01)
        except BaseException as exc:
            failed.append(exc)

    def start():
        thread = Thread(target=present)
        thread.start()
        until(host.ack.exists)
        return thread

    active = []
    try:
        yield lambda: active.append(start())
    finally:
        done.set()
        for thread in active:
            thread.join(timeout=3)
            assert not thread.is_alive()
        assert not failed


def test_stubborn_worker_update_restores_previous_release(host, continuous_display):
    one, two, _ = host.payloads
    with host.running():
        continuous_display()
        (host.runtime/'stubborn').touch()
        host.call('install','0.1.0',data=one)
        pid = worker_id(host)
        (host.runtime/'fail-once').touch()
        host.call('update','0.2.0','0.1.0',data=two,check=False)
        assert host.call()[3:7] == ['running',sha256(one).hexdigest(),'-','ready']
        assert worker_id(host) != pid and not (host.store/'transition').exists()
        host.call('unload','0.1.0','0.1.0')
        assert not host.lease.exists()


def test_publication_pressure_keeps_single_worker(host, continuous_display):
    with host.running():
        continuous_display()
        host.call('install','0.1.0',data=host.payloads[0])
        initial = worker_id(host)
        for _ in range(60):
            assert host.call()[3] == 'running'
            assert worker_id(host) == initial
        host.call('unload','0.1.0','0.1.0')


def receiving(daemon, n):
    """Observe progress on the unnamed staging file without changing it."""
    for fd in Path('/proc', str(daemon.pid), 'fd').glob('*'):
        try:
            stat = fd.stat()
        except FileNotFoundError:
            continue
        if stat.st_nlink == 0 and stat.st_size == n:
            return True
    return False


@pytest.mark.parametrize('event', ['display', 'heartbeat', 'stop', 'deadline', 'complete'])
def test_supervision_while_update_waits_for_input(host, continuous_display, event):
    one, two, _ = host.payloads
    with host.running() as daemon:
        if event == 'display':
            host.call()
            host.tick()
        else:
            continuous_display()
        host.call('install','0.1.0',data=one)
        assert host.lease.exists()
        start = time.monotonic()
        with subprocess.Popen([host.manager, 'outline', PROFILE, 'update', '0.2.0', '0.1.0', '-'],
                              cwd=host.root, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as job:
            try:
                job.stdin.write(two[:128])
                job.stdin.flush()
                until(lambda: receiving(daemon,128))
                if event == 'complete':
                    host_pid = worker_id(host)
                    job.stdin.write(two[128:])
                    job.stdin.close()
                    assert job.wait(timeout=4) == 0
                    assert worker_id(host) != host_pid and host.lease.exists()
                    assert (host.store/'worker').read_bytes() == two
                    return
                if event == 'heartbeat':
                    (host.runtime/'stalled').touch()
                if event == 'stop':
                    daemon.terminate()
                    assert daemon.wait(timeout=3) == 0
                if event == 'deadline':
                    # Periodic bytes must not reset the total time budget.
                    for i in range(128,151):
                        try:
                            if job.wait(timeout=.45) is not None:
                                break
                        except subprocess.TimeoutExpired:
                            try:
                                job.stdin.write(two[i:i+1])
                                job.stdin.flush()
                            except BrokenPipeError:
                                break
                    assert 7.5 <= time.monotonic()-start < 10
                    assert host.lease.exists()
                else:
                    until(lambda: not host.lease.exists(),timeout=3)
                assert job.wait(timeout=3) and not job.stdout.read()
            finally:
                if job.poll() is None:
                    job.kill()
        assert (host.store/'worker').read_bytes() == one
        assert not (host.store/'transition').exists()
        if event != 'stop':
            assert host.call()[3] == ('running' if event == 'deadline' else 'runtime_unavailable')


def interrupted_store(host, current, saved):
    with host.running():
        host.call()
        host.tick()
        host.call('install','0.1.0',data=host.payloads[0])
    pending, active = host.store/'transition', host.store/'worker'
    active.unlink()
    for path, data in [(active, current), (pending, saved)]:
        path.write_bytes(data)
        path.chmod(0o500)
    return active, pending


def test_interrupted_first_install_is_discarded_without_running(host):
    one, two, _ = host.payloads
    active, pending = interrupted_store(host, two, one)
    active.unlink()
    with host.running():
        assert host.call()[3:7] == ['interrupted','-',sha256(one).hexdigest(),'missing']
        assert host.call('recover','0.1.0','-','0.1.0')[3:7] == ['absent','-','-','missing']
        assert not active.exists() and not pending.exists() and not host.lease.exists()


def test_interrupted_exchange_restores_only_verified_fallback(host, continuous_display):
    one, _, unusable = host.payloads
    active, pending = interrupted_store(host, unusable, one)
    with host.running():
        assert host.call()[3] == 'interrupted'
        host.call('recover','0.1.0','0.3.0','0.1.0',check=False)
        assert pending.read_bytes() == one
        assert active.read_bytes() == unusable
        continuous_display()
        recovered = host.call('recover','0.1.0','0.3.0','0.1.0')
        assert recovered[3:7] == ['running',sha256(one).hexdigest(),'-','ready']
        assert active.read_bytes() == one and not pending.exists()
        host.call('unload','0.1.0','0.1.0')


@pytest.mark.parametrize('lose_display', [False, True])
def test_recovery_retains_both_on_failure_or_display_loss(host, continuous_display, lose_display):
    one, two, _ = host.payloads
    active, pending = interrupted_store(host, two, one)
    with host.running():
        assert host.call()[3] == 'interrupted'
        if lose_display:
            host.tick()
        else:
            continuous_display()
        (host.runtime/'stalled').touch()
        host.call('recover','0.1.0','0.2.0','0.1.0',check=False)
        assert (active.read_bytes(), pending.read_bytes()) == ((two, one) if lose_display else (one, two))
        assert host.call()[3] == 'interrupted'
        assert not host.lease.exists()


def test_restart_during_fallback_rechecks_both_files(host, continuous_display):
    one, _, bad = host.payloads
    active, pending = interrupted_store(host, bad, one)
    with subprocess.Popen([host.manager, 'serve', PROFILE], cwd=host.root) as daemon:
        try:
            until(lambda: (host.root/'run/manager.sock').is_socket())
            assert host.call()[3] == 'interrupted'
            continuous_display()
            (host.runtime/'stalled').touch()
            with subprocess.Popen([host.manager, 'outline', PROFILE, 'recover', '0.1.0', '0.3.0', '0.1.0'],
                                  cwd=host.root, stdin=subprocess.DEVNULL) as job:
                until(lambda: active.read_bytes() == one)
                assert pending.read_bytes() == bad
                daemon.kill()
                daemon.wait(timeout=4)
                assert job.wait(timeout=4)
        finally:
            if daemon.poll() is None:
                daemon.kill()
    (host.root/'run/manager.sock').unlink()
    (host.runtime/'stalled').unlink()
    with host.running():
        assert host.call()[3] == 'interrupted'
        until(host.ack.exists)
        assert host.call('recover','0.3.0','0.1.0','0.3.0')[3] == 'running'
        assert active.read_bytes() == one and not pending.exists()


def test_stubborn_worker_recovers_after_stall(host, continuous_display):
    with host.running():
        continuous_display()
        (host.runtime/'stubborn').touch()
        host.call('install','0.1.0',data=host.payloads[0])
        pid = worker_id(host)
        stalled = host.runtime/'stalled'
        stalled.touch()
        until(lambda: host.call()[3] == 'runtime_unavailable')
        stalled.unlink()
        host.call('recover','0.1.0','0.1.0')
        assert worker_id(host) != pid
    assert not host.lease.exists()


def test_parent_death_stops_stubborn_child(host):
    if not hasattr(os,'pidfd_open'):
        pytest.skip('Linux PID handles required')
    with subprocess.Popen([host.manager,'serve',PROFILE], cwd=host.root,
                          stdin=subprocess.DEVNULL) as daemon:
        try:
            until(lambda: (host.root/'run/manager.sock').is_socket())
            (host.runtime/'stubborn').touch()
            host.tick()
            host.call('install','0.1.0',data=host.payloads[0])
            handle = os.pidfd_open(worker_id(host))
            try:
                events = select.poll()
                events.register(handle,select.POLLIN)
                assert not events.poll(0)
                daemon.kill()
                daemon.wait(timeout=4)
                assert events.poll(2000)
            finally:
                os.close(handle)
        finally:
            if daemon.poll() is None:
                daemon.kill()
                daemon.wait(timeout=4)


def test_owner_and_peer_identity(host):
    with host.running():
        host.call()
        copy = Path.cwd() / 'copy'
        shutil.copy2(host.manager, copy)
        assert subprocess.run([copy, 'outline', PROFILE, 'status', '-', '-', '-'], timeout=3).returncode
        assert subprocess.run([host.manager,'serve',PROFILE],timeout=3).returncode
        assert host.call()[3] == 'absent'
        (host.root / 'usrdata/ascent').symlink_to(host.root)
        host.call(check=False)
        assert not (host.root / 'widgets').exists()


def setup_channel(host):
    host.runtime.mkdir(mode=0o700,parents=True)
    host.runtime.parent.chmod(0o700)
    host.lease.write_bytes(struct.pack('<Q',1000))


@pytest.mark.parametrize('field', range(15))
def test_frame_contract(host,field):
    setup_channel(host)
    host.publish(field=field)
    assert host.compose() == 0 and not host.pixels[0]


def test_surface_geometry_and_ack(host):
    setup_channel(host)
    assert not host.present()
    host.publish()
    assert host.compose(size=80) == -1
    assert host.compose(width=640) == -1
    assert host.compose(stride=1279) == -1
    assert host.compose(visible=False) == 0
    assert host.compose(width=960,height=540,stride=3840) == 1
    assert all(host.pixels[960*y+x] == 0xFFFF00FF for x in range(3) for y in range(3))
    assert not host.pixels[3] and not host.pixels[3*960]
    assert host.present() == 1
    assert host.ack.read_text().split()[2:4] == ['1000','1']
    assert not host.present()
    host.publish(sequence=2,color=0x80FF0000)
    host.pixels[0] = 0xFF0000FF
    assert host.compose() == 1 and host.pixels[0] == 0xFF80007F
    assert not host.present(False) and not host.ack.exists()
    host.publish(sequence=3,color=0)
    assert host.compose() == 0 and host.present()
    assert host.ack.read_text().split()[2:] == ['0','0','0']


@pytest.mark.parametrize('scale', [1, 2, 3, 4, 5, 6])
def test_dedicated_transparent_layer_clears_without_erasing_padding(host, scale):
    import ctypes as ct
    setup_channel(host)
    width, height = 320 * scale, 180 * scale
    pitch = width + 1
    surface = (ct.c_uint32 * (pitch * height))()
    ct.memset(surface, 0x77, ct.sizeof(surface))

    def layer(visible=True):
        return host.surface.ascent_vision_layer(ct.byref(host.context), surface, ct.sizeof(surface),
                                                width, height, 4 * pitch, visible)

    host.publish(color=0x80FF0000)
    assert layer() == 1
    assert surface[0] == surface[(scale-1)*pitch+scale-1] == 0x80FF0000
    assert not surface[scale] and not surface[pitch*scale] and not surface[-2]
    assert host.present()
    assert layer(False) == 0 and not surface[0] and host.present()
    host.publish(sequence=2)
    assert layer() == 1 and surface[0]
    ack = host.ack.read_bytes()
    host.lease.unlink()
    assert not host.present() and host.ack.read_bytes() == ack
    assert layer() == 0 and not surface[0] and host.present()
    assert all(surface[y * pitch + width] == 0x77777777 for y in range(height))
    assert bytes(surface) == (bytes(4*width) + b'\x77'*4) * height


def test_stale_replacements_and_restarts(tmp_path, monkeypatch):
    # The exact same frame must still be valid after the lease changes.
    # A slow filesystem or suspended runner cannot control that condition.
    import ctypes as ct
    compiled = tmp_path / 'clocked'
    compiled.mkdir()
    payloads = compile_host(compiled, clocked_surface=True)
    monkeypatch.chdir(tmp_path)
    Path('usrdata').mkdir(mode=0o700)
    host = Host(tmp_path, compiled, payloads)
    clock = host.surface.test_surface_ms
    clock.argtypes = [ct.c_uint64]
    clock.restype = None
    setup_channel(host)
    start = 10980
    clock(start)
    for stamp in (0, start - 81, start + 1, start + 10000):
        host.publish(stamp=stamp)
        assert host.compose() == 0
    host.publish(sequence=2, stamp=start)
    assert host.compose() == 1
    assert host.present()
    assert host.compose(visible=False) == 0 and host.present()
    assert host.compose() == 0 and host.present()
    assert host.compose() == 0 and host.present()
    host.publish(sequence=3, stamp=start)
    assert host.compose() == 1
    clock(start + 80)
    assert host.present() == 1 and host.compose() == 1
    replacement = start + 81
    clock(replacement)
    assert host.present() == 0 and host.compose() == 0
    host.publish(sequence=1, stamp=replacement)
    assert host.compose() == 0
    host.publish(instance=2000, sequence=1, stamp=replacement)
    assert host.compose() == 0
    host.lease.write_bytes(struct.pack('<Q',2000))
    clock(replacement + 80)
    assert host.compose() == 1
    host.lease.unlink()
    assert host.compose() == 0
    host.lease.write_bytes(struct.pack('<Q',2000))
    assert host.compose() == 0 and host.present()
    host.publish(instance=2000, sequence=2, stamp=replacement)
    assert host.compose() == 1 and host.present()
    host.channel.write_bytes(b'x')
    assert host.compose() == 0
    host.channel.unlink()
    host.channel.symlink_to(host.ack)
    assert host.compose() == 0
