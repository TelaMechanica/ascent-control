
"""Run an explicitly forked observer fixture with no public socket."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


def test_observer(tmp_path):
    cc = os.environ.get('CC', 'cc')
    if sys.platform != 'linux' or not shutil.which(cc):
        pytest.skip('Native observer fixture requires a Linux C compiler')
    tests = Path(__file__).resolve().parent
    source = tests.parent / 'tools/widget_sources/pilot'
    fixture = tmp_path / 'observer'
    subprocess.run([
        cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-pedantic',
        '-I', source, tests / 'pilot_observer.c', source / 'observer.c',
        '-o', fixture,
    ], check=True)
    report = subprocess.run([fixture], input='', check=True,
                            cwd=tmp_path, timeout=70, capture_output=True, text=True)
    assert report.stdout == '31 observation cases passed\n'
    assert report.stderr == ''
