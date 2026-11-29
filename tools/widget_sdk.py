"""Build/validate the SDK example or scan a local catalog; no installation."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import re
import zipfile
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ascent_core.widget_sdk import MAX_ARCHIVE_BYTES, PackageInvalid, inspect_package, inspect_package_bytes, inspect_receiver_lifecycle
from ascent_core.widget_catalog_io import open_folder
from ascent_core.widget_catalog import scan_folder


def build_example(output):
    view = b'{"type":"text","text":"Hello from a widget"}\n'
    manifest = {'schema': 'ascent.widget.v0', 'id': 'example-hello', 'version': '0.1.0',
                'sdk': '0.1', 'display_name': 'Hello widget', 'capabilities': [],
                'files': {'view.json': hashlib.sha256(view).hexdigest()}, 'view': 'view.json'}
    with output.open('xb') as target:
        with zipfile.ZipFile(target, 'w', compression=zipfile.ZIP_STORED) as archive:
            for name, data in [('widget.json', json.dumps(manifest, sort_keys=True).encode()), ('view.json', view)]:
                info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
                info.external_attr = 0o100644 << 16
                archive.writestr(info, data)
    return inspect_package(output)


def check_candidate(path, expected_sha256):
    # Inspect the same immutable snapshot used for the archive digest.
    with open_folder(path.absolute().parent) as folder:
        data = folder.read(path.name, folder.stat(path.name), MAX_ARCHIVE_BYTES)
    digest = hashlib.sha256(data).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256:
        raise PackageInvalid('Candidate archive digest differs')
    return {'archive_sha256': digest, **inspect_package_bytes(data)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('example', 'validate', 'catalog', 'check', 'receiver-lifecycle'))
    parser.add_argument('package', type=Path)
    parser.add_argument('--sha256', help='Expected archive SHA-256 for check')
    args = parser.parse_args()
    if args.sha256 is not None and (args.action != 'check' or not re.fullmatch(r'[0-9a-f]{64}', args.sha256)):
        parser.error('--sha256 requires check and 64 lowercase hexadecimal characters')
    try:
        if args.action == 'receiver-lifecycle':
            with open_folder(args.package.absolute().parent) as folder:
                data = folder.read(args.package.name, folder.stat(args.package.name), 8192)
            result = inspect_receiver_lifecycle(data)
        else:
            result = (build_example(args.package) if args.action == 'example' else
                      scan_folder(args.package) if args.action == 'catalog' else
                      check_candidate(args.package, args.sha256) if args.action == 'check' else
                      inspect_package(args.package))
    except PackageInvalid as exc:
        parser.exit(1, f'Package rejected: {exc}\n')
    except OSError:
        parser.exit(1, 'Package file unavailable or unsafe\n')
    print(json.dumps(result, sort_keys=True))
    if args.action == 'catalog' and (not result['complete'] or
            any(row['status'] != 'VALIDATED_PREVIEW' for row in result['entries'])):
        raise SystemExit(1)
