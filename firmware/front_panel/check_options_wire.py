"""Exercise two independent station clients against the firmware and C bridge."""
import runpy
from select import select
import subprocess

from build import HERE, TRACKER_REPOSITORY, blob

HOST = '340dc37a4754c9fdd6170c4c049a1f0f65f7d22e'


def check_options_wire(root, panel):
    for path in ('receiver/tracker_ingress.c', 'receiver/ascent_ring.h',
                 'receiver/ascent_types.h', 'host/panel_station.py'):
        (root / path.split('/')[-1]).write_bytes(blob(TRACKER_REPOSITORY, HOST, path))
    ingress = root / 'ingress'
    subprocess.run(['gcc', '-O2', '-ffunction-sections', '-Wl,--gc-sections', '-I', root,
                    f'-DTRACKER_RUNTIME_DIR="{root}"', HERE / 'test_options_ingress.c',
                    '-o', ingress], check=True)

    def client():
        inspect = runpy.run_path(str(root / 'panel_station.py'))['panel_options']
        inspect.__globals__['RUNTIME'] = root
        return inspect

    for patch in ('4', '5'):
        with subprocess.Popen([panel, 'wire'+patch], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE) as firmware:
            try:
                with subprocess.Popen([ingress], stdin=firmware.stdout, stdout=firmware.stdin,
                                      stderr=subprocess.PIPE) as bridge:
                    try:
                        assert select([bridge.stderr], [], [], 3)[0] and bridge.stderr.read(1) == b'R'
                        first, second = client(), client()
                        original = first()
                        assert original == second()
                        assert original['factory'] == '1.18.'+patch and original['costume'] == 'C01'
                        assert original['digest'] == '36'*32 and original['generation'] == 0
                        assert original['buttons'] == [0, 2, 3, 4, 0]
                        assert original['fields'] == [4, 7, 8, 5]
                        choices = [3, 6, 10, 11, 2, 5, 2, 4, 7]
                        saved = first(original['revision'], choices)
                        assert saved['generation'] == 1 and saved['buttons'] + saved['fields'] == choices
                        assert saved == second() == client()()
                        try:
                            second(original['revision'], [0]*9)
                        except ValueError as error:
                            assert 'Inspect current' in str(error)
                        else:
                            raise AssertionError('stale settings replaced newer ones')
                        assert second() == saved
                    finally:
                        bridge.terminate()
                        bridge.wait(timeout=3)
            finally:
                firmware.stdin.close()
                firmware.wait(timeout=3)
            assert firmware.returncode == 0
        print('C01 two-client settings readback passed with factory 1.18.'+patch)
