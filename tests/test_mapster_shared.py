"""Real first-generation widget shell boundaries with inert fixture executables."""

from hashlib import sha256
from pathlib import Path
import re
import shutil
import subprocess

import pytest

from ascent_core import mapster_shared as shared
from ascent_core.mapster_status import _receiver_transfer
from test_vrx_shared_supervisor import MAPSTER, Rig, wait_for

BOOT = 'aabbccdd-1234-1234-1234-123456789abc'
ANCHOR = 'nice -n -2 ./ar_ldy_gnd --board_type $board_type --board_ver $board_ver --rf_board $RF_BOARD &'
PINS = {
    'native-start.sh': 'df26872d',
    'gui_run.native.sh': 'fa696828',
    'payload.sha256': '7e8a64af',
    'manifest.json': 'dbe276b3',
    'ascent_map_engine': '914fec10',
    'ascent_runtime_bridge': '894f2c9a',
    'gui_run.sh': 'd6cba209',
    'fpv_gnd_run.sh': '4702a804',
    'observed.sh': 'f64dc6ba',
    'ar_ldy_gnd': '1abc7067',
    'GlassesUI': '4da6a973',
    'next_ground': '28d82894',
    'next_gui': 'b05695c5',
    'tar': 'fe46b3d5',
}


class Fixture(Rig):
    def __init__(self, tmp):
        super().__init__(tmp)
        self.tmp = tmp
        self.fpv = tmp / 'fpv'
        self.fpv.mkdir()
        self.display = self.volatile / 'fpvdata/bin/GlassesUI'
        self.display.parent.mkdir(parents=True)
        (tmp / 'boot').write_text(BOOT)
        source = self.script.read_text()
        for index, name in enumerate(MAPSTER):
            fixture = tmp / name
            subprocess.run(['cc', '-x', 'c', '-', '-o', fixture], check=True, text=True,
                           input=f'#include <unistd.h>\nint main(void){{ pause();return {index}; }}')
            data = fixture.read_bytes()
            source = source.replace(sha256(self.files[name]).hexdigest(), sha256(data).hexdigest())
            self.files[name] = data
        self.script.write_text(source)
        self.common['native-start.sh'] = source.encode()
        self.common['gui_run.native.sh'] = b'#!/bin/sh\nexit 0\n'
        self.common['payload.sha256'] = ''.join(
            f'{sha256(data).hexdigest()}  {name}\n' for name, data in self.common.items()
            if name != 'payload.sha256').encode()
        self.common['manifest.json'] = b'{}'
        for name, data in self.common.items():
            path = self.root / name
            path.write_bytes(data)
            if name.endswith('.sh'):
                path.chmod(0o755)
        self.tar = _receiver_transfer({name: self.files[name] for name in MAPSTER})
        hooked = shared._ATTACH.split("<<'OBSERVER'\n")[1].split('\nOBSERVER')[0]
        self.payload = {**self.common, **self.files, 'tar': self.tar,
                        'gui_run.sh': b'#!/bin/sh\nexit 1\n',
                        'fpv_gnd_run.sh': f'#!/bin/sh\n{ANCHOR}\n'.encode(),
                        'observed.sh': f'#!/bin/sh\n{self.translate(hooked)}\n'.encode(),
                        'ar_ldy_gnd': b'ground', 'GlassesUI': b'display',
                        'next_ground': b'ground2', 'next_gui': b'display2'}
        for name in ('ar_ldy_gnd', 'gui_run.sh', 'fpv_gnd_run.sh'):
            path = self.fpv / name
            path.write_bytes(self.payload[name])
            path.chmod(0o755)
        self.display.write_bytes(self.payload['GlassesUI'])

    def translate(self, cmd):
        return (cmd.replace('/tmp/', str(self.volatile) + '/')
                .replace('/usrdata/ascent/', str(self.tmp) + '/')
                .replace('/usrdata/fpv', str(self.fpv))
                .replace('/proc/sys/kernel/random/boot_id', str(self.tmp / 'boot'))
                .replace('sleep 1', 'sleep 0.12').replace('sync\n', ':\n'))

    def run(self, operation, data=b'', expected=0):
        if operation == 'boot':
            cmd = shared.boot_command(BOOT)
        elif operation == 'inventory':
            cmd = shared.inventory_command(BOOT)
        else:
            cmd = shared.action_command(BOOT, operation)
        for name, prefix in PINS.items():
            cmd = re.sub(prefix + '[a-f0-9]{56}', sha256(self.payload[name]).hexdigest(), cmd)
        result = subprocess.run(['/bin/sh', '-c', self.translate(cmd)], input=data,
                                capture_output=True, timeout=12)
        assert result.returncode == expected, result
        return result.stdout.decode().strip()


