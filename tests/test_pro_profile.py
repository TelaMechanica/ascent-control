import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from ascent_core import pro_profile as P


def test_is_pro_exact_only():
    assert P.is_pro('Ascent_VRX_pro', 'Ascent_VRX_Pro_18_21_10')
    assert not P.is_pro('Ascent_VRX_max_wf', 'Ascent_VRX_Max_19_2_17')
    assert not P.is_pro('Ascent_VRX', 'FPV-Ascent-Gnd-485-V1.1-1.0')   # Classic
    assert not P.is_pro('Ascent_VRX_pro', 'Ascent_VRX_Pro_18_21_9')    # wrong fw fails closed


def test_glassesui_gate():
    assert P.glassesui_gate_ok(P.PRO_PROFILE['glassesui_sha256'])
    assert not P.glassesui_gate_ok('0' * 64)


def test_classify_absent_installed_legacy():
    exp = P.PRO_PICKER_BINARIES
    assert P.classify_inventory({'binary_shas': {}}, exp) == 'absent'
    assert P.classify_inventory({'binary_shas': dict(exp)}, exp) == 'installed'
    legacy = {k: '0' * 64 for k in exp}
    assert P.classify_inventory({'binary_shas': legacy}, exp) == 'legacy'


def test_classify_rejects_bad_probe():
    import pytest
    with pytest.raises(ValueError):
        P.classify_inventory(None, P.PRO_PICKER_BINARIES)
