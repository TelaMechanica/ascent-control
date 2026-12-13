"""Offline checks of the display-only receiver model contract."""
from ascent_core.receiver_profiles import hardware_catalog, profile_definitions, receiver_profile_fields, resolve_receiver_profile


def test_catalog_receiver_firmware_pairs():
    for raw_name, firmware, family, variant, revision in (
        ("Ascent_VRX", "Ascent_G_Gnd_19_2_14", "classic", None, "5"),
        ("Ascent_VRX", "Ascent_G_Gnd_19_2_17", "classic", None, "5"),
        ("Ascent_VRX_pro", "Ascent_VRX_Pro_18_21_10", "pro", None, "4"),
        ("Ascent_VRX_max_WF", "Ascent_VRX_Max_19_2_4", "max", "wf", "6"),
        ("Ascent_VRX_Max_WF", "Ascent_VRX_Max_19_2_14", "max", "wf", "6"),
        ("Ascent VRX Max WF", "V19.2.17", "max", "wf", "6"),
        ("ascent-vrx-max-hf", "18.21.7", "max", "hf", "6"),
        ("Ascent_VRX_max_HF", "Ascent_VRX_Max_19_2_14", "max", "hf", "6"),
    ):
        definition_id = f"vrx.{family}.{variant}" if variant else f"vrx.{family}"
        assert resolve_receiver_profile(raw_name, firmware) == {
            "status": "matched", "definition_id": definition_id,
            "definition_revision": revision,
            "family": family, "variant": variant,
            "service_client_key_type": "ecdsa" if family == "classic" else "ed25519",
        }


def test_version_observations_belong_to_a_specific_model():
    for name, version, variant, revision in (
        ("Ascent_VRX_Max", "19.2.14", None, "5"),
        ("Ascent_VRX_Max_WF", "18.21.7", "wf", "6"),
        ("Ascent_VRX_Max_HF", "19.2.4", "hf", "6"),
        ("Ascent_VRX_Max_HF", "Ascent_VRX_Max_0_0_1", "hf", "6"),
    ):
        assert resolve_receiver_profile(name, version) == {
            "status": "unqualified_firmware", "family": "max", "variant": variant,
            "definition_id": f"vrx.max.{variant}" if variant else "vrx.max",
            "definition_revision": revision, "service_client_key_type": "ed25519",
        }


