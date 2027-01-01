"""Application-owned visual layer and matching platform build, without hardware."""
import ctypes as ct
from hashlib import sha256
import os
from pathlib import Path
import struct
import subprocess
from zipfile import ZipFile

import pytest

from ascent_core import vision_service
from tools.widget_sources.vision import build, platform_stage
from vision_native import Host, compile_host


def kit(tmp_path):
    files = {'visionctl': b'service', 'vision.h': build.frame_header(28),
             'libascent_vision.a': b'reader'}
    path = tmp_path / 'host.zip'
    with ZipFile(path, 'x') as archive:
        for key, content in files.items():
            archive.writestr(key, content)
        archive.writestr('host.json', b'{}')
    return path, {k: sha256(v).hexdigest() for k, v in files.items()}


@pytest.mark.parametrize('profile', ['vrx.max.wf', 'vrx.max.hf'])
def test_pair(tmp_path, profile):
    root = tmp_path/'platform'
    archive, pins = kit(tmp_path)
    record = platform_stage.stage(root, archive, pins, profile, 28)
    assert record['service'] == [vision_service.HOST, 'serve', profile]
    assert vision_service.profile(dict(device_name=record['model'], hardware=record['hardware'],
           firmware=record['firmware'], serial_number='test')) == profile
    assert record['files'] == {p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest()
                               for p in root.rglob('*') if p.is_file()}
    assert (root/('root'+vision_service.HOST)).stat().st_mode & 0o777 == 0o700
    assert len(record['files']) == 5 and record['frame_age_ms'] == 28
    with pytest.raises(FileExistsError):
        platform_stage.stage(root, archive, pins, profile, 28)


def test_reject_before_staging(tmp_path):
    root = tmp_path/'bad'
    archive, pins = kit(tmp_path)
    for board, age, digests in [('other', 28, pins), ('vrx.max.hf', 80, pins),
                                ('vrx.max.wf', 28, dict(pins, visionctl='0'*64))]:
        with pytest.raises(ValueError):
            platform_stage.stage(root, archive, digests, board, age)
        assert not root.exists()
    with ZipFile(archive, 'a') as extra:
        extra.writestr('extra', b'')
    with pytest.raises(ValueError):
        platform_stage.stage(root, archive, pins, 'vrx.max.wf', 28)
    assert not root.exists()


ADAPTER = """
#include "vision_output.h"
#include <unistd.h>
extern void test_surface_ms(uint64_t);
static ascent_vision context;
static uint32_t pixels[640*360], shown;
static int fault;
static int show(void *owner, const uint32_t *p, unsigned w, unsigned h, unsigned stride) {
  if (owner != &shown || w != 640 || h != 360 || stride != 2560 ||
      p[0] != p[641] || p[2]) return 0;
  shown = p[0];
  if (fault == 1) test_surface_ms(5081);
  if (fault == 2) unlink("run/instance");
  return fault != 3;
}
static int clear(void *owner) {
  if (owner != &shown) return 0;
  shown = 0;
  return fault != 4;
}
int tick(int visible, int f) {
  const ascent_vision_output layer = {&shown, show, clear};
  fault = f;
  return ascent_vision_tick(&context, &layer, pixels, sizeof pixels, f == 5 ? 641 : 640,
                            360, 2560, visible);
}
int visible(void) { return shown == 0xffff00ff; }
"""


def test_owner_loses_ink_on_every_failure(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    payloads = compile_host(tmp_path, clocked_surface=True)
    Path('adapter.c').write_text(ADAPTER)
    clock = Path(__file__).resolve().with_name('vision_clock.c')
    subprocess.run([os.environ.get('CC', 'cc'), '-std=c11', '-Wall', '-Wextra', '-Werror',
                    '-shared', '-fPIC', 'surface.c', 'adapter.c', str(clock),
                    '-Wl,--wrap=clock_gettime', '-o', 'adapter.so'], check=True)
    h = Host(tmp_path, tmp_path, payloads)
    h.runtime.mkdir(parents=True, mode=0o700)
    h.runtime.parent.chmod(0o700)
    h.lease.write_bytes(struct.pack('<Q', 1000))
    h.publish(stamp=5000)
    h.channel.chmod(0o600)
    h.lease.chmod(0o600)
    lib = ct.CDLL(str(tmp_path/'adapter.so'))
    lib.test_surface_ms.argtypes = (ct.c_uint64,)
    for visible, fault, result in ((0,0,0), (2,0,0), (1,1,-1), (1,3,-1),
                                    (0,4,-1), (1,5,-1), (1,2,-1)):
        lib.test_surface_ms(5000)
        assert lib.tick(1, 0) == 1 and lib.visible()
        h.ack.unlink()
        assert lib.tick(visible, fault) == result and not lib.visible()
        if result == 0:
            assert h.ack.read_text().split()[2:] == ['0','0','0']
        else:
            assert not h.ack.exists()
