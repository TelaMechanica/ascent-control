import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from ascent_core import picker_pro_status as S
from ascent_core.pro_profile import PRO_PROFILE, PRO_PICKER_BINARIES, PRO_MAPSTER_BINARIES

GOOD_GUI = PRO_PROFILE['glassesui_sha256']
CUR_PICK = PRO_PICKER_BINARIES['ascent_picker_overlay']
CUR_MAP = PRO_MAPSTER_BINARIES['ascent_map_engine']


def _status(gui=GOOD_GUI, pick_run='running', map_run='running', pick_sha=CUR_PICK, map_sha=CUR_MAP,
            hooks='S99zascentpicker'):
    return (
        f'glassesui_sha={gui}\n'
        f'picker_overlay={pick_run}\n'
        f'map_engine={map_run}\n'
        f'picker_overlay_sha={pick_sha}\n'
        f'map_engine_sha={map_sha}\n'
        f'hooks={hooks} \n'
    )


def test_parse_ignores_blank_and_unkeyed_lines():
    p = S.parse_pro_status('glassesui_sha=abc\n\n   \nnot a kv line\npicker_overlay=running\n')
    assert p == {'glassesui_sha': 'abc', 'picker_overlay': 'running'}


def test_installed_current_build():
    r = S.recognize(_status())
    assert r['glassesui_ok'] is True and r['can_deploy'] is True
    assert r['picker'] == 'installed' and r['mapster'] == 'installed'
    assert r['picker_running'] and r['map_running']
    assert r['repair_needed'] is False


def test_legacy_build_flags_repair():
    r = S.recognize(_status(pick_sha='00' * 32, map_sha='11' * 32))
    assert r['picker'] == 'legacy' and r['mapster'] == 'legacy'
    assert r['repair_needed'] is True
    # still deployable because the GlassesUI gate matches
    assert r['can_deploy'] is True


def test_absent_is_clean():
    r = S.recognize(_status(pick_run='absent', map_run='absent', pick_sha='', map_sha=''))
    assert r['picker'] == 'absent' and r['mapster'] == 'absent'
    assert r['repair_needed'] is False
    assert not r['picker_running'] and not r['map_running']


def test_wrong_glassesui_blocks_deploy():
    r = S.recognize(_status(gui='de' * 32))
    assert r['glassesui_ok'] is False and r['can_deploy'] is False
    # recognition of the binaries is independent of the gate
    assert r['picker'] == 'installed'


def test_missing_glassesui_line_fails_closed():
    r = S.recognize('picker_overlay=absent\nmap_engine=absent\n')
    assert r['glassesui_sha'] is None
    assert r['glassesui_ok'] is False and r['can_deploy'] is False
    assert r['picker'] == 'absent'


def test_mixed_one_legacy_one_current():
    r = S.recognize(_status(map_sha='22' * 32))
    assert r['picker'] == 'installed' and r['mapster'] == 'legacy'
    assert r['repair_needed'] is True
