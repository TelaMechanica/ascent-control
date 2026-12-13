"""Run the staged C01 Arduino loop with a simulated clock, serial link and display."""
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from build import HERE, NIGHTWITCH_REPOSITORY, TRACKER_REPOSITORY, stage
from check_options_wire import check_options_wire


def recovery_frames(patch):
    from ascent_core.service_receiver import _factory_transition_command, _panel_transfer_job
    boot_id = '01234567-89ab-cdef-0123-456789abcdef'
    command = _factory_transition_command(boot_id)
    transfer = _panel_transfer_job(boot_id, 'C01', str(patch), 'ab'*32, app_digest=bytes([0x36])*32)
    probe = re.findall(r"^capture '([^']+)'$", command, re.M)[0]
    query = re.findall(r"^capture '([^']+)'$", transfer, re.M)[-1]
    receipt, = re.findall(r'case "\$hex" in ([a-f0-9]{96})\*\)', transfer)

    def octets(value):
        return bytes(int(o, 8) for o in value.split(chr(92))[1:])

    cases = re.findall(r"\*([a-f0-9]+)\*\) patch=(\d); request='([^']+)'", command)
    result, = [bytes.fromhex(scan) + octets(request) for scan, version, request in cases
               if int(version) == patch and bytes.fromhex(scan)[6] == 1]
    frames = octets(probe) + result + octets(query) + bytes.fromhex(receipt)
    assert len(frames) == 13 + 16 + 19 + 13 + 48
    return frames


def check():
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        sketch, _ = stage(root, 'C01', TRACKER_REPOSITORY, NIGHTWITCH_REPOSITORY)
        # Replace hardware dependencies only in the temporary host build.
        for header in ('Arduino', 'nvs', 'esp_ota_ops', 'esp_system', 'esp_partition',
                       'PanelDisplay', 'TrackerRadio', 'PairingRadio'):
            (sketch / (header + '.h')).write_text('#pragma once\n')
        obj = root / 'decoder.o'
        exe = root / 'boot'
        subprocess.run(['gcc', '-O2', '-c', sketch/'Decoder.c', '-o', obj], check=True)
        subprocess.run(['g++', '-O2', '-std=c++17', '-I', sketch, '-I', root/'MatcWire',
                        HERE/'test_boot_loop.cpp', obj, '-o', exe], check=True)
        sys.path.insert(0, str(HERE.parents[1]))
        check_options_wire(root, exe)
        for patch in (4, 5):
            subprocess.run([exe, str(patch)], input=recovery_frames(patch), check=True)
        for scenario in ('early', 'delayed', 'offline', 'wrap', 'tracker', 'drop', 'options', 'rounds'):
            subprocess.run([exe, scenario], check=True)


if __name__ == '__main__':
    check()
