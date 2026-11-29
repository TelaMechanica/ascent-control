"""Offline checks of the package contract and its CLI."""
import json
from pathlib import Path
import subprocess
import sys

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
        "sdk": "0.1.0-dev",
        "manifest_schema": "ascent.widget.v0",
        "manifest_sdk": "0.1",
        "allowed_capabilities": ["host.version.read"],
        "view_types": ["text"],
        "executable": False,
    }


@pytest.mark.parametrize("arguments", [("contract", "folder"), ("check",), ("validate",), ("catalog",), ("example",)])
def test_cli_rejects_wrong_path_cardinality(arguments):
    assert run_sdk(*arguments).returncode == 2


def test_cli_rejects_digest_for_contract():
    assert run_sdk("contract", "--sha256", "a" * 64).returncode == 2
