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


@pytest.mark.parametrize("target", ["z8", "z40", "hub"])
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
    assert trial["buildable"] and trial["stage1"]["complete"] and not trial["compatibility_report"]["failed_checks"]
    assert "DONOR_HASH_MISMATCH" not in trial["compatibility_report"]["failed_checks"]


@pytest.mark.parametrize("base,zoom,reason", [
    ("zoom","base","ZOOM_ROLE_MISMATCH"), ("base","base","SAME_IMAGE"),
    ("other","base","ZOOM_ROLE_MISMATCH")])
def test_no_role_guessing(images, base, zoom, reason):
    result = plan(base, zoom)
    assert reason in result["compatibility_report"]["failed_checks"]
    assert not result["stage1"]["complete"] and not result["buildable"]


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
def test_pair_uses_selected_applications_and_requires_stock_rebuild(images, monkeypatch, tmp_path, failure):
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
        elif any(x.endswith("mode_a_build.py") for x in argv):
            assert failure is None and "--gate2" not in argv
            return subprocess.CompletedProcess(argv, 1, "", "failed stock reconstruction")
        else:
            assert any(x.endswith("verify_z40_app.py") for x in argv)
        return subprocess.CompletedProcess(argv, 0, "" if failure=="unverified" else "RESULT: PASS", "")

    monkeypatch.setattr(builder.camera_support, "materialize_target", support)
    result = builder.run_variant_build("z40", donor="other", work_dir=str(tmp_path),
        sources=dict(zoom="zoom", zoom_sha256="a"*64, base_sha256="b"*64),
        builder_dir=str(ROOT/"firmware/mode_a"), out_name=builder.output_name("z40","18.21.7"),
        runner=run, mkfs="unused")
    assert not result["ok"]
    if failure is None:
        assert result["failed_stage"] == "gate1"
    if failure:
        assert result["compatibility_failure"] == {"zoom":"ZOOM_LAYOUT", "target":"TARGET_LAYOUT",
                                                   "unverified":"APPLICATION_CHECKS"}[failure]
    assert result["image"] is None and not list(tmp_path.glob("*.img"))


def test_pair_ui():
    subprocess.run(["node", "tests/zoom_pair.cjs"], check=True, cwd=ROOT)


@pytest.mark.parametrize("product", ["hub", "z8", "z40"])
@pytest.mark.parametrize("tamper", [None, "wrong_target", "changed_manifest", "changed_image", "missing_manifest"])
def test_output_bound_to_plan_and_both_inputs(images, monkeypatch, tmp_path, product, tamper):
    """Simulate stage processes, including an apparently successful but stale gate."""
    import hashlib
    digest = lambda data: hashlib.sha256(data).hexdigest()
    images["zoom"]["verdict"]["product"] = product
    sources = dict(zoom="zoom", zoom_sha256="a"*64, base_sha256="b"*64)
    reference = "n18213" if product == "hub" else "hub"
    monkeypatch.setattr(builder, "inspect_camera_support", lambda *a: {
        "pack_dir": "pack", "source_versions": {reference: {}}, "pack_id": "fixture"})

    def read(path, *, support_files=None):
        if support_files is not None:
            assert product == "hub" and path == "zoom"
            for name in support_files:
                support_files[name] = name.encode()
        return images[path], b"\x7fELF" + path.encode()

    def support(pack, target, root, *, external_zoom):
        assert external_zoom and target == product
        fpv = Path(root) / reference / "usrdata/fpv"
        fpv.mkdir(parents=True)
        (fpv / "ar_ldyhs_sky").write_bytes(b"reference")
        if reference == "hub":
            for name in builder.staging_list(builder.read_delta(product, str(ROOT / "firmware/mode_a"))):
                file = fpv.parent / name.lstrip("/")
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(name.encode())
        return {reference: fpv}

    def run(argv, **kwargs):
        def arg(flag):
            return argv[argv.index(flag)+1]
        if "--pair" in argv:
            assert arg("--pair") == product and arg("--camera") == "zoom"
            assert Path(arg("--reference")).read_bytes() == b"reference"
            files = dict(argv[i+1].split("=", 1) for i, item in enumerate(argv) if item == "--source")
            assert all(Path(path).read_bytes() == name.encode() for name, path in files.items()
                       if name != builder.APP_DEVPATH)
            manifest = dict(variant=product, target_sha256="x" if tamper == "wrong_target" else "b"*64,
                            camera_sha256="a"*64, files={builder.APP_DEVPATH: ["replace", digest(b"app"), 3]})
            data = json.dumps(manifest).encode()
            if tamper != "missing_manifest":
                Path(arg("--manifest")).write_bytes(data + (b" " if tamper == "changed_manifest" else b""))
            Path(arg("--out")).write_bytes(b"stale" if tamper == "changed_image" else b"image")
            Path(arg("--report")).write_text(json.dumps({"PASS": True, "manifest_sha256": digest(data),
                "image": {"sha256": digest(b"image"), "bytes": 5}}))
        elif any(x.endswith("mode_a_build.py") for x in argv):
            Path(arg("--report")).write_text('{"PASS":true}')
        elif "--n19" in argv:
            assert Path(arg("--"+product)).read_bytes() == b"\x7fELFzoom"
            assert ("--paired" in argv) == (product == "z8")
            Path(arg("--out")).write_bytes(b"app")
        else:
            assert any(x.endswith("verify_"+product+"_app.py") for x in argv)
        return subprocess.CompletedProcess(argv, 0, "RESULT: PASS", "")

    monkeypatch.setattr(variant, "analyse_with_application", read)
    monkeypatch.setattr(builder.camera_support, "materialize_target", support)
    result = builder.run_variant_build(product, donor="other", sources=sources, work_dir=str(tmp_path),
        builder_dir=str(ROOT / "firmware/mode_a"), out_name=builder.output_name(product, "18.21.7"),
        runner=run, mkfs="unused")
    assert result["ok"] == (tamper is None)
    if tamper:
        assert result["failed_stage"] == "gate2" and result["image"] is None
    else:
        assert Path(result["manifest_path"]).is_file()
        assert result["image"]["sha256"] == digest(b"image")


