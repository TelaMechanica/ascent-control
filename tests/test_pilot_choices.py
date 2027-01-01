"""Opt-in test operator settings, through the real supervisor and manager."""

from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from tools.widget_sources.pilot import choices
from vision_native import Host, SOURCES, compile_host, until


@pytest.fixture(scope='module')
def compiled(tmp_path_factory):
    cc = os.environ.get('CC', 'cc')
    if sys.platform != 'linux' or not shutil.which(cc):
        pytest.skip('Native simulation requires a Linux C compiler')
    root = tmp_path_factory.mktemp('choices')
    pilot = SOURCES.parent / 'pilot'
    tests = Path(__file__).resolve().parent
    flags = [cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
             '-I', pilot, '-I', root]
    subprocess.run([*flags, tests / 'pilot_managed_worker.c', pilot / 'observer.c',
                    '-o', 'fixture'], cwd=root, check=True, timeout=90)
    payloads = compile_host(root, worker=(root / 'fixture').read_bytes(), channels=(8, 11, 16))
    (root / 'manager').rename(root / 'regular')
    subprocess.run([*flags, '-DAC_SIMULATE_MANAGED', '-DAC_SIMULATE_CHOICES',
                    tests / 'pilot_managed.c', 'storage.c', 'supervisor.c',
                    pilot / 'managed.c', pilot / 'observer.c', '-o', 'manager'],
                   cwd=root, check=True, timeout=90)
    return root, payloads


