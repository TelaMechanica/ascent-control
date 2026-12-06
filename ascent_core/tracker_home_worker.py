"""Read or update Tracker's home elevation using its installed MAX runtime."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time


class Failure(Exception):
    pass


def require(condition, code):
    if not condition:
        raise Failure(code)


def elevation(value):
    return type(value) in (float, int) and abs(value) <= 100000 and math.isfinite(value)


def config(raw):
    if raw is None:
        return None, None, False
    try:
        parts = raw.decode('ascii').split()
        if (len(raw.splitlines()) != 1 or len(parts) not in (2, 3) or
                (len(parts) == 3 and parts[2] != 'crsf-msl')):
            raise ValueError()
        home = float(parts[0])
        if not elevation(home) or (parts[1] != 'egm96' and not elevation(float(parts[1]))):
            raise ValueError()
        return home, parts[1], len(parts) == 3
    except (UnicodeError, ValueError, OverflowError):
        raise Failure('TRACKER_HOME_CONFIG_INVALID') from None


def read_config(path):
    if not path.exists() and not path.is_symlink():
        return None
    require(stat.S_ISREG(path.lstat().st_mode) and path.stat().st_size <= 256, 'TRACKER_HOME_CONFIG_INVALID')
    raw = path.read_bytes()
    config(raw)
    return raw


def replace_config(path, raw):
    if raw is None:
        path.unlink(missing_ok=True)
    else:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
            temp = Path(output.name)
            try:
                output.write(raw)
                output.flush()
                os.fsync(output.fileno())
                os.replace(temp, path)
            finally:
                temp.unlink(missing_ok=True)
    directory = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def report(raw, running, seed, boot):
    home, geoid, crsf = config(raw)
    content = b'absent' if raw is None else b'present\0' + raw
    digest = hashlib.sha256(seed.encode() + boot.encode() + bytes([running]) + content).hexdigest()
    return dict(ok=True, home_msl_m=home, geoid_mode='unset' if geoid is None else
                ('egm96' if geoid == 'egm96' else 'fixed'), crsf_msl=crsf, running=running, revision=digest)


def transaction(path, seed, boot, revision, value, is_running, stop, start, grid_ready):
    raw = read_config(path)
    running = is_running()
    before = report(raw, running, seed, boot)
    if revision is None:
        return before
    require(revision == before['revision'], 'TRACKER_HOME_CHANGED')
    require(elevation(value), 'TRACKER_HOME_INVALID')
    previous, geoid, crsf = config(raw)
    if value == previous:
        return dict(before, readback_verified=True)
    if geoid is None:
        require(grid_ready(), 'TRACKER_HOME_GEOID_REQUIRED')
        geoid = 'egm96'
    new = (f'{value!r} {geoid}' + (' crsf-msl' if crsf else '') + '\n').encode('ascii')
    try:
        if running:
            stop()
        replace_config(path, new)
        if running:
            start()
        verified = read_config(path)
        require(verified == new and is_running() == running, 'TRACKER_HOME_APPLY_FAILED')
        return dict(report(verified, running, seed, boot), readback_verified=True)
    except Exception:
        try:
            current = read_config(path)
            if current != raw:
                if is_running():
                    stop()
                replace_config(path, raw)
            if running and not is_running():
                start()
            require(read_config(path) == raw and is_running() == running, 'TRACKER_HOME_ROLLBACK_UNCONFIRMED')
        except Exception:
            raise Failure('TRACKER_HOME_ROLLBACK_UNCONFIRMED') from None
        raise Failure('TRACKER_HOME_PREVIOUS_RESTORED') from None


def main():
    import fcntl
    import uuid
    root = Path('/usrdata/ascent/widgets/tracker')
    runtime = Path('/tmp/ascent-tracker')
    hook = Path('/etc/init.d/S99ztracker')
    binary = root / 'python/bin/python3.11'
    script = root / 'host/receiver_ingress.py'
    require(root.resolve() == root and root.is_dir() and binary.is_file() and script.is_file()
            and hook.is_symlink() and hook.resolve() == root / 'S99ztracker'
            and os.access(hook, os.X_OK), 'TRACKER_HOME_NOT_INSTALLED')
    require(not runtime.is_symlink(), 'TRACKER_HOME_STATE_UNVERIFIED')
    boot = str(uuid.UUID(Path('/proc/sys/kernel/random/boot_id').read_text().strip()))
    seed = sys.argv[1]
    require(re.fullmatch('[a-f0-9]{64}', seed), 'TRACKER_HOME_INVALID')
    revision, value = (sys.argv[2], float(sys.argv[3])) if len(sys.argv) == 4 else (None, None)

    def stopped():
        for exe in Path('/proc').glob('[0-9]*/exe'):
            try:
                if exe.resolve(strict=True) == binary.resolve() and os.fsencode(script) in exe.with_name('cmdline').read_bytes().split(b'\0'):
                    raise Failure('TRACKER_HOME_STATE_UNVERIFIED')
            except FileNotFoundError:
                continue
        return False

    def running():
        pidfile = runtime / 'bridge.pid'
        if not pidfile.exists():
            return stopped()
        require(not pidfile.is_symlink(), 'TRACKER_HOME_STATE_UNVERIFIED')
        pid = pidfile.read_text().strip()
        require(re.fullmatch('[1-9][0-9]{0,7}', pid), 'TRACKER_HOME_STATE_UNVERIFIED')
        proc = Path('/proc') / pid
        try:
            exe = (proc / 'exe').resolve(strict=True)
            argv = (proc / 'cmdline').read_bytes().split(b'\0')
        except FileNotFoundError:
            return stopped()
        require(exe == binary.resolve() and os.fsencode(script) in argv, 'TRACKER_HOME_STATE_UNVERIFIED')
        return True

    def call_hook(action):
        completed = subprocess.run([str(hook), action], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=9)
        require(completed.returncode == 0, 'TRACKER_HOME_SERVICE_FAILED')

    def stop():
        call_hook('stop')
        require(not running(), 'TRACKER_HOME_SERVICE_FAILED')

    def start():
        call_hook('start')
        deadline = time.monotonic() + 6
        expected = config(read_config(root/'position.conf'))[0]
        while time.monotonic() < deadline:
            status = runtime / 'status.json'
            if running() and status.is_file() and not status.is_symlink() and abs(time.time()-status.stat().st_mtime) <= 5:
                pid = (runtime / 'bridge.pid').read_text().strip()
                argv = (Path('/proc') / pid / 'cmdline').read_bytes().split(b'\0')
                if expected is None and b'--home-msl' not in argv:
                    return
                if b'--home-msl' in argv and float(argv[argv.index(b'--home-msl')+1]) == expected:
                    return
            time.sleep(.2)
        raise Failure('TRACKER_HOME_SERVICE_FAILED')

    def grid_ready():
        g = root / 'data/egm96_15.gtx'
        return (g.is_file() and g.resolve() == g and g.stat().st_size == 4153000 and
                (root/'host/egm96_grid.py').is_file() and
                hashlib.sha256(g.read_bytes()).hexdigest() == 'c02a6eb70a7a78efebe5adf3ade626eb75390e170bb8b3f36136a2c28f5326a0')

    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    fd = os.open(root, os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, (fcntl.LOCK_EX if revision else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Failure('TRACKER_HOME_BUSY') from None
        return transaction(root/'position.conf', seed, boot, revision, value, running, stop, start, grid_ready)
    finally:
        os.close(fd)


if __name__ == '__main__':
    try:
        print(json.dumps(main(), allow_nan=False))
    except Failure as error:
        print(json.dumps({'ok': False, 'error': str(error)}))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        print(json.dumps({'ok': False, 'error': 'TRACKER_HOME_STATE_UNVERIFIED'}))