def test_stock_span_verifier_refuses_invented_or_missing_hub_edits(monkeypatch):
    from types import SimpleNamespace
    pytest.importorskip("capstone")
    pytest.importorskip("elftools")
    monkeypatch.syspath_prepend(str(ROOT / "firmware/mode_a"))
    import fextent
    names = ("main uav_ar_sys_detect_sensor do_init_vi_vpss init_vi_vpss init_vb get_sensor_type "
             "fpv_sys_get_sensor_type fpv_sys_ch0_res_remap load_pq_bin fpv_config_init "
             "sample_comm_vi_set_vi_vpss_mode uar_ar_set_sensor_want_angle uav_ar_sys_set_sensor_res").split()
    header = dict(e_phoff=64, e_phnum=9, e_phentsize=32, e_ehsize=52)
    for base in (0x50000, 0x78000):
        symbols = {name: (base + 32*i + 1, 32, "STT_FUNC") for i, name in enumerate(names)}
        img = SimpleNamespace(syms=symbols, section_of=lambda addr: ".text",
                              segs=[(0, base, 4096)], elf=SimpleNamespace(header=header))
        edits = [dict(site=hex(addr & ~1), span=4) for addr, _, _ in symbols.values()]
        assert fextent.verify_camera_spans(img, None, "hub", edits) == (64, 352)
        for altered in (edits[:-1], edits + edits[:1], [dict(site=hex(base+2), span=4), *edits[1:]]):
            with pytest.raises(ValueError, match="stock analysis"):
                fextent.verify_camera_spans(img, None, "hub", altered)
    assert fextent.camera_rx(0x2b042c) == 0x2c0000
    with pytest.raises(ValueError, match="expected one match"):
        fextent.unique([0x51000, 0x52000], "ambiguous")


@pytest.mark.parametrize("name", ["..", "../outside", "C:outside", "dir\\outside", "loop"])
def test_untrusted_inventory_refuses_unsafe_paths_and_directory_cycles(monkeypatch, name):
    import struct
    monkeypatch.syspath_prepend(str(ROOT / "firmware/mode_a"))
    import ubifs_inventory as inv
    root = bytearray(160)
    struct.pack_into("<I", root, 104, inv.S_IFDIR)
    dent = bytearray(56)
    struct.pack_into("<Q", dent, 40, inv.ROOT_INO)
    tree = {"ino": {inv.ROOT_INO: (1, root)}, "dent": {(inv.ROOT_INO, name): (1, dent)}}
    monkeypatch.setattr(inv, "sweep", lambda vol: tree)
    with pytest.raises(inv.InventoryError) as error:
        inv.inventory(b"")
    assert error.value.code == ("DIRECTORY_CYCLE" if name == "loop" else "UNSAFE_NAME")
