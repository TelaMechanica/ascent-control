"""Run with the extracted AC+ pyembed/python.exe -I -B and this script's path."""
from pathlib import Path
import hashlib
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
        assert {p.name for p in (root / 'runtime' / 'panel-templates').iterdir()} == {'C01.bin'}
        for costume in settings.PANEL_COSTUMES:
            settings.set_panel_costume(costume)
            bindings = settings.shared_panel_profile()['bindings']
            receipt = firmware.preview_shared(costume, bindings)
            data = firmware.selected_candidate(root / 'runtime' / 'panel-templates')
            assert hashlib.sha256(data).hexdigest() == receipt['sha256']
            assert all(key in data for key in STOCK)
            print(costume, receipt['sha256'])
        for mode in ('default', 'tracker'):
            try:
                firmware.build(mode)
            except ValueError as error:
                assert 'missing from this installation' in str(error)
            else:
                raise AssertionError('Unexpected legacy template')
        print('Only C01 is packaged. Both vendor recovery digests verified.')


if __name__ == '__main__':
    main()
