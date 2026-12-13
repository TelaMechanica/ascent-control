"""Run with the extracted AC+ pyembed/python.exe -I -B and this script's path."""
from pathlib import Path
import hashlib
import json
import os
import sys
import tempfile

# Both MAX panel firmware sources recognize these vendor partitions on held Left.
STOCK = tuple(bytes.fromhex(value) for value in (
    '4f604cde88191fff684fdecae46f8acec386f2120e6e2896b360db2db89e1c2b',
    '137903902f3f718e12c18acd93466d36e6298845c8973792519d8e58c2306bf3',
))


def main():
    if not sys.flags.isolated or not sys.dont_write_bytecode or not __debug__:
        raise SystemExit('Use the packaged interpreter with -I -B and assertions enabled')
    root = Path(sys.executable).resolve().parents[1]
    assert (root / 'ascent_edition.txt').read_text().strip() == 'acplus'
    sys.path[:0] = [str(root / 'runtime'), str(root)]
    with tempfile.TemporaryDirectory() as work:
        os.environ['LOCALAPPDATA'] = work
        import front_panel_firmware as firmware
        import local_settings as settings
        for module in (firmware, settings):
            assert Path(module.__file__).resolve().parent == root / 'runtime'
        settings.save_root = lambda: Path(work)
        assert settings.nightwitch_enabled()
        for enabled in (False, True):
            settings.set_nightwitch_enabled(enabled)
            assert settings.nightwitch_enabled() is enabled
        assert settings.PANEL_COSTUMES == ('C01',)
        assert not (root / 'runtime' / 'panel-templates' / 'C02.bin').exists()
        for costume in settings.PANEL_COSTUMES:
            settings.set_panel_costume(costume)
            bindings = settings.shared_panel_profile()['bindings']
            receipt = firmware.preview_shared(costume, bindings)
            data = firmware.selected_candidate(root / 'runtime' / 'panel-templates')
            assert hashlib.sha256(data).hexdigest() == receipt['sha256']
            assert all(key in data for key in STOCK)
            print(costume, receipt['sha256'])
        settings.set_panel_assignment('default', 'up', 'network')
        for mode, action in [('default', 'network'), ('tracker', 'previous')]:
            result = firmware.build(mode)
            output = Path(result['path'])
            data = output.read_bytes()
            assert hashlib.sha256(data).hexdigest() == result['sha256']
            assert firmware.inspect_build(data, mode)['up'] == action
            assert firmware.transfer_image(mode, result['sha256']) == data
            assert data.count(b'NW5D-DEFAULT-V1') + data.count(b'NW5D-TRACKER-V1') == 1
            assert all(key in data for key in STOCK), 'Missing vendor recovery digest'
            output.unlink()
            del result['path']
            print(json.dumps(result, sort_keys=True))
        peer = bytes([2, 3, 4, 5, 6, 7]).hex(':').upper()
        result = firmware.build('tracker', partner=peer)
        output = Path(result['path'])
        paired = output.read_bytes()
        checked = firmware.inspect_build(paired, 'tracker', partner=peer)
        assert checked == result['bindings'] and result['partner'] == peer
        assert paired != data
        assert firmware.transfer_image('tracker', result['sha256'], partner=peer) == paired
        output.unlink()
        assert Path(firmware.build('tracker')['path']).read_bytes() == data
        print('Tracker partner verified. Generic template unchanged.')


if __name__ == '__main__':
    main()
