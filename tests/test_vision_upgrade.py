"""Pair identity and atomic boot transitions, isolated from any receiver."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shlex
import shutil
import struct
import subprocess
import sys

import pytest

from tools import vision_platform as platform


def digest(data):
    return sha256(data).hexdigest()


def elf(text):
    blob = bytearray(128)
    blob[:7] = b'\x7fELF\x02\x01\x01'
    struct.pack_into('<HHIQQ', blob, 16, 3, 183, 1, 8, 64)
    struct.pack_into('<HH', blob, 54, 56, 1)
    struct.pack_into('<IIQQQQ', blob, 64, 1, 5, 0, 0, 0, 128)
    return bytes(blob) + text + b'\0'


def image(path, service=b'current', profile='vrx.max.wf'):
    binary = elf(service)
    target = path / ('platform/root' + platform.HOST)
    target.parent.mkdir(parents=True)
    target.write_bytes(binary)
    model, hardware = platform.BOARDS[profile]
    record = dict(schema='ascent.vision.platform.v1', model=model, hardware=hardware,
                  profile=profile, firmware=platform.FIRMWARE, service=[platform.HOST,'serve',profile],
                  frame_age_ms=28, files={'root'+platform.HOST:digest(binary)})
    receipt = json.dumps(dict(schema='ascent.vision.build.v1', platform=record, frame_age_ms=28)).encode()
    (path/'receipt.json').write_bytes(receipt)
    display = elf(f'ascent-vision-v1/{profile}/{digest(binary)}'.encode())
    (path/'owner').write_bytes(display)
    return (path, digest(receipt), path/'owner', digest(display))


def test_approved_pair_only(tmp_path):
    current = image(tmp_path/'a')
    wrong = image(tmp_path/'b', profile='vrx.max.hf')
    for row in [(current, wrong), (current, current),
                ((*current[:3], '0'*64), None), ((current[0], '0'*64, *current[2:]), None),
                ((*current[:2], *wrong[2:]), None)]:
        with pytest.raises(ValueError):
            platform.compose(tmp_path/'rejected', *row)
        assert not (tmp_path/'rejected').exists()
    for data in (b'x', elf(b'display').replace(b'\xb7', b'\x3e'), elf(b'')[:60],
                 elf(b'')[:24] + bytes(8) + elf(b'')[32:]):
        with pytest.raises(ValueError):
            platform.executable(data)
    (current[0]/('platform/root'+platform.HOST)).write_bytes(b'changed')
    with pytest.raises(ValueError):
        platform.pair(*current)


def compile_manager(out, runtime):
    cxx = os.environ.get('CXX', 'c++')
    if (sys.platform != 'linux' or not shutil.which(cxx) or not shutil.which('pkg-config')
            or subprocess.call(['pkg-config','--exists','Qt5Core'])):
        pytest.skip('Linux and Qt 5 development tools required')
    path = out/'vision_platform.h'
    path.write_text(path.read_text().replace('/usrdata/ascent/runtime', str(runtime)))
    flags = shlex.split(subprocess.check_output(['pkg-config','--cflags','--libs','Qt5Core'],text=True))
    subprocess.run([cxx,'-std=c++17','-fPIC','-O2','-Wall','-Wextra','-Werror','-I.',
                    Path(__file__).with_name('vision_platform.cpp'), *flags, '-o','gate'],cwd=out,check=True)


def test_atomic_upgrade(tmp_path):
    runtime = tmp_path/'runtime'
    runtime.mkdir(mode=0o700)
    live = runtime/'vision-v1'
    peer = runtime/'another-widget'
    peer.write_bytes(b'preserve')
    old = image(tmp_path/'one', b'prior')
    new = image(tmp_path/'two')
    first, update = tmp_path/'first', tmp_path/'update'
    platform.compose(first, old)
    platform.compose(update, new, old)
    for out in (first, update):
        compile_manager(out, runtime)

    def run(where, action='begin', ok=True):
        result = subprocess.run(['./gate', action],cwd=where,capture_output=True,text=True)
        assert (result.returncode == 0) == ok, result.stderr
        return result.stdout.strip()

    assert run(first) == 'absent'
    run(update,'install',False)
    run(first,'install')
    assert run(first) == 'trial'
    run(first,ok=False)
    (live/'ticket').write_bytes(b'invalid')
    run(first,ok=False)
    # An interrupted first install must return to an empty platform.
    (live/'ticket').write_bytes(b'00000000-0000-4000-8000-000000000000')
    assert run(first) == 'absent'
    assert not live.exists()
    run(first,'retry')
    assert run(first) == 'trial'
    (live/'ticket').write_bytes(b'ready')
    assert run(first) == 'current'
    os.link(live/'display', runtime/'extra')
    run(first,ok=False)
    (runtime/'extra').unlink()
    (live/'extra').touch()
    run(first,ok=False)
    (live/'extra').unlink()
    (live/'display').chmod(0o755)
    run(first,ok=False)
    (live/'display').chmod(0o700)
    assert run(first) == 'current'
    run(first,'install',False)
    saved = (update/'display').read_bytes()
    (update/'display').write_bytes(b'foreign')
    run(update,'install',False)
    assert run(first) == 'current'
    (update/'display').write_bytes(saved)
    run(update,'install')
    assert run(update) == 'trial'
    assert (live/'display').read_bytes() == saved
    backup = runtime/('.vision-previous-' + digest(saved))
    (backup/'display').write_bytes(b'bad')
    run(update,'rollback',False)
    assert (live/'display').read_bytes() == saved
    (backup/'display').write_bytes((first/'display').read_bytes())
    run(first,ok=False)
    # A power loss between the first attempt and healthy acknowledgement.
    (live/'ticket').write_bytes(b'00000000-0000-4000-8000-000000000000')
    assert run(update) == 'previous'
    assert run(first) == 'current'
    assert (live/'display').read_bytes() == (first/'display').read_bytes()
    run(update,'retry')
    assert run(update) == 'trial'
    (live/'ticket').write_bytes(b'ready')
    assert run(update) == 'current'
    run(update,'rollback')
    assert run(update) == 'previous'
    assert peer.read_bytes() == b'preserve'
    (live/'visionctl').unlink()
    (live/'visionctl').symlink_to(first/'visionctl')
    run(first,ok=False)
    run(update,'install',False)
