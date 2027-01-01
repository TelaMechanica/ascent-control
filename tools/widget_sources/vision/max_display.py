"""Build-only integration for the pinned shared Max display owner.

Consumes only committed source blobs. Does not open a receiver, alter a
checkout, edit a binary or change the distributed display and startup pins.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from .build import DEFAULT_FRAME_AGE_MS, frame_header, header

REVISION = 'e56042bdee66fe463365327849b4d9da0db4fd00'
SOURCE = 'vrx/map_runtime/src'
TREE = 'a98b06c44669f0c02418f72dc0d0a5a538bc8a9b'
BASE = 'ascent_frame_overlay.c'
BASE_SHA256 = '63b5cb77913cba936df52e24ed2104d4517e21ae62a3333b93f8645cdb97c381'
INPUT_SHA256 = '4d6266989d990309365fa8e705df956efd7b913696bac1bb8aa597fb000232bd'
OPTIONAL = frozenset('fstat geteuid lstat memcmp memset mkstemp pread rename snprintf unlink'.split())
COMMON = ('frame', 'render', 'symbols', 'overlay', 'surface', 'vis_policy')
SOURCES = tuple('ascent_' + name + '.c' for name in COMMON)
HEADERS = tuple('ascent_' + name + '.h' for name in (*COMMON, 'types', 'sys'))
HERE = Path(__file__).resolve().parent


def committed(repo):
    def git(*args):
        return subprocess.check_output(['git', '--no-replace-objects', '-C', str(repo), *args],
                                       env=dict(os.environ, GIT_NO_LAZY_FETCH='1'))
    tree = git('rev-parse', '--verify', REVISION + ':' + SOURCE).decode('ascii').strip()
    if tree != TREE:
        raise ValueError('Unreviewed display owner tree')
    result = {}
    for name in (BASE, *SOURCES, *HEADERS):
        line = git('ls-tree', TREE, '--', name).decode('ascii')
        if not line.startswith('100644 blob ') or not line.endswith('\t' + name + '\n'):
            raise ValueError('Missing regular display source')
        result[name] = git('cat-file', 'blob', TREE + ':' + name)
    if input_digest(result) != INPUT_SHA256:
        raise ValueError('Unreviewed display owner content')
    return result


def input_digest(inputs):
    return sha256(b''.join(name.encode('ascii') + b'\0' + sha256(inputs[name]).digest()
                           for name in sorted(inputs))).hexdigest()


TICK = """    /* Run before any per-widget early return. A menu on a previously
     * verified surface hides the visual child but keeps the owner alive. */
    {
        int popup = (Q_popup && Q_popup()) || (Q_modal && Q_modal());
        int fade = Cfg_menu_fade_ms && LastMenuKeyMs &&
                   now - LastMenuKeyMs < (au64)Cfg_menu_fade_ms;
        int same = act == A_OVL_KEEP && OVL.have && Q_geom &&
                   cand == OVL.current && cw == (int)Cfg_scrw && ch == (int)Cfg_scrh;
        int menu = stock_ui || popup || fade;
        int covered = menu && OVL.have && OVL.current &&
                      OVL.current == __atomic_load_n(&Visual.verified_parent, __ATOMIC_ACQUIRE);
        visual_tick(OVL.current, same || covered, Cfg_scrw, Cfg_scrh, menu);
    }

