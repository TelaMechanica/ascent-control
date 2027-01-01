"""Prepare a separate visual host build from an independently approved release set.

The standard desktop, installed programs and receiver stay untouched. This is a
release engineering tool. A user-facing package never selects its own approval.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ascent_core import tracker_bench, vision_widget, widget_release_catalog
from ascent_core.widget_sdk import _json
from tools.widget_sources.vision.build import DEFAULT_FRAME_AGE_MS, build, frame_header, header


def _require(condition):
    if not condition:
        raise ValueError('Unreviewed visual release or base build')


def decode(review, expected):
    _require(isinstance(review, bytes) and 0 < len(review) <= 256 * 1024
             and sha256(review).hexdigest() == expected)
    doc = _json(review)
    required = {'schema', 'label', 'releases'}
    _require(isinstance(doc, dict) and required <= doc.keys() <= required | {'frame_age_ms'}
             and doc['schema'] == 'ascent.vision.approval.v1'
             and isinstance(doc['label'], str) and re.fullmatch(r'[A-Za-z0-9][- A-Za-z0-9.]{0,47}', doc['label'])
             and isinstance(doc['releases'], list) and 1 <= len(doc['releases']) <= 32)
    age = doc.get('frame_age_ms', DEFAULT_FRAME_AGE_MS)
    frame_header(age)
    releases, entries, families = [], [], set()
    for item in doc['releases']:
        required = {'entry', 'worker_sha256', 'worker_bytes'}
        _require(isinstance(item, dict) and required <= item.keys() <= required | {'aux_channels'})
        channels = item.get('aux_channels', [])
        _require(isinstance(channels, list) and ('aux_channels' not in item or channels))
        row = item['entry']
        _require(isinstance(row, dict) and isinstance(row.get('package'), dict)
                 and all(isinstance(row.get(k), str) for k in ('widget', 'repository', 'version'))
                 and row['widget'] not in widget_release_catalog.WIDGETS
                 and re.fullmatch(r'TelaMechanica/[A-Za-z0-9][-A-Za-z0-9_.]{1,79}', row['repository'])
                 and isinstance(item['worker_sha256'], str)
                 and isinstance(row['package'].get('sha256'), str)
                 and re.fullmatch('[a-f0-9]{64}', row['package']['sha256']))
        families.add((row['widget'], doc['label'], row['repository']))
        releases.append(vision_widget.Release(row['widget'], row['version'], row['package']['sha256'],
                                              item['worker_sha256'], item['worker_bytes'], tuple(channels)))
        entries.append(row)
    _require(len(families) == 1)
    header(releases)
    return tuple(families), releases, entries, age


def _copy_public_stage(destination):
    """Use exactly the reviewed desktop Python and runtime assets, without dependencies."""
    payload = json.loads((ROOT / 'release/public-payload.json').read_bytes())
    for row in payload['files']:
        name = row['target']
        if not name.startswith(('ascent_core/', 'runtime/')):
            continue
        src = ROOT / row['source']
        dst = destination / name
        _require(src.resolve() == src and src.is_file() and src.is_relative_to(ROOT)
                 and dst.resolve() == dst and dst.is_relative_to(destination))
        raw = src.read_bytes()
        _require(len(raw) == row['bytes'] and sha256(raw).hexdigest() == row['sha256'])
        dst.parent.mkdir(parents=True, exist_ok=True)
        with dst.open('xb') as out:
            out.write(raw)


def _registration(desktop, families, releases, entries, host_hash, *, managed_inputs=()):
    # Separate build approval. Never read this capability from the widget manifest.
    approved = tuple((r.widget, r.version, r.package_sha256, r.worker_sha256, r.aux_channels, host_hash)
                     for r in releases if r.aux_mask())
    _require(type(managed_inputs) is tuple and all(row in approved for row in managed_inputs)
             and len(managed_inputs) == len(set(managed_inputs))
             and (not managed_inputs or (isinstance(host_hash, str) and re.fullmatch('[0-9a-f]{64}', host_hash))))
    registry = desktop / 'ascent_core/vision_registry.py'
    catalog = desktop / 'runtime/widget-release-catalog.json'
    _require(registry.is_file() and catalog.read_bytes() == tracker_bench.station_catalog())
    doc = widget_release_catalog.validate_catalog(catalog.read_bytes())
    doc['sequence'] += 1
    doc['releases'].extend(entries)
    doc['releases'].sort(key=lambda row: row['package']['name'])
    raw = (json.dumps(doc, sort_keys=True, indent=2) + '\n').encode('ascii')
    catalog.write_bytes(raw)
    pins = tuple((r.widget, r.version, r.package_sha256, r.worker_sha256, r.worker_bytes,
                  r.aux_channels) for r in releases)
    # Literal-only generated module. No optional executable import or runtime registry path.
    fields = dict(FAMILIES=families, RELEASES=pins, CATALOG_SHA256=sha256(raw).hexdigest(),
                  SERVICE_SHA256=host_hash)
    if managed_inputs:
        fields['MANAGED_INPUTS'] = managed_inputs
    registry.write_bytes(''.join(f'{k} = {v!r}\n' for k, v in fields.items()).encode('ascii'))
    return {p.relative_to(desktop).as_posix(): sha256(p.read_bytes()).hexdigest() for p in (catalog, registry)}


def compose(review, expected, library, output, zig, *, display_source=None, platform=None):
    families, releases, entries, age = decode(review, expected)
    output = output.absolute()
    _require(not output.exists() and not output.is_symlink() and output.parent.is_dir()
             and not output.resolve().is_relative_to(ROOT.resolve()))
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        work = Path(temp).resolve()
        desktop = work / 'desktop'
        _copy_public_stage(desktop)
        kit = work / 'vision-host.zip'
        hashes = build(kit, zig, releases, frame_age_ms=age)
        generated = _registration(desktop, families, releases, entries, hashes['visionctl'])
        # A fresh interpreter verifies the entire catalog, ZIP inventory, both
        # profiles and each immutable worker using only the staged host code.
        verify_stage(desktop, library.resolve())
        receipt = {'schema': 'ascent.vision.build.v1', 'approval': expected, 'generated': generated,
                   'host': sha256(kit.read_bytes()).hexdigest(), 'frame_age_ms': age,
                   'base': sha256((ROOT / 'release/public-payload.json').read_bytes()).hexdigest()}
        members = ['desktop', 'vision-host.zip', 'receipt.json']
        if platform is not None:
            from tools.widget_sources.vision.platform_stage import stage
            receipt['platform'] = stage(work / 'platform', kit, hashes, platform, age)
            members.append('platform')
        if display_source is not None:
            from tools.widget_sources.vision.max_display import compile_owner
            from tools.widget_sources.vision.max_startup import build as boot_check
            record = compile_owner(display_source, work / 'display-probe', zig, releases,
                                   frame_age_ms=age)
            receipt['display_probe'] = record
            receipt['boot_check'] = boot_check(display_source, work / 'display-probe', releases,
                                               hashes['visionctl'], record['sha256'])
            members.append('display-probe')
        (work / 'receipt.json').write_bytes(json.dumps(receipt, sort_keys=True, indent=2).encode('ascii'))
        _require(not output.exists() and not output.is_symlink())
        # Keep publication exclusive. Only the new private staging directory is populated.
        output.mkdir(mode=0o700)
        for member in members:
            (work / member).rename(output / member)
    return receipt


def verify_stage(desktop, library, *, input_host=None):
    # The staged modules were emitted by the builder. Do not import anything
    # from the package library or from the user's Python environment.
    subprocess.run([sys.executable, '-I', '-B', '-c', """
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
from ascent_core import tracker_bench as bench, vision_widget as vision, widget_release_catalog as catalog
from ascent_core import vision_service as service
raw = bench.station_catalog()
catalog.validate_catalog(raw, previous=Path(sys.argv[3]).read_bytes())
if not vision.RELEASES:
    raise ValueError('No reviewed release')
