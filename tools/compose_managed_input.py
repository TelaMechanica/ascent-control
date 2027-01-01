"""Compose one independently approved Max input host and widget release.

Release engineering only. The approval digest comes from the host reviewer.
Never execute kit members or attach to a receiver during composition.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ascent_core.widget_sdk import _json
from tools import compose_vision as visual

MIB = 1024 * 1024
PROFILES = ['vrx.max.wf', 'vrx.max.hf']


def _require(check, message):
    if not check:
        raise ValueError(message)


def _read(root, name, limit, expected):
    path = root / name
    _require(path.resolve() == path and path.is_file(), 'Missing or linked host input')
    with path.open('rb') as stream:
        data = stream.read(limit + 1)
    _require(0 < len(data) <= limit and sha256(data).hexdigest() == expected,
             'Input size or digest mismatch')
    return data


def _copy_kit(root, out, expected):
    raw = _read(root, 'build.json', 256 * 1024, expected)
    doc = _json(raw)
    fixed = dict(abi=2, firmware='19.2.17', profiles=PROFILES, manager='visionctl',
                 input='managed-side-crsf', physical_qualification=False)
    _require(isinstance(doc, dict) and doc.keys() == fixed.keys() | {'version', 'ac', 'source', 'files'}
             and all(type(doc[k]) is type(v) and doc[k] == v for k, v in fixed.items())
             and all(isinstance(doc[k], str) and re.fullmatch('[0-9a-f]{40}', doc[k])
                     for k in ('ac', 'source')), 'Invalid host scope')
    pins = doc['files']
    _require(isinstance(pins, dict) and 6 <= len(pins) <= 160 and 'approval.json' in pins
             and all(isinstance(v, str) and re.fullmatch('[0-9a-f]{64}', v) for v in pins.values()),
             'Invalid host inventory')
    approval = _read(root, 'approval.json', 256 * 1024, pins['approval.json'])
    families, releases, entries, age = visual.decode(approval, pins['approval.json'])
    # ABI 2 supplies an already compiled supervisor. It cannot adopt a new display lifetime.
    _require(age == visual.DEFAULT_FRAME_AGE_MS, 'Custom display age requires a matching host build')
    _require(len(releases) == 1, 'Expected one managed release')
    release = releases[0]
    provider = entries[0].get('provider')
    _require(release.aux_mask() and release.version == doc['version']
             and isinstance(provider, dict) and provider.get('revision') == doc['source'],
             'Mismatched release or missing switch approval')
    archive = 'lib' + release.widget + '_input.a'
    package = 'library/' + release.name
    limits = {'worker': 2*MIB, 'visionctl': 4*MIB, archive: 16*MIB, package: 16*MIB,
              'include/reader.h': MIB}
    _require(limits.keys() <= pins.keys() and pins['worker'] == release.worker_sha256
             and pins[package] == release.package_sha256, 'Incomplete or mixed input host')
    (out / 'build.json').write_bytes(raw)
    (out / 'approval.json').write_bytes(approval)
    total = 0
    for name, digest in pins.items():
        if name == 'approval.json':
            continue
        _require(name in limits or re.fullmatch(r'include/[a-z][a-z0-9_]{0,95}\.h', name),
                 'Unexpected host input')
        data = _read(root, name, limits.get(name, MIB), digest)
        total += len(data)
        _require(total <= 48*MIB, 'Oversized host kit')
        if name == 'visionctl':
            _require(len(data) >= 64 and data[:7] == b'\x7fELF\x02\x01\x01'
                     and data[16:20] == b'\x02\0\xb7\0', 'Expected ARM64 supervisor')
        if name == archive:
            _require(data.startswith(b'!<arch>\n') and len(data) > 68,
                     'Expected static owner library')
        if name == 'worker':
            _require(len(data) == release.worker_bytes, 'Mismatched worker size')
        file = out / name
        file.parent.mkdir(mode=0o700, exist_ok=True)
        with file.open('xb') as stream:
            stream.write(data)
        if name in ('visionctl', 'worker'):
            file.chmod(0o700)
    return doc, families, releases, entries


def compose(kit, expected, output):
    """Stage a separate host build. The widget cannot supply the decision to opt in."""
    root = kit.resolve(strict=True)
    parent = output.parent.resolve(strict=True)
    _require(root.is_dir() and not kit.is_symlink() and not output.exists()
             and not output.is_symlink() and not parent.is_relative_to(root)
             and not parent.is_relative_to(ROOT), 'Choose a new output outside the source and kit')
    with tempfile.TemporaryDirectory(dir=parent) as temp:
        out = Path(temp) / 'stage'
        out.mkdir(mode=0o700)
        doc, families, releases, entries = _copy_kit(root, out, expected)
        release, = releases
        manager = doc['files']['visionctl']
        binding = (release.widget, release.version, release.package_sha256,
                   release.worker_sha256, release.aux_channels, manager)
        desktop = out / 'desktop'
        visual._copy_public_stage(desktop)
        generated = visual._registration(desktop, families, releases, entries, manager,
                                         managed_inputs=(binding,))
        visual.verify_stage(desktop, out / 'library', input_host=manager)
        result = dict(schema='ascent.vision.managed-build.v1', approved=expected,
                      widget=release.widget, release=release.version, source=doc['source'],
                      ac=doc['ac'], firmware=doc['firmware'], registered=generated,
                      physical_qualification=False, requires_original_input_owner=True,
                      requires_display_owner=True,
                      base=sha256((ROOT / 'release/public-payload.json').read_bytes()).hexdigest())
        (out / 'receipt.json').write_text(json.dumps(result, sort_keys=True) + '\n', encoding='ascii')
        _require(not output.exists() and not output.is_symlink(), 'Output already exists')
        out.rename(output)
    return result


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kit', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--reviewed-sha256', required=True, help='Independently approved build.json digest')
    args = parser.parse_args()
    print(json.dumps(compose(args.kit, args.reviewed_sha256, args.output), sort_keys=True))
