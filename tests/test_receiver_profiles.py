"""Offline checks of the display-only receiver model contract."""
from ascent_core.receiver_profiles import profile_definitions, resolve_receiver_profile


def test_observed_receiver_firmware_pairs():
    for raw_name, firmware, family, variant in (
        ("Ascent_VRX", "Ascent_G_Gnd_19_2_14", "classic", None),
        ("Ascent_VRX_pro", "Ascent_VRX_Pro_18_21_10", "pro", None),
        ("Ascent_VRX_max_WF", "Ascent_VRX_Max_19_2_4", "max", "wf"),
        ("Ascent_VRX_Max_WF", "Ascent_VRX_Max_19_2_14", "max", "wf"),
        ("Ascent VRX Max WF", "V19.2.17", "max", "wf"),
        ("ascent-vrx-max-hf", "18.21.7", "max", "hf"),
        ("Ascent_VRX_max_HF", "Ascent_VRX_Max_19_2_14", "max", "hf"),
    ):
        definition_id = f"vrx.{family}.{variant}" if variant else f"vrx.{family}"
        assert resolve_receiver_profile(raw_name, firmware) == {
            "status": "matched", "definition_id": definition_id, "definition_revision": "1",
            "family": family, "variant": variant,
        }


def test_version_observations_belong_to_a_specific_model():
    for name, version, variant in (
        ("Ascent_VRX_Max", "19.2.14", None),
        ("Ascent_VRX_Max_WF", "18.21.7", "wf"),
        ("Ascent_VRX_Max_HF", "19.2.17", "hf"),
        ("Ascent_VRX_Max_HF", "Ascent_VRX_Max_0_0_1", "hf"),
    ):
        assert resolve_receiver_profile(name, version) == {
            "status": "unqualified_firmware", "family": "max", "variant": variant,
            "definition_id": f"vrx.max.{variant}" if variant else "vrx.max",
            "definition_revision": "1",
        }


def test_malformed_and_missing_firmware_preserve_only_model_identification():
    for firmware in (None, {}, "", "0.0.1", "file-v19.2.14.img", "fw: 19.2.14",
                     "Ascent_G_Gnd_19_2_14.img", "Other_Model_19_2_14", "１９.２.１４"):
        assert resolve_receiver_profile("Ascent_VRX", firmware) == {
            "status": "unqualified_firmware", "family": "classic", "variant": None,
            "definition_id": "vrx.classic", "definition_revision": "1",
        }


def test_conflicting_family_specific_identifiers_discard_profile():
    for name, firmware in (
        ("Ascent_VRX", "Ascent_VRX_Pro_18_21_10"),
        ("Ascent_VRX_Pro", "Ascent_VRX_Max_0_0_1"),
        ("Ascent_VRX_Max", "Ascent_G_Gnd_19_2_14"),
        ("Ascent_VRX_Max_HF", "Ascent_VRX_Pro_18_21_10"),
    ):
        assert resolve_receiver_profile(name, firmware) == {"status": "ambiguous"}


def test_complete_model_identifier_required_even_for_recognized_firmware():
    for name in (None, {}, "", "Pro", "Max", "GT_VRX_Pro", "Ascent_VRX_Max_RF",
                 "Ascent_VRX/Max/HF", "Ascent_VRX_Max_WF_backup", "Ａscent_VRX"):
        assert resolve_receiver_profile(name, "Ascent_VRX_Pro_18_21_10") == {"status": "unknown"}


def test_catalog_descriptors_are_detached_and_match_the_resolver():
    names = ("Ascent_VRX", "Ascent_VRX_Pro", "Ascent_VRX_Max", "Ascent_VRX_Max_WF",
             "Ascent_VRX_Max_HF")
    catalog = profile_definitions()
    resolved = [resolve_receiver_profile(name) for name in names]
    for result in resolved:
        assert result.pop("status") == "unqualified_firmware"
    assert {p["definition_id"]: p for p in catalog} == {p["definition_id"]: p for p in resolved}
    assert len(catalog) == len({p["definition_id"] for p in catalog}) == len(names)
    catalog[0].clear()
    assert all(p.keys() == {"family", "variant", "definition_id", "definition_revision"}
               for p in profile_definitions())