def test_malformed_and_missing_firmware_preserve_only_model_identification():
    for firmware in (None, {}, "", "0.0.1", "file-v19.2.14.img", "fw: 19.2.14",
                     "Ascent_G_Gnd_19_2_14.img", "Other_Model_19_2_14", "１９.２.１４"):
        assert resolve_receiver_profile("Ascent_VRX", firmware) == {
            "status": "unqualified_firmware", "family": "classic", "variant": None,
            "definition_id": "vrx.classic", "definition_revision": "5",
            "service_client_key_type": "ecdsa",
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
    assert all(p.keys() == {"family", "variant", "definition_id", "definition_revision", "service_client_key_type"}
               for p in profile_definitions())

def test_offline_inventory_preserves_model_and_evidence_scope():
    definitions = {d["definition_id"]: d for d in hardware_catalog()}
    assert set(definitions) == {p["definition_id"] for p in profile_definitions()}
    def values(model, kind):
        return {f["value"] for f in definitions[model]["facts"] if f["kind"] == kind}
    assert values("vrx.max.wf", "wifi_module") == {"AIC8800DC"}
    assert values("vrx.max.hf", "wifi_module_family") == {"AIC8800"}
    assert not values("vrx.max.hf", "wifi_module")
    assert values("vrx.max.hf", "uart") == {"UART0", "UART2", "UART6"}
    assert values("vrx.max.wf", "baseband_module") == {"Artosyn AR8030"}
    assert values("vrx.pro", "cpu_core") == {"Arm Cortex-A55"}
    assert values("vrx.pro", "regional_mode_evidence") == {"Restore baseline verified on a tested unit"}
    assert not values("vrx.max", "regional_mode_evidence")
    assert values("vrx.max", "uart") == {"UART2"}
    assert all(d["schema"] == "ascent.receiver-hardware.v1" for d in definitions.values())
    assert all(fact["evidence"] and fact["basis"] for d in definitions.values() for fact in d["facts"])
    definitions["vrx.pro"]["facts"].clear()
    assert next(d["facts"] for d in hardware_catalog() if d["definition_id"] == "vrx.pro")


def test_live_inventory_uses_only_current_model_and_firmware_evidence():
    def fields(name, fw):
        return receiver_profile_fields(resolve_receiver_profile(name, fw), fw)
    classic = fields("Ascent_VRX", "19.2.14")["receiver_hardware"]["facts"]
    assert any(f["kind"] == "soc_family" and f["value"] == "Artosyn AR9311-class"
               and f["basis"] == "firmware_device_tree" for f in classic)
    assert any(f["kind"] == "cpu_core" and f["value"] == "Arm Cortex-A53" for f in classic)
    assert any(f["kind"] == "baseband_stack" and f["value"] == "Artosyn AR8030 family" for f in classic)
    assert not any(f["kind"] in ("soc", "baseband") for f in classic)
    for fw in ("19.2.17", "Ascent_VRX_Max_19_2_17"):
        result = fields("Ascent_VRX_Max_WF", fw)
        facts = result["receiver_hardware"]["facts"]
        assert all(f.get("firmware") == "19.2.17" or f["basis"] in ("host_policy", "family_reference") for f in facts)
        assert any(f["kind"] == "wifi_module" and f["value"] == "AIC8800DC" for f in facts)
        assert result["receiver_profile"]["definition_revision"] == result["receiver_hardware"]["definition_revision"]
    for name, fw in (("Ascent_VRX_Max_WF", "0.0.1"), ("Ascent_VRX_Max_WF", None),
                     ("Ascent_VRX_Max", "19.2.17"), ("future", "19.2.17"),
                     ("Ascent_VRX_Max_WF", "Ascent_VRX_Pro_18_21_10")):
        assert "receiver_hardware" not in fields(name, fw)


def test_selected_storage_facts_stay_with_their_observed_model_and_firmware():
    for name, firmware, expected in (
        ("Ascent_VRX", "19.2.14", {"storage_controller": "QSPI with SPI NOR and SPI NAND slots"}),
        ("Ascent_VRX_Pro", "18.21.10", {"storage": "SPI NAND"}),
        ("Ascent_VRX_Max", "19.2.17", {}),
        ("Ascent_VRX_Max_WF", "19.2.17", {"storage": "256 MiB SPI NAND"}),
        ("Ascent_VRX_Max_WF", "19.2.14", {}),
        ("Ascent_VRX_Max_HF", "19.2.14", {"storage": "NAND", "storage_logical_extent": "255.5 MiB"}),
        ("Ascent_VRX_Max_HF", "18.21.7", {}),
        ("Ascent_VRX_Max_HF", "19.2.17", {}),
    ):
        fields = receiver_profile_fields(resolve_receiver_profile(name, firmware), firmware)
        storage = [fact for fact in fields.get("receiver_hardware", {}).get("facts", [])
                   if fact["kind"].startswith("storage")]
        assert {fact["kind"]: fact["value"] for fact in storage} == expected, (name, firmware)
        assert all(fact["firmware"] == firmware for fact in storage)

def test_max_platform_references_survive_firmware_filtering_without_crossing_radio_boards():
    for variant, versions in (("WF", ("19.2.4", "19.2.14", "19.2.17")), ("HF", ("18.21.7", "19.2.14", "19.2.17"))):
        for firmware in versions:
            profile = resolve_receiver_profile("Ascent_VRX_Max_" + variant, firmware)
            facts = receiver_profile_fields(profile, firmware)["receiver_hardware"]["facts"]
            assert [f["value"] for f in facts if f.get("role") == "rc_input"] == ["UART2"]
            assert [f["value"] for f in facts if f["kind"] == "soc"] == ["Rockchip RK3568"]
            assert [f["value"] for f in facts if f["kind"] == "wifi_driver"] == ["aic8800_fdrv"]
            modules = [f["value"] for f in facts if f["kind"] in ("wifi_module", "wifi_module_family")]
            assert modules == (["AIC8800DC"] if variant == "WF" and firmware == "19.2.17" else ["AIC8800"])
            shared = [f for f in facts if f["basis"] == "family_reference"]
            assert all(f["kind"] in {"soc", "uart", "wifi_driver", "wifi_module_family"} for f in shared)
            assert all("board" not in f and "firmware" not in f for f in shared)


def test_widget_device_names_preserve_each_providers_matching_rules():
    from ascent_core.receiver_profiles import reported_receiver_family

    for name, family in (("Ascent_VRX", "classic"), ("Ascent_VRX_pro", "pro"),
                         ("Ascent_VRX_Max", "max"), ("Ascent_VRX_max_WF", "max"),
                         ("Ascent_VRX_max_HF", "max")):
        assert reported_receiver_family(name) == family
        assert reported_receiver_family(name.upper()) is None
        assert reported_receiver_family(name.upper(), ignore_case=True) == family
    for alias in ("Ascent VRX Max WF", "Ascent-VRX-Max-HF", " Ascent_VRX", "Ascent_VRX_Max "):
        assert resolve_receiver_profile(alias).get("family")
        assert reported_receiver_family(alias) is None
        assert reported_receiver_family(alias, ignore_case=True) is None


def test_max_regional_evidence_is_a_scoped_readback_not_live_state():
    for variant, version in (("WF", "19.2.17"), ("WF", "19.2.14"), ("WF", "19.2.4"),
                             ("HF", "19.2.14"), ("HF", "19.2.17"), ("HF", "18.21.7")):
        profile = resolve_receiver_profile("Ascent_VRX_max_" + variant, version)
        facts = receiver_profile_fields(profile, version)["receiver_hardware"]["facts"]
        rows = [row for row in facts if row["kind"] == "regional_mode_evidence"]
        if (variant, version) == ("WF", "19.2.17"):
            row, = rows
            assert row["board"] == "V2.2-10.0" and row["firmware"] == version
            assert row["evidence"] == "wf-regional-readback"
            assert row["basis"] == "unit_observation"
        else:
            assert not rows
        assert not any(row["kind"] in ("fcc_enabled", "observed_mode") for row in facts)


def test_both_max_targets_match_exact_reports_without_borrowing_hardware():
    for variant in ("WF", "HF"):
        for tag in ("19_2_14", "19_2_17"):
            firmware = "Ascent_VRX_Max_" + tag
            profile = resolve_receiver_profile("Ascent_VRX_max_" + variant, firmware)
            assert profile["status"] == "matched"
            assert profile["definition_id"] == "vrx.max." + variant.lower()
            assert profile["definition_revision"] == "6"
            facts = receiver_profile_fields(profile, firmware)["receiver_hardware"]["facts"]
            if variant == "HF" and tag == "19_2_17":
                assert all(f["basis"] in ("family_reference", "host_policy") for f in facts)
