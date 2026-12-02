"""Run the private AC+ widget conformance checks without receiver hardware."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from check_mapster_distribution import check as check_mapster, PACKAGE as MAPSTER
from ascent_core import tracker_bench
from compose_private_acplus import read_overlay

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_PACKAGES = (
    ('picker', 'ascent-picker-1.2.6.zip', 'ascent-picker-1.2.1-bundle.zip', 'runtime_capabilities'),
    ('netrunner', 'ascent-netrunner-2.10.10.zip', 'ascent-netrunner-2.10.2-bundle.zip', 'client_link_capabilities'),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('public_source', type=Path)
    parser.add_argument('picker_source', type=Path)
    parser.add_argument('netrunner_source', type=Path)
    parser.add_argument('mapster_source', type=Path)
    parser.add_argument('receiver_assets', type=Path)
    args = parser.parse_args()

    base = args.public_source.resolve()
    read_overlay(ROOT, base)
    pins = json.loads((ROOT / 'runtime' / 'netrunner-download-pins.json').read_text(encoding='utf-8'))
    assets = args.receiver_assets.resolve()
    with TemporaryDirectory() as directory:
        root = Path(directory)
        downloads = root / 'Downloads'
        library = root / 'Widgets'
        for widget, package, receiver, _marker in PUBLIC_PACKAGES:
            source = getattr(args, f'{widget}_source').resolve()
            subprocess.run(
                [sys.executable, str(base / 'tools' / 'check_widget_distribution.py'), package,
                 '--source', str(source), '--receiver-bundle', str(assets / receiver),
                 '--output-directory', str(downloads)],
                check=True,
            )
        check_mapster(args.mapster_source, assets / MAPSTER, output_directory=downloads)

        roots = {'downloads': downloads}
        expected = [(widget, package, marker) for widget, package, _receiver, marker in PUBLIC_PACKAGES]
        expected.append(('mapster', MAPSTER, 'refresh_scoped_capabilities'))
        for _, package, _ in expected:
            if not tracker_bench.import_candidate(roots, library, 'downloads', package, pins):
                raise ValueError(f'Clean AC+ import of {package} made no changes')
        rows = tracker_bench.discover({'library': library}, pins)
        for widget, package, marker in expected:
            if not any(row['name'] == package and row['kind'] == 'unified' for row in rows):
                raise ValueError(f'{package} missing from the combined AC+ catalog')
            if not any(row['id'] == widget and row['kind'] == 'monitor' and row.get(marker) for row in rows):
                raise ValueError(f'The reviewed {widget} desktop view is missing')
        print('All three ZIPs rebuilt and imported into one clean AC+ library')

    for widget in ('picker', 'netrunner'):
        subprocess.run(
            ['node', str(base / 'tests' / f'widget_{widget}_session.cjs'),
             str(getattr(args, f'{widget}_source').resolve())],
            check=True,
        )
    subprocess.run(
        ['node', str(ROOT / 'tests' / 'widget_mapster_session.cjs'), str(args.mapster_source.resolve())],
        check=True,
    )


if __name__ == '__main__':
    main()
