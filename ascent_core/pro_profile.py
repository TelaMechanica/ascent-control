"""VRX Pro widget platform profile + inventory classifier (pure, no device I/O).

The Pro is MAX-family (same RK3568 SoC and the same libascent_frame_overlay.so blit-shim
overlay into GlassesUI), differing only in a few live-captured paths/ports. This module holds
those facts as data and classifies a Pro widget-status probe into a lifecycle state, so the
dispatch/deploy layers (which DO touch the device, behind the reviewed-program model and a
bench gate) have a single tested source of truth. Nothing here reaches a receiver.
"""

PRO_PROFILE = {
    'device_name': 'Ascent_VRX_pro',
    'firmware': 'Ascent_VRX_Pro_18_21_10',
    'board_type': 'VRX_PRO',
    'kernel': '5.10.198',
    'glassesui_path': '/ar8030soc/GlassesUI',
    'glassesui_sha256': '5cfb237fe224a16d4c922286ac215eba7c783306423f505451e17f589e95e319',
    'overlay_lib': 'libascent_frame_overlay.so',
    'widget_host': '/opt/ascent',
    'picker_host': '/usrdata/ascent/widgets/picker',
    'rc_serial': '/dev/ttyS0',
    'rc_ring_prefix': '/tmp/ascent_ttyS2',  # ring filenames keep the ttyS2 name for compatibility
}

# Current Pro widget binary digests (the proven build). A probe whose binaries match these is
# 'installed'; present-but-mismatched is 'legacy' (an older build AC+ can repair); absent is clean.
PRO_PICKER_BINARIES = {
    'ascent_picker_overlay': 'cb0c85988aebbcf928559536bfab8c9bfac0022185d8f7efc9c375bce4731e0c',
}
PRO_MAPSTER_BINARIES = {
    'ascent_map_engine': '1c3feb0d3549928e8f5e47b29665b09fc136354da9081cb245d4c7798081ac4d',
}


def is_pro(device_name, firmware):
    """True only for the exact Pro profile; everything else fails closed."""
    return (str(device_name) == PRO_PROFILE['device_name']
            and str(firmware) == PRO_PROFILE['firmware'])


def glassesui_gate_ok(observed_sha256):
    """The overlay LD_PRELOAD only attaches to the Pro's exact GlassesUI; this is the deploy gate."""
    return str(observed_sha256) == PRO_PROFILE['glassesui_sha256']


def classify_inventory(probe, expected):
    """Pure classifier. `probe` is a dict of observed facts; `expected` is a {name: sha256} of the
    current package binaries for the widget. Returns one of 'installed' / 'legacy' / 'absent'.

    probe keys used:
      running  -- bool, is the widget's process up
      binary_shas -- {binary_name: sha256} observed on the host (missing/None = not present)
    """
    if not isinstance(probe, dict):
        raise ValueError('probe must be a dict')
    observed = probe.get('binary_shas') or {}
    present = [n for n in expected if observed.get(n)]
    if not present:
        return 'absent'
    if all(observed.get(n) == sha for n, sha in expected.items()):
        return 'installed'
    return 'legacy'
