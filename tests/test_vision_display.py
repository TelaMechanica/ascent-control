"""Real offscreen Qt5 rendering and pinned-source build checks. No device."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

import pytest

from tools.widget_sources.vision import max_display as display
from vision_samples import sample


def test_no_unreviewed_display_input(tmp_path):
    with pytest.raises(ValueError, match='Unreviewed'):
        display.integrate(b'/* different branch */')
    with pytest.raises(ValueError, match='reviewed family'):
        display.compile_owner(tmp_path, tmp_path/'unexpected', 'zig', [])
    assert not (tmp_path/'unexpected').exists()
    one = {'a.c': b'one', 'b.c': b'two'}
    assert display.input_digest(one) == display.input_digest(dict(reversed(one.items())))
    assert display.input_digest(one) != display.input_digest(dict(one, added=b''))
    assert display.input_digest(one) != display.input_digest({'b.c': b'one', 'a.c': b'two'})


def test_no_change_to_required_symbols():
    reference = ({'init'}, {'read'}, set())
    display.check_interface(reference, ({'init'}, {'read'}, display.OPTIONAL))
    for invalid in [({'init', 'extra'}, {'read'}, display.OPTIONAL),
                    ({'init'}, {'read', 'extra'}, display.OPTIONAL),
                    ({'init'}, {'read', 'lstat'}, display.OPTIONAL - {'lstat'}),
                    ({'init'}, {'read'}, display.OPTIONAL | {'extra'}),
                    (set(), set(), set())]:
        with pytest.raises(ValueError, match='interface'):
            display.check_interface(reference, invalid)


def test_unsupported_target_tree_is_rejected(tmp_path, monkeypatch):
    calls = []

    def changed(args, **kwargs):
        assert '--no-replace-objects' in args and kwargs['env']['GIT_NO_LAZY_FETCH'] == '1'
        calls.append(args)
        return b'0'*40 + b'\n'

    monkeypatch.setattr(subprocess, 'check_output', changed)
    with pytest.raises(ValueError, match='tree'):
        display.committed(tmp_path)
    assert len(calls) == 1


def test_pinned_arm_display_is_reproducible(tmp_path):
    repo = os.environ.get('ASCENT_DISPLAY_SOURCE')
    if not repo:
        pytest.skip('Set ASCENT_DISPLAY_SOURCE to the pinned shared display source repository')
    path = Path(repo).resolve()
    release = sample()[0]
    inputs = display.committed(path)
    assert len(inputs) == 15
    staged = display.integrate(inputs[display.BASE])
    assert staged.count(b'visual_tick(OVL.current,') == 1
    assert staged.index(b'visual_tick(OVL.current,') < staged.index(b'    if (MapHidden) {')
    assert staged.count(b'visual_release(p);') == 1
    assert staged.count(b'#include "max_layer.inc"') == 1
    first = None
    for n in ('a', 'b'):
        dest = tmp_path / n
        receipt = display.compile_owner(path, dest, os.environ.get('ZIG', 'zig'), [release])
        raw = (dest/'display.so').read_bytes()
        assert json.loads((dest/'display.json').read_bytes()) == receipt
        assert receipt['sha256'] == sha256(raw).hexdigest()
        assert receipt['bytes'] == len(raw) and receipt['inputs'] == display.INPUT_SHA256
        assert raw[:6] == b'\x7fELF\x02\x01' and raw[16:20] == b'\x03\x00\xb7\x00'
        assert sorted(display.OPTIONAL) == receipt['optional']
        if first is None:
            first = raw
        assert raw == first


@pytest.fixture(scope='module')
def qt_renderer(tmp_path_factory):
    # The reader has the same weak libc bindings as the ARM64 build. Use
    # that toolchain to avoid host-specific fortified inline substitutions.
    zig = os.environ.get('ZIG', 'zig')
    cxx = os.environ.get('CXX', 'c++')
    if (sys.platform != 'linux' or not all(shutil.which(t) for t in [zig, cxx, 'pkg-config'])
            or subprocess.call(['pkg-config', '--exists', 'Qt5Widgets'])):
        pytest.skip('Linux, Zig, C++ and Qt5 Widgets development files required')
    root = tmp_path_factory.mktemp('offscreen')
    for name in ('vision.h', 'surface.c', 'max_layer.inc', 'max_reader.c', 'vision_output.h', 'vision_qt.h'):
        shutil.copyfile(display.HERE/name, root/name)
    paths = (display.HERE/'paths.h').read_text()
    (root/'paths.h').write_text(paths.replace('/tmp/ascent-vision-v1', './run')
                               .replace('/usrdata/', './usrdata/'))
    (root/'approved.h').write_text('#define VISION_WIDGET "outline"\n')
    flags = ['-O2', '-fPIC', '-Wall', '-Wextra', '-Werror']
    subprocess.run([zig, 'cc', '-std=c11', *flags, '-fno-builtin', '-c', 'max_reader.c', '-o', 'surface.o'],
                   cwd=root, check=True)
    qt = subprocess.check_output(['pkg-config', '--cflags', '--libs', 'Qt5Widgets'], text=True)
    subprocess.run([cxx, '-std=c++17', *flags, '-I.', str(Path(__file__).with_name('vision_qt.cpp')),
                    'surface.o', *shlex.split(qt), '-o', 'display-check'], cwd=root, check=True)
    return root/'display-check'


@pytest.mark.parametrize('scale', [1, 2, 3, 4, 5, 6])
def test_offscreen_rendering_and_loss(qt_renderer, tmp_path, scale):
    result = subprocess.run([qt_renderer, str(scale)], cwd=tmp_path,
                            env=dict(os.environ, QT_QPA_PLATFORM='offscreen',
                                     QT_SCALE_FACTOR='1', QT_AUTO_SCREEN_SCALE_FACTOR='0',
                                     XDG_RUNTIME_DIR=str(tmp_path)), capture_output=True,
                            timeout=20, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f'{320*scale}x{180*scale} checked {4*320*180*scale*scale} pixels' in result.stdout
