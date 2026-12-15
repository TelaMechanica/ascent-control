"""A C01 preview adds firmware and pinned helpers to shared AC+ source."""
import json
from pathlib import Path
import runpy

import pytest


def test_panel_preview_cannot_replace_shared_source_or_repin_code(tmp_path):
    tool = runpy.run_path(str(Path(__file__).parents[1] / 'tools/compose_private_acplus.py'))
    digest = tool['digest']
    read = tool['read_overlay']
    baseline = tmp_path / 'base'
    variant = tmp_path / 'variant'
    for root in (baseline, variant):
        (root / 'release').mkdir(parents=True)
    manifest = baseline / 'release/public-payload.json'
    overlay = variant / 'release/nightwitch-preview.json'
    files = {}
    modules = {}
    for name in ('front_panel_firmware.py', 'tracker_pairing.py', 'panel_mapster.py',
                 'panel-templates/C01.bin'):
        path = 'runtime/' + name
        candidate = variant / path
        candidate.parent.mkdir(parents=True, exist_ok=True)
        candidate.write_text(name)
        files[path] = dict(private_sha256=digest(candidate), public_sha256=None, publish=True)
        if name.endswith('.py'):
            modules[path] = digest(candidate)
    manifest.write_text(json.dumps(dict(panel_overlay_sources=modules)))
    spec = dict(schema='ascent.acplus.private_overlay.v1', public_manifest_sha256=digest(manifest), files=files)

    def check():
        overlay.write_text(json.dumps(spec))
        return read(variant, baseline, panel=True)

    assert check() == spec
    package = tool['PANEL_FILES']
    (variant/package).write_bytes(b'unreviewed')
    files[package] = dict(private_sha256=digest(variant/package), public_sha256=None, publish=True)
    with pytest.raises(ValueError, match='independent display package'):
        check()
    files.pop(package)
    (variant/package).unlink()
    image = 'runtime/panel-templates/C01.bin'
    original = (variant / image).read_bytes()
    (variant / image).write_bytes(b'\x00' + b'/'.join((b'', b'Users', b'test-fixture', b'sdk.c')))
    files[image]['private_sha256'] = digest(variant / image)
    with pytest.raises(ValueError, match='workstation path'):
        check()
    (variant / image).write_bytes(original)
    files[image]['private_sha256'] = digest(variant / image)
    for unexpected in ('runtime/dev_harness.py', 'runtime/panel-templates/default.bin',
                       'runtime/panel-templates/tracker.bin', 'runtime/panel-templates/C02.bin'):
        files[unexpected] = dict(files['runtime/tracker_pairing.py'])
        with pytest.raises(ValueError, match='inventory'):
            check()
        del files[unexpected]
    module = 'runtime/tracker_pairing.py'
    (variant / module).write_text('replacement')
    files[module]['private_sha256'] = digest(variant / module)
    with pytest.raises(ValueError, match='approved modules'):
        check()


@pytest.mark.parametrize('encoding', ['utf-8', 'utf-16le', 'utf-16be'])
@pytest.mark.parametrize('parts', [
    ('D:', 'Users', 'test-fixture', 'sdk', 'driver.c'),
    ('', 'home', 'test-fixture', 'sdk', 'driver.c'),
    ('', 'AppData', 'Local', 'tools', 'driver.c'),
])
def test_panel_images_reject_embedded_profile_paths_without_logging_them(encoding, parts):
    check = runpy.run_path(str(Path(__file__).parents[1] / 'tools/panel_image_privacy.py'))['check_panel_image']
    path = ('\\' if parts[0] else '/').join(parts)
    with pytest.raises(ValueError, match='workstation path') as error:
        check(b'\xe9\x00' + path.encode(encoding) + b'\x00')
    assert 'test-fixture' not in str(error.value)
    check(b'\xe9\x00' + b'/sdk/cores/driver.c\x00')


def test_prepare_only_stages_the_pinned_profile_free_template(tmp_path):
    import hashlib
    import shutil
    root = Path(__file__).parents[1]
    tool = runpy.run_path(str(root / 'tools/prepare_panel_preview.py'))
    repo, baseline = tmp_path / 'repo', tmp_path / 'public'
    image, output = tmp_path / 'image.bin', tmp_path / 'variant'
    (repo / 'runtime').mkdir(parents=True)
    (repo / 'tools').mkdir()
    for name in ('Publish-PrivateACPlus.ps1', 'compose_private_acplus.py',
                 'panel_image_privacy.py', 'verify_public_build.py'):
        shutil.copyfile(root / 'tools' / name, repo / 'tools' / name)
    firmware = b'synthetic application'
    pin = hashlib.sha256(firmware).hexdigest()
    modules = {}
    for name in ('front_panel_firmware.py', 'panel_mapster.py', 'tracker_pairing.py'):
        path = repo / 'runtime' / name
        path.write_text("_CANDIDATES = {'C01': " + repr(pin) + "}\nraise RuntimeError()\n")
        modules['runtime/' + name] = tool['digest'](path)
    for base in (repo, baseline / 'source'):
        (base / 'release').mkdir(parents=True)
        (base / 'release/public-payload.json').write_text(json.dumps(dict(panel_overlay_sources=modules)))
    image.write_bytes(b'wrong application')
    with pytest.raises(ValueError, match='Pinned file differs'):
        tool['prepare'](repo, baseline, image, output)
    assert not output.exists()
    image.write_bytes(firmware)
    tool['prepare'](repo, baseline, image, output)
    templates = output / 'runtime/panel-templates'
    assert [file.name for file in templates.iterdir()] == ['C01.bin']
    assert (templates / 'C01.bin').read_bytes() == firmware
    with pytest.raises(FileExistsError):
        tool['prepare'](repo, baseline, image, output)
