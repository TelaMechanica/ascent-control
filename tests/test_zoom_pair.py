"""Explicit zoom and base roles. Synthetic planner and stage inputs only."""
from pathlib import Path
import json
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runtime"))
import caddx_firmware_variant as variant
import dev_harness as host
import firmware_builder as builder


@pytest.fixture
def images(monkeypatch):
    def image(product, sha, version):
        return dict(file="PRIVATE_FIXTURE", verdict={"product": product}, sha256=sha,
                    application_sha256="c" * 64, sensors={}, app_version={"APP_VERSION": version})
    rows = {"zoom": image("z40", "a"*64, "19.2.13"),
            "base": image("normal", builder.SKY_DONOR_SHA256, "19.2.14"),
            "other": image("normal", "b"*64, "18.21.7")}
    monkeypatch.setattr(host, "APP_EDITION", host.EDITION_ACPLUS)
    monkeypatch.setattr(variant, "analyse", lambda path: rows[path])
    monkeypatch.setattr(variant, "analyse_with_application",
                        lambda path: (rows[path], b"\x7fELF" + path.encode()))
    monkeypatch.setattr(variant, "packer_capability", lambda path: {"can_regenerate_filesystem": True})
    monkeypatch.setattr(builder, "discover_images", lambda *a: pytest.fail("unexpected discovery"))
    monkeypatch.setattr(builder, "inspect_camera_support", lambda *a: {
        "pack_dir": "pack", "source_versions": {"hub": {}}, "pack_id": "fixture"})
    return rows


def plan(base="base", zoom="zoom", target="z40"):
    return host.firmware_variant_plan({"path": base, "zoom": zoom, "target": target})


@pytest.mark.parametrize("target", ["z8", "z40"])
def test_pair_reports_both_roles(images, target):
    images["zoom"]["verdict"]["product"] = target
    result = plan(target=target)
    assert result["outcome"] == "EXPERIMENTAL" and result["buildable"]
    report = result["compatibility_report"]
    assert report["zoom"]["donor_sha256"] == "a"*64
    assert report["zoom"]["firmware_version"] == "19.2.13"
    assert report["donor_sha256"] == builder.SKY_DONOR_SHA256
    assert "PRIVATE_FIXTURE" not in json.dumps(report)
    assert not report["cautions"]
    trial = plan("other", target=target)
    assert trial["stage1"]["trial"] and not trial["buildable"]


@pytest.mark.parametrize("base,zoom,reason", [
    ("zoom","base","ZOOM_ROLE_MISMATCH"), ("base","base","SAME_IMAGE"),
    ("other","base","ZOOM_ROLE_MISMATCH")])
def test_no_role_guessing(images, base, zoom, reason):
    result = plan(base, zoom)
    assert reason in result["compatibility_report"]["failed_checks"]
    assert not result["stage1"]["trial"] and not result["buildable"]


def test_missing_or_wrong_edition(images, monkeypatch):
    assert plan(zoom="")["error"] == "ZOOM_REQUIRED"
    monkeypatch.setattr(builder, "inspect_camera_support", lambda *a: None)
    assert not plan("other")["stage1"]["complete"]
    monkeypatch.setattr(host, "APP_EDITION", "ac")
    assert plan()["error"] == "CAPABILITY_UNAVAILABLE"


@pytest.mark.parametrize("changed", ["other", "zoom"])
def test_changed_pair_rejected_before_staging(images, changed):
    sources = dict(zoom="zoom", zoom_sha256="a"*64, base_sha256="b"*64)
    images[changed]["sha256"] = "d"*64
    with pytest.raises(builder.BuilderError, match="changed"):
        builder._pair_applications("z40", "other", sources)


@pytest.mark.parametrize("failure", ["target", "zoom", "unverified", None])
def test_trial_uses_selected_applications_and_cannot_pack(images, monkeypatch, tmp_path, failure):
    def support(pack, target, root, *, external_zoom):
        assert external_zoom
        hub = Path(root) / "hub/usrdata/fpv"
        hub.mkdir(parents=True)
        (hub / "ar_ldyhs_sky").write_bytes(b"hub")
        return {"hub": hub}

    def run(argv, **kwargs):
        if any(x.endswith("z40_build.py") for x in argv):
            for option, role in [("--z40","zoom"),("--n19","other")]:
                assert Path(argv[argv.index(option)+1]).read_bytes() == b"\x7fELF"+role.encode()
            if failure in ("target", "zoom"):
                return subprocess.CompletedProcess(argv, 1, "", "patch site changed" if failure=="target"
                                                   else "dedicated Z40 register-program extent changed")
            Path(argv[argv.index("--out")+1]).write_bytes(b"candidate")
        else:
            assert any(x.endswith("verify_z40_app.py") for x in argv)
        return subprocess.CompletedProcess(argv, 0, "" if failure=="unverified" else "RESULT: PASS", "")

    monkeypatch.setattr(builder.camera_support, "materialize_target", support)
    result = builder.run_variant_build("z40", donor="other", work_dir=str(tmp_path),
        sources=dict(zoom="zoom", zoom_sha256="a"*64, base_sha256="b"*64),
        builder_dir=str(ROOT/"firmware/mode_a"), out_name=builder.output_name("z40","18.21.7"),
        runner=run, mkfs="unused")
    assert result["ok"] == (failure is None)
    if failure:
        assert result["compatibility_failure"] == {"zoom":"ZOOM_LAYOUT", "target":"TARGET_LAYOUT",
                                                   "unverified":"APPLICATION_CHECKS"}[failure]
    assert result["application_only"] and result["image"] is None and not list(tmp_path.glob("*.img"))


def test_pair_ui():
    subprocess.run(["node", "tests/zoom_pair.cjs"], check=True, cwd=ROOT)
