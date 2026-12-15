"""Packaged receiver model identities for the read-only widget profile field."""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class _Profile:
    family: str
    variant: str | None
    catalog_versions: tuple[str, ...]
    service_client_key_type: str
    revision: str
    regional_read_board: str | None = None

    def descriptor(self):
        definition_id = f"vrx.{self.family}"
        if self.variant:
            definition_id += f".{self.variant}"
        return {
            "definition_id": definition_id,
            "definition_revision": self.revision,
            "service_client_key_type": self.service_client_key_type,
            "family": self.family,
            "variant": self.variant,
        }


# Catalog matching includes the two Classic and Max release targets. Observed
# hardware stays scoped to its own variant and firmware in _HARDWARE.
# This list does not authorize device operations.
_PAIRED_TARGETS = ("19.2.14", "19.2.17")
_REPORTED_MODELS = {
    "Ascent_VRX": _Profile("classic", None, _PAIRED_TARGETS, "ecdsa", revision="5",
        regional_read_board="FPV-Ascent-Gnd-485-V1.1-1.0"),
    "Ascent_VRX_pro": _Profile("pro", None, ("18.21.10",), "ed25519", revision="4",
        regional_read_board="Ascent-VRX-Pro-V3.0-1.0"),
    "Ascent_VRX_Max": _Profile("max", None, (), "ed25519", revision="5"),
    "Ascent_VRX_max_WF": _Profile("max", "wf", ("19.2.4", *_PAIRED_TARGETS), "ed25519", revision="6",
        regional_read_board="Ascent-VRX-Max-V2.2-10.0"),
    "Ascent_VRX_max_HF": _Profile("max", "hf", ("18.21.7", *_PAIRED_TARGETS), "ed25519", revision="6",
        regional_read_board="Ascent-VRX-Max-V2.2-3.0"),
}

_MODELS = {name.lower(): profile for name, profile in _REPORTED_MODELS.items()}


# Normal and clean command-60 identities are paired per observed board.
# A shared SoC does not imply that HF can use a WF board revision.
MAX_WF_NORMAL = ('Ascent_VRX_max_WF', 'Ascent-VRX-Max-V2.2-10.0')
MAX_WF_CLEAN = ('Ascent_VRX_max', 'Ascent-VRX-Max-V2.2-0.0')
MAX_HF_NORMAL = ('Ascent_VRX_max_HF', 'Ascent-VRX-Max-V2.1-3.0')
MAX_HF_CLEAN = ('Ascent_VRX_max', 'Ascent-VRX-Max-V2.1-0.0')


def reported_receiver_family(name, *, ignore_case=False):
    """Match a device report without accepting the display resolver's aliases.

    Picker accepts case variations. NetRunner requires the exact reported name.
    The calling provider still verifies its board, firmware and release pins.
    """
    if not isinstance(name, str) or not name.isascii():
        return None
    model = _MODELS.get(name.lower()) if ignore_case else _REPORTED_MODELS.get(name)
    return model.family if model else None


_FIRMWARE_FAMILIES = {
    "ascent_g_gnd": "classic",
    "ascent_vrx_pro": "pro",
    "ascent_vrx_max": "max",
}
_TAGGED_FIRMWARE = re.compile(r"([a-z_]+)_([0-9]+_[0-9]+_[0-9]+)")
_BARE_FIRMWARE = re.compile(r"v?([0-9]+\.[0-9]+\.[0-9]+)")


def _reported_board(name, hardware):
    model = _REPORTED_MODELS.get(name) if isinstance(name, str) else None
    if model and model.regional_read_board and (
            hardware == model.regional_read_board or (name, hardware) == MAX_HF_NORMAL):
        return model
    return None


def regional_read_family(name, hardware, firmware):
    """Match a reported board for observation only. Never authorize a change."""
    model = _reported_board(name, hardware)
    if not model:
        return None
    if not isinstance(firmware, str) or not firmware.isascii():
        return None
    match = _TAGGED_FIRMWARE.fullmatch(firmware.lower())
    if not match or _FIRMWARE_FAMILIES.get(match[1]) != model.family:
        return None
    if model.family == "max":
        return model.family if firmware.startswith("Ascent_VRX_Max_") else None
    if match[2].replace("_", ".") not in model.catalog_versions:
        return None
    if model.family == "classic" and firmware.startswith(("Ascent_G_Gnd_", "Ascent_G_GND_")):
        return model.family
    if model.family == "pro" and firmware.startswith("Ascent_VRX_Pro_"):
        return model.family
    return None


