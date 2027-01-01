"""The public graphics API is usable from both a C host and Qt/C++."""
import os
from pathlib import Path
import shutil
import sys
import subprocess

import pytest


@pytest.mark.parametrize('compiler,standard', [('CC', 'c11'), ('CXX', 'c++17')])
def test_application_graphics(tmp_path, compiler, standard):
    cc = os.environ.get(compiler, 'cc' if compiler == 'CC' else 'c++')
    if not shutil.which(cc):
        pytest.skip('native compiler unavailable')
    root = Path(__file__).resolve().parents[1]
    source = tmp_path / ('test.c' if compiler == 'CC' else 'test.cpp')
    source.write_bytes((root / 'tests/vision_graphics.c').read_bytes())
    exe = tmp_path / 'graphics'
    subprocess.run([cc, '-std=' + standard, '-Wall', '-Wextra', '-Werror',
                    '-I', root / 'tools/widget_sources/vision', source, '-o', exe], check=True)
    subprocess.run([exe], check=True)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux headless loop')
def test_independent_graphics_host(tmp_path):
    cxx = os.environ.get('CXX', 'c++')
    if not shutil.which(cxx):
        pytest.skip('native compiler unavailable')
    root = Path(__file__).resolve().parents[1]
    exe = tmp_path / 'graphics-host'
    subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror',
                    '-I', root / 'tools/widget_sources/vision',
                    root / 'tests/vision_graphics_host.cpp', '-o', exe], check=True)
    subprocess.run([exe], check=True, timeout=5)