@pytest.fixture
def host(compiled, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path('usrdata').mkdir(mode=0o700)
    return Host(tmp_path, *compiled)


def client(h):
    def exchange(args):
        h.tick()
        p = subprocess.run([h.manager, *args], cwd=h.root, input=b'',
                           capture_output=True, timeout=12)
        if p.returncode:
            assert not p.stdout and not p.stderr
            raise ValueError("Manager rejected request")
        return p.stdout

    return exchange


def select(h, channel=8, revision=0, profile='vrx.max.wf'):
    h.tick()
    result = h.call('selector', '0.1.0', '0.1.0', profile=profile,
                    extra=(str(revision), str(channel)))
    assert result[10:13] == ['aux-v1', str(revision+1), str(channel)]
    return choices.Binding('outline', profile, '0.1.0', sha256(h.payloads[0]).hexdigest(),
                           revision+1, channel)


def load(h, profile='vrx.max.wf'):
    h.tick()
    h.call('install', '0.1.0', data=h.payloads[0], profile=profile)


def observed():
    return [tuple(map(int, row.split())) for row in Path('captured').read_text().splitlines()]


@pytest.mark.parametrize('profile', ['vrx.max.wf', 'vrx.max.hf'])
def test_choices_on_one_launch(host, profile):
    h = host
    send = client(h)
    with h.running(profile):
        load(h, profile)
        target = select(h, profile=profile)
        old = choices.read(send, target)
        assert (old.axes, old.weight) == (0, 0)
        tokens = {old.nonce}
        for axes, weight in [(3, 0), (1, 25), (2, 70), (3, 100), (0, 100)]:
            new = choices.apply(send, old, roll=bool(axes & 1), yaw=bool(axes & 2), weight=weight)
            assert new == choices.Reading(target, new.nonce, axes, weight)
            assert observed()[-1] == (new.nonce, 1, 8, axes, weight)
            assert new.nonce not in tokens
            tokens.add(new.nonce)
            with pytest.raises(ValueError):
                choices.apply(send, old, roll=True, yaw=True, weight=100)
            assert choices.read(send, target) == new
            old = new
        changed = select(h, 16, 1, profile)
        fresh = choices.read(send, changed)
        assert observed()[-1] == (fresh.nonce, 2, 16, 0, 0)
        assert fresh.nonce not in tokens
        with pytest.raises(ValueError):
            choices.read(send, target)
        assert len(observed()) == 7


def test_rejection_after_failed_restart(host):
    h = host
    send = client(h)
    with h.running():
        load(h)
        target = select(h)
        active = choices.apply(send, choices.read(send, target), roll=False, yaw=True, weight=70)
        Path('decline-next').touch()
        with pytest.raises(ValueError):
            choices.apply(send, active, roll=True, yaw=False, weight=50)
        with pytest.raises(ValueError):
            choices.read(send, target)
        h.tick()
        assert h.call('recover', '0.1.0', '0.1.0')[3] == 'running'
        recovered = choices.read(send, target)
        assert recovered.nonce != active.nonce
        assert (recovered.axes, recovered.weight) == (0, 0)
        assert observed()[-1] == (recovered.nonce, 1, 8, 0, 0)
        assert len(observed()) == 4


def test_limits_and_wrong_identity(host):
    h = host
    send = client(h)
    with h.running():
        load(h)
        with pytest.raises(ValueError):
            send(('outline', 'vrx.max.wf', 'sim-read', '0.1.0'))
        target = select(h)
        p = choices.read(send, target)
        for update in [dict(profile='vrx.max.hf'), dict(version='0.2.0'),
                       dict(channel=16), dict(worker='a'*64), dict(revision=2)]:
            with pytest.raises(ValueError):
                choices.read(send, replace(target, **update))
        valid = ['outline', target.profile, 'sim-choose', '0.1.0', '1', '8',
                 str(p.nonce), '3', '75']
        for index, value in [(0, 'another'), (1, 'vrx.max.hf'), (2, 'status'),
                             (3, '0.2.0'), (4, '2'), (4, '0'), (4, '01'), (5, '4'),
                             (5, '16'), (6, '0'), (6, str(p.nonce+1)), (6, str(2**64)),
                             (6, '+1'), (6, '001'), (7, '-1'), (7, '4'), (7, '03'),
                             (8, '101'), (8, '0x10'), (8, '4 '), (8, '0.5')]:
            altered = valid.copy()
            altered[index] = value
            with pytest.raises(ValueError):
                send(altered)
        first = send(valid)
        with pytest.raises(ValueError):
            send(valid)
        assert choices.read(send, target) == choices._parse(target, first)
        assert len(observed()) == 2
        for args in [(True, False, True), (0, True, 22), (True, 1, 22),
                     (True, False, -1), (False, True, 101), (True, True, 1.1)]:
            with pytest.raises(ValueError):
                choices.apply(send, p, roll=args[0], yaw=args[1], weight=args[2])
        no_owner = select(h, 11, 1)
        with pytest.raises(ValueError):
            choices.read(send, no_owner)
        assert len(observed()) == 2


@pytest.mark.parametrize('when', ['write', 'verify'])
def test_lost_response_no_write_retry(host, when):
    h = host
    send = client(h)
    with h.running():
        load(h)
        target = select(h)
        old = choices.read(send, target)
        actions = []

        def lose(args):
            actions.append(args[2])
            reply = send(args)
            if len(actions) == (2 if when == 'write' else 3):
                return b''
            return reply

        with pytest.raises(ValueError):
            choices.apply(lose, old, roll=True, yaw=False, weight=60)
        assert actions.count('sim-choose') == 1
        assert len(observed()) == 2
        applied = choices.read(send, target)
        assert applied.nonce != old.nonce
        assert (applied.axes, applied.weight) == (1, 60)
        # A fresh status check is the only way to resolve an unknown result.
        with pytest.raises(ValueError):
            choices.apply(send, old, roll=True, yaw=False, weight=60)
        assert len(observed()) == 2


def test_two_changes_race_and_service_restarts(host):
    h = host
    send = client(h)
    with h.running():
        load(h)
        target = select(h)
        old = choices.read(send, target)
        prefix = [h.manager, target.widget, target.profile, 'sim-choose', target.version,
                  '1', '8', str(old.nonce)]
        h.tick()
        options = [(1, 60), (2, 80)]
        procs = [subprocess.Popen([*prefix, str(axis), str(weight)], cwd=h.root,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE) for axis, weight in options]
        results = [p.communicate(input=b'', timeout=12) for p in procs]
        assert sum(p.returncode == 0 for p in procs) == 1
        current = choices.read(send, target)
        for p, (raw, error), option in zip(procs, results, options):
            assert not error
            if p.returncode:
                assert not raw
            else:
                assert choices._parse(target, raw) == current
                assert (current.axes, current.weight) == option
        assert len(observed()) == 2
    with h.running():
        h.tick()
        until(lambda: len(observed()) == 3)
        fresh = choices.read(send, target)
        assert fresh.nonce != current.nonce and (fresh.axes, fresh.weight) == (0, 0)
        with pytest.raises(ValueError):
            send(tuple(prefix[1:-1]) + (str(current.nonce), '3', '100'))
        assert choices.read(send, target) == fresh


def test_unavailable_on_ordinary_build(host):
    h = host
    h.manager = h.manager.with_name('regular')
    send = client(h)
    with h.running():
        load(h)
        target = select(h)
        with pytest.raises(ValueError):
            choices.read(send, target)
        with pytest.raises(ValueError):
            send(('outline', target.profile, 'sim-choose', target.version, '1', '8',
                  '123', '3', '100'))
    assert not Path('captured').exists()


def test_refuse_unverified_replies():
    target = choices.Binding('outline', 'vrx.max.wf', '0.1.0', 'a'*64, 1, 8)
    header = f'choices-v1 outline vrx.max.wf {target.worker} 1 8 '.encode()
    assert choices.read(lambda _: header + b'1 0 0\n', target) == choices.Reading(target, 1, 0, 0)
    for value in [b'0 3 90\n', b'1 4 100\n', b'2 0 101\n', b'1 -1 10\n',
                  b'01 0 0\n', b'1 0 0\r\n', b'1  2 3\n', b'1 3 0', b'1 3 0\n\n',
                  str(2**64).encode() + b' 3 20\n', b'1 2 3\nmore\n', b'\xff']:
        with pytest.raises(ValueError):
            choices.read(lambda _: header + value, target)
    for change in [dict(worker='.'*64), dict(widget='No'), dict(profile='any'),
                   dict(version='v1'), dict(revision=False), dict(revision=0),
                   dict(channel=1), dict(channel=17)]:
        with pytest.raises(ValueError):
            replace(target, **change)
