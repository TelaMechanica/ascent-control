"""Parse a VRX Pro widget status probe and classify it — pure, no device I/O.

`picker_pro_commands.status_command()` emits `key=value` lines over Service Mode SSH. This module
turns that stdout into a structured dict and, using `pro_profile`, into a per-widget lifecycle
verdict (installed / legacy / absent) plus the GlassesUI overlay-gate check. It is the read-only
"recognize" half of recognize/repair/remove; nothing here reaches a receiver. The dispatch layer
runs the command and feeds its stdout here.
"""
from . import pro_profile


def parse_pro_status(stdout):
    """Turn the status_command `key=value` lines into a dict. Unknown/blank lines are ignored;
    a missing key simply does not appear. Values are stripped; an empty sha stays ''."""
    out = {}
    for raw in str(stdout or '').splitlines():
        line = raw.strip()
        if not line or '=' not in line:
            continue
        key, _, val = line.partition('=')
        out[key.strip()] = val.strip()
    return out


def _sha_or_none(parsed, key):
    v = parsed.get(key)
    return v if v else None


def recognize(stdout):
    """Classify a Pro widget host from raw status stdout. Returns:
        {
          'glassesui_sha': str|None,
          'glassesui_ok': bool,              # matches the Pro overlay gate
          'picker':  'installed'|'legacy'|'absent',
          'mapster': 'installed'|'legacy'|'absent',
          'picker_running': bool,
          'map_running': bool,
          'repair_needed': bool,             # any widget present but not current
          'can_deploy': bool,                # gate ok (repair/deploy may attach the overlay)
        }
    'legacy' = present but digest != the current proven build → AC+ can repair (redeploy).
    'absent' = clean. The verdict is advisory; the deploy itself still re-gates on the device."""
    p = parse_pro_status(stdout)
    gsha = _sha_or_none(p, 'glassesui_sha')
    gate = pro_profile.glassesui_gate_ok(gsha) if gsha else False

    picker_probe = {
        'running': p.get('picker_overlay') == 'running',
        'binary_shas': {'ascent_picker_overlay': _sha_or_none(p, 'picker_overlay_sha')},
    }
    map_probe = {
        'running': p.get('map_engine') == 'running',
        'binary_shas': {'ascent_map_engine': _sha_or_none(p, 'map_engine_sha')},
    }
    picker = pro_profile.classify_inventory(picker_probe, pro_profile.PRO_PICKER_BINARIES)
    mapster = pro_profile.classify_inventory(map_probe, pro_profile.PRO_MAPSTER_BINARIES)

    return {
        'glassesui_sha': gsha,
        'glassesui_ok': gate,
        'picker': picker,
        'mapster': mapster,
        'picker_running': picker_probe['running'],
        'map_running': map_probe['running'],
        'repair_needed': 'legacy' in (picker, mapster),
        'can_deploy': gate,
    }
