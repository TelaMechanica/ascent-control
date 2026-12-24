"""Issue 70. Synthetic donor metadata and host checks only."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))
import caddx_firmware_variant as variant
import firmware_builder as builder


@pytest.mark.parametrize("version,digest,product,outcome", [
    ("18.21.7", "a" * 64, "normal", "BLOCKED"),
    ("19.2.14", "b" * 64, "normal", "BLOCKED"),
    ("19.2.14", builder.SKY_DONOR_SHA256, "normal", "BUILDABLE"),
    ("17.5.8", "c" * 64, "z40", "ALREADY_THIS_PRODUCT"),
])
def test_z40_plan(monkeypatch, version, digest, product, outcome):
    donor = "Ascent_G_Sky_19_2_14.img"
    monkeypatch.setattr(variant, "analyse", lambda path: {
        "file": path, "sha256": digest, "verdict": {"product": product},
        "app_version": {"APP_VERSION": version}, "sensors": {},
    })
    monkeypatch.setattr(variant, "packer_capability", lambda path: {
        "can_regenerate_filesystem": True, "donor_round_trips_byte_identical": True,
    })
    plan = variant.plan_variant_build(donor, "z40")
    assert plan["outcome"] == outcome
    assert plan["buildable"] == (outcome == "BUILDABLE")
    if outcome == "BLOCKED":
        blocker, = plan["blockers"]
        assert blocker["id"] == "DONOR_HASH_MISMATCH"
        assert version in blocker["what"] and "19.2.14" in blocker["what"]
    else:
        assert not plan["blockers"]


def test_z40_build_rechecks_bytes_before_running(tmp_path):
    donor = tmp_path / "Ascent_G_Sky_19_2_14.img"
    donor.write_bytes(b"replacement")
    with pytest.raises(builder.BuilderError) as error:
        builder.run_variant_build(
            "z40", donor=str(donor), sources={"hub": "hub", "z40": "z40"},
            work_dir=str(tmp_path / "work"), builder_dir=str(tmp_path), mkfs="mkfs",
            out_name="Ascent_G_Sky_19_2_14_z40_1.img",
            runner=lambda *a, **kw: pytest.fail("unexpected build step"))
    assert error.value.code == "DONOR_HASH_MISMATCH"
    assert not (tmp_path / "work").exists()
