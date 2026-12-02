"""Rebuild a reviewed widget and verify its import into a fresh AC library."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfileobj
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ascent_core import tracker_bench

PACKAGES = ('ascent-picker-1.2.6.zip', 'ascent-netrunner-2.10.10.zip')


def check(package, source, receiver_bundle, *, output_directory=None):
    widget, version, review, desktop, receiver = tracker_bench.UNIFIED_WIDGET_SPECS[package]
    source = source.resolve()
    pins_path = Path(__file__).resolve().parents[1] / "runtime" / "netrunner-download-pins.json"
    pins = json.loads(pins_path.read_text(encoding="utf-8"))
    with TemporaryDirectory() as directory:
        root = Path(directory)
        downloads = root / 'downloads'
        downloads.mkdir()
        library = root / 'Widgets'
        desktop_archive = root / desktop
        subprocess.run(
            [sys.executable, str(source / 'tools' / f'build_{widget}_widget.py'),
             str(desktop_archive), '--revision', review.revision],
            cwd=source, check=True,
        )
        manifest = {'id': widget, 'schema': 'ascent.widget.package.v1', 'version': version}
        components = {
            'widget-package.json': json.dumps(manifest, sort_keys=True).encode(),
            desktop: desktop_archive.read_bytes(),
            receiver: receiver_bundle.read_bytes(),
        }
        with ZipFile(downloads / package, 'w') as archive:
            for name, data in sorted(components.items()):
                archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
        roots = {'downloads': downloads}
        if not tracker_bench.import_candidate(roots, library, 'downloads', package, pins):
            raise ValueError('Expected the clean library to import the package')
        if tracker_bench.import_candidate(roots, library, 'downloads', package, pins):
            raise ValueError('Reimport should leave the library unchanged')
        rows = tracker_bench.discover({'library': library}, pins)
        if not any(row['name'] == package and row['id'] == widget
                   and row['version'] == version and row['kind'] == 'unified' for row in rows):
            raise ValueError('Imported package is missing from the library catalog')
        for name in (desktop, receiver):
            if (library / name).read_bytes() != components[name]:
                raise ValueError(f'Imported component differs from {name}')
        if widget == 'netrunner':
            release = pins[tracker_bench.NETRUNNER_VARIANTS['max']]
            helper_digest = release['files']['ascent_wifi_channels']
            script = subprocess.check_output(
                [sys.executable, '-c',
                 'from netrunner_persist import build_boot_script; import sys; '
                 'sys.stdout.buffer.write(build_boot_script(channel_digest=sys.argv[1]).encode())',
                 helper_digest],
                cwd=source / 'host',
            )
            if sha256(script).hexdigest() != release['startup_sha256']:
                raise ValueError('Generated NetRunner startup script differs from the receiver release pin')
        if output_directory:
            output_directory.mkdir(parents=True, exist_ok=True)
            with (library / package).open('rb') as verified, (output_directory / package).open('xb') as output:
                copyfileobj(verified, output)
        print(f'Imported {package} from {review.revision} with receiver component {receiver}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', choices=PACKAGES)
    parser.add_argument('--source', type=Path)
    parser.add_argument('--receiver-bundle', type=Path)
    parser.add_argument('--output-directory', type=Path)
    parser.add_argument('--pin', action='store_true')
    args = parser.parse_args()
    if args.pin:
        print(tracker_bench.UNIFIED_WIDGET_SPECS[args.package][2].revision)
    elif args.source and args.receiver_bundle:
        check(args.package, args.source, args.receiver_bundle, output_directory=args.output_directory)
    else:
        parser.error('provide --source and --receiver-bundle to verify import')


if __name__ == '__main__':
    main()