def profile_definitions():
    """List public model descriptors from this build, independent of selection."""
    return [profile.descriptor() for profile in _MODELS.values()]


def _firmware_identity(raw):
    if not isinstance(raw, str) or not raw.isascii():
        return None, None
    value = raw.strip().lower()
    tagged = _TAGGED_FIRMWARE.fullmatch(value)
    if tagged and tagged.group(1) in _FIRMWARE_FAMILIES:
        prefix, version = tagged.groups()
        return _FIRMWARE_FAMILIES[prefix], version.replace("_", ".")
    bare = _BARE_FIRMWARE.fullmatch(value)
    return None, bare.group(1) if bare else None


def resolve_receiver_profile(raw_name, firmware=None):
    """Resolve observations from one receiver session to a public descriptor."""
    if not isinstance(raw_name, str) or not raw_name.isascii():
        return {"status": "unknown"}
    name = raw_name.strip().lower().replace("-", "_").replace(" ", "_")
    profile = _MODELS.get(name)
    if profile is None:
        return {"status": "unknown"}
    family, version = _firmware_identity(firmware)
    if family is not None and family != profile.family:
        return {"status": "ambiguous"}
    status = "matched" if version in profile.catalog_versions else "unqualified_firmware"
    return {"status": status, **profile.descriptor()}

# A record describes what its source established on the specified sample or image.
# A missing fact has no attested value. Never infer one from a related model.
@dataclass(frozen=True)
class _Evidence:
    reference: str
    basis: str
    firmware: str | None
    board: str | None
    facts: tuple[tuple[str, str, str | None], ...]

    def observations(self):
        for kind, value, role in self.facts:
            fact = dict(kind=kind, value=value, basis=self.basis, evidence=self.reference)
            if self.firmware:
                fact["firmware"] = self.firmware
            if self.board:
                fact["board"] = self.board
            if role:
                fact["role"] = role
            yield fact


# Shared Max platform references are independent of the RF board and firmware.
_MAX_PLATFORM = _Evidence("max-shared-platform", "family_reference", None, None, (
    ("soc", "Rockchip RK3568", None),
    ("uart", "UART2", "rc_input"),
    ("wifi_module_family", "AIC8800", None),
    ("wifi_driver", "aic8800_fdrv", None),
))


