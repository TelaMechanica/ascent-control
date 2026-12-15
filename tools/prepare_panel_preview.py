"""Prepare a C01-only preview from the same source revision as public AC+."""
import argparse
import ast
import json
from pathlib import Path
import shutil
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from compose_private_acplus import digest, ordinary, pinned, read_overlay, PANEL_FILES, PANEL_FILES_SHA
from panel_image_privacy import check_panel_image


def candidate_pin(module):
    # Inspect source without importing the runtime or accessing local settings.
    declarations = [node.value for node in ast.parse(module.read_bytes()).body
                    if isinstance(node, ast.Assign) and any(
                        isinstance(target, ast.Name) and target.id == '_CANDIDATES'
                        for target in node.targets)]
    if len(declarations) != 1:
        raise ValueError('Expected one panel candidate table')
    return ast.literal_eval(declarations[0])['C01']


def prepare(repo, baseline, image, output, *, display_files=None):
    source = baseline / 'source'
    manifest = repo / 'release/public-payload.json'
    fingerprint = digest(manifest)
    pinned(source / 'release/public-payload.json', fingerprint)
    modules = json.loads(manifest.read_text(encoding='utf-8'))['panel_overlay_sources']
    if set(modules) != {'runtime/front_panel_firmware.py', 'runtime/panel_mapster.py',
                        'runtime/tracker_pairing.py'}:
        raise ValueError('Unexpected panel helper inventory')
    for name, expected in modules.items():
        pinned(repo / name, expected)
    if not ordinary(image):
        raise ValueError('Expected an ordinary C01 image')
    check_panel_image(image.read_bytes())
    image_pin = candidate_pin(repo / 'runtime/front_panel_firmware.py')
    pinned(image, image_pin)
    if display_files is not None:
        pinned(display_files, PANEL_FILES_SHA)
    output.mkdir()
    entries = {}
    for name, expected in {**modules, 'runtime/panel-templates/C01.bin': image_pin}.items():
        destination = output / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(image if name.endswith('.bin') else repo / name, destination)
        pinned(destination, expected)
        entries[name] = dict(private_sha256=expected, public_sha256=None, publish=True)
    if display_files is not None:
        shutil.copyfile(display_files, output / PANEL_FILES)
        entries[PANEL_FILES] = dict(private_sha256=PANEL_FILES_SHA, public_sha256=None, publish=True)
    (output / 'tools').mkdir()
    for name in ('Publish-PrivateACPlus.ps1', 'compose_private_acplus.py',
                 'panel_image_privacy.py', 'verify_public_build.py'):
        shutil.copyfile(repo / 'tools' / name, output / 'tools' / name)
    (output / 'release').mkdir()
    overlay = dict(schema='ascent.acplus.private_overlay.v1', public_manifest_sha256=fingerprint, files=entries)
    (output / 'release/nightwitch-preview.json').write_text(
        json.dumps(overlay, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    read_overlay(output, source, panel=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('baseline', 'image', 'output'):
        parser.add_argument('--' + option, required=True, type=Path)
    parser.add_argument('--display-files', type=Path)
    args = parser.parse_args()
    prepare(Path(__file__).resolve().parents[1], args.baseline, args.image, args.output, display_files=args.display_files)
