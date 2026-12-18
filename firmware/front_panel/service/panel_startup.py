"""AC+ exclusive UART session. The approved boot selection comes from the installer."""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import termios
import time

from panel_service import Service

RUNTIME = Path('/tmp/ascent-panel')
UART = Path('/dev/ttyS0')
LOCK = Path('/tmp/esp/lock')
STOCK = Path('/ar8030soc/GlassesUI')
STAGE = Path('/ar8030soc/fw')
PROC = Path('/proc')

def available():
    if STAGE.resolve(strict=True)!=STAGE or any(STAGE.glob('esp_fw_*.bin')):
        return False
    return subprocess.run(['pidof','esp_upgrade'],stdout=subprocess.DEVNULL).returncode==1


def owners():
    """Count descriptors, including duplicates and other paths to the same device."""
    target = UART.stat()
    if not stat.S_ISCHR(target.st_mode) or UART.is_symlink():
        raise RuntimeError('Panel device changed')
    result = []
    for proc in PROC.iterdir():
        if not proc.name.isdecimal():
            continue
        try:
            for fd in (proc / 'fd').iterdir():
                try:
                    info = fd.stat()
                    if stat.S_ISCHR(info.st_mode) and info.st_rdev == target.st_rdev:
                        result.append((int(proc.name), (proc / 'exe').resolve(strict=True)))
                except (FileNotFoundError, ProcessLookupError):
                    continue
        except (FileNotFoundError, ProcessLookupError):
            continue
    return result


def stock_owner():
    current = owners()
    if len(current) != 1 or current[0][1] != STOCK or STOCK.resolve(strict=True) != STOCK:
        raise RuntimeError('Stock display ownership unconfirmed')
    if not (PROC / str(current[0][0]) / 'exe').samefile(STOCK):
        raise RuntimeError('Stock display executable changed')
    return current


def wait_for(predicate, seconds):
    end = time.monotonic() + seconds
    while not predicate():
        if time.monotonic() >= end:
            raise RuntimeError('Panel handoff timed out')
        time.sleep(.05)


@contextmanager
def lease(enabled):
    if not enabled() or LOCK.parent.resolve(strict=True) != LOCK.parent:
        raise RuntimeError('Panel unavailable')
    descriptor = None
    written = 0
    requested = complete = False

    def handback_requested():
        # The read-only status probe never takes this lock. A confirmed
        # maintenance transaction keeps it until the stock owner is back.
        import fcntl
        nonlocal requested
        try:
            fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            requested = True
            return True
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        return False

    def retained():
        return os.path.samestat(os.fstat(descriptor), LOCK.lstat()) and LOCK.read_bytes() == marker

    try:
        if not available():
            raise RuntimeError('Panel unavailable')
        original = stock_owner()
        role = 'panel-service-v1'
        marker = f'{role}:{os.getpid()}:{original[0][0]}\n'.encode()
        descriptor = os.open(LOCK, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        written = os.write(descriptor, marker)
        if written != len(marker):
            raise RuntimeError('Panel lease incomplete')
        wait_for(lambda: not owners(), 5)
        if not retained() or not enabled() or not available():
            raise RuntimeError('Panel state changed')
        yield retained, handback_requested
        complete = True
    finally:
        if descriptor is not None:
            try:
                if not os.path.samestat(os.fstat(descriptor), LOCK.lstat()):
                    raise RuntimeError('Panel lease changed')
                if LOCK.read_bytes() != marker[:written]:
                    raise RuntimeError('Panel lease changed')
                LOCK.unlink()
                wait_for(lambda: owners() == original, 6)
                if stock_owner() != original or os.path.lexists(LOCK):
                    raise RuntimeError('Stock display handback unconfirmed')
                if complete and requested:
                    # Only the caller holding this exact unlinked inode can
                    # observe the response. No reusable signal file remains.
                    ack = b'stock-returned\n'
                    if os.write(descriptor, ack) != len(ack):
                        raise RuntimeError('Panel acknowledgement incomplete')
            finally:
                os.close(descriptor)


def _check_image(fd, factory, digest):
    """Read only the build receipt over the exclusive descriptor before transfer."""
    import select
    import termios
    import tty

    def packet(op, data):
        return (bytes((254, 239, op, 0, len(data))) + data +
                sum(data).to_bytes(2, 'big') + b'\r\n')

    tty.setraw(fd, termios.TCSANOW)
    attrs = termios.tcgetattr(fd)
    attrs[4] = attrs[5] = termios.B115200
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    nonce = os.urandom(4)
    if not any(nonce):
        raise RuntimeError('Missing receipt nonce')
    request = packet(0xf6, nonce)
    expected = packet(0x76, bytes((1, 1, int(factory[-1]))) + nonce + digest)
    if os.write(fd, request) != len(request):
        raise RuntimeError('Incomplete panel query')
    deadline = time.monotonic() + 2
    buf = b''
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            raise RuntimeError('Panel build unconfirmed')
        chunk = os.read(fd, 512)
        if not chunk:
            raise RuntimeError('Panel disconnected')
        buf += chunk
        if expected in buf:
            return
        # Skip unrelated status polls and retain any split receipt prefix.
        buf = buf[-(len(expected) - 1):]


def start(selection, approved):
    """Run one session. Never acquire a competing owner or restart on lost approval."""
    selected = selection()
    if selected is None:
        return
    boot, profile, costume, factory, digest = selected
    if (profile not in ('vrx.max.wf', 'vrx.max.hf') or costume!='C01'
            or factory not in ('1.18.4','1.18.5') or selected[2:] not in approved
            or not re.fullmatch('[a-f0-9]{64}', digest) or int(digest,16)==0):
        raise ValueError('Unapproved panel selection')

    def enabled():
        return (selection()==selected and selected[2:] in approved
                and (PROC/'sys/kernel/random/boot_id').read_text().strip()==boot)

    wait_for(lambda: not enabled() or (LOCK.parent.exists() and not os.path.lexists(LOCK)
                                      and STAGE.exists() and UART.exists() and owners()), 12)
    with lease(enabled) as (retained, handback):
        fd=os.open(UART,os.O_NOCTTY|os.O_NOFOLLOW|os.O_RDWR|os.O_NONBLOCK)
        try:
            previous=termios.tcgetattr(fd)
            expected=[(os.getpid(),Path(sys.executable).resolve())]
            last=-1.
            def keep():
                nonlocal last
                if not retained() or handback():
                    return False
                if time.monotonic()-last>.3:
                    if not enabled() or not available() or owners()!=expected:
                        return False
                    last=time.monotonic()
                return True
            try:
                if not keep():
                    return
                _check_image(fd,factory,bytes.fromhex(digest))
                import panel_mode
                try:
                    panel_mode.reconcile()
                except (ValueError,KeyError,OSError,TypeError):
                    pass  # Unconfirmed change stays pending and inhibits another write.
                Service(fd).run(keep)
            finally:
                termios.tcsetattr(fd,termios.TCSANOW,previous)
        finally:
            os.close(fd)
