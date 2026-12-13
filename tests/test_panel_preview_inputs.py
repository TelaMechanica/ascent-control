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
                 'panel-templates/default.bin', 'panel-templates/tracker.bin', 'panel-templates/C01.bin'):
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
    files['runtime/dev_harness.py'] = dict(files['runtime/tracker_pairing.py'])
    with pytest.raises(ValueError, match='inventory'):
        check()
    del files['runtime/dev_harness.py']
    module = 'runtime/tracker_pairing.py'
    (variant / module).write_text('replacement')
    files[module]['private_sha256'] = digest(variant / module)
    with pytest.raises(ValueError, match='approved modules'):
        check()
