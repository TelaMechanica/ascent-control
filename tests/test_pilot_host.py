"""Opt-in host, real supervisor and selector, synthetic local input owner."""

from collections import namedtuple
from contextlib import contextmanager
import ctypes as ct
from hashlib import sha256
import mmap
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile

import pytest

from vision_native import Host, PROFILE, SOURCES, compile_host, until


VERSION = '0.1.0'
Window = namedtuple('Window', 'version instance worker revision channel axes weight '
                             'count request frame left right')


def test_queued_terminal_message(tmp_path):
    cc = os.environ.get('CC', 'cc')
    if sys.platform != 'linux' or not shutil.which(cc):
        pytest.skip('Native supervisor fixture requires a Linux C compiler')
    pilot = SOURCES.parent / 'pilot'
    fixture = tmp_path / 'terminal'
    subprocess.run([
        cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-pedantic',
        '-DAC_MANAGED_INPUT', '-I', pilot, Path(__file__).with_name('pilot_terminal.c'),
        pilot / 'host.c', pilot / 'observer.c', pilot / 'managed.c', pilot / 'exchange.c',
        '-o', fixture,
    ], check=True, timeout=90)
    report = subprocess.run([fixture], cwd=tmp_path, input='', check=True, timeout=35,
                            capture_output=True, text=True)
    assert report.stdout == '9 terminal orderings passed\n'
    assert report.stderr == ''


@pytest.fixture(scope='module')
def compiled(tmp_path_factory):
    cc = os.environ.get('CC', 'cc')
    if sys.platform != 'linux' or not shutil.which(cc):
        pytest.skip('Native host tests require a Linux C compiler')
    root = tmp_path_factory.mktemp('managed-host')
    pilot = SOURCES.parent / 'pilot'
    tests = Path(__file__).resolve().parent
    flags = [cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
             '-I', pilot, '-I', root]

    def build(name, *sources):
        subprocess.run([*flags, *sources, '-o', name], cwd=root, check=True, timeout=90)

    build('fixture', tests / 'pilot_host_worker.c', pilot / 'observer.c')
    payloads = compile_host(root, worker=(root / 'fixture').read_bytes(), channels=(8, 11, 16))
    (root / 'manager').rename(root / 'ordinary')
    common = ['-DAC_MANAGED_INPUT', tests / 'pilot_host.c', pilot / 'exchange.c']
    build('reader.so', *common, '-DTEST_INPUT_OWNER', '-shared', '-fPIC')
    build('manager', *common, 'manager.c', 'storage.c', 'supervisor.c',
          pilot / 'host.c', pilot / 'managed.c', pilot / 'observer.c')
    return root, payloads


