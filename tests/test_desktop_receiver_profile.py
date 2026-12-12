"""Shared AC and AC+ device-capabilities response, using synthetic session observations."""
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))
import dev_harness as host


@pytest.mark.parametrize("service_mode", [False, True], ids=["AC", "AC-plus"])
def test_desktop_profile_uses_the_selected_receiver(monkeypatch, service_mode):
    session = SimpleNamespace(device=None)
    monkeypatch.setattr(host, "SESSION", session)
    monkeypatch.setattr(host, "SERVICE_MODE_AVAILABLE", service_mode)
    monkeypatch.setattr(host, "discovery_summary", lambda: {"reported": True, "candidates": 1, "identified": 1})
    assert "receiver_profile" not in host.device_capabilities()

    identity = {"device_name": "Ascent_VRX_max_WF", "firmware": "19.2.14"}
    session.device = SimpleNamespace(identity=identity, network_target=None)
    selected = host.device_capabilities()
    assert selected["receiver_profile"]["definition_id"] == "vrx.max.wf"
    assert selected["receiver_profile"]["status"] == "matched"
    identity["firmware"] = "Ascent_VRX_Pro_18_21_10"
    conflict = host.device_capabilities()
    assert conflict["receiver_profile"] == {"status": "ambiguous"}
    assert conflict["pages"] == selected["pages"]

    session.device.network_target = {"kind": "max"}
    assert "receiver_profile" not in host.device_capabilities()
    session.device = None
    assert "receiver_profile" not in host.device_capabilities()


def test_desktop_withdraws_profile_when_selection_changes_during_observation(monkeypatch):
    old = SimpleNamespace(identity={"device_name": "Ascent_VRX", "firmware": "19.2.14"}, network_target=None)
    current = SimpleNamespace(device=old)
    monkeypatch.setattr(host, "SESSION", current)

    def swap_receiver():
        current.device = SimpleNamespace(identity={"device_name": "Ascent_VRX_Pro"}, network_target=None)
        return {"reported": True, "candidates": 1, "identified": 1}

    monkeypatch.setattr(host, "discovery_summary", swap_receiver)
    assert "receiver_profile" not in host.device_capabilities()
