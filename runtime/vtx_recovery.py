"""Validate an operator-supplied recovery kit and open the fixed Windows tools."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Callable


TOOL_ARCHIVE = Path("ToolPlatform-CAM-5.6.58-win32-x86_64.zip")
ZADIG_EXE = Path("zadig-2.9.exe")
GUIDE_FILE = Path("Caddx_Ascent_VTX_Hi3516CV610_Recovery_Guide.md")
IMAGE_ROOT = Path("images") / "19.2.4"

BOOTROM_VID = "3361"
BOOTROM_PID = "D001"
BOOTROM_NAME = "USBBurn"
CHIP_PROFILE = "Hi3516CV610"
TOOL_PLATFORM_VERSION = "5.6.58"
BURN_TOOL_VERSION = "5.4.56"

TOOL_ARCHIVE_SHA256 = "a58d1fd100eaa1010163f7f75ee06439130605121675999d372ad46ab13aee10"
TOOL_EXE_MEMBER = "ToolPlatform/ToolPlatform.exe"
CHIP_PROFILE_MEMBER = "ToolPlatform/Resources/Common/ChipProperties/Hi3516CV610.txt"
BURN_PLUGIN_MEMBER = "ToolPlatform/plugins/com.vendor.burn_5.4.56.jar"


class RecoveryError(RuntimeError):
    def __init__(self, code: str, message: str, *, evidence: dict | None = None):
        super().__init__(message)
        self.code = code
        self.evidence = evidence or {}


ARTIFACTS = (
    {
        "key": "tool_platform",
        "label": "ToolPlatform 5.6.58 / BurnTool 5.4.56",
        "path": TOOL_ARCHIVE,
        "size": 132_529_305,
        "sha256": TOOL_ARCHIVE_SHA256,
        "kind": "tool_archive",
    },
    {
        "key": "zadig",
        "label": "Zadig 2.9",
        "path": ZADIG_EXE,
        "size": 5_334_088,
        "sha256": "4ecaa95df3da3621486a043aef8b3050b8bafe7c901402871e816229ef82039b",
        "kind": "driver_tool",
    },
    {
        "key": "guide",
        "label": "Recovery guide",
        "path": GUIDE_FILE,
        "size": 12_024,
        "sha256": "b6fc1020fe4079c6c20f6900661ada167bd6b520f0f41debe09ebfaca65848f6",
        "kind": "guide",
    },
    {
        "key": "uboot",
        "label": "Caddx uboot.bin",
        "path": IMAGE_ROOT / "uboot.bin",
        "size": 524_288,
        "sha256": "225a6b50846c8b8830424dbce047cb4f29ef692ac277cddea7048aa73bcb7c64",
        "kind": "recovery_image",
    },
    {
        "key": "env",
        "label": "Caddx env.bin",
        "path": IMAGE_ROOT / "env.bin",
        "size": 524_288,
        "sha256": "49768e07f7361f3cea53877b5481eba5ee4d14a405c65b853872a5e527ea49c4",
        "kind": "recovery_image",
    },
    {
        "key": "sel",
        "label": "Caddx sel.bin",
        "path": IMAGE_ROOT / "sel.bin",
        "size": 1_048_576,
        # The supplied guide accidentally truncates this digest to 63 hex
        # characters. This is the complete SHA-256 computed from the supplied
        # 1,048,576-byte Caddx file; the source archive is pinned separately.
        "sha256": "56ffa6bd2b86b36688ebe2e0b5b4231379d938774ad41b69ca099fa49f7d4c2a",
        "kind": "recovery_image",
    },
)


RECOVERY_STEPS = (
    {
        "order": 1,
        "title": "RESTORE U-BOOT",
        "image_key": "uboot",
        "file": "uboot.bin",
        "tool_tab": "Burn Fastboot",
        "flash_type": "spi nand/nand",
        "address_hex": "0x000000",
        "length_hex": "0x080000",
        "length_bytes": 524_288,
        "programmer_file": "NOT USED",
    },
    {
        "order": 2,
        "title": "RESTORE ENVIRONMENT",
        "image_key": "env",
        "file": "env.bin",
        "tool_tab": "Burn by Address",
        "flash_type": "spi nand/nand",
        "address_hex": "0x080000",
        "length_hex": "0x080000",
        "length_bytes": 524_288,
        "programmer_file": "BLANK",
    },
    {
        "order": 3,
        "title": "RESTORE BANK SELECTOR",
        "image_key": "sel",
        "file": "sel.bin",
        "tool_tab": "Burn by Address",
        "flash_type": "spi nand/nand",
        "address_hex": "0x100000",
        "length_hex": "0x100000",
        "length_bytes": 1_048_576,
        "programmer_file": "BLANK",
    },
)


def _kit_root() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    if not local or not Path(local).is_absolute():
        raise RecoveryError("LOCAL_APP_DATA_REQUIRED", "Windows local application data is unavailable.")
    return Path(local) / "Ascent Control" / "RecoveryKit"


def _ordinary(path: Path, *, directory=False) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)) and not (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _artifact_path(root: Path, relative: Path) -> Path:
    path = root / relative
    parent = path.parent
    while parent != root.parent:
        if not _ordinary(parent, directory=True):
            raise FileNotFoundError(parent)
        parent = parent.parent
    return path


def _sha256(stream) -> str:
    checksum = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        checksum.update(block)
    return checksum.hexdigest()


def artifact_status(root: Path) -> list[dict]:
    rows = []
    for item in ARTIFACTS:
        relative = item["path"]
        row = {"label": item["label"], "file": relative.as_posix(),
               "expected_size": item["size"], "expected_sha256": item["sha256"],
               "state": "MISSING"}
        try:
            path = _artifact_path(root, relative)
            if _ordinary(path):
                row["state"] = "MISMATCH"
                if path.stat().st_size == item["size"]:
                    with path.open("rb") as stream:
                        if _sha256(stream) == item["sha256"]:
                            row["state"] = "VERIFIED"
        except FileNotFoundError:
            pass
        except OSError:
            row["state"] = "UNREADABLE"
        rows.append(row)
    return rows


def _hidden_subprocess_kwargs() -> dict:
    if platform.system().lower() != "windows":
        return {}
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    return {"startupinfo": startup, "creationflags": subprocess.CREATE_NO_WINDOW}


_USBBURN_PNP = re.compile(r"^USB\\VID_3361&PID_D001(?:&[^\\]+)?\\", re.IGNORECASE)


def is_usbburn_pnp_id(value: str | None) -> bool:
    return bool(_USBBURN_PNP.match(str(value or "")))


_USBBURN_PS = r"""
$items = Get-CimInstance Win32_PnPEntity -ErrorAction Stop |
  Where-Object { $_.Present -eq $true -and $_.PNPDeviceID -like 'USB\VID_3361&PID_D001*' } |
  ForEach-Object {
    $signed = Get-CimInstance Win32_PnPSignedDriver -Filter ("DeviceID='" + ($_.PNPDeviceID -replace "'", "''") + "'") -ErrorAction SilentlyContinue |
      Select-Object -First 1
    [pscustomobject]@{
      Name=$_.Name; Status=$_.Status; PNPClass=$_.PNPClass;
      PNPDeviceID=$_.PNPDeviceID; Service=$_.Service;
      Manufacturer=$_.Manufacturer;
      DriverProviderName=if($signed){$signed.DriverProviderName}else{$null};
      DriverVersion=if($signed){$signed.DriverVersion}else{$null};
      InfName=if($signed){$signed.InfName}else{$null}
    }
  }
