"""The Max boot decision can request a display before any worker exists."""
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from tools.widget_sources.vision import max_startup as boot
from vision_samples import sample

BOOT = '12345678-abcd-4000-8000-000000000000'
WF, HF = 'vrx.max.wf', 'vrx.max.hf'
FW = 'Ascent_VRX_Max_19_2_14'
PROFILE = (WF, FW, BOOT)
CLIENT = b'''#!/bin/sh
[ "$*" = "outline $2 status - - -" ] || exit 1
if [ -e rotate ]; then echo other > proc/sys/kernel/random/boot_id; fi
if [ -e hang ]; then exec sleep 20; fi
cat response
[ ! -e failed ]
'''
DISPLAY = b'non-executable display sample'
RELEASE = sample()[0]
HASH = RELEASE.worker_sha256
PINS = ([RELEASE], sha256(CLIENT).hexdigest(), sha256(DISPLAY).hexdigest())
EMPTY = 'absent - - missing - 0 0'


def test_reject_foreign_launcher_and_bad_pins():
    with pytest.raises(ValueError, match='Unreviewed'):
        boot.decision(b'other', *PINS)
    for pins in (([], *PINS[1:]), (PINS[0], ';', PINS[2]), (*PINS[:2], 'a'*63)):
        with pytest.raises(ValueError):
            boot.guard(*pins)


@pytest.fixture
def rig(tmp_path):
    if not all(shutil.which(tool) for tool in ['sh', 'timeout', 'sha256sum', 'readlink']):
        pytest.skip('Requires a Linux shell and checksum utilities')
    for path, data in (
            ('proc/sys/kernel/random/boot_id', BOOT.encode()),
            ('usrdata/ascent/runtime/vision-v1/visionctl', CLIENT),
            ('opt/ascent/bin/libascent_frame_overlay.so', DISPLAY)):
        file = tmp_path/path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
    (tmp_path/'usrdata/ascent/runtime/vision-v1/visionctl').chmod(0o700)
    (tmp_path/'usrdata/ascent/widget_state').mkdir()
    (tmp_path/'opt/ascent/var').mkdir()
    (tmp_path/'gate').write_text(boot.guard(*PINS) + boot.FIRST + boot.READY + 'echo FALLBACK\n')

    def run(state=EMPTY, args=PROFILE, profile=WF, gate='gate'):
        (tmp_path/'response').write_text(f'vision-v1 outline {profile} {state}\n')
        return subprocess.run(['sh', gate, *args], cwd=tmp_path, timeout=6, capture_output=True,
                              check=True, text=True).stdout.strip()
    return run


@pytest.mark.parametrize('profile', [WF, HF])
@pytest.mark.parametrize('version', [FW, 'Ascent_VRX_Max_19_2_17'])
def test_supported_cold_boot(rig, profile, version):
    states = (EMPTY, f'runtime_unavailable {HASH} - missing - 0 0',
              f'interrupted - {HASH} missing - 0 0', f'interrupted {HASH} {HASH} missing - 0 0')
    for state in states:
        assert rig(state, (profile, version, BOOT), profile) == 'DISPLAY_VISION'


@pytest.mark.parametrize('profile', [WF, HF])
def test_switch_worker_restarts_with_missing_renderer(rig, tmp_path, profile):
    state = f'runtime_unavailable {HASH} - missing - 0 0'
    assert rig(state + ' aux-v1 0 0 0') == 'FALLBACK'
    released = replace(RELEASE, aux_channels=(8, 11, 16))
    (tmp_path/'gate').write_text(boot.guard([released], *PINS[1:]) + boot.FIRST +
                                boot.READY + 'echo FALLBACK\n')
    args = (profile, 'Ascent_VRX_Max_19_2_17', BOOT)
    for suffix in (' aux-v1 0 0 0', ' aux-v1 1 8 0', ' aux-v1 2147483647 16 0'):
        assert rig(state + suffix, args, profile) == 'DISPLAY_VISION'
    for suffix in ('', ' aux-v1 0 8 0', ' aux-v1 1 4 0', ' aux-v1 1 7 0', ' aux-v1 1 11 1500',
                   ' aux-v1 01 8 0', ' aux-v1 invalid', ' aux-v1 2147483648 8 0',
                   ' aux-v1 1 08 0', ' aux-v1 1 8 0\n', ' aux-v2 1 8 0'):
        assert rig(state + suffix, args, profile) == 'FALLBACK'
    assert rig(EMPTY, args, profile) == 'DISPLAY_VISION'


