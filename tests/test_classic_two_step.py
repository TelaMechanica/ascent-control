"""Two-step shared-startup routing 1.2.10 -> 1.2.11 -> 1.2.12 and rollback.

Runs the actual pinned stage workers on a temporary host tree. Each worker stays
paired with its own kit; the host advances one step at a time. No live receiver.
"""
import os
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

import pytest

from ascent_core import picker_unload as picker

pytestmark = pytest.mark.skipif(
    sys.platform != 'linux' or not os.environ.get('ASCENT_PICKER_PACKAGE_DIR'),
    reason='Requires Linux and the unified Picker archive in ASCENT_PICKER_PACKAGE_DIR',
)

PAYLOAD = {'1.2.10': '7e8a64af122a603e03a784a9c3865ef8c61fbd65145f8af304b47077b9aedc41',
           '1.2.11': 'e3cf653ec7b2e79124b072eee8d1c40e37580f9bc06038f3d04256b6d24e5347',
           '1.2.12': '84c66b1f4619e5714a41d0c2f651b8eebd1cc3c69179e8ab58658c3626ba19e3'}


def _kits_and_workers():
    pkg = Path(os.environ['ASCENT_PICKER_PACKAGE_DIR']) / picker.CLASSIC_PACKAGE
    with ZipFile(pkg) as z:
        kit = {v: z.read(f'classic-widget-startup-{v}.zip') for v in ('1.2.10', '1.2.11', '1.2.12')}
        stage = {v: z.read(f'classic-widget-stage-{v}.zip') for v in ('1.2.11', '1.2.12')}
    worker = {}
    for v, data in stage.items():
        with ZipFile(BytesIO(data)) as s:
            worker[v] = s.read('change-classic-startup.sh').decode()
    return kit, worker


def _write_kit(root, kit_bytes):
    with ZipFile(BytesIO(kit_bytes)) as k:
        for name in k.namelist():
            path = root / name
            path.write_bytes(k.read(name))
            if name.endswith('.sh'):
                path.chmod(0o755)


def _run(worker, root, parent, stage_dir, state, target_kit):
    # Lay the target kit into the stage, then run the worker with translated paths.
    for p in (stage_dir,):
        for f in p.glob('*'):
            f.unlink()
    _write_kit(stage_dir, target_kit)
    script = (worker.replace('/usrdata/ascent/native-widgets-v1', str(root))
                    .replace('/usrdata/ascent/widget_state', str(state))
                    .replace('/usrdata/ascent', str(parent))
                    .replace('/tmp/ascent-classic-startup-input', str(stage_dir))
                    .replace('/tmp/ascent-classic-startup-lock', str(parent / 'lock'))
                    .replace('/tmp/ascent-picker-lifecycle', str(parent / 'picker-lifecycle')))
    return subprocess.run(['sh', '-c', script, 'sh', 'upgrade'], capture_output=True, text=True, timeout=20)


def _state(root):
    digest = sha256((root / 'payload.sha256').read_bytes()).hexdigest()
    return {v: k for k, v in PAYLOAD.items()}.get(digest)


def _rollback(worker, root, parent, stage_dir, state, target_kit):
    for f in stage_dir.glob('*'):
        f.unlink()
    _write_kit(stage_dir, target_kit)
    script = (worker.replace('/usrdata/ascent/native-widgets-v1', str(root))
                    .replace('/usrdata/ascent/widget_state', str(state))
                    .replace('/usrdata/ascent', str(parent))
                    .replace('/tmp/ascent-classic-startup-input', str(stage_dir))
                    .replace('/tmp/ascent-classic-startup-lock', str(parent / 'lock'))
                    .replace('/tmp/ascent-picker-lifecycle', str(parent / 'picker-lifecycle')))
    return subprocess.run(['sh', '-c', script, 'sh', 'rollback'], capture_output=True, text=True, timeout=20)


def test_two_step_upgrade_and_rollback(tmp_path):
    kit, worker = _kits_and_workers()
    parent = tmp_path / 'usrdata/ascent'
    root = parent / 'native-widgets-v1'
    state = parent / 'widget_state'
    stage_dir = tmp_path / 'stage'
    for d in (root, state, stage_dir):
        d.mkdir(parents=True)
    _write_kit(root, kit['1.2.10'])
    (root / '.enabled').write_text('')
    assert _state(root) == '1.2.10'

    # Upgrade 1.2.10 -> 1.2.11 (observer worker) -> 1.2.12 (display worker).
    r = _run(worker['1.2.11'], root, parent, stage_dir, state, kit['1.2.11'])
    assert r.returncode == 0 and r.stdout.strip() == 'CLASSIC_WIDGET_STARTUP_VERIFIED', r.stderr
    assert _state(root) == '1.2.11'
    r = _run(worker['1.2.12'], root, parent, stage_dir, state, kit['1.2.12'])
    assert r.returncode == 0 and r.stdout.strip() == 'CLASSIC_WIDGET_STARTUP_VERIFIED', r.stderr
    assert _state(root) == '1.2.12'
    with ZipFile(BytesIO(kit['1.2.12'])) as k:
        for name in k.namelist():
            assert (root / name).read_bytes() == k.read(name)

    # A 1.2.12 host re-runs the display worker as a no-op verify.
    r = _run(worker['1.2.12'], root, parent, stage_dir, state, kit['1.2.12'])
    assert r.returncode == 0 and _state(root) == '1.2.12'

    # Rollback 1.2.12 -> 1.2.11 (display worker) -> 1.2.10 (observer worker).
    r = _rollback(worker['1.2.12'], root, parent, stage_dir, state, kit['1.2.11'])
    assert r.returncode == 0 and _state(root) == '1.2.11', r.stderr
    r = _rollback(worker['1.2.11'], root, parent, stage_dir, state, kit['1.2.10'])
    assert r.returncode == 0 and _state(root) == '1.2.10', r.stderr


def test_startup_step_plan():
    pieces = {'kit': {'1.2.10': b'k10', '1.2.11': b'k11', '1.2.12': b'k12'},
              'stage': {'1.2.11': b's11', '1.2.12': b's12'}}
    assert picker.classic_startup_steps('1.2.10', 'upgrade', pieces) == [(b'k11', b's11'), (b'k12', b's12')]
    assert picker.classic_startup_steps('1.2.11', 'upgrade', pieces) == [(b'k12', b's12')]
    assert picker.classic_startup_steps('1.2.12', 'upgrade', pieces) == [(b'k12', b's12')]
    assert picker.classic_startup_steps('1.2.12', 'rollback', pieces) == [(b'k11', b's12'), (b'k10', b's11')]
    assert picker.classic_startup_steps('1.2.11', 'rollback', pieces) == [(b'k10', b's11')]
