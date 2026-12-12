"""Shared AC and AC+ device-capabilities response, using synthetic session observations."""
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))
import dev_harness as host
from device_session import DeviceSession


MAX_WF = {"device_name": "Ascent_VRX_max_WF", "firmware": "19.2.14", "serial_number": "fixture-A"}
PRO = {"device_name": "Ascent_VRX_Pro", "firmware": "18.21.10", "serial_number": "fixture-B"}
DISCOVERY = {"reported": True, "candidates": 1, "identified": 1}


@pytest.fixture(params=[False, True], ids=["AC", "AC-plus"])
def session(monkeypatch, request):
    inventory = SimpleNamespace(peek=lambda: SimpleNamespace(inventory={}))
    selected = DeviceSession(mirror={}, inventory=inventory, policy={})
    monkeypatch.setattr(host, "SESSION", selected)
    monkeypatch.setattr(host, "SERVICE_MODE_AVAILABLE", request.param)
    monkeypatch.setattr(host, "discovery_summary", lambda: DISCOVERY)
    return selected


def test_desktop_profile_uses_the_selected_receiver(session):
    assert "receiver_profile" not in host.device_capabilities()

    session.connect(candidate={"id": "fixture"}, identity=MAX_WF)
    selected = host.device_capabilities()
    assert selected["receiver_profile"]["definition_id"] == "vrx.max.wf"
    assert selected["picker_page_source"] == "receiver"
    assert selected["receiver_profile"]["status"] == "matched"
    assert selected["receiver_hardware"]["definition_id"] == "vrx.max.wf"

    session.set_identity({**MAX_WF, "firmware": "Ascent_VRX_Pro_18_21_10"})
    conflict = host.device_capabilities()
    assert conflict["receiver_profile"] == {"status": "ambiguous"}
    assert "picker_page_source" not in conflict
    assert "receiver_hardware" not in conflict
    assert conflict["pages"] == selected["pages"]

    session.set_identity(PRO)
    assert host.device_capabilities()["picker_page_source"] == "local_preview"

    session.connect(candidate={"id": "ethernet", "network_target": {"kind": "max"}}, identity={})
    assert "receiver_profile" not in host.device_capabilities()
    session.clear()
    assert "receiver_profile" not in host.device_capabilities()


@pytest.mark.parametrize("transition", ["refresh", "round-trip", "disconnect", "replace", "unchanged"])
def test_profile_is_bound_to_one_selection_generation(session, monkeypatch, transition):
    original = session.connect(candidate={"id": "fixture"}, identity=MAX_WF)
    generation = session.generation

    def refresh_during_observation():
        if transition == "refresh":
            session.set_identity(PRO)
        elif transition == "round-trip":
            session.set_identity(PRO)
            session.set_identity(MAX_WF)
        elif transition == "disconnect":
            session.clear()
        elif transition == "replace":
            session.connect(candidate={"id": "other"}, identity=PRO)
        else:
            session.set_identity(dict(MAX_WF))
        return DISCOVERY

    monkeypatch.setattr(host, "discovery_summary", refresh_during_observation)
    response = host.device_capabilities()
    if transition == "unchanged":
        assert session.generation == generation
        assert response["receiver_profile"]["definition_id"] == "vrx.max.wf"
        assert response["receiver_hardware"]["definition_id"] == "vrx.max.wf"
        return
    if transition in ("refresh", "round-trip"):
        assert session.device is original
    assert session.generation > generation
    assert "receiver_profile" not in response
    assert "picker_page_source" not in response
    assert "receiver_hardware" not in response


def test_identity_refresh_while_resolving_profile(session, monkeypatch):
    session.connect(candidate={"id": "fixture"}, identity=MAX_WF)
    resolve = host.resolve_receiver_profile

    def refresh_before_returning_profile(raw, firmware):
        profile = resolve(raw, firmware)
        session.set_identity(PRO)
        return profile

    monkeypatch.setattr(host, "resolve_receiver_profile", refresh_before_returning_profile)
    assert "receiver_profile" not in host.device_capabilities()


@pytest.mark.parametrize("name,firmware,driver", [
    ("Ascent_VRX_Pro", "Ascent_VRX_Pro_18_21_10", "RTL8189FU"),
    ("Ascent VRX Max WF", "Ascent_VRX_Max_19_2_4", "AIC8800"),
    ("Ascent_VRX_Max_WF", "V19.2.14", "AIC8800"),
    ("ascent-vrx-max-hf", "19.2.14", "AIC8800"),
    ("Ascent_VRX_Max_WF", "19.2.17", None),
    ("Ascent_VRX_Max_HF", "19.2.4", None),
    ("Ascent_VRX_Max", "19.2.14", None),
    ("Ascent_VRX", "19.2.14", None),
    ("Ascent_VRX_Max_WF_backup", "19.2.14", None),
    ("Ascent_VRX_Max_WF", "Ascent_G_Gnd_19_2_14", None),
    ("Ascent_VRX_Pro", "Ascent_VRX_Pro_18_21_10.img", None),
    ("Ascent_Gnd485", "19.2.4", None),
])
def test_video_reference_for_selected_receiver(session, name, firmware, driver):
    session.connect(candidate={"id": "fixture"}, identity={"device_name": name, "firmware": firmware})
    metadata = host.vendor_rf_metadata()
    video = metadata["video"]
    assert video["wifi_driver"] == driver
    if driver:
        assert video["scope"] == "static_reference_firmware"
        assert video["rtsp_stack"] == "SmolRTSP"
        assert video["uvc_code_present"] is True
    else:
        assert video["scope"] == "unqualified_reference"
        assert video["rtsp_stack"] is None
        assert video["uvc_code_present"] is None
    for key in ("current_board_subtype", "rtsp_listening", "uvc_enabled", "uvc_streaming"):
        assert video[key] is None
    assert video["uvc_rtsp_concurrency"] == "hardware_unverified"
    if name == "Ascent_Gnd485":
        assert metadata["profile"]["name"] == "Gnd48519.2.4 reference layout"