def test_stale_and_mismatched_identity(rig, tmp_path):
    for args in ((), (WF,), ('vrx.other', FW, BOOT), (HF, FW, BOOT),
                 (WF, FW+'x', BOOT), (WF, FW, '0'+BOOT[1:])):
        assert rig(args=args) == 'FALLBACK'
    (tmp_path/'rotate').touch()
    assert rig() == 'FALLBACK'


def test_only_exact_cold_statuses(rig, tmp_path):
    for state in ('absent - -', EMPTY+' ', EMPTY+'\n', EMPTY+'\n'+EMPTY, EMPTY+' *',
                  'absent - - ready - 0 0', f'running {HASH} - submitted offset 1 1',
                  'interrupted - - missing - 0 0', f'interrupted {HASH} - missing - 0 0',
                  'runtime_unavailable ' + '0'*64 + ' - missing - 0 0'):
        assert rig(state) == 'FALLBACK'
    (tmp_path/'failed').touch()
    assert rig() == 'FALLBACK'


def test_slow_status_does_not_block_old_path(rig, tmp_path):
    (tmp_path/'hang').touch()
    assert rig() == 'FALLBACK'


@pytest.mark.parametrize('relative', ['usrdata/ascent/runtime/vision-v1/visionctl',
                                      'opt/ascent/bin/libascent_frame_overlay.so'])
def test_wrong_bytes_and_redirected_paths(rig, tmp_path, relative):
    path = tmp_path/relative
    original = path.read_bytes()
    path.write_bytes(original+b'x')
    assert rig() == 'FALLBACK'
    path.write_bytes(original)
    path.rename(tmp_path/'copy')
    path.symlink_to(tmp_path/'copy')
    assert rig() == 'FALLBACK'


def test_pinned_legacy_and_new_startup(rig, tmp_path):
    source = os.environ.get('ASCENT_DISPLAY_SOURCE')
    if not source:
        pytest.skip('Set ASCENT_DISPLAY_SOURCE for the reviewed Max launcher')
    record = boot.build(Path(source), tmp_path, *PINS)
    data = (tmp_path/'boot-check.sh').read_bytes()
    assert sha256(data).hexdigest() == record['sha256']
    assert all(word not in data for word in (b'LD_PRELOAD', b'pidof', b'kill ', b'GlassesUI'))
    marker = tmp_path/'usrdata/ascent/widget_state/mapster.unloaded'
    marker.touch()
    for unloaded in (True, False):
        if not unloaded:
            marker.unlink()
        assert rig(gate='boot-check.sh') == 'DISPLAY_VISION'
        assert rig(args=(), gate='boot-check.sh') == ('' if unloaded else 'NO_MAP_YET')
        assert marker.exists() == unloaded
    for name in ('opt/ascent/var/dataset', 'usrdata/record/ascent/mapster/dataset',
                 'opt/ascent/var/show_map', 'usrdata/ascent/widget_state/ascent_overlay_visible'):
        path = tmp_path/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('show\n')
        assert rig(args=(), gate='boot-check.sh') == 'DISPLAY_MAP'
        marker.touch()
        assert rig(args=(), gate='boot-check.sh') == ''
        assert rig(gate='boot-check.sh') == 'DISPLAY_VISION'
        marker.unlink()
        assert path.read_text() == 'show\n'
        path.unlink()
