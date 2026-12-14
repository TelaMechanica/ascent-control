"""Exercise real shell supervision in temporary directories with inert children."""
from hashlib import sha256
from pathlib import Path
import re
import subprocess
import time

import pytest

SOURCE = Path(__file__).resolve().parents[1] / 'tools/widget_sources/vrx/native-start.sh'
PICKER = ('ascent_picker_rt', 'ascent_picker_overlay', 'ascent_picker_ipc_client')
MAPSTER = ('ascent_map_engine', 'ascent_runtime_bridge')
WIDGETS = {'picker': PICKER, 'mapster': MAPSTER}


def wait_for(check):
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.02)
    raise AssertionError('Supervisor did not settle')


class Rig:
    def __init__(self, tmp):
        self.root = tmp / 'native-widgets-v1'
        self.state = tmp / 'widget_state'
        self.volatile = tmp / 'run'
        self.lock = self.volatile / 'ascent-native-supervisor'
        self.lease = self.volatile / 'ascent_native_widgets.enable'
        self.script = self.root / 'native-start.sh'
        for p in (self.root, self.state, self.volatile, self.root / 'layout'):
            p.mkdir()
        (self.root / '.enabled').touch()
        (self.root / 'layout/ascent_overlay_visible').write_text('hide\n')
        self.files = {}
        source = SOURCE.read_text().replace('/tmp/', str(self.volatile) + '/')
        source = source.replace('/usrdata/ascent/', str(tmp) + '/')
        source = source.replace('sleep 1', 'sleep 0.12').replace('sleep 3', 'sleep 0.06')
        for name in (*PICKER, *MAPSTER):
            data = (f'#!/bin/sh\necho "$$" >> "{self.volatile}/{name}.log"\n'
                    'trap "exit 0" TERM\nwhile :; do sleep 0.03; done\n').encode()
            self.files[name] = data
            source, count = re.subn('digest ' + name + ' [0-9a-f]{64}',
                                    'digest ' + name + ' ' + sha256(data).hexdigest(), source)
            assert count == 1
        self.script.write_text(source)
        names = ('gui_run.native.sh', 'ui-launch.sh', 'uart-launch.sh',
                 'libascent_native_qt_overlay.so', 'libascent_native_uart_tap.so')
        for name in names:
            (self.root / name).write_bytes(name.encode())
        self.common = {name: (self.root / name).read_bytes() for name in (*names, self.script.name)}
        checks = ''.join(f'{sha256(data).hexdigest()}  {name}\n' for name, data in self.common.items())
        (self.root / 'payload.sha256').write_text(checks)
        self.common['payload.sha256'] = checks.encode()

    def enable(self, widget, broken=None):
        for name in WIDGETS[widget]:
            path = self.root / name
            path.write_bytes(self.files[name] + (b'# altered\n' if broken == name else b''))
            path.chmod(0o755)
        (self.state / (widget + '.enabled')).touch()

    def pids(self, widget):
        result = []
        for name in WIDGETS[widget][:2]:
            try:
                lines = (self.volatile / (name + '.log')).read_text().splitlines()
                pid = int(lines[-1])
                if not Path(f'/proc/{pid}').exists():
                    return ()
            except (FileNotFoundError, ValueError, IndexError):
                return ()
            result.append(pid)
        return tuple(result)

    def unload(self, widget):
        stopped = self.lock / (widget + '.stopped')
        stopped.unlink(missing_ok=True)
        (self.state / (widget + '.enabled')).unlink()
        wait_for(stopped.is_file)
        assert not self.pids(widget)
        for name in WIDGETS[widget]:
            (self.root / name).unlink()

    def invoke(self, cmd, ok=True):
        proc = subprocess.run(['/bin/sh', str(self.script), cmd], timeout=5, capture_output=True)
        assert (proc.returncode == 0) == ok, proc.stderr

    def start(self):
        self.process = subprocess.Popen(['/bin/sh', str(self.script), 'supervise'])
        wait_for(self.lease.is_file)
        assert self.process.poll() is None

    def stop(self):
        if hasattr(self, 'process') and self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=5)


@pytest.fixture
def rig(tmp_path):
    scenario = Rig(tmp_path)
    try:
        yield scenario
    finally:
        scenario.stop()


@pytest.mark.parametrize('first,second', [('picker', 'mapster'), ('mapster', 'picker')])
def test_coexistence_roundtrips_preserve_shared_host_and_optional_neighbor(rig, first, second):
    rig.start()
    wait_for(lambda: all((rig.lock / (w + '.stopped')).is_file() for w in WIDGETS))
    assert not rig.pids('picker') and not rig.pids('mapster')
    assert (rig.volatile / 'ascent_overlay_visible').read_text() == 'hide\n'
    for _ in range(3):
        rig.enable(first)
        wait_for(lambda: rig.pids(first))
        surviving = rig.pids(first)
        rig.enable(second)
        wait_for(lambda: rig.pids(second))
        assert rig.pids(first) == surviving
        other = rig.pids(second)
        rig.invoke('start')
        assert rig.process.pid == int((rig.lock / 'pid').read_text())
        rig.unload(first)
        assert rig.pids(second) == other
        rig.enable(first)
        wait_for(lambda: rig.pids(first))
        assert rig.pids(first) != surviving and rig.pids(second) == other
        rig.unload(second)
        assert rig.pids(first)
        rig.unload(first)
        assert rig.lease.is_file() and rig.process.poll() is None
    assert not (rig.volatile / 'ascent_picker_ipc_client.log').exists()
    for name, expected in rig.common.items():
        assert (rig.root / name).read_bytes() == expected


@pytest.mark.parametrize('invalid', PICKER + MAPSTER)
def test_wrong_component_never_runs_or_prevents_other_widget(rig, invalid):
    bad, good = ('picker', 'mapster') if invalid in PICKER else ('mapster', 'picker')
    rig.enable(bad, broken=invalid)
    rig.enable(good)
    rig.start()
    wait_for(lambda: rig.pids(good))
    time.sleep(0.22)
    assert not any((rig.volatile / (name + '.log')).exists() for name in WIDGETS[bad])


def test_preserve_saved_layout_across_full_stop_and_restart(rig):
    rig.enable('mapster')
    rig.start()
    wait_for(lambda: rig.pids('mapster'))
    before = rig.pids('mapster')
    (rig.volatile / 'ascent_map_zoom').write_text('4\n')
    wait_for((rig.root / 'layout/ascent_map_zoom').exists)
    rig.invoke('stop')
    rig.process.wait(timeout=5)
    assert not rig.lock.exists() and not rig.lease.exists()
    assert all(not Path(f'/proc/{pid}').exists() for pid in before)
    (rig.volatile / 'ascent_map_zoom').unlink()
    (rig.root / '.enabled').touch()
    rig.start()
    wait_for(lambda: rig.pids('mapster'))
    assert rig.pids('mapster') != before
    assert (rig.volatile / 'ascent_map_zoom').read_text() == '4\n'
    assert not rig.pids('picker')


def test_refuse_unknown_supervisor_and_tampered_shared_files(rig):
    rig.lock.mkdir()
    (rig.lock / 'pid').write_text('1\n')
    rig.invoke('start', ok=False)
    rig.invoke('stop', ok=False)
    assert (rig.root / '.enabled').exists()
    (rig.lock / 'pid').unlink()
    rig.lock.rmdir()
    (rig.root / 'ui-launch.sh').write_bytes(b'wrong')
    rig.invoke('start', ok=False)
    assert not rig.lock.exists()
