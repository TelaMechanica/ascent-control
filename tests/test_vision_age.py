"""Check host-selected expiration with generated data and local builds."""
import ctypes as ct
from hashlib import sha256
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from zipfile import ZipFile

import pytest

from tools import compose_vision
from tools.widget_sources.vision import build
from vision_native import Host, SOURCES
from vision_samples import encode, sample


def approval():
    release, entry, _ = sample()
    return dict(schema='ascent.vision.approval.v1', label='OUTLINE',
                releases=[dict(entry=entry, worker_sha256=release.worker_sha256,
                               worker_bytes=release.worker_bytes)])


def read(review):
    raw = encode(review)
    return compose_vision.decode(raw, sha256(raw).hexdigest())


def test_default_is_unchanged_and_only_review_can_shorten():
    base = approval()
    assert read(base)[-1] == 80
    assert build.frame_header() == (SOURCES/'vision.h').read_bytes()
    for age in (1, 28, 80):
        custom = dict(base, frame_age_ms=age)
        assert read(custom)[-1] == age
        assert f'#define VISION_FRESH_MS {age}'.encode() in build.frame_header(age).splitlines()
        with pytest.raises(ValueError):
            compose_vision.decode(encode(custom), sha256(encode(base)).hexdigest())
    base['releases'][0]['frame_age_ms'] = 28
    with pytest.raises(ValueError):
        read(base)


@pytest.mark.parametrize('invalid', [None, True, False, 0, -1, 81, 100000, 4.0, '12', [], {}])
def test_age_is_an_integer_within_the_existing_ceiling(invalid):
    with pytest.raises(ValueError):
        read(dict(approval(), frame_age_ms=invalid))
    with pytest.raises(ValueError):
        build.frame_header(invalid)


def test_template_drift_is_not_a_silent_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(build, 'HERE', tmp_path)
    for body in [b'', b'#define VISION_FRESH_MS 800\n', b'#define VISION_FRESH_MS 80\n'*2]:
        (tmp_path/'vision.h').write_bytes(body)
        with pytest.raises(ValueError):
            build.frame_header(28)


@pytest.mark.parametrize('age', [1, 28, 80])
def test_expiry_at_snapshot_and_before_submission(tmp_path, monkeypatch, age):
    cc = os.environ.get('CC', 'cc')
    if sys.platform != 'linux' or not shutil.which(cc):
        pytest.skip('Linux C compiler required')
    monkeypatch.chdir(tmp_path)
    paths = (SOURCES/'paths.h').read_text().replace('/tmp/ascent-vision-v1', './run')
    Path('paths.h').write_text(paths)
    Path('approved.h').write_text(build.header([sample()[0]]))
    Path('vision.h').write_bytes(build.frame_header(age))
    shutil.copyfile(SOURCES/'surface.c', 'surface.c')
    # A local monotonic test clock allows exact boundary checks even on a busy runner.
    Path('test_time.c').write_text('''
#define _POSIX_C_SOURCE 200809L
#include <time.h>
static int now;
void tick_ms(int n) { now = n; }
int test_time(clockid_t id, struct timespec *out) {
  if (id != CLOCK_MONOTONIC || !out) return -1;
  out->tv_sec = now / 1000;
  out->tv_nsec = (now % 1000) * 1000000L;
  return 0;
}
''')
    subprocess.run([cc, '-std=c11', '-fPIC', '-shared', '-Dclock_gettime=test_time',
                    'surface.c', 'test_time.c', '-o', 'surface.so'], check=True)
    host = Host(tmp_path, tmp_path, ())
    host.runtime.mkdir(mode=0o700, parents=True)
    host.runtime.parent.chmod(0o700)
    host.lease.write_bytes(struct.pack('<Q', 1000))
    host.surface.tick_ms.argtypes = [ct.c_int]
    host.surface.tick_ms.restype = None
    host.surface.tick_ms(5000 + age)
    host.publish(stamp=5000)
    assert host.compose() == 1 and host.present()
    assert host.compose() == 1
    host.surface.tick_ms(5001 + age)
    assert not host.present()
    assert host.compose() == 0 and host.present()
    assert host.ack.read_text().split()[2:] == ['0', '0', '0']
    host.publish(stamp=5002 + age, sequence=2)
    assert host.compose() == 0
    host.surface.tick_ms(5002 + age)
    assert host.compose() == 1 and host.present()


def test_kit_and_optional_display_share_the_reviewed_limit(tmp_path):
    zig = os.environ.get('ZIG', 'zig')
    if sys.platform != 'linux' or not shutil.which(zig):
        pytest.skip('Linux and Zig required for the standalone host kit')
    library = tmp_path/'library'
    library.mkdir(mode=0o700)
    release, _, raw = sample()
    (library/release.name).write_bytes(raw)
    prior = None
    for age in (80, 28):
        blob = encode(dict(approval(), frame_age_ms=age))
        stage = tmp_path/f'kit-{age}'
        source = os.environ.get('ASCENT_DISPLAY_SOURCE')
        report = compose_vision.compose(blob, sha256(blob).hexdigest(), library, stage,
                                        zig, display_source=Path(source) if source else None,
                                        platform='vrx.max.wf' if age == 28 else None)
        assert report['frame_age_ms'] == age
        with ZipFile(stage/'vision-host.zip') as z:
            assert z.read('vision.h') == build.frame_header(age)
            pins = [sha256(z.read(name)).hexdigest() for name in ('visionctl', 'libascent_vision.a')]
        if age == 28:
            platform = report['platform']
            assert platform['files']['root' + platform['service'][0]] == pins[0]
            assert platform['files']['sdk/libascent_vision.a'] == pins[1]
            assert platform['frame_age_ms'] == age
            assert (stage/'platform/sdk/vision.h').read_bytes() == build.frame_header(age)
        else:
            assert 'platform' not in report and not (stage/'platform').exists()
        if source:
            pins.append(report['display_probe']['sha256'])
        if prior:
            assert all(a != b for a, b in zip(pins, prior, strict=True))
        prior = pins
