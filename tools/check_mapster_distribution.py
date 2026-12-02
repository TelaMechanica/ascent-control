"""Rebuild Mapster from its reviewed revision and verify AC+ library import."""

import argparse
from io import BytesIO
import json
from pathlib import Path
from shutil import copyfileobj
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ascent_core import reviewed_views, tracker_bench

PACKAGE = 'ascent-mapster-1.2.8.zip'
REVIEW = reviewed_views.FRESH_CAPABILITIES_MAPSTER


def check(source, release_archive, *, output_directory=None):
    source = source.resolve()
    pins = json.loads((ROOT / 'runtime' / 'netrunner-download-pins.json').read_text(encoding='utf-8'))
    with TemporaryDirectory() as directory:
        root = Path(directory)
        downloads = root / 'downloads'
        downloads.mkdir()
        library = root / 'Widgets'
        # Check the original too. The production validator bounds the inventory and
        # verifies every component before we read or copy it.
        with release_archive.open('rb') as archive:
            original = archive.read(tracker_bench.MAX_CONSOLIDATED_BYTES + 1)
        if len(original) > tracker_bench.MAX_CONSOLIDATED_BYTES:
            raise ValueError('Mapster release archive exceeds the import limit')
        item, components = tracker_bench._unified_widget(original, PACKAGE, pins)
        desktop = root / item['desktop_name']
        subprocess.run(
            [sys.executable, str(source / 'tools' / 'build_mapster_widget.py'),
             str(desktop), '--revision', REVIEW.revision],
            cwd=source, check=True,
        )
        rebuilt = desktop.read_bytes()
        if rebuilt != components[desktop.name]:
            raise ValueError('Rebuilt Mapster desktop ZIP differs from the release archive')
        components[desktop.name] = rebuilt
        with ZipFile(BytesIO(original)) as archive:
            manifest = archive.read('widget-package.json')
        with ZipFile(downloads / PACKAGE, 'w') as archive:
            for name, data in sorted({**components, 'widget-package.json': manifest}.items()):
                archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
        roots = {'downloads': downloads}
        if not tracker_bench.import_candidate(roots, library, 'downloads', PACKAGE, pins):
            raise ValueError('Expected Mapster to import into the clean library')
        if tracker_bench.import_candidate(roots, library, 'downloads', PACKAGE, pins):
            raise ValueError('Reimport should leave the library unchanged')
        rows = tracker_bench.discover({'library': library}, pins)
        if {'source': 'library', 'name': PACKAGE, **item} not in rows:
            raise ValueError('Imported Mapster is missing from the library catalog')
        for name, data in components.items():
            if (library / name).read_bytes() != data:
                raise ValueError(f'Imported Mapster component differs from {name}')
        if output_directory:
            output_directory.mkdir(parents=True, exist_ok=True)
            with (library / PACKAGE).open('rb') as verified, (output_directory / PACKAGE).open('xb') as output:
                copyfileobj(verified, output)
        print(f'Imported {PACKAGE} with the desktop ZIP rebuilt from {REVIEW.revision}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path)
    parser.add_argument('--release-archive', type=Path)
    parser.add_argument('--output-directory', type=Path)
    parser.add_argument('--pin', action='store_true')
    args = parser.parse_args()
    if args.pin:
        print(REVIEW.revision)
    elif args.source and args.release_archive:
        check(args.source, args.release_archive, output_directory=args.output_directory)
    else:
        parser.error('provide --source and --release-archive to verify import')


if __name__ == '__main__':
    main()
