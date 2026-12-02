"""Run the private AC+ widget conformance checks without receiver hardware."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from check_mapster_distribution import check as check_mapster, PACKAGE as MAPSTER
from ascent_core import reviewed_views, tracker_bench
from ascent_core.mapster_status import (
    MAPSTER_MAX_PROVIDERS, MAPSTER_MAX_RECEIVER_ARCHIVE,
    build_mapster_max_transfer, mapster_classic_packages_available,
)
from ascent_core.picker_unload import picker_max_load_available
from ascent_core.reviewed_receiver_program import read_receiver_provider
from ascent_core.widget_catalog_io import open_folder
from ascent_core.widget_sdk import read_release_payload
from compose_private_acplus import pinned, read_overlay

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_PACKAGES = (
    ('picker', 'ascent-picker-1.2.6.zip', 'ascent-picker-1.2.1-bundle.zip', 'runtime_capabilities'),
    ('netrunner', 'ascent-netrunner-2.10.10.zip', 'ascent-netrunner-2.10.2-bundle.zip', 'client_link_capabilities'),
)


def require_reviewed_checkout(source, revision):
    head = subprocess.check_output(
        ['git', 'rev-parse', '--verify', 'HEAD'], cwd=source, text=True,
    ).strip()
    if head != revision:
        raise ValueError(f'Widget checkout is at {head}, expected {revision}')
    changed = subprocess.check_output(
        ['git', 'status', '--porcelain', '--untracked-files=no'], cwd=source, text=True,
    )
    if changed:
        raise ValueError(f'Widget checkout has tracked changes: {source.name}')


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
    public_manifest = json.loads((base / 'release' / 'public-payload.json').read_text(encoding='utf-8'))
    for name in ('tools/check_widget_distribution.py', 'tests/widget_picker_session.cjs',
                 'tests/widget_netrunner_session.cjs'):
        pinned(base / name, public_manifest['source_files'][name])

    sources = {
        'picker': args.picker_source.resolve(),
        'netrunner': args.netrunner_source.resolve(),
        'mapster': args.mapster_source.resolve(),
    }
    for widget, review in (
        ('picker', reviewed_views.CAPABILITIES_PICKER),
        ('netrunner', reviewed_views.CLIENT_LINK_NETRUNNER),
        ('mapster', reviewed_views.FRESH_CAPABILITIES_MAPSTER),
    ):
        require_reviewed_checkout(sources[widget], review.revision)
    pins = json.loads((ROOT / 'runtime' / 'netrunner-download-pins.json').read_text(encoding='utf-8'))
    assets = args.receiver_assets.resolve()
    with TemporaryDirectory() as directory:
        root = Path(directory)
        downloads = root / 'Downloads'
        library = root / 'Widgets'
        for widget, package, receiver, _marker in PUBLIC_PACKAGES:
            source = sources[widget]
            subprocess.run(
                [sys.executable, str(base / 'tools' / 'check_widget_distribution.py'), package,
                 '--source', str(source), '--receiver-bundle', str(assets / receiver),
                 '--output-directory', str(downloads)],
                check=True,
            )
        check_mapster(sources['mapster'], assets / MAPSTER, output_directory=downloads)

        roots = {'downloads': downloads}
        expected = [(widget, package, marker) for widget, package, _receiver, marker in PUBLIC_PACKAGES]
        expected.append(('mapster', MAPSTER, 'refresh_scoped_capabilities'))
        for _, package, _ in expected:
            if not tracker_bench.import_candidate(roots, library, 'downloads', package, pins):
                raise ValueError(f'Clean AC+ import of {package} made no changes')
            if tracker_bench.import_candidate(roots, library, 'downloads', package, pins):
                raise ValueError(f'Reimport of {package} changed the AC+ library')
        rows = tracker_bench.discover({'library': library}, pins)
        for widget, package, marker in expected:
            if not any(row['name'] == package and row['kind'] == 'unified' for row in rows):
                raise ValueError(f'{package} missing from the combined AC+ catalog')
            if not any(row['id'] == widget and row['kind'] == 'monitor' and row.get(marker) for row in rows):
                raise ValueError(f'The reviewed {widget} desktop view is missing')
        netrunner_release = 'netrunner-max-2.10.2'
        netrunner_pin = pins[netrunner_release]
        read_release_payload(library / (netrunner_release + '.zip'),
                             archive_digest=netrunner_pin['sha256'], file_digests=netrunner_pin['files'])
        if not picker_max_load_available(library):
            raise ValueError('Imported Picker ZIP does not provide the reviewed MAX lifecycle assets')
        with open_folder(library) as folder:
            provider = read_receiver_provider(folder, MAPSTER_MAX_PROVIDERS)
        build_mapster_max_transfer(provider, (library / MAPSTER_MAX_RECEIVER_ARCHIVE).read_bytes())
        if not mapster_classic_packages_available(library, unloading=True):
            raise ValueError('Imported Mapster ZIP does not provide the reviewed Classic lifecycle assets')
        print('All three ZIPs rebuilt and imported into one clean AC+ library')

    for widget in ('picker', 'netrunner'):
        subprocess.run(
            ['node', str(base / 'tests' / f'widget_{widget}_session.cjs'),
             str(sources[widget])],
            check=True,
        )
    subprocess.run(
        ['node', str(ROOT / 'tests' / 'widget_mapster_session.cjs'), str(sources['mapster'])],
        check=True,
    )


if __name__ == '__main__':
    main()
