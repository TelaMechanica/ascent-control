"""Use only generated in-memory deliveries to exercise the native input owner."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from runtime import caddx_crsf


def _status(quality):
    record = bytearray(range(0, 42, 3))
    record[:3] = bytes((0xC8, 12, 0x14))
    record[5] = quality
    record[-1] = caddx_crsf.crc8_d5(record[2:-1])
    return bytes(record)


def test_pilot_stream(tmp_path):
    cc = os.environ.get('CC', 'cc')
    if sys.platform != 'linux' or not shutil.which(cc):
        pytest.skip('Native input fixtures require a Linux C compiler')
    tests = Path(__file__).resolve().parent
    source = tests.parent / 'tools/widget_sources/pilot'
    fixture = tmp_path / 'pilot-stream'
    subprocess.run([
        cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-pedantic',
        '-I', source, tests / 'pilot_stream.c', source / 'stream.c',
        source / 'side.c', source / 'session.c', source / 'pilot.c',
        source / 'exchange.c', '-o', fixture,
    ], check=True, timeout=120)
    sample, result = subprocess.check_output([fixture], text=True, timeout=30).splitlines()
    assert result == 'stream and exchange checks passed'

    # Independently reproduce both status records and the sixteen packed fields.
    # The pilot supplied roll one tick above neutral and the selector on CH11.
    values = [271 + i * 83 for i in range(16)]
    values[0] = 993 - 60
    values[3] = 992 + 48
    values[10] = 1792
    delivery = bytes.fromhex(sample)
    assert delivery == _status(13) + caddx_crsf.build_rc_channels(values) + _status(70)
    assert caddx_crsf.decode_channels(delivery[14:40]) == values