"""


def integrate(data):
    if sha256(data).hexdigest() != BASE_SHA256:
        raise ValueError('Unreviewed display owner source')
    source = data.decode('utf-8')
    before_vis = 'static int vis_is_ours(void *w)'
    own = 'return w == ASCENT_NULL || w == Label || w == OVL.current;'
    release = 'static void vis_free_hook(void *p)\n{\n    int i;'
    tick = '    if (Q_hide && OVL.have && Label) {'
    for anchor, replacement in (
        (before_vis, '#include "max_layer.inc"\n\n' + before_vis),
        (own, own[:-1] + ' || w == visual_label();'),
        (release, release + '\n    visual_release(p);'),
        (tick, TICK + tick),
    ):
        if source.count(anchor) != 1:
            raise ValueError('Unexpected display source layout')
        source = source.replace(anchor, replacement)
    return source.encode('utf-8')


def symbols(path):
    def read(*args):
        return subprocess.check_output(['readelf', '-W', *args, path], text=True,
                                       env=dict(os.environ, LC_ALL='C'))
    dynamic = read('-d')
    if any(tag in dynamic for tag in ('(NEEDED)', '(RPATH)', '(RUNPATH)', '(TEXTREL)')):
        raise ValueError('Unapproved dynamic dependency or relocation')
    exports, required, optional = set(), set(), set()
    for line in read('--dyn-syms').splitlines():
        row = line.split()
        if len(row) < 8 or row[4] not in ('GLOBAL', 'WEAK'):
            continue
        if row[6] != 'UND':
            exports.add(row[7])
        elif row[4] == 'WEAK':
            optional.add(row[7])
        else:
            required.add(row[7])
    return exports, required, optional


def check_interface(reference, candidate):
    exports, required, optional = reference
    if not exports or not required or optional or candidate != (exports, required, OPTIONAL):
        raise ValueError('Unexpected display library interface')


def compile_owner(repo, destination, zig, releases, *, frame_age_ms=DEFAULT_FRAME_AGE_MS):
    approved = header(releases)
    interface = frame_header(frame_age_ms)
    inputs = committed(repo)
    if subprocess.check_output([zig, 'version']).strip() != b'0.14.1':
        raise ValueError('Use the reviewed Zig 0.14.1 toolchain')
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        for name in (BASE, *SOURCES, *HEADERS):
            (root/name).write_bytes(inputs[name])
        (root/'vision.h').write_bytes(interface)
        for name in ('paths.h', 'surface.c', 'max_reader.c', 'max_layer.inc'):
            shutil.copyfile(HERE/name, root/name)
        (root/'approved.h').write_text(approved, encoding='ascii')
        cflags = [zig, 'cc', '-target', 'aarch64-linux-gnu.2.17', '-std=gnu11', '-O2',
                  '-mno-outline-atomics', '-fvisibility=hidden', '-ffunction-sections',
                  '-fdata-sections', '-Wall', '-Wextra', '-Werror', '-fPIC', '-g0']
        flags = [*cflags, '-ffreestanding', '-fno-builtin-memcpy', '-Wno-unused-function']
        link = [zig, 'ld.lld', '-shared', '--gc-sections', '-z', 'max-page-size=4096',
                '--build-id=none', '-s']

        def run(args):
            subprocess.run(args, cwd=root, check=True)

        (root/'visual.c').write_bytes(integrate(inputs[BASE]))
        for source in (BASE, 'visual.c', *SOURCES):
            run([*flags, '-c', source, '-o', Path(source).stem + '.o'])
        run([*cflags, '-fno-builtin', '-c', 'max_reader.c', '-o', 'reader.o'])
        shared = [Path(name).stem + '.o' for name in SOURCES]
        run([*link, 'ascent_frame_overlay.o', *shared, '-o', 'reference.so'])
        # The upstream transport file also contains an unused producer. Its
        # discarded sections declare these two names strongly. Keep the
        # display reader's optional binding in this build of the consumer.
        (root/'consumer.c').write_text(
            '#include "ascent_sys.h"\n#pragma weak rename\n#pragma weak unlink\n'
            '#include "ascent_frame.c"\n', encoding='ascii')
        run([*flags, '-c', 'consumer.c', '-o', 'ascent_frame.o'])
        run([*link, 'visual.o', *shared, 'reader.o', '-o', 'display.so'])
        reference = symbols(root/'reference.so')
        candidate = symbols(root/'display.so')
        check_interface(reference, candidate)
        blob = (root/'display.so').read_bytes()
        if any(os.fsencode(x) in blob for x in (Path.home(), root)):
            raise ValueError('Unexpected local build metadata')
        digest = sha256(blob).hexdigest()
        record = dict(schema='ascent.vision.display-probe.v1', source=REVISION,
                      tree=TREE, inputs=INPUT_SHA256, bytes=len(blob), sha256=digest,
                      exports=sorted(candidate[0]), required=sorted(candidate[1]),
                      optional=sorted(candidate[2]))
        destination.mkdir(mode=0o700)
        (destination/'display.so').write_bytes(blob)
        (destination/'display.json').write_text(json.dumps(record, sort_keys=True, indent=2)+'\n',
                                                encoding='ascii')
        return record