_HARDWARE = {
    "vrx.classic": (
        _Evidence("classic-ground-image", "firmware_artifact", "18.21.8", "Gnd485 / CX485", (
            ("soc_family", "Artosyn AR9311-class", None),
            ("baseband_family", "Artosyn AR8030 family", None),
        )),
        _Evidence("classic-19-2-14-device-tree", "firmware_device_tree", "19.2.14", "Proxima Development Board", (
            ("soc_family", "Artosyn AR9311-class", None),
            ("cpu_core", "Arm Cortex-A53", None),
            ("cpu_nodes", "2", None),
            ("storage_controller", "QSPI with SPI NOR and SPI NAND slots", None),
        )),
        _Evidence("classic-19-2-14-baseband-stack", "firmware_artifact", "19.2.14", "Gnd485 / CX485", (
            ("baseband_stack", "Artosyn AR8030 family", None),
        )),
        _Evidence("classic-board-photos", "board_photograph", None, "CX485 industrial ground", (
            ("board_marking", "CX485_SOC_V1.1_2025-07-17", "mainboard"),
            ("board_marking", "CX4856_RF_BOARD_V2.2", "rf_daughterboard"),
            ("memory_marking", "GigaDevice GDQ2BFAA", None),
        )),
        _Evidence("wifi-study-classic", "unit_observation", "19.2.14", "FPV-Ascent-Gnd-485-V1.1-1.0", (
            ("platform", "Artosyn Gnd485", None),
            ("cpu_architecture", "AArch64", None),
            ("kernel", "Linux 4.9.38", None),
            ("wifi_driver", "rtl8188fu", None),
        )),
        _Evidence("wifi-study-classic", "operator_identification", "19.2.14", "FPV-Ascent-Gnd-485-V1.1-1.0", (
            ("wifi_chipset", "RTL8188FTV", None),
        )),
        _Evidence("classic-baseband-artifact", "firmware_artifact", None, None, (
            ("baseband_family", "Artosyn AR8030 family", None),
        )),
        _Evidence("classic-19-2-17-enrollment", "archived_qualification", "19.2.17", None, (
            ("service_credential_class", "ECDSA P-256", "enrolled_service_operations"),
        )),
        _Evidence("classic-enrollment-review", "documented_compatibility", "19.2.14", None, (
            ("service_credential_class", "ECDSA P-256", "enrolled_service_operations"),
        )),
        _Evidence("classic-rc-observation", "unit_observation", "19.2.14", None, (
            ("uart", "UART4", "rc_input"),
        )),
    ),
    "vrx.pro": (
        _Evidence("pro-board-survey", "unit_observation", "18.21.10", None, (
            ("soc", "Rockchip RK3568", None),
            ("baseband", "Artosyn AR8030", None),
            ("storage", "SPI NAND", None),
            ("uart", "UART0", "rc_input"),
        )),
        _Evidence("pro-stock-device-tree", "firmware_device_tree", "18.21.10", "pro-rk3568", (
            ("cpu_core", "Arm Cortex-A55", None),
            ("cpu_nodes", "4", None),
        )),
        _Evidence("pro-regional-review", "archived_qualification", "18.21.10", None, (
            ("regional_mode_evidence", "Restore baseline verified on a tested unit", "regional_settings"),
        )),
        _Evidence("pro-enrollment-review", "unit_observation", "18.21.10", None, (
            ("service_credential_class", "Ed25519", "enrolled_service_operations"),
        )),
        _Evidence("wifi-study-pro", "stock_module", "18.21.10", "Ascent-VRX-Pro-V3.0-1.0", (
            ("wifi_driver", "RTL8189FU", None),
        )),
    ),
    "vrx.max": (),
    "vrx.max.wf": (
        _Evidence("wf-board-observation", "unit_observation", "19.2.14", "V2.2-10.0", (
            ("soc", "Rockchip RK3568", None),
            ("uart", "UART0", "front_panel"),
        )),
        _Evidence("wf-rc-observation", "unit_observation", None, "RF board 160", (
            ("uart", "UART2", "rc_input"),
        )),
        _Evidence("wf-boot-hardware", "unit_observation", "19.2.17", "V2.2-10.0", (
            ("soc", "Rockchip RK3568", None),
            ("baseband_module", "Artosyn AR8030", None),
            ("cpu_core", "Arm Cortex-A55", None),
            ("cpu_online", "4", None),
            ("network_phy", "Realtek RTL8211F", "ethernet"),
            ("storage", "256 MiB SPI NAND", None),
        )),
        _Evidence("wf-regional-readback", "unit_observation", "19.2.17", "V2.2-10.0", (
            ("regional_mode_evidence", "FCC flag and expanded table status read twice on a tested unit", "regional_settings"),
        )),
        _Evidence("wf-radio-enumeration", "unit_observation", "19.2.17", "V2.2-10.0", (
            ("wifi_module", "AIC8800DC", None),
            ("wifi_driver", "aic8800_fdrv", None),
        )),
    ),
    "vrx.max.hf": (
        _Evidence("hf-board-matrix", "unit_observation", "18.21.7", "V2.2-3.0", (
            ("soc", "Rockchip RK3568", None),
        )),
        _Evidence("hf-device-tree", "firmware_device_tree", "19.2.14", "V2.2-3.0", (
            ("cpu_core", "Arm Cortex-A55", None),
            ("cpu_nodes", "4", None),
            ("uart", "UART6", "diagnostic_console"),
        )),
        _Evidence("hf-interface-survey", "unit_observation", None, None, (
            ("uart", "UART0", None),
            ("uart", "UART2", "telemetry"),
        )),
        _Evidence("hf-board-readback", "unit_observation", "19.2.14", "V2.2-3.0", (
            ("rf_board_code", "48", None),
            ("board_label", "FPV_SKY_RF_420_6500", "rf_board"),
        )),
        _Evidence("hf-storage-readback", "unit_observation", "19.2.14", "V2.2-3.0", (
            ("storage", "NAND", None),
            ("storage_logical_extent", "255.5 MiB", None),
        )),
        _Evidence("hf-radio-observation", "loaded_driver", "19.2.14", None, (
            ("wifi_driver", "aic8800_fdrv", None),
        )),
        _Evidence("hf-image-comparison", "firmware_artifact", "19.2.14", None, (
            ("baseband_stack", "Artosyn AR8030 family", None),
        )),
        _Evidence("wifi-study-hf", "documented_platform", "19.2.14", None, (
            ("soc", "Rockchip RK3568", None),
        )),
        _Evidence("wifi-study-hf", "stock_module", "19.2.14", None, (
            ("wifi_module_family", "AIC8800", None),
        )),
    ),
}


