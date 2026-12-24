"""Only the allowlisted donor report may leave the local planning workflow."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runtime"))
import caddx_firmware_variant as variant
import firmware_builder as builder
import dev_harness as host


@pytest.mark.parametrize("target", ["z40", "z8", "hub", "sky", "hdpro"])
def test_private_metadata_excluded(monkeypatch, target):
    private = "PRIVATE_FIXTURE"
    monkeypatch.setattr(variant, "analyse", lambda path: {
        "file": private, "sha256": "a" * 64, "application_sha256": "b" * 64,
        "updater_sha256": private, "container": {"header_version": "18.21.7"},
        "app_version": {"APP_VERSION": "18.21.7\n" + private},
        "verdict": {"product": "normal", "note": private}, "sensors": {},
    })
    monkeypatch.setattr(variant, "packer_capability", lambda path: {
        "can_regenerate_filesystem": True, "donor_round_trips_byte_identical": True,
        "round_trip_error": private,
    })
    plan = variant.plan_variant_build(private, target)
    report = plan["compatibility_report"]
    assert not plan["buildable"] and report["preflight"] == "BLOCKED"
    assert "DONOR_HASH_MISMATCH" in report["failed_checks"]
    assert report["header_version"] == "18.21.7" and report["firmware_version"] is None
    assert report["application_sha256"] == "b" * 64 and report["updater_sha256"] is None
    assert private not in json.dumps(report)


def test_damaged_asw_preserves_identity_without_scanning_folder(tmp_path, monkeypatch):
    image = tmp_path / "private-name.img"
    data = struct.pack("<4s4xIII", b"ASW\0", 18, 21, 7).ljust(128, b"\0")
    image.write_bytes(data)
    monkeypatch.setattr(host, "_variant_stage1_slots", lambda *a: pytest.fail("unexpected scan"))
    plan = host.firmware_variant_plan({"path": str(image), "target": "z40"})
    report = plan["compatibility_report"]
    assert report["donor_sha256"] == hashlib.sha256(data).hexdigest()
    assert report["header_version"] == "18.21.7"
    assert report["failed_checks"] == ["COMPONENT_OUT_OF_RANGE"]
    assert not plan["buildable"] and report["preflight"] == "ANALYSIS_FAILED"
    assert "private-name" not in json.dumps(report)
    image.write_bytes(b"unrelated private file")
    with pytest.raises(variant.FirmwareVariantError):
        host.firmware_variant_plan({"path": str(image), "target": "z40"})


def test_exact_donor_distinct_from_host_support(monkeypatch):
    monkeypatch.setattr(variant, "analyse", lambda path: {
        "file": path, "sha256": builder.SKY_DONOR_SHA256, "app_version": {"APP_VERSION": "19.2.14"},
        "verdict": {"product": "normal"}, "sensors": {},
    })
    monkeypatch.setattr(variant, "packer_capability", lambda path: {
        "can_regenerate_filesystem": True, "donor_round_trips_byte_identical": True})
    monkeypatch.setattr(host, "_variant_stage1_slots", lambda *a: {
        "complete": False, "mode": "support_unavailable", "message": "PRIVATE_FIXTURE"})
    report = host.firmware_variant_plan({"target": "hub", "path": "PRIVATE_FIXTURE"})["compatibility_report"]
    assert report["preflight"] == "INPUTS_REQUIRED"
    assert report["stock_19_2_14_match"] and not report["source_inputs_complete"]
    assert report["failed_checks"] == ["CAMERA_SUPPORT_UNAVAILABLE"]
    assert "PRIVATE_FIXTURE" not in json.dumps(report)


def test_report_control():
    subprocess.run(["node", "tests/donor_report.cjs"], cwd=ROOT, check=True)