@pytest.fixture
def host(compiled, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path('usrdata').mkdir(mode=0o700)
    return Host(tmp_path, *compiled)


class Owner:
    def __init__(self, reader, shared):
        self.reader, self.shared = reader, shared
        reader.snapshot.argtypes = (ct.c_void_p, ct.POINTER(ct.c_uint64))
        reader.select_request.argtypes = (ct.c_void_p, ct.c_uint64, ct.c_uint)
        reader.current.argtypes = (ct.c_void_p, ct.c_uint64)

    @property
    def address(self):
        return ct.addressof(ct.c_char.from_buffer(self.shared))

    def window(self):
        fields = (ct.c_uint64 * len(Window._fields))()
        result = self.reader.snapshot(self.address, fields)
        assert result in (0, 1), 'Inconsistent report identity or timing'
        return Window(*fields) if result else None

    def issue(self, request, age=0):
        assert self.reader.select_request(self.address, request, age) == 1

    def current(self, version):
        return self.reader.current(self.address, version) == 1

    def observe(self, request, count):
        self.issue(request)
        until(lambda: (w := self.window()) and w.count == count)
        reported = self.window()
        assert (reported.request, reported.frame, reported.left, reported.right) == (
            request, 1, 73, 207)
        assert self.current(reported.version)
        return reported


@contextmanager
def service(h, profile=PROFILE, *, expected=0):
    reader = ct.CDLL(str(h.manager.with_name('reader.so')))
    reader.area_bytes.restype = ct.c_size_t
    with tempfile.TemporaryFile() as area:
        area.truncate(reader.area_bytes())
        with mmap.mmap(area.fileno(), 0) as shared, subprocess.Popen(
            [h.manager, 'serve', profile], cwd=h.root, stdin=area
        ) as daemon:
            owner = Owner(reader, shared)
            try:
                until(lambda: (h.root / 'run/manager.sock').is_socket() or daemon.poll() is not None)
                assert daemon.poll() is None and owner.window() is None
                yield owner, daemon
            finally:
                if daemon.poll() is None:
                    daemon.terminate()
                    try:
                        daemon.wait(timeout=6)
                    except subprocess.TimeoutExpired:
                        daemon.kill()
                        daemon.wait()
                assert daemon.returncode == expected
                assert owner.window() is None


def preferences(h, *change, profile=PROFILE, reject=False, action=None):
    h.tick()
    command = action or ('input-set' if change else 'input-read')
    proc = subprocess.run([h.manager, 'outline', profile, command, VERSION, *map(str, change)],
                          cwd=h.root, input=b'', capture_output=True, timeout=12)
    assert not proc.stderr
    if reject:
        assert proc.returncode and not proc.stdout
        return
    assert proc.returncode == 0
    fields = proc.stdout.decode('ascii').split()
    assert proc.stdout == (' '.join(fields) + '\n').encode('ascii')
    assert fields[:4] == ['choices-v1', 'outline', profile, sha256(h.payloads[0]).hexdigest()]
    revision, channel, nonce, axes, weight = map(int, fields[4:])
    assert nonce > 0
    return revision, channel, nonce, axes, weight


def select(h, channel, revision, profile=PROFILE):
    h.tick()
    reply = h.call('selector', VERSION, VERSION, extra=(str(revision), str(channel)),
                   profile=profile)
    assert reply[3] == 'running'
    assert reply[10:13] == ['aux-v1', str(revision + 1), str(channel)]


def install(h, profile=PROFILE):
    h.tick()
    assert h.call('install', VERSION, data=h.payloads[0], profile=profile)[3] == 'running'
    preferences(h, profile=profile, reject=True)
    select(h, 8, 0, profile)


@pytest.mark.parametrize('profile', ['vrx.max.wf', 'vrx.max.hf'])
def test_choices_bound_to_verified_launch(host, profile):
    with service(host, profile) as (owner, _):
        install(host, profile)
        current = preferences(host, profile=profile)
        assert current[:2] == (1, 8) and current[3:] == (0, 0)
        for axes, weight in [(1, 25), (2, 70), (3, 100), (3, 0), (0, 60)]:
            before = owner.window()
            update = (*current[:3], axes, weight)
            changed = preferences(host, *update, profile=profile)
            assert changed[:2] == current[:2] and changed[2] != current[2]
            assert changed[3:] == (axes, weight)
            assert preferences(host, profile=profile) == changed
            fresh = owner.window()
            assert (fresh.revision, fresh.channel, fresh.axes, fresh.weight) == (1, 8, axes, weight)
            assert fresh.instance != before.instance and not owner.current(before.version)
            preferences(host, *update, profile=profile, reject=True)
            assert owner.window() == fresh
            current = changed
        select(host, 16, 1, profile)
        reset = preferences(host, profile=profile)
        assert reset[:2] == (2, 16) and reset[2] != current[2] and reset[3:] == (0, 0)
        select(host, 11, 2, profile)  # Approved widget channel outside host policy.
        preferences(host, profile=profile, reject=True)
        assert owner.window() is None


def test_grant_reset_regrant_and_unload(host):
    with service(host) as (owner, _):
        install(host)
        start = preferences(host)
        preferences(host, *start[:3], 3, 45)
        first = owner.observe(7, 1)
        assert (first.axes, first.weight) == (3, 45)
        pending = host.runtime / 'awaiting-ack'
        pending.touch()
        owner.issue(0)
        until(lambda: not pending.exists())
        second = owner.observe(8, 2)
        assert second.instance == first.instance and not owner.current(first.version)
        select(host, 16, 1)
        replacement = owner.window()
        assert replacement.instance != first.instance and replacement.count == 0
        assert (replacement.channel, replacement.axes, replacement.weight) == (16, 0, 0)
        assert not owner.current(second.version)
        third = owner.observe(1, 1)
        host.tick()
        assert host.call('unload', VERSION, VERSION)[3] == 'absent'
        assert owner.window() is None and not owner.current(third.version)


def test_preferences_reject_unapproved_or_stale_request(host):
    with service(host) as (owner, _):
        install(host)
        state = preferences(host)
        original = owner.window()
        nonce = state[2]
        for change in [(2, 8, nonce, 3, 50), (1, 16, nonce, 3, 50),
                       (1, 8, nonce, 4, 1), (1, 8, nonce, 3, 101),
                       (1, 8, 0, 3, 50), (1, 8, '0' + str(nonce), 3, 50)]:
            preferences(host, *change, reject=True)
        preferences(host, *state, profile='vrx.max.hf', reject=True)
        preferences(host, reject=True, action='sim-read')
        preferences(host, *state, reject=True, action='sim-choose')
        assert owner.window() == original
        assert preferences(host) == state


def test_session_expiry_and_defaults_on_restart(host):
    with service(host) as (owner, daemon):
        install(host)
        active = preferences(host, *preferences(host)[:3], 3, 75)
        observed = owner.observe(1, 1)
        daemon.send_signal(signal.SIGSTOP)
        try:
            until(lambda: not owner.current(observed.version))
        finally:
            daemon.send_signal(signal.SIGCONT)
    with service(host) as (owner, _):
        host.tick()
        until(lambda: owner.window() is not None)
        reset = preferences(host)
        assert reset[2] != active[2] and reset[3:] == (0, 0)
        assert owner.window().count == 0
        preferences(host, *active, reject=True)


@pytest.mark.parametrize('fault', ['stale', 'replay', 'no-ack', 'worker-exit'])
def test_fault_invalidates_owner(host, fault):
    with service(host, expected=1) as (owner, daemon):
        install(host)
        observed = owner.observe(1, 1)
        if fault == 'stale':
            owner.issue(2, age=45001)
        elif fault == 'replay':
            owner.issue(1)
        elif fault == 'no-ack':
            (host.runtime / 'skip-ack').touch()
            owner.issue(0)
        else:
            (host.runtime / 'finish').touch()
        assert daemon.wait(timeout=4) == 1
        assert not owner.current(observed.version) and owner.window() is None
        assert not host.lease.exists()


def test_ordinary_build_has_no_input_actions(host):
    host.manager = host.manager.with_name('ordinary')
    with host.running():
        install(host)
        preferences(host, reject=True)
        preferences(host, 1, 8, 1, 3, 75, reject=True)


def test_managed_settings_round_trip(host):
    from tools.widget_sources.pilot import choices

    requests = []

    def exchange(request):
        host.tick()
        requests.append(request[2])
        return subprocess.check_output([host.manager, *request], cwd=host.root,
                                       input=b'', timeout=12)

    with service(host) as (owner, _):
        install(host)
        binding = choices.Binding('outline', PROFILE, VERSION,
                                  sha256(host.payloads[0]).hexdigest(), 1, 8)
        initial = choices.read_managed(exchange, binding)
        changed = choices.apply_managed(exchange, initial, roll=True, yaw=False, weight=45)
        assert initial.nonce != changed.nonce
        assert (changed.axes, changed.weight) == (1, 45)
        actual = owner.window()
        assert (actual.axes, actual.weight) == (changed.axes, changed.weight)
        with pytest.raises(ValueError):
            choices.apply_managed(exchange, initial, roll=False, yaw=True, weight=90)
        assert requests == ['input-read', 'input-read', 'input-set', 'input-read', 'input-read']
