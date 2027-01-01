"""Only the opt-in test host inherits a channel for a pinned observation child."""

import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys

import pytest

from vision_native import Host, SOURCES, compile_host, until


@pytest.fixture(scope='module')
def compiled(tmp_path_factory):
    cc = os.environ.get('CC', 'cc')
    if sys.platform != 'linux' or not shutil.which(cc):
        pytest.skip('Native simulation requires a Linux C compiler')
    root = tmp_path_factory.mktemp('managed')
    pilot = SOURCES.parent / 'pilot'
    tests = Path(__file__).resolve().parent
    flags = [cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
             '-I', pilot, '-I', root]

    def compile_test(name, *sources):
        subprocess.run([*flags, *sources, '-o', name], cwd=root, check=True, timeout=90)

    compile_test('fixture', tests / 'pilot_managed_worker.c', pilot / 'observer.c')
    payloads = compile_host(root, worker=(root / 'fixture').read_bytes(), channels=(8, 11, 16))
    (root / 'manager').rename(root / 'regular')
    compile_test('manager', '-DAC_SIMULATE_MANAGED', tests / 'pilot_managed.c',
                 'storage.c', 'supervisor.c', pilot / 'managed.c', pilot / 'observer.c')
    return root, payloads


@pytest.fixture
def host(compiled, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path('usrdata').mkdir(mode=0o700)
    return Host(tmp_path, *compiled)


def evidence():
    path = Path('events')
    lines = path.read_text().splitlines() if path.exists() else []
    return [tuple(line.split()) for line in lines]


def phases():
    return [line[0] for line in evidence()]


def change(h, revision, channel, **options):
    h.tick()
    return h.call('selector', '0.1.0', '0.1.0', extra=(str(revision), str(channel)), **options)


def load(h):
    h.tick()
    assert h.call('install', '0.1.0', data=h.payloads[0])[3] == 'running'
    assert not evidence()


@pytest.mark.parametrize('profile', ['vrx.max.wf', 'vrx.max.hf'])
def test_managed_lifetime(host, profile):
    h = host
    one, two, _ = h.payloads
    with h.running(profile):
        h.tick()
        assert h.call('install', '0.1.0', data=one, profile=profile)[3] == 'running'
        assert not evidence()
        assert change(h, 0, 8, profile=profile)[10:] == ['aux-v1', '1', '8', '1500']
        change(h, 0, 16, profile=profile, check=False)
        assert phases() == ['start', 'measurement']
        assert change(h, 1, 11, profile=profile)[10:] == ['aux-v1', '2', '11', '1500']
        assert phases() == ['start', 'measurement', 'stop']
        assert change(h, 2, 16, profile=profile)[10:13] == ['aux-v1', '3', '16']
        h.tick()
        assert h.call('update', '0.2.0', '0.1.0', data=two, profile=profile)[3] == 'running'
        assert phases() == ['start', 'measurement', 'stop'] * 2
        h.tick()
        h.call('rollback', '0.1.0', '0.2.0', data=one, profile=profile)
        assert phases()[-2:] == ['start', 'measurement']
        assert h.call('unload', '0.1.0', '0.1.0', profile=profile)[3] == 'absent'
    assert phases() == ['start', 'measurement', 'stop'] * 3
    records = evidence()
    for i, revision, channel in [(0, '1', '8'), (3, '3', '16'), (6, '3', '16')]:
        assert len({line[1:] for line in records[i:i+3]}) == 1
        assert records[i][1:4] == (str(1+i//3), revision, channel)


@pytest.mark.parametrize('normal', [True, False])
def test_no_argument_without_explicit_test_binding(host, normal):
    h = host
    if normal:
        h.manager = h.manager.with_name('regular')
    else:
        Path('ordinary').touch()
    with h.running():
        load(h)
        (h.runtime / 'reject-argument').touch()
        assert change(h, 0, 8)[3] == 'running'
        assert not evidence()


def test_partial_start_and_stale_configuration(host):
    h = host
    with h.running():
        load(h)
        Path('decline-next').touch()
        change(h, 0, 8, check=False)
        assert phases() == ['start', 'stop']
        h.tick()
        assert h.call('recover', '0.1.0', '0.1.0')[3] == 'running'
        assert phases()[-2:] == ['start', 'measurement']
        data = h.store.parent / 'vision-switch-v1'
        raw = data.read_bytes()
        data.write_bytes(b'unconfirmed')
        until(lambda: phases()[-1] == 'stop')
        h.tick()
        assert h.call()[3] == 'runtime_unavailable'
        data.write_bytes(raw)
        h.tick()
        assert h.call('recover', '0.1.0', '0.1.0')[3] == 'running'
    assert phases() == ['start', 'stop'] + ['start', 'measurement', 'stop'] * 2


def signal_fixture(h, sig):
    pid = int(evidence()[-1][-1])
    if not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'):
        pytest.skip('Child fault injection requires Linux process descriptors')
    handle = os.pidfd_open(pid)
    try:
        assert (Path('/proc') / str(pid) / 'exe').samefile(h.store / 'worker')
        signal.pidfd_send_signal(handle, sig)
    finally:
        os.close(handle)


def test_status_mismatch_and_unexpected_exit(host):
    h = host
    with h.running():
        load(h)
        change(h, 0, 8)
        (h.runtime / 'wrong-channel').touch()
        until(lambda: phases()[-1] == 'stop')
        (h.runtime / 'wrong-channel').unlink()
        h.tick()
        assert h.call('recover', '0.1.0', '0.1.0')[3] == 'running'
        assert phases()[-2:] == ['start', 'measurement']
        signal_fixture(h, signal.SIGKILL)
        h.tick()
        until(lambda: phases()[-1] == 'stop')
        assert h.call()[3] == 'runtime_unavailable'
    assert phases() == ['start', 'measurement', 'stop'] * 2


def test_stopped_worker_never_rebinds_on_continue(host):
    h = host
    with h.running():
        load(h)
        change(h, 0, 8)
        signal_fixture(h, signal.SIGSTOP)
        h.tick()
        h.call()
        until(lambda: phases()[-1] == 'stop')
        signal_fixture(h, signal.SIGCONT)
        h.tick()
        h.call()
        assert phases() == ['start', 'measurement', 'stop']
        assert change(h, 1, 16)[10:13] == ['aux-v1', '2', '16']
    assert phases() == ['start', 'measurement', 'stop'] * 2


def test_child_descriptors_retired_on_each_rebind(host):
    h = host
    with h.running() as service:
        load(h)
        h.tick()
        slots = Path('/proc') / str(service.pid) / 'fd'
        before = len(list(slots.iterdir()))
        for rev in range(12):
            channel = 8 if rev % 2 == 0 else 16
            change(h, rev, channel)
            until(lambda: len(list(slots.iterdir())) == before + 1)
        change(h, 12, 0)
        until(lambda: len(list(slots.iterdir())) == before)
        assert phases() == ['start', 'measurement', 'stop'] * 12


def test_bad_status_within_display_grace_retires_interval(host):
    h = host
    with h.running():
        load(h)
        change(h, 0, 8)
        (h.runtime / 'wrong-channel').touch()

        def bad_or_closed():
            if phases()[-1] == 'stop':
                return True
            try:
                return ' aux-v1 2 1500' in (h.runtime / 'status').read_text()
            except FileNotFoundError:
                return False

        until(bad_or_closed)
        h.tick()
        # The previous visual report is still recent. It must not count
        # as a new successful validation of the private test binding.
        assert h.call()[3] == 'runtime_unavailable'
        assert phases() == ['start', 'measurement', 'stop']