for release in vision.RELEASES.values():
    for profile in vision.PROFILES:
        vision.read_worker(Path(sys.argv[2]), release, profile)
        if not bench.manager_release_supported(release.widget, 'install', release.release_id(profile)):
            raise ValueError('Missing visual adapter')
        if sys.argv[4]:
            if (service.HOST_SHA256 != sys.argv[4] or not service._managed(release)
                    or not service.supported(release.widget, 'input', release.release_id(profile))):
                raise ValueError('Unverified input host binding')
        elif service._managed(release):
            raise ValueError('Unexpected input permission in visual build')
""", str(desktop), str(library), str(ROOT / 'runtime/widget-release-catalog.json'),
                    input_host or ''], check=True)


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('review', type=Path)
    parser.add_argument('sha256')
    parser.add_argument('library', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--zig', default=os.environ.get('ZIG', 'zig'))
    parser.add_argument('--platform', choices=vision_widget.PROFILES,
                        help='Stage paired .17 image and display SDK inputs for a platform owner')
    parser.add_argument('--display-source', type=Path,
                        help='Local source repository for the optional pinned Max display probe')
    args = parser.parse_args()
    with args.review.open('rb') as stream:
        print(json.dumps(compose(stream.read(256 * 1024 + 1), args.sha256, args.library,
                                 args.output, args.zig, display_source=args.display_source,
                                 platform=args.platform), sort_keys=True))
