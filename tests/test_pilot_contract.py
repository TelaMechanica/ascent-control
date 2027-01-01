"""Offline contract for one simulated input owner, independent of the UI."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from runtime import caddx_crsf


def test_synthetic_owner(tmp_path):
    cc = os.environ.get('CC', 'cc')
    if sys.platform != 'linux' or not shutil.which(cc):
        pytest.skip('Native simulation requires a Linux C compiler')
    tests = Path(__file__).resolve().parent
    source = tests.parent / 'tools/widget_sources/pilot'
    fixture = tmp_path / 'pilot_check'
    subprocess.run([
        cc, '-std=c11', '-Wall', '-Wextra', '-Werror', '-I', source,
        tests / 'pilot_contract.c', source / 'pilot.c', '-o', fixture,
    ], check=True, timeout=120)
    report = subprocess.check_output([fixture], timeout=30, text=True)
    sample, status = report.splitlines()
    assert status == 'pilot input checks passed'
    packet = bytes.fromhex(sample)
    channels = caddx_crsf.decode_channels(packet)
    assert caddx_crsf.build_rc_channels(channels) == packet
    assert (channels[0], channels[3], channels[9]) == (876, 1100, 1811)