@pytest.fixture
def host(tmp_path):
    if not shutil.which('cc') or not Path('/proc/self/exe').exists():
        pytest.skip('inert executable fixture needs Linux and cc')
    h = Fixture(tmp_path)
    try:
        yield h
    finally:
        h.stop()


def test_live_shell_pair_load_unload_and_interrupted_steps(host):
    assert host.run('boot') == 'SHARED_WIDGET_BOOT_ATTACHED'
    host.enable('picker')
    host.start()
    wait_for(lambda: host.pids('picker'))
    peers = host.pids('picker')
    assert host.run('inventory') == 'MAPSTER_SHARED_ABSENT'
    one = host.root / MAPSTER[0]
    one.write_bytes(host.files[MAPSTER[0]])
    one.chmod(0o755)
    assert host.run('inventory') == 'MAPSTER_SHARED_PARTIAL'
    for _ in range(2):
        assert host.run('install', host.tar) == 'MAPSTER_SHARED_RUNNING'
        assert host.run('inventory') == 'MAPSTER_SHARED_RUNNING'
        (host.state / 'mapster.enabled').unlink()
        wait_for((host.lock / 'mapster.stopped').exists)
        assert host.run('inventory') == 'MAPSTER_SHARED_PARTIAL'
        assert host.run('unload') == 'MAPSTER_SHARED_ABSENT'
        assert host.run('inventory') == 'MAPSTER_SHARED_ABSENT'
        assert peers == host.pids('picker')
        assert all((host.root / name).read_bytes() == data for name, data in host.common.items())


def test_tampering_and_stale_boot_leave_owner_intact(host):
    host.run('install', host.tar[:-1], expected=5)
    assert host.run('inventory') == 'MAPSTER_SHARED_ABSENT'
    (host.tmp / 'boot').write_text('changed')
    for action in ('boot', 'install', 'unload', 'inventory'):
        host.run(action, expected=87)
    (host.tmp / 'boot').write_text(BOOT)
    (host.state / '.mapster-op.1').mkdir()
    host.run('install', expected=4)
    (host.state / '.mapster-op.1').rmdir()
    binary = host.root / MAPSTER[0]
    binary.write_bytes(b'other owner')
    for action in ('install', 'unload', 'inventory'):
        host.run(action, expected=5)
        assert binary.read_bytes() == b'other owner'
    binary.unlink()
    binary.symlink_to('missing')
    host.run('unload', expected=5)
    host.script.write_bytes(b'other supervisor')
    host.run('unload', expected=3)


@pytest.mark.parametrize('new', [False, True])
def test_exact_boot_pairs_recover_half_attach_and_preserve_originals(host, new):
    gui = host.fpv / 'gui_run.sh'
    launcher = host.fpv / 'fpv_gnd_run.sh'
    host.display.write_bytes(host.payload['next_gui'])
    host.run('boot', expected=5)
    assert gui.read_bytes() == host.payload[gui.name]
    assert launcher.read_bytes() == host.payload[launcher.name]
    if new:
        (host.fpv / 'ar_ldy_gnd').write_bytes(host.payload['next_ground'])
    else:
        host.display.write_bytes(host.payload['GlassesUI'])
    assert host.run('boot') == 'SHARED_WIDGET_BOOT_ATTACHED'
    gui.write_bytes(host.payload[gui.name])
    for _ in range(2):
        assert host.run('boot') == 'SHARED_WIDGET_BOOT_ATTACHED'
        assert gui.read_bytes() == host.payload['gui_run.native.sh']
        assert launcher.read_bytes() == host.payload['observed.sh']
        for script in (gui, launcher):
            assert (host.root / (script.stem + '.original.sh')).read_bytes() == host.payload[script.name]
    (host.root / 'gui_run.original.sh').write_bytes(b'unknown')
    host.run('boot', expected=5)
