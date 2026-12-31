"""Compile the isolated owner. Check its output with the desktop codec."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from runtime import caddx_crsf


def test_session(tmp_path):
    cc = os.environ.get('CC', 'cc')
    if sys.platform != 'linux' or not shutil.which(cc):
        pytest.skip('Native simulation requires a Linux C compiler')
    tests = Path(__file__).resolve().parent
    source = tests.parent / 'tools/widget_sources/pilot'
    fixture = tmp_path / 'session'
    subprocess.run([
        cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-pedantic',
        '-I', source, tests / 'pilot_session.c', source / 'session.c',
        source / 'pilot.c', source / 'side.c', source / 'reader.c', '-o', fixture,
    ], check=True, timeout=120)
    sample, status = subprocess.check_output([fixture], timeout=30, text=True).splitlines()
    assert status == 'input session checks passed'
    values = [(i * 137 + 179) % 2048 for i in range(16)]
    values[0] = 992 - 60
    values[2] = values[4] = 192
    values[3] = 992 + 48
    values[10] = 1792
    packet = bytes.fromhex(sample)
    assert caddx_crsf.decode_channels(packet) == values
    assert caddx_crsf.build_rc_channels(values) == packet
