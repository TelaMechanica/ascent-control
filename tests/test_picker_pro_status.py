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


# ---- strict reviewed-inventory validation ----

def _reviewed(body):
    return body + S.INVENTORY_TRAILER + '\n'


# The exact output captured from the live clean Pro (serial 1828), post widget removal.
LIVE_CLEAN_PRO = (
    'glassesui_sha=5cfb237fe224a16d4c922286ac215eba7c783306423f505451e17f589e95e319\n'
    'picker_overlay=absent\n'
    'map_engine=absent\n'
    'picker_overlay_sha=\n'
    'map_engine_sha=\n'
    'hooks=\n'
    'PICKER_PRO_INVENTORY_COMPLETE\n'
)


def test_reviewed_accepts_the_live_clean_pro_capture():
    r = S.recognize_reviewed(LIVE_CLEAN_PRO)
    assert r is not None
    assert r['glassesui_ok'] is True
    assert r['picker'] == 'absent' and r['mapster'] == 'absent'
    assert r['repair_needed'] is False


def test_reviewed_accepts_installed():
    r = S.recognize_reviewed(_reviewed(_status()))
    assert r is not None and r['picker'] == 'installed' and r['mapster'] == 'installed'


def test_reviewed_rejects_missing_trailer():
    assert S.recognize_reviewed(_status()) is None  # no trailer


def test_reviewed_rejects_truncated_body():
    body = 'glassesui_sha=%s\npicker_overlay=absent\n' % GOOD_GUI
    assert S.recognize_reviewed(_reviewed(body)) is None  # missing keys


def test_reviewed_rejects_extra_key():
    assert S.recognize_reviewed(_reviewed(_status() + 'rogue=1\n')) is None


def test_reviewed_rejects_bad_sha():
    assert S.recognize_reviewed(_reviewed(_status(pick_sha='not-a-sha'))) is None


def test_reviewed_rejects_bad_running_token():
    assert S.recognize_reviewed(_reviewed(_status(pick_run='maybe'))) is None


def test_reviewed_rejects_unreadable_glassesui():
    assert S.recognize_reviewed(_reviewed(_status(gui=''))) is None


def test_reviewed_rejects_oversize_and_nonstring():
    assert S.recognize_reviewed('x' * 4097) is None
    assert S.recognize_reviewed(None) is None