$items | ConvertTo-Json -Compress -Depth 4
"""


def _run_powershell_inventory() -> list[dict]:
    cp = subprocess.run(
        [str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"), "-NoProfile", "-NonInteractive", "-Command", _USBBURN_PS],
        capture_output=True,
        text=True,
        timeout=10,
        **_hidden_subprocess_kwargs(),
    )
    if cp.returncode != 0:
        raise RuntimeError((cp.stderr or cp.stdout or "PowerShell USB query failed").strip())
    raw = (cp.stdout or "").strip()
    if not raw:
        return []
    value = json.loads(raw)
    return value if isinstance(value, list) else [value]


def _driver_is_libusb_win32(row: dict) -> bool:
    return (str(row.get("Service") or "").casefold() == "libusb0" and
            str(row.get("Status") or "").casefold() == "ok")


def usbburn_inventory(runner: Callable[[], list[dict]] | None = None) -> dict:
    if platform.system().lower() != "windows" and runner is None:
        return {
            "supported": False,
            "devices": [],
            "device_count": 0,
            "state": "WINDOWS_REQUIRED",
            "exactly_one": False,
            "driver_ready": False,
        }
    try:
        raw = (runner or _run_powershell_inventory)()
        devices = []
        for item in raw or []:
            if not isinstance(item, dict) or not is_usbburn_pnp_id(item.get("PNPDeviceID")):
                continue
            row = dict(item)
            row["vid"] = BOOTROM_VID
            row["pid"] = BOOTROM_PID
            row["identity_exact"] = True
            row["driver_ready"] = _driver_is_libusb_win32(row)
            devices.append(row)
        count = len(devices)
        exact_one = count == 1
        driver_ready = exact_one and bool(devices[0]["driver_ready"])
        return {
            "supported": True,
            "devices": devices,
            "device_count": count,
            "state": "READY" if driver_ready else (
                "DRIVER_REQUIRED" if exact_one else ("NOT_DETECTED" if count == 0 else "MULTIPLE_DEVICES")
            ),
            "exactly_one": exact_one,
            "driver_ready": driver_ready,
        }
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return {
            "supported": True,
            "devices": [],
            "device_count": 0,
            "state": "INVENTORY_FAILED",
            "exactly_one": False,
            "driver_ready": False,
            "error": "Windows could not complete USB inventory.",
        }


def _copy_verified(root: Path, stage: Path, item: dict) -> None:
    relative = item["path"]
    source = _artifact_path(root, relative)
    target = stage / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    if not _ordinary(source) or source.stat().st_size != item["size"]:
        raise RecoveryError("RECOVERY_ARTIFACT_INVALID", "Recovery kit file size or type differs.")
    with source.open("rb") as src, target.open("x+b") as dst:
        remaining = item["size"]
        while remaining:
            block = src.read(min(remaining, 1024 * 1024))
            if not block:
                break
            dst.write(block)
            remaining -= len(block)
        if remaining or src.read(1):
            raise RecoveryError("RECOVERY_ARTIFACT_INVALID", "Recovery kit file size differs.")
        dst.seek(0)
        if _sha256(dst) != item["sha256"]:
            raise RecoveryError("RECOVERY_ARTIFACT_INVALID", "Recovery kit file digest differs.")


def _extract_verified_tool(stage: Path) -> Path:
    source = stage / TOOL_ARCHIVE
    with zipfile.ZipFile(source) as archive:
        members = set(archive.namelist())
        required = {TOOL_EXE_MEMBER, CHIP_PROFILE_MEMBER, BURN_PLUGIN_MEMBER}
        if not required <= members:
            raise RecoveryError("RECOVERY_ARTIFACT_INVALID", "ToolPlatform archive inventory differs.")
        root = stage.resolve()
        for item in archive.infolist():
            path = (stage / item.filename).resolve()
            if not path.is_relative_to(root) or not path.relative_to(root).parts:
                raise RecoveryError("RECOVERY_ARTIFACT_INVALID", "ToolPlatform archive has an invalid path.")
        archive.extractall(stage)
    source.unlink()
    return stage / TOOL_EXE_MEMBER


def _launch_executable(path: Path, cwd: Path | None = None) -> None:
    flags = 0
    if platform.system().lower() == "windows":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([str(path)], cwd=str(cwd or path.parent), close_fds=True,
                     creationflags=flags)


def _open_path(path: Path) -> None:
    if platform.system().lower() != "windows" or not hasattr(os, "startfile"):
        raise RecoveryError("WINDOWS_REQUIRED", "This recovery action requires Windows Explorer.")
    os.startfile(str(path))  # type: ignore[attr-defined]


def _require_one_usbburn(*, require_driver: bool) -> dict:
    status = usbburn_inventory()
    if not status.get("exactly_one"):
        raise RecoveryError(
            "EXACT_USBBURN_REQUIRED",
            "Connect exactly one USBBurn device with VID 3361 and PID D001.",
            evidence={"state": status.get("state"), "device_count": status.get("device_count")},
        )
    if require_driver and not status.get("driver_ready"):
        raise RecoveryError(
            "LIBUSB_WIN32_REQUIRED",
            "The exact USBBurn device must use the proven libusb-win32 driver before ToolPlatform is launched.",
            evidence={"state": status.get("state")},
        )
    return status


ACTIONS = {"launch_tool", "launch_zadig", "open_files", "open_guide"}


def perform_action(action: str) -> dict:
    if not isinstance(action, str) or action not in ACTIONS:
        raise RecoveryError("ACTION_NOT_ALLOWED", "Unknown VTX recovery action.")
    if platform.system().lower() != "windows":
        raise RecoveryError("WINDOWS_REQUIRED", "VTX recovery actions require Windows.")
    root = _kit_root()
    if not all(row["state"] == "VERIFIED" for row in artifact_status(root)):
        raise RecoveryError("RECOVERY_ARTIFACT_INVALID", "Verify every recovery kit file before opening tools.")
    launches_tool = action in {"launch_tool", "launch_zadig"}
    needs_driver = action == "launch_tool"
    initial = _require_one_usbburn(require_driver=needs_driver) if launches_tool else None

    runs = root.parent / "RecoveryRuns"
    runs.mkdir(exist_ok=True)
    if not _ordinary(runs, directory=True):
        raise RecoveryError("RECOVERY_DIRECTORY_INVALID", "The recovery work directory is unavailable.")
    stage = Path(tempfile.mkdtemp(prefix="kit-", dir=runs))
    try:
        keys = {"launch_tool": {"tool_platform", "uboot", "env", "sel", "guide"},
                "launch_zadig": {"zadig"}, "open_files": {"uboot", "env", "sel"},
                "open_guide": {"guide"}}
        for item in ARTIFACTS:
            if item["key"] in keys[action]:
                _copy_verified(root, stage, item)
        tool = _extract_verified_tool(stage) if needs_driver else stage / ZADIG_EXE
        if launches_tool:
            current = _require_one_usbburn(require_driver=needs_driver)
            if current["devices"][0]["PNPDeviceID"] != initial["devices"][0]["PNPDeviceID"]:
                raise RecoveryError("RECOVERY_TARGET_CHANGED", "The USBBurn device changed during preparation.")
            _launch_executable(tool)
            message = ("ToolPlatform opened. Recovery still requires manual steps."
                       if needs_driver else "Zadig opened. Select USBBurn (3361:D001) and libusb-win32.")
        elif action == "open_files":
            _open_path(stage / IMAGE_ROOT)
            message = "Verified recovery files opened."
        else:
            _open_path(stage / GUIDE_FILE)
            message = "Verified recovery guide opened."
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return {"ok": True, "message": message}


def page_document(inventory_runner: Callable[[], list[dict]] | None = None) -> dict:
    windows = platform.system().lower() == "windows"
    root = _kit_root() if windows else None
    artifacts = artifact_status(root) if root is not None else []
    artifacts_ok = bool(artifacts and all(row["state"] == "VERIFIED" for row in artifacts))
    bootrom = usbburn_inventory(inventory_runner)
    return {
        "ok": True,
        "windows": windows,
        "kit_directory": str(root) if root else None,
        "artifacts": artifacts,
        "artifacts_ok": artifacts_ok,
        "bootrom": {k: bootrom[k] for k in ("state", "device_count", "exactly_one")},
        "ready_for_guided_recovery": bool(artifacts_ok and bootrom["driver_ready"]),
        "steps": [dict(step) for step in RECOVERY_STEPS] if artifacts_ok else [],
    }
