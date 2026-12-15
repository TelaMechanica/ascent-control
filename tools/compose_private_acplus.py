"""Stage and verify an explicit private overlay on a reviewed public AC+ build."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import stat
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_public_build import expected_files, verify


OVERLAY = 'release/acplus-private-overlay.json'
PANEL_FILES = 'runtime/panel-templates/ascent-panel-status-max.zip'
PANEL_FILES_SHA = '104f0fa8cd6c0b49037795fc2954a91c1fb08d95f71d2b6710d5556e365d0d55'
NATIVE_DELTA = {'AscentControl.dll', 'AscentControl.pdb'}


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def ordinary(path, *, directory=False):
    info = path.lstat()
    expected_type = stat.S_ISDIR if directory else stat.S_ISREG
    return expected_type(info.st_mode) and not (
        getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def fixed_path(root, relative):
    current = root
    parts = Path(relative).parts
    for part in parts[:-1]:
        current /= part
        if not ordinary(current, directory=True):
            raise ValueError('Non-ordinary source directory: ' + current.name)
    return current / parts[-1]


def pinned(path, expected):
    if not ordinary(path) or digest(path) != expected:
        raise ValueError('Pinned file differs: ' + path.name)


def inventory(root):
    if not ordinary(root, directory=True):
        raise ValueError('Non-ordinary publish root')
    result = {}
    pending = [root]
    while pending:
        for path in pending.pop().iterdir():
            if ordinary(path, directory=True):
                pending.append(path)
            elif ordinary(path):
                result[path.relative_to(root).as_posix()] = digest(path)
            else:
                raise ValueError('Non-ordinary publish payload: ' + path.name)
    return result


def read_overlay(root, source, *, panel=False):
    overlay = json.loads((root / ('release/nightwitch-preview.json' if panel else OVERLAY)).read_text(encoding='utf-8'))
    if overlay['schema'] != 'ascent.acplus.private_overlay.v1':
        raise ValueError('Unknown private AC+ overlay')
    fixed_source = {'src/Ascent.Desktop/Ascent.Desktop.csproj',
                    'src/Ascent.Desktop/ServiceHostRequestPolicy.cs'}
    fixed_payload = {'runtime/dev_harness.py', 'runtime/www/app.js',
                     'runtime/acplus_fcc.py', 'runtime/caddx_fcc_unlock.py',
                     'runtime/acplus_wallpaper.py'}
    if panel:
        # Panel controls now live in both editions. The preview contributes
        # pinned helpers, C01 and optionally its independent file component.
        fixed_source = set()
        fixed_payload = {
            'runtime/front_panel_firmware.py', 'runtime/tracker_pairing.py', 'runtime/panel_mapster.py',
            'runtime/panel-templates/C01.bin',
        }
        if PANEL_FILES in overlay['files']:
            if overlay['files'][PANEL_FILES]['private_sha256'] != PANEL_FILES_SHA:
                raise ValueError('Unexpected independent display package')
            fixed_payload.add(PANEL_FILES)
    # The overlay is a reviewed file inventory, never a caller-selected module loader.
    if set(overlay['files']) != fixed_source | fixed_payload:
        raise ValueError('Private AC+ inputs differ from the approved inventory')
    if not ordinary(source, directory=True):
        raise ValueError('Non-ordinary public source root')
    pinned(fixed_path(source, 'release/public-payload.json'), overlay['public_manifest_sha256'])
    if panel:
        from panel_image_privacy import check_panel_image
        manifest = json.loads((source / 'release/public-payload.json').read_text(encoding='utf-8'))
        modules = manifest.get('panel_overlay_sources', {})
        if set(modules) != {name for name in fixed_payload if name.endswith('.py')}:
            raise ValueError('Unexpected panel module inventory')
    for relative, item in overlay['files'].items():
        if panel and (item.get('public_sha256') or
                      (relative in modules and modules[relative] != item['private_sha256'])):
            raise ValueError('Panel preview must use approved modules without replacing public files')
        pinned(fixed_path(root, relative), item['private_sha256'])
        if panel and relative.endswith('.bin'):
            check_panel_image(fixed_path(root, relative).read_bytes())
        if item.get('public_sha256'):
            pinned(fixed_path(source, relative), item['public_sha256'])
        elif (source / relative).exists():
            raise ValueError('Private module in the base source: ' + relative)
        if item['publish'] != (relative in fixed_payload):
            raise ValueError('Invalid AC+ private publish destination')
    return overlay


def stage(root, baseline, output, *, panel=False):
    source = baseline / 'source'
    published = baseline / 'publish'
    overlay = read_overlay(root, source, panel=panel)
    before = inventory(published)
    if (published / 'ascent_edition.txt').read_bytes() != b'acplus':
        raise ValueError('Private features require an AC+ public base')
    public = json.loads((source / 'release/public-payload.json').read_text(encoding='utf-8'))
    dependencies = json.loads((source / 'release/dependencies.json').read_text(encoding='utf-8'))
    verify(source, source, 'source')
    verify(published, source, 'publish')

    files = set(public['source_files']) | {'release/public-payload.json'}
    for item in expected_files(public, dependencies).values():
        if 'source' in item:
            files.add(item['source'])
    for name in ('native', 'camera', 'max_uart2'):
        files.update('runtime/device_tools/' + item for item in dependencies[name]['files'])
    for name in ('pyembed', 'gstreamer'):
        files.update(name + '/' + item for item in public['dependencies'][name])

    destination = output / 'source'
    destination.mkdir(parents=True)
    for relative in sorted(files):
        path = fixed_path(source, relative)
        if not ordinary(path):
            raise ValueError('Non-ordinary base input: ' + relative)
        if relative in public['source_files']:
            pinned(path, public['source_files'][relative])
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    for relative in overlay['files']:
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / relative, target)
        pinned(target, overlay['files'][relative]['private_sha256'])
    (output / 'base-publish.json').write_text(json.dumps(before), encoding='utf-8')


def check(root, baseline, output, publish=None, *, panel=False):
    overlay = read_overlay(root, baseline / 'source', panel=panel)
    published = publish or output / 'publish'
    if (published / 'ascent_edition.txt').read_bytes() != b'acplus':
        raise ValueError('Private publish lost the AC+ edition stamp')
    before = json.loads((output / 'base-publish.json').read_text(encoding='utf-8'))
    after = inventory(published)
    changes = {name for name in before.keys() | after.keys() if before.get(name) != after.get(name)}
    private_files = {name for name, item in overlay['files'].items() if item['publish']}
    if changes != private_files | NATIVE_DELTA:
        raise ValueError('Unexpected private publish delta: ' + repr(sorted(changes ^ (private_files | NATIVE_DELTA))))
    for relative in private_files:
        pinned(published / relative, overlay['files'][relative]['private_sha256'])
    (output / 'private-publish.json').write_text(json.dumps(after, indent=2, sort_keys=True)+'\n',
                                                 encoding='utf-8')
    print(json.dumps({'edition': 'acplus', 'private_payload': sorted(private_files),
                      'native_delta': sorted(NATIVE_DELTA), 'publish_files': len(after)}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--nightwitch-preview', action='store_true')
    parser.add_argument('phase', choices=('stage', 'verify'))
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--publish', type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if args.phase == 'stage':
        stage(root, args.baseline.resolve(), args.output.resolve(), panel=args.nightwitch_preview)
    else:
        check(root, args.baseline.resolve(), args.output.resolve(),
              args.publish.resolve() if args.publish else None, panel=args.nightwitch_preview)


if __name__ == '__main__':
    main()
