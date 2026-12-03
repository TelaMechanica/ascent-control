"""Pure builders for the VRX Pro widget deploy/remove/status receiver commands.

These return the exact shell the proven lifecycle tool runs (tools/pro/pro_widget_lifecycle.sh
in ascent-picker), as strings, parameterized by pro_profile. No device I/O here -- the dispatch
layer executes them over Service Mode SSH, behind a feature flag and a bench gate. Keeping them as
tested pure functions means the command shape (the GlassesUI deploy gate, the exact remove steps,
'keep RTSP/NetRunner/Service-Mode') has one reviewed source of truth.
"""
from .pro_profile import PRO_PROFILE


def status_command():
    """Read-only: report the Pro widget lifecycle facts. Safe to run any time."""
    g = PRO_PROFILE['glassesui_path']
    binc = PRO_PROFILE['widget_host'] + '/bin'
    return (
        'echo "glassesui_sha=$(sha256sum %s 2>/dev/null | cut -d\\" \\" -f1)"; '
        'echo "picker_overlay=$(pidof ascent_picker_overlay >/dev/null 2>&1 && echo running || echo absent)"; '
        'echo "map_engine=$(pidof ascent_map_engine >/dev/null 2>&1 && echo running || echo absent)"; '
        'echo "picker_overlay_sha=$(sha256sum %s/ascent_picker_overlay 2>/dev/null | cut -d\\" \\" -f1)"; '
        'echo "map_engine_sha=$(sha256sum %s/ascent_map_engine 2>/dev/null | cut -d\\" \\" -f1)"; '
        'echo "hooks=$(ls /etc/init.d/S99zascent* 2>/dev/null | tr \'\\n\' \' \')"' % (g, binc, binc)
    )


def remove_command():
    """The proven removal: stop launchers, restore stock S99ar8030 from .orig, drop widget hooks
    and dirs, KEEP RTSP/NetRunner/Service-Mode, then reboot. Verified on the bench 2026-12-03."""
    return (
        'set -e; '
        '[ -x /etc/init.d/S99zascentpicker ] && /etc/init.d/S99zascentpicker stop || true; '
        '[ -x /etc/init.d/S99zascent ] && /etc/init.d/S99zascent stop || true; '
        '[ -f /usrdata/ascent/widgets/picker/S99ar8030.orig ] && '
        'cp -a /usrdata/ascent/widgets/picker/S99ar8030.orig /etc/init.d/S99ar8030 || true; '
        'rm -f /etc/init.d/S99zascent /etc/init.d/S99zascentpicker; '
        'rm -rf /opt/ascent/bin /opt/ascent/ascent-start.sh /opt/ascent/ascent.manifest '
        '/opt/ascent/maps /opt/ascent/var; '
        'rm -rf /usrdata/ascent/widgets/picker /usrdata/ascent/runtime /usrdata/ascent/widget_state; '
        'nohup reboot >/dev/null 2>&1 &'
    )


def deploy_gate_command():
    """The refuse-closed gate the deploy runs FIRST: the overlay only attaches to the Pro's exact
    GlassesUI. Returns a snippet that exits non-zero on any other unit before touching the host."""
    return (
        'g=$(sha256sum %s 2>/dev/null | cut -d" " -f1); '
        '[ "$g" = %s ] || { echo "REFUSE: GlassesUI $g != Pro gate"; exit 3; }'
        % (PRO_PROFILE['glassesui_path'], PRO_PROFILE['glassesui_sha256'])
    )
