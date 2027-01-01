"""Pair a reviewed application with its AC visual service for a platform release.

This tool never executes a supplied binary. The platform build owner reviews
both inputs independently and compiles the generated pins into the boot owner.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import struct
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ascent_core import receiver_profiles, vision_service
from ascent_core.widget_sdk import _json

BOARDS = {'vrx.max.wf': receiver_profiles.MAX_WF_NORMAL,
          'vrx.max.hf': receiver_profiles.MAX_HF_NORMAL}
FIRMWARE = 'Ascent_VRX_Max_19_2_17'
HOST = '/usrdata/ascent/runtime/vision-v1/visionctl'
LIMIT = 32 * 1024 * 1024


def checked(path, digest, limit):
    if (not path.is_file() or path.is_symlink() or not 0 < path.stat().st_size <= limit
            or not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest)):
        raise ValueError('Invalid platform input')
    blob = path.read_bytes()
    if len(blob) > limit or sha256(blob).hexdigest() != digest:
        raise ValueError('Platform digest mismatch')
    return blob


def executable(data):
    # A shared renderer library alone is not a display application.
    if (len(data) < 64 or data[:7] != b'\x7fELF\x02\x01\x01'
            or struct.unpack_from('<H', data, 18)[0] != 183):
        raise ValueError('Expected Linux ARM64 application')
    kind, _, _, entry, offset = struct.unpack_from('<HHIQQ', data, 16)
    size, count = struct.unpack_from('<HH', data, 54)
    if (kind not in (2, 3) or not entry or size != 56 or not 1 <= count <= 128
            or offset + count * size > len(data)):
        raise ValueError('Expected an executable with an entry point')
    for n in range(count):
        segment, flags, pos, address, _, length = struct.unpack_from('<IIQQQQ', data, offset + n * size)
        if segment == 1 and flags & 1 and pos + length <= len(data) and address <= entry < address + length:
            return
    raise ValueError('Missing executable segment')


def pair(build, receipt_pin, application, application_pin):
    receipt = _json(checked(build / 'receipt.json', receipt_pin, 65536))
    platform = receipt['platform']
    profile = platform['profile']
    if (receipt['schema'] != 'ascent.vision.build.v1' or platform['schema'] != 'ascent.vision.platform.v1'
            or profile not in BOARDS or (platform['model'], platform['hardware']) != BOARDS[profile]
            or platform['firmware'] != FIRMWARE or vision_service.HOST != HOST
            or platform['service'] != [HOST, 'serve', profile]
            or type(platform['frame_age_ms']) is not int or not 1 <= platform['frame_age_ms'] <= 80
            or platform['frame_age_ms'] != receipt['frame_age_ms']):
        raise ValueError('Incompatible platform')
    root = build / 'platform'
    files = platform['files']
    service = checked(root / ('root' + HOST), files['root' + HOST], 2 * 1024 * 1024)
    display = checked(application, application_pin, LIMIT)
    for blob in (display, service):
        executable(blob)
    # The managed entry point retains this marker. Approval of the exact
    # program is separate from this compatibility check.
    binding = ('ascent-vision-v1/' + profile + '/' + sha256(service).hexdigest()).encode('ascii')
    if binding + b'\0' not in display or display == service:
        raise ValueError('Application lacks the paired visual session')
    return profile, display, service


def compose(output, current, previous=None):
    profile, display, service = pair(*current)
    old_display = old_service = b''
    if previous:
        old, old_display, old_service = pair(*previous)
        if old != profile or (old_display, old_service) == (display, service):
            raise ValueError('Expected a different release for the same board')
    pins = dict(model=BOARDS[profile][0], hardware=BOARDS[profile][1], firmware=FIRMWARE,
                profile=profile, display=sha256(display).hexdigest(), service=sha256(service).hexdigest(),
                previousDisplay=sha256(old_display).hexdigest() if previous else '',
                previousService=sha256(old_service).hexdigest() if previous else '')
    lines = ['#pragma once', 'namespace ascent { namespace approved {']
    lines.extend(f'inline constexpr char {k}[] = "{v}";' for k, v in pins.items())
    header = '\n'.join(lines + ['}}', '']).encode('ascii')
    manager = (ROOT / 'tools/widget_sources/vision/vision_platform.h').read_bytes()
    output.mkdir(mode=0o700)
    inventory = {}
    for name, content in [('display', display), ('visionctl', service),
                          ('vision_plan.h', header), ('vision_platform.h', manager)]:
        with (output / name).open('xb') as stream:
            stream.write(content)
        (output / name).chmod(0o600)
        inventory[name] = sha256(content).hexdigest()
    record = dict(schema='ascent.vision.upgrade.v1', pins=pins, files=inventory,
                  build=current[1], previous=previous[1] if previous else None)
    (output/'upgrade.json').write_text(json.dumps(record, sort_keys=True, indent=2) + '\n')
    return record


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    fields = ('BUILD', 'RECEIPT_SHA256', 'APPLICATION', 'APPLICATION_SHA256')
    parser.add_argument('--current', required=True, nargs=4, metavar=fields)
    parser.add_argument('--previous', nargs=4, metavar=fields)
    args = parser.parse_args()

    def paths(row):
        return (Path(row[0]), row[1], Path(row[2]), row[3]) if row else None

    compose(args.output, paths(args.current), paths(args.previous))
