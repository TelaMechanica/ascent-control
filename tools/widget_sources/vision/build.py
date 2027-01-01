"""Build the reviewed Max host inputs. No installation or receiver access."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from ascent_core import vision_widget


DEFAULT_FRAME_AGE_MS = 80


def frame_header(frame_age_ms=DEFAULT_FRAME_AGE_MS):
    """Compile one reviewed ceiling into the service, reader and exported header."""
    if type(frame_age_ms) is not int or not 1 <= frame_age_ms <= DEFAULT_FRAME_AGE_MS:
        raise ValueError('Invalid display frame age')
    template = (HERE / 'vision.h').read_bytes()
    label = b'#define VISION_FRESH_MS '
    prior = label + str(DEFAULT_FRAME_AGE_MS).encode('ascii')
    if template.count(label) != 1 or prior not in template.splitlines():
        raise ValueError('Unexpected display frame age definition')
    return template.replace(prior, label + str(frame_age_ms).encode('ascii'))


def header(releases):
    if (not releases or len(releases) > 32 or len({r.widget for r in releases}) != 1
            or len({r.worker_sha256 for r in releases}) != len(releases)
            or len({r.version for r in releases}) != len(releases)):
        raise ValueError('Expected one reviewed family with distinct release and worker identities')
    name = releases[0].widget
    if not re.fullmatch('[a-z][a-z0-9-]{2,31}', name):
        raise ValueError('Invalid visual family')
    pins = []
    for item in releases:
        if (not re.fullmatch(r'(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}', item.version)
                or not re.fullmatch('[a-f0-9]{64}', item.worker_sha256)
                or type(item.worker_bytes) is not int or not 1 <= item.worker_bytes <= 2*1024*1024):
            raise ValueError('Invalid visual worker pin')
        pins.append((tuple(map(int, item.version.split('.'))),
                     '{"%s", %d, "%s", %d}' % (item.version, item.worker_bytes,
                                              item.worker_sha256, item.aux_mask())))
    items = ','.join(text for _, text in sorted(pins))
    return '#define VISION_WIDGET "' + name + '"\n#define VISION_RELEASES {' + items + '}\n'


def build(destination, zig, releases, *, frame_age_ms=DEFAULT_FRAME_AGE_MS):
    approved = header(releases)
    interface = frame_header(frame_age_ms)
    if subprocess.check_output([zig, 'version']).strip() != b'0.14.1':
        raise ValueError('Use the reviewed Zig 0.14.1 toolchain')
    flags = [zig, 'cc', '-std=c11', '-Os', '-Wall', '-Wextra', '-Werror',
             '-target', 'aarch64-linux-musl']
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        (root / 'approved.h').write_text(approved, encoding='ascii')
        (root / 'vision.h').write_bytes(interface)
        for src in ('paths.h', 'service.h', 'manager.c', 'storage.c',
                    'supervisor.c', 'surface.c'):
            shutil.copyfile(HERE / src, root / src)
        subprocess.run([*flags, '-static', '-s', '-Wl,--build-id=none',
                        'manager.c', 'storage.c', 'supervisor.c', '-o', 'visionctl'],
                       check=True, cwd=root)
        subprocess.run([*flags, '-g0', '-fPIC', '-c', 'surface.c', '-o', 'surface.o'],
                       check=True, cwd=root)
        subprocess.run([zig, 'ar', 'rcsD', 'libascent_vision.a', 'surface.o'], check=True, cwd=root)
        assets = {name: (root / name).read_bytes() for name in
                  ('visionctl', 'vision.h', 'libascent_vision.a')}
        if any(os.fsencode(Path.home()) in data or os.fsencode(root) in data for data in assets.values()):
            raise ValueError('Unexpected local build metadata')
    hashes = {name: sha256(data).hexdigest() for name, data in assets.items()}
    assets['host.json'] = json.dumps({'schema': 'ascent.vision.host.v1', 'files': hashes,
                                      'profiles': list(vision_widget.PROFILES)}, sort_keys=True).encode()
    with ZipFile(destination, 'x') as archive:
        for name, data in sorted(assets.items()):
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = (0o100755 if name == 'visionctl' else 0o100644) << 16
            archive.writestr(info, data)
    return hashes


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--zig', default=os.environ.get('ZIG', 'zig'))
    args = parser.parse_args()
    print(json.dumps(build(args.output, args.zig, list(vision_widget.RELEASES.values())), sort_keys=True))
