"""Offline checks of the package contract and its CLI."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

import pytest

from ascent_core.widget_sdk import package_contract

CLI = Path(__file__).resolve().parents[1] / "tools/widget_sdk.py"


def run_sdk(*arguments):
    return subprocess.run(
        [sys.executable, str(CLI), *arguments], capture_output=True, text=True,
        check=False,
    )


def test_cli_reports_local_contract_without_package():
    result = run_sdk("contract")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == package_contract() == {
        "sdk": "0.3.0-dev",
        "manifest_schema": "ascent.widget.v0",
        "manifest_sdk": "0.2",
        "allowed_capabilities": ["host.version.read"],
        "view_types": ["text", "form"],
        "legacy_text_sdk": "0.1",
        "form_capabilities": [],
        "profile_form": {"sdk": "0.3", "capabilities": ["receiver.profile.read"]},
        "executable": False,
    }


def test_cli_lists_public_model_definitions_without_a_receiver():
    result = run_sdk("profiles")
    assert result.returncode == 0, result.stderr
    definitions = json.loads(result.stdout)
    assert {row["family"] for row in definitions} >= {"classic", "pro", "max"}
    assert len({row["definition_id"] for row in definitions}) == len(definitions)
    for row in definitions:
        assert row["definition_revision"]
        assert set(row) <= {"family", "variant", "definition_id", "definition_revision",
                            "service_client_key_type"}
    algorithms = {row["definition_id"]: row.get("service_client_key_type") for row in definitions}
    assert algorithms["vrx.classic"] == "ecdsa"
    assert algorithms["vrx.pro"] == "ed25519"


def test_cli_lists_scoped_catalog_without_a_receiver():
    from ascent_core.receiver_profiles import hardware_catalog
    result = run_sdk("hardware")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == hardware_catalog()
    assert run_sdk("hardware", "folder").returncode == 2


@pytest.mark.parametrize("arguments", [("profiles", "folder"), ("contract", "folder"), ("check",), ("validate",), ("catalog",), ("example",)])
def test_cli_rejects_wrong_path_cardinality(arguments):
    assert run_sdk(*arguments).returncode == 2


def test_cli_rejects_digest_for_contract():
    assert run_sdk("contract", "--sha256", "a" * 64).returncode == 2


def test_discovered_contract_matches_package_validation(tmp_path):
    discovery = run_sdk("contract")
    assert discovery.returncode == 0, discovery.stderr
    contract = json.loads(discovery.stdout)
    manifest = {
        "schema": contract["manifest_schema"],
        "sdk": contract["manifest_sdk"],
        "id": "contract-fixture",
        "version": "0.1.0",
        "display_name": "Contract fixture",
        "capabilities": contract["allowed_capabilities"],
        "view": "view.json",
    }
    view = {"type": contract["view_types"][0], "text": "Synthetic status"}
    archive = tmp_path / "contract.zip"

    def validate(manifest_fields, definition):
        payload = json.dumps(definition).encode()
        pinned = {**manifest_fields, "files": {"view.json": hashlib.sha256(payload).hexdigest()}}
        with ZipFile(archive, "w") as output:
            output.writestr("widget.json", json.dumps(pinned))
            output.writestr("view.json", payload)
        return run_sdk("validate", archive)

    valid = validate(manifest, view)
    assert valid.returncode == 0, valid.stderr
    assert json.loads(valid.stdout)["executable"] == contract["executable"]

    for version in ("1.2.3", "2.10.11"):
        checked = validate({**manifest, "version": version}, view)
        assert checked.returncode == 0, checked.stderr
        assert json.loads(checked.stdout)["version"] == version
        catalog = json.loads(run_sdk("catalog", tmp_path).stdout)
        assert catalog["entries"][0]["package"]["version"] == version

    for version in ("1", "1.2", "v1.2.3", "1.2.3.4", "0.\u0661.0", "1." + "2" * 64 + ".3"):
        assert validate({**manifest, "version": version}, view).returncode == 1

    mutations = (
        ({**manifest, "schema": "unsupported"}, view, "Unsupported SDK/schema"),
        ({**manifest, "sdk": "99.0"}, view, "Unsupported SDK/schema"),
        ({**manifest, "capabilities": ["example.unsupported"]}, view, "Unsupported capabilities"),
        (manifest, {**view, "type": "html"}, "Unsupported declarative view"),
    )
    for manifest_fields, definition, reason in mutations:
        rejected = validate(manifest_fields, definition)
        assert rejected.returncode == 1
        assert reason in rejected.stderr


def test_example_round_trips_through_validator(tmp_path):
    archive = tmp_path / "hello.zip"
    example = run_sdk("example", archive)
    assert example.returncode == 0, example.stderr
    validated = run_sdk("validate", archive)
    assert validated.returncode == 0, validated.stderr
    assert json.loads(example.stdout) == json.loads(validated.stdout)


def test_documented_starter_builds_and_loads_from_a_clean_library(tmp_path):
    from ascent_core.tracker_bench import discover, import_candidate
    from ascent_core.widget_catalog_host import DeclarativeViews

    guide = CLI.parents[1] / "docs" / "sdk" / "README.md"
    recipe = guide.read_text(encoding="utf-8").split("```python\n", 1)[1].split("```", 1)[0]
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    builder = downloads / "build_widget.py"
    builder.write_text(recipe, encoding="utf-8")
    subprocess.run([sys.executable, str(builder)], cwd=downloads, check=True)

    roots = {"downloads": downloads}
    library = tmp_path / "Widgets"
    [candidate] = discover(roots, {})
    assert candidate["id"] == "field-notes"
    check = run_sdk("check", downloads / candidate["name"], "--sha256", candidate["sha256"])
    assert check.returncode == 0, check.stderr
    assert json.loads(check.stdout)["archive_sha256"] == candidate["sha256"]

    assert import_candidate(roots, library, "downloads", candidate["name"], {})
    assert not import_candidate(roots, library, "downloads", candidate["name"], {})
    [imported] = discover({"library": library}, {})
    view = DeclarativeViews()
    view.load(library, imported["name"], imported["sha256"])
    [loaded] = view.status()
    assert loaded["text"] == "Hello from Field Notes"
    view.unload(loaded["id"], loaded["sha256"])
    assert view.status() == []
