"""FCC / expanded-RF unlock -- read and set the vendor bb_std flag.

Mechanism hardware-proven 2026-10-12 (before/after capture of the REC-button long
press): the gesture sets `/factory/fact_env.json` -> `stSetBase.bb_stb = 7`, and on
reboot the firmware regenerates the expanded `/factory/fpv_bb_freq.json` band table
(~4.4-7.3 GHz). The vendor ALSO ships a file-driven setter: a decimal written to
`/usrdata/record/Ascent_std.txt` is read, applied to `bb_std`, and the file deleted
(consumed once), applied on reboot. This module drives that shipped vendor setter --
it is not an exploit, it is the manufacturer's own path. Because it is a SET (7 =
unlock, 0 = lock), it can also DISABLE, which the physical gesture cannot.

SCOPE -- READ BEFORE EXTENDING. This reads one byte and writes one of exactly two
decimals (7 or 0) to one fixed vendor path, then reboots. No caller supplies shell
text; the value is validated to 7 or 0 here. This is the Service-Mode (SSH) tier.
A no-Service-Mode SENDFILE tier is a separate, later addition that must reuse these
pure helpers (parse/state/step builders) rather than duplicate them.

Compliance is vendor parity: there is no regulatory gate here. The only operator
confirm that belongs on this is the practical "it reboots the unit", which is the
UI's job, not this module's.
"""
from __future__ import annotations

import json

FACT_ENV_PATH = "/factory/fact_env.json"
STD_FILE = "/usrdata/record/Ascent_std.txt"
EXPANDED_TABLE_PATH = "/factory/fpv_bb_freq.json"

BB_STB_ON = 7
BB_STB_OFF = 0

# VRX Pro (18.21.10) stock value. The Pro's GlassesUI band builder gates the
# expanded A/B/C bands on runtime bb_std == 7 (sysenv offset 28), loaded at boot
# from stSetBase.bb_stb; its SD-file crack deliberately REFUSES to store 7, and
# its stock bb_stb is 4 (not 0). So the Pro unlocks via a DIRECT fact_env write
# (7 unlock / 4 stock), not the shipped SD setter. Proven live 2026-12-05.
BB_STB_PRO_OFF = 4

# Classic / Gnd485 stock value -- UNVERIFIED on hardware. Static analysis of the
# Gnd485 ar_ldy_gnd (wireless_set_channel_hop, cmp bb_stb,#7) confirms the SAME
# stSetBase.bb_stb field and the SAME ==7 gate, enforced in ar_ldy_gnd (not a UI
# band builder), with NO SD setter (its /usrdata/record is read-only). So the
# Classic unlocks via a DIRECT fact_env write like the Pro. Enable (=7) is
# correct; the stock/restore value could not be read from the corpus (no Gnd485
# fact_env.json). ar_ldy_gnd gates purely on ==7, so any value != 7 is "locked";
# 0 is used as the restore target until a bench read confirms the true stock.
BB_STB_CLASSIC_OFF = 0


class FccUnlockError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def parse_fact_env_bb_stb(json_text):
    """`stSetBase.bb_stb` from fact_env.json text, or None if absent/malformed.

    Pure. A missing file, non-JSON, a non-dict, a missing section, or a
    non-integer value all read as None -- "unknown", never a guessed 0.
    """
    try:
        doc = json.loads(json_text)
    except (TypeError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    base = doc.get("stSetBase")
    if not isinstance(base, dict):
        return None
    v = base.get("bb_stb")
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v


def fcc_state_from(bb_stb, has_expanded_table):
    """Pure state model. `enabled` is strictly bb_stb == 7."""
    return {
        "bb_stb": bb_stb,
        "enabled": bb_stb == BB_STB_ON,
        "expanded_table_present": bool(has_expanded_table),
    }


def read_steps():
    """Named read steps: dump fact_env and test for the expanded table."""
    return [
        {"step": "READ_FACT_ENV", "describe": "Read the RF-mode flag",
         "command": "cat %s" % FACT_ENV_PATH},
        {"step": "CHECK_TABLE", "describe": "Check for the expanded band table",
         "command": "[ -e %s ] && echo PRESENT || echo ABSENT" % EXPANDED_TABLE_PATH},
    ]


def set_steps(enable: bool):
    """Named steps that drive the vendor file-setter, then reboot.

    `enable` True -> 7 (unlock), False -> 0 (lock). The value is a hardcoded int
    chosen HERE; nothing the caller passes becomes shell text. The reboot is
    backgrounded after a short sleep so the command returns cleanly before the
    link drops -- the drop is expected, not a failure.
    """
    val = BB_STB_ON if enable else BB_STB_OFF
    if val not in (BB_STB_ON, BB_STB_OFF):                     # defensive; unreachable
        raise FccUnlockError("VALUE_INVALID", "bb_std value must be 7 or 0")
    return [
        {"step": "WRITE_STD_FILE",
         "describe": "Request FCC %s via the vendor setter"
                     % ("unlock" if enable else "lock"),
         "command": "printf '%%d' %d > %s && sync && echo WROTE" % (val, STD_FILE)},
        {"step": "REBOOT",
         "describe": "Reboot to apply (the link drops -- that is success)",
         "command": "( sleep 2; /etc/sys_reboot.sh 2>/dev/null || reboot ) "
                    ">/dev/null 2>&1 & echo REBOOTING"},
    ]


def set_steps_fact_env(enable: bool, off_value: int):
    """Named steps for the DIRECT fact_env setter (VRX Pro), then reboot.

    The Pro's shipped SD-file crack refuses value 7, so unlock is a direct edit
    of stSetBase.bb_stb in fact_env.json: `enable` True -> 7, False -> off_value
    (the Pro's stock, 4). Both target values are ints chosen HERE; nothing the
    caller passes becomes shell text. The edit is backed up, changes EXACTLY the
    one bb_stb occurrence, and is verified before the atomic rename -- a wrong or
    multi-match edit aborts without touching the live file. Reboot is backgrounded
    so the command returns before the link drops.
    """
    if off_value not in (BB_STB_PRO_OFF, BB_STB_CLASSIC_OFF):   # defensive; unreachable
        raise FccUnlockError("VALUE_INVALID", "unsupported fact_env off value")
    val = BB_STB_ON if enable else off_value
    bak, tmp = FACT_ENV_PATH + ".fccbak", FACT_ENV_PATH + ".fcctmp"
    write = (
        "cp %s %s && "
        "sed 's/\"bb_stb\": *[0-9][0-9]*/\"bb_stb\": %d/' %s > %s && "
        "[ \"$(grep -c '\"bb_stb\"' %s)\" = 1 ] && "
        "grep -q '\"bb_stb\": *%d' %s && "
        "mv %s %s && sync && echo WROTE"
    ) % (FACT_ENV_PATH, bak, val, bak, tmp, tmp, val, tmp, tmp, FACT_ENV_PATH)
    return [
        {"step": "WRITE_FACT_ENV",
         "describe": "Request FCC %s via a direct fact_env write"
                     % ("unlock" if enable else "stock restore"),
         "command": write},
        {"step": "REBOOT",
         "describe": "Reboot to apply (the link drops -- that is success)",
         "command": "( sleep 2; /etc/sys_reboot.sh 2>/dev/null || reboot ) "
                    ">/dev/null 2>&1 & echo REBOOTING"},
    ]
