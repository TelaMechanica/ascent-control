"""Exercise the actual layout view, including interaction races."""
from pathlib import Path
import subprocess

import pytest


@pytest.mark.parametrize('script', [
    'widget_layout_discovery_render.cjs',
    'widget_layout_races_render.cjs',
    'picker_layout_apply_render.cjs',
])
def test_layout_render(script):
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(['node', str(root / 'tests' / script)], cwd=root,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
