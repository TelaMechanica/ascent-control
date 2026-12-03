import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from ascent_core import picker_pro_commands as C
from ascent_core.pro_profile import PRO_PROFILE


def test_status_is_read_only():
    s = C.status_command()
    assert '/ar8030soc/GlassesUI' in s
    assert 'picker_overlay=' in s and 'map_engine=' in s
    # emits the widget binary digests so recognize() can classify installed/legacy
    assert 'picker_overlay_sha=' in s and 'map_engine_sha=' in s
    assert PRO_PROFILE['widget_host'] + '/bin/ascent_picker_overlay' in s
    for bad in ('rm ', 'reboot', 'cp -a', '> /etc'):
        assert bad not in s, f'status must be read-only, found {bad!r}'


def test_remove_restores_stock_and_keeps_subsystems():
    r = C.remove_command()
    assert 'S99ar8030.orig' in r and '/etc/init.d/S99ar8030' in r   # restore stock boot
    assert 'rm -rf /opt/ascent/bin' in r and '/usrdata/ascent/widgets/picker' in r
    assert 'reboot' in r
    # must NOT delete the preserved subsystems
    assert 'pro-smolrtsp-v1' not in r and 'rm -rf /usrdata/ascent/netrunner' not in r
    assert '/root/.ssh' not in r and 'authorized_keys' not in r


def test_deploy_gate_fails_closed_on_wrong_glassesui():
    g = C.deploy_gate_command()
    assert PRO_PROFILE['glassesui_sha256'] in g
    assert 'REFUSE' in g and 'exit 3' in g
