"""Compare the two-axis session against a slow enumeration in isolation."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


def test_scaled_inputs(tmp_path):
    cc = os.environ.get('CC', 'cc')
    if sys.platform != 'linux' or not shutil.which(cc):
        pytest.skip('Native simulation requires a Linux C compiler')
    tests = Path(__file__).resolve().parent
    source = tests.parent / 'tools/widget_sources/pilot'
    binary = tmp_path / 'neutral'
    subprocess.run([
        cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-pedantic',
        '-I', source, tests / 'pilot_scale.c', source / 'pilot.c',
        source / 'session.c', '-o', binary,
    ], check=True, timeout=120)
    run = subprocess.run([binary], cwd=tmp_path, input='', check=True,
                         text=True, capture_output=True, timeout=60)
    assert run.stdout == '503367 interval checks passed\n'
    assert not run.stderr
