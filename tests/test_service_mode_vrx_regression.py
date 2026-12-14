"""December 14 release regression on Ascent VRX: one-touch INITIAL enrollment.

The shipped AC+ feature is *one-touch initial enrollment*, including after a stock
flash, and it is required across the supported receiver families (canon:
engineering/corpus/ACPLUS_ONE_TOUCH_SERVICE_MODE.md, "December 14 release regression
on Ascent VRX"). Two behaviours were lost during consolidation between the Dec-5
snapshot 359ee24 and main 53cf6b1 and are restored here with these guards:

  1. first_access.install_key re-runs the proven access mechanism on an inconclusive
     NO_RESPONSE silence (covered by test_first_access_retry.py).
  2. The Ascent VRX (Gnd485 Classic) 19.2.17 firmware is OPERATOR_DESIGNATED for
     Stage 1 and Stage 2, so one-touch *proceeds* on it rather than being blocked as
     unqualified -- while a genuinely unknown version still fails closed.

These tests assert the firmware-evidence contract directly through the stable public
API (service_firmware), so a future consolidation that drops the rows again turns the
suite red instead of silently shipping the regression. They do NOT substitute an
existing-key reuse path for initial enrollment, and they treat a missing table row as
"unknown / fail closed", never as a failed hardware test.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'runtime'))

from ascent_core import service_firmware as fw  # noqa: E402

# Exact catalog identifiers (device_name, firmware), per family and version.
CLASSIC_14 = ("Ascent_G_Gnd_19_2_14", "Ascent_G_Gnd_19_2_14")
CLASSIC_17 = ("Ascent_G_Gnd_19_2_17", "Ascent_G_Gnd_19_2_17")
CLASSIC_UNKNOWN = ("Ascent_G_Gnd_19_2_99", "Ascent_G_Gnd_19_2_99")
PRO_10 = ("Ascent_VRX_Pro", "Ascent_VRX_Pro_18_21_10")
MAX_HF_7 = ("Ascent_VRX_max_HF", "Ascent_VRX_Max_18_21_7")
MAX_WF_14 = ("Ascent_VRX_max_WF", "Ascent_VRX_Max_19_2_14")
MAX_WF_17 = ("Ascent_VRX_max_WF", "Ascent_VRX_Max_19_2_17")
MAX_HF_17 = ("Ascent_VRX_max_HF", "Ascent_VRX_Max_19_2_17")

ALL_FOUR_FAMILIES = {
    "Ascent VRX (Classic) 19.2.14": CLASSIC_14,
    "Ascent VRX (Classic) 19.2.17": CLASSIC_17,
    "Ascent VRX Pro 18.21.10": PRO_10,
    "Ascent VRX Max HF 18.21.7": MAX_HF_7,
    "Ascent VRX Max WF 19.2.14": MAX_WF_14,
    "Ascent VRX Max WF 19.2.17": MAX_WF_17,   # operator: "max should include 19.2.14 and 19.2.17"
}


# --- Regression #2: the Ascent VRX 19.2.17 operator designation --------------- #

def test_classic_19_2_17_is_operator_designated_stage1_and_stage2():
    # The deleted rows: Gnd485 (Ascent VRX) 19.2.17 is operator-designated for both
    # stages. This is what lets one-touch PROCEED after the 19.2.14 -> 19.2.17 flash.
    dn, fws = CLASSIC_17
    assert fw.platform_of(dn, fws) == fw.PLATFORM_GND485
    assert fw.stage2_grade(dn, fws) == fw.OPERATOR_DESIGNATED
    s1 = fw.STAGE1_EVIDENCE.get((fw.PLATFORM_GND485, (19, 2, 17)))
    assert s1 is not None and s1["grade"] == fw.OPERATOR_DESIGNATED


def test_classic_19_2_17_first_access_is_attemptable():
    # stage1_supported True means automated first access may run here, so activation
    # is not refused as "not qualified". That is the behaviour the regression removed.
    assert fw.stage1_supported(*CLASSIC_17) is True


def test_classic_19_2_17_designation_is_recorded_not_claimed_verified():
    # The grade is the executable truth: operator-designated, explicitly NOT an
    # independent VERIFIED measurement at this version. The detail must say so, so a
    # reviewer never reads the row as a fresh bench pass.
    detail = fw.stage2_detail_text(*CLASSIC_17).lower()
    assert "operator-designated" in detail
    assert "not an independent verified" in detail


def test_unknown_classic_version_still_fails_closed():
    # The contrast that keeps the designation honest: an unrecorded version is NOT
    # first-access attemptable and has no Stage-2 grade. A missing row is "unknown /
    # fail closed", never a failed hardware test, and never an invitation to
    # substitute saved-key authentication for initial enrollment.
    assert fw.stage1_supported(*CLASSIC_UNKNOWN) is False
    assert fw.stage2_grade(*CLASSIC_UNKNOWN) == fw.UNKNOWN


# --- "Account for all four receiver profiles" --------------------------------- #

def test_all_four_families_resolve_first_access_and_stage2_evidence():
    # Every supported family+version the operator confirmed must carry first-access
    # evidence (so one-touch initial enrollment is attemptable) and a Stage-2 grade
    # that is not UNKNOWN. This fails if any family's evidence is dropped.
    for label, (dn, fws) in ALL_FOUR_FAMILIES.items():
        assert fw.platform_of(dn, fws) is not None, label
        assert fw.stage1_supported(dn, fws) is True, label
        assert fw.stage2_grade(dn, fws) != fw.UNKNOWN, label


def test_classic_and_max_are_distinct_platforms():
    # The Classic (Gnd485) and Max platforms are distinct; a fix for one must not be
    # read as covering the other. (HF and WF share the 'max' platform but differ by
    # device name / hardware revision elsewhere.)
    assert fw.platform_of(*CLASSIC_17) == fw.PLATFORM_GND485
    assert fw.platform_of(*MAX_HF_7) != fw.PLATFORM_GND485
    assert fw.platform_of(*MAX_WF_14) != fw.PLATFORM_GND485


# --- qualification() surfaces the two distinct answers ------------------------ #

def test_qualification_recognises_classic_19_2_17_platform():
    # The UI qualification answer must recognise the platform and offer first access
    # for the operator-designated row, so the one-touch entry point is neither hidden
    # nor downgraded to manual steps.
    q = fw.qualification(*CLASSIC_17)
    assert q["platform_recognised"] is True
    assert q["platform"] == fw.PLATFORM_GND485


# --- Operator decision 2026-12-14: Max includes 19.2.14 and 19.2.17 ----------- #

def test_max_19_2_17_is_operator_designated_stage1_and_stage2():
    for dn, fws in (MAX_WF_17, MAX_HF_17):
        assert fw.platform_of(dn, fws) == fw.PLATFORM_MAX
        assert fw.stage2_grade(dn, fws) == fw.OPERATOR_DESIGNATED
        assert fw.stage1_supported(dn, fws) is True
    s1 = fw.STAGE1_EVIDENCE.get((fw.PLATFORM_MAX, (19, 2, 17)))
    assert s1 is not None and s1["grade"] == fw.OPERATOR_DESIGNATED


# --- Operator decision 2026-12-14: remove the fw gate that blocks attempting --- #

def test_any_recognised_platform_is_first_access_attemptable_on_an_unlisted_version():
    # The gate removal, at the firmware layer: a recognised platform (Classic, Max,
    # Pro->max) is first-access ATTEMPTABLE even on a version with no evidence row of
    # its own. stage1_attemptable returns a platform record (not None), which is what
    # lets the orchestrator proceed and settle the outcome live -- no "unproven"
    # acknowledgement modal.
    for dn, fws in (("Ascent_G_Gnd_19_2_88", "Ascent_G_Gnd_19_2_88"),
                    ("Ascent_VRX_max_WF", "Ascent_VRX_Max_77_7_7"),
                    ("Ascent_VRX_Pro", "Ascent_VRX_Pro_18_21_99")):
        assert fw.stage1_supported(dn, fws) is False          # not proven at this version
        assert fw.stage1_attemptable(dn, fws) is not None      # but still attemptable


def test_unrecognised_platform_is_not_attemptable():
    # The floor that stays: an unrecognised device has no platform record, so it is
    # neither supported nor attemptable -- one-touch fails closed on it.
    assert fw.platform_of("Totally_Unknown_Box", "Mystery_1_0_0") is None
    assert fw.stage1_attemptable("Totally_Unknown_Box", "Mystery_1_0_0") is None
