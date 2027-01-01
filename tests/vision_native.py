"""Compile the real host components against private directories and synthetic pins."""
from contextlib import contextmanager
import ctypes as ct
from hashlib import sha256
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import time

import pytest

SOURCES = Path(__file__).resolve().parents[1] / 'tools/widget_sources/vision'
WIDTH, HEIGHT = 320, 180
PLANE = WIDTH * HEIGHT
Pixel = ct.c_uint32
PROFILE = 'vrx.max.wf'


def ms():
    return time.monotonic_ns() // 1_000_000


def until(predicate, timeout=4):
    until_time = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= until_time:
            raise AssertionError('Timed out waiting for service evidence')
        time.sleep(.02)


def compile_host(root, *, worker=None, channels=(), clocked_surface=False):
    cc = os.environ.get('CC', 'cc')
    if sys.platform != 'linux' or not shutil.which(cc):
        pytest.skip('Linux toolchain required for native service tests')
    flags = [cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror']
    for src in (*SOURCES.glob('*.h'), *SOURCES.glob('*.c')):
        shutil.copyfile(src, root / src.name)
    paths = root / 'paths.h'
    paths.write_text(paths.read_text().replace('/tmp/ascent-vision-v1', './run')
                     .replace('/usrdata/', './usrdata/'))
    if worker is None:
        subprocess.run([*flags, str(Path(__file__).with_name('vision_stub.c')), '-o', 'stub'],
                       cwd=root, check=True)
        worker = (root / 'stub').read_bytes()
    payloads = (worker, worker + b'v2', b'unlaunchable')
    from tools.widget_sources.vision.build import header
    from ascent_core.vision_widget import Release
    rows = [Release('outline', f'0.{i+1}.0', 'a'*64, sha256(d).hexdigest(), len(d),
                    channels if i == 0 else ())
            for i, d in enumerate(payloads)]
    (root / 'approved.h').write_text(header(rows))
    shutil.copyfile(Path(__file__).with_name('vision_publication.c'),root/'publication.c')
    subprocess.run([*flags,'publication.c','storage.c','-o','publication'],cwd=root,check=True)
    subprocess.run([*flags, 'manager.c', 'storage.c', 'supervisor.c', '-o', 'manager'],
                   cwd=root, check=True)
    clock = ([str(Path(__file__).with_name('vision_clock.c')), '-Wl,--wrap=clock_gettime']
             if clocked_surface else [])
    subprocess.run([*flags, '-shared', '-fPIC', 'surface.c', *clock, '-o', 'surface.so'],
                   cwd=root, check=True)
    return payloads


class Context(ct.Structure):
    _fields_ = [('pixels', Pixel * PLANE), ('instance', ct.c_uint64),
                ('sequence', ct.c_uint64), ('sample_ms', ct.c_uint64),
                ('pending', ct.c_int), ('outlined', ct.c_int), ('withdrawn', ct.c_int)]


class Host:
    def __init__(self, root, compiled, payloads):
        self.root, self.payloads = root, payloads
        self.manager = compiled / 'manager'
        self.surface = ct.CDLL(str(compiled / 'surface.so'))
        self.surface.ascent_vision_compose.argtypes = (ct.POINTER(Context), ct.POINTER(Pixel),
            ct.c_size_t, ct.c_uint, ct.c_uint, ct.c_uint, ct.c_int)
        self.surface.ascent_vision_layer.argtypes = self.surface.ascent_vision_compose.argtypes
        self.surface.ascent_vision_present.argtypes = (ct.POINTER(Context), ct.c_int)
        self.context = Context()
        self.runtime = root / 'run/outline'
        self.store = root / 'usrdata/ascent/widgets/outline/vision-v1'
        self.channel = self.runtime / 'ascent_outline_frame.bin'
        self.lease = root / 'run/instance'
        self.ack = root / 'run/presentation'
        self.pixels = (Pixel * (PLANE * 9))()

    def compose(self, *, width=WIDTH, height=HEIGHT, stride=WIDTH*4, visible=True, size=None):
        size = ct.sizeof(self.pixels) if size is None else size
        return self.surface.ascent_vision_compose(
            ct.byref(self.context), self.pixels, size, width, height, stride, visible)

    def present(self, success=True):
        return self.surface.ascent_vision_present(ct.byref(self.context), success)

    def tick(self):
        assert self.compose() >= 0
        assert self.present() == 1

    def publish(self, *, instance=1000, sequence=1, stamp=None, color=0xFFFF00FF, field=None):
        active = (sequence - 1) % 3
        size = 120 + PLANE * 12
        header = [0x32414d41, 3, 120, WIDTH, HEIGHT, WIDTH*4, 3, 1, PLANE*4,
                  size, instance, sequence, ms() if stamp is None else stamp, sequence, active]
        if field is not None:
            # A one-millisecond future timestamp can already be current
            # before the consumer is scheduled.
            header[field] += 10000 if field == 12 else 1
        raw = bytearray(size)
        struct.pack_into('<8I6Q10I', raw, 0, *header, *([0]*9))
        struct.pack_into('<I', raw, 120 + active * PLANE*4, color)
        self.channel.write_bytes(raw)

    def call(self, action='status', wanted='-', current='-', pending='-', data=b'',
             profile=PROFILE, check=True, extra=()):
        result = subprocess.run([self.manager, 'outline', profile, action, wanted, current, pending, *extra],
            cwd=self.root, input=data, capture_output=True, timeout=12)
        if check:
            assert result.returncode == 0, (result.returncode, result.stderr)
            return result.stdout.decode('ascii').split()
        assert result.returncode and not result.stdout

    @contextmanager
    def running(self, profile=PROFILE):
        with subprocess.Popen([self.manager, 'serve', profile], cwd=self.root,
                              stdin=subprocess.DEVNULL) as daemon:
            try:
                until(lambda: (self.root / 'run/manager.sock').is_socket() or daemon.poll() is not None)
                assert daemon.poll() is None
                yield daemon
            finally:
                if daemon.poll() is None:
                    daemon.terminate()
                    try:
                        daemon.wait(timeout=6)
                    except subprocess.TimeoutExpired:
                        daemon.kill()
                        daemon.wait()
                assert daemon.returncode == 0
