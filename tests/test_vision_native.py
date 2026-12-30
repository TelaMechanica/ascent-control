"""Exercise the compiled display consumer and the restricted local endpoint."""
from hashlib import sha256
from pathlib import Path
import shutil
import struct
import subprocess
import time

import pytest

from vision_native import Host, PROFILE, compile_host, ms, until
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
    host.lease.unlink()
    assert not host.present() and not host.ack.exists()
    assert layer() == 0 and not surface[0] and host.present()
    assert all(surface[y * pitch + width] == 0x77777777 for y in range(height))
    assert bytes(surface) == (bytes(4*width) + b'\x77'*4) * height


def test_stale_replacements_and_restarts(host):
    setup_channel(host)
    for stamp in (0, ms()-81, ms()+10000):
        host.publish(stamp=stamp)
        assert host.compose() == 0
    host.publish(sequence=2)
    assert host.compose() == 1
    time.sleep(.09)
    assert host.present() == 0 and host.compose() == 0
    host.publish(sequence=1)
    assert host.compose() == 0
    host.publish(instance=2000,sequence=1)
    assert host.compose() == 0
    host.lease.write_bytes(struct.pack('<Q',2000))
    assert host.compose() == 1
    host.lease.unlink()
    assert host.compose() == 0
    host.lease.write_bytes(struct.pack('<Q',2000))
    host.channel.write_bytes(b'x')
    assert host.compose() == 0
    host.channel.unlink()
    host.channel.symlink_to(host.ack)
    assert host.compose() == 0