# This is the prerequisite of the named host operation on every model. Other
# operations (including first-time setup) have their own requirements.
_MANAGED_STATUS_POLICY = _Evidence("service-session-policy", "host_policy", None, None, (
    ("service_mode_prerequisite", "enrolled_credential", "managed_widget_status"),
))


def _inventory(profile, records):
    facts = [fact for record in records for fact in record.observations()]
    if profile["family"] == "max":
        # Prefer the scoped observation for each role, including a more
        # specific module when the selected image identifies one.
        covered = {(fact["kind"], fact.get("role")) for fact in facts}
        if ("wifi_module", None) in covered:
            covered.add(("wifi_module_family", None))
        for fact in _MAX_PLATFORM.observations():
            if (fact["kind"], fact.get("role")) not in covered:
                facts.append(fact)
    facts.extend(_MANAGED_STATUS_POLICY.observations())
    return {
        "schema": "ascent.receiver-hardware.v1",
        "definition_id": profile["definition_id"],
        "definition_revision": profile["definition_revision"],
        "facts": facts,
    }


def hardware_catalog():
    """Offline reference for every definition and documented firmware observation."""
    return [_inventory(profile, _HARDWARE[profile["definition_id"]])
            for profile in profile_definitions()]


def receiver_profile_fields(profile, firmware):
    """Combine scoped firmware observations and documented platform references."""
    fields = {"receiver_profile": profile}
    if profile.get("status") != "matched":
        return fields
    _, version = _firmware_identity(firmware)
    records = _HARDWARE[profile["definition_id"]]
    fields["receiver_hardware"] = _inventory(profile, (row for row in records if row.firmware == version))
    return fields


def max_calendar_supported(name, hardware, firmware):
    """The two production Max families share the external calendar worker."""
    # The external calendar worker and boot hook verify the 19.2.17 vendor
    # binary. Other revisions retain the shared system and PMIC clock path.
    model = _reported_board(name, hardware)
    return bool(model and model.family == "max" and firmware == "Ascent_VRX_Max_19_2_17")


def widget_dependency_plan(name, hardware, firmware):
    """Resolve only exact receiver reports. A display alias cannot select payloads."""
    model = _reported_board(name, hardware)
    if not model:
        return None
    family, version = _firmware_identity(firmware)
    if family not in (None, model.family) or version not in model.catalog_versions:
        return None
    definition = model.descriptor()['definition_id']
    plan = {'definition_id': definition, 'pack': None,
            'mapster_maps': 'check_dataset_capacity'}
    if definition == 'vrx.classic':
        plan['netrunner_wifi'] = 'mounted_sd_with_verified_assets'
    elif definition in ('vrx.max.wf', 'vrx.max.hf') and version in _PAIRED_TARGETS:
        plan['pack'] = 'max-uart2-v1'
        # Directly matched the stock startup digest on WF V2.2 and HF V2.1.
        if version == '19.2.17' and (name, hardware) in (MAX_WF_NORMAL, MAX_HF_NORMAL):
            plan['vendor_init_sha256'] = '95ebb06fb5cd5a3998d1deec002b1d003230ed052d4042380029ba9c97cf070b'
    return plan
