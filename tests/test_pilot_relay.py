"""Run the Linux parent, manager and child on anonymous socket pairs."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


def test_relay(tmp_path):
    cc = os.environ.get('CC', 'cc')
    if sys.platform != 'linux' or not shutil.which(cc):
        pytest.skip('Native relay fixture requires a Linux C compiler')
    tests = Path(__file__).resolve().parent
    source = tests.parent / 'tools/widget_sources/pilot'
    fixture = tmp_path / 'relay'
    subprocess.run([
        cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-pedantic',
        '-DAC_SIMULATE_MANAGED', '-I', source, tests / 'pilot_relay.c',
        source / 'relay.c', source / 'observer.c', '-o', fixture,
    ], check=True, timeout=90)
    result = subprocess.run([fixture], check=True, cwd=tmp_path, input='',
                            capture_output=True, timeout=60, text=True)
    assert result.stdout == '21 relay cases passed\n'
    assert result.stderr == ''
