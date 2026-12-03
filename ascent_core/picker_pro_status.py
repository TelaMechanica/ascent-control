"""Parse a VRX Pro widget status probe and classify it — pure, no device I/O.

`picker_pro_commands.status_command()` emits `key=value` lines over Service Mode SSH. This module
turns that stdout into a structured dict and, using `pro_profile`, into a per-widget lifecycle
verdict (installed / legacy / absent) plus the GlassesUI overlay-gate check. It is the read-only
"recognize" half of recognize/repair/remove; nothing here reaches a receiver. The dispatch layer
runs the command and feeds its stdout here.
"""
import re

from . import pro_profile

#: The reviewed in-product inventory command ends with this exact line, mirroring the MAX
#: discipline (a completion trailer proves the probe ran to the end and was not truncated).
INVENTORY_TRAILER = 'PICKER_PRO_INVENTORY_COMPLETE'
_INVENTORY_KEYS = ('glassesui_sha', 'picker_overlay', 'map_engine',
                   'picker_overlay_sha', 'map_engine_sha', 'hooks')
_SHA_OR_EMPTY = re.compile(r'\A(|[0-9a-f]{64})\Z')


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


def recognize_reviewed(stdout):
    """Strict in-product variant for the reviewed inventory command. Validates the output SHAPE
    before classifying — exact key set, a readable GlassesUI digest, well-formed binary digests,
    running flags in {running, absent}, and the completion trailer as the last line. Returns the
    same dict as recognize(), or None when the output is malformed/truncated so the caller shows
    nothing rather than a guessed state (the MAX inventory fails closed the same way)."""
    if not isinstance(stdout, str) or len(stdout) > 4096:
        return None
    lines = stdout.splitlines()
    while lines and lines[-1] == '':
        lines.pop()
    if not lines or lines[-1] != INVENTORY_TRAILER:
        return None
    body = lines[:-1]
    parsed = parse_pro_status('\n'.join(body))
    if set(parsed) != set(_INVENTORY_KEYS):
        return None
    if not parsed['glassesui_sha'] or not _SHA_OR_EMPTY.match(parsed['glassesui_sha']):
        return None
    if not _SHA_OR_EMPTY.match(parsed['picker_overlay_sha']):
        return None
    if not _SHA_OR_EMPTY.match(parsed['map_engine_sha']):
        return None
    if parsed['picker_overlay'] not in ('running', 'absent'):
        return None
    if parsed['map_engine'] not in ('running', 'absent'):
        return None
    return recognize('\n'.join(body))
