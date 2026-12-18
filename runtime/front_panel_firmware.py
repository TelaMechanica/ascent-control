"""Personalize a reviewed ESP32-S3 application image for a MAX front panel."""
from functools import reduce
import hashlib
from operator import xor
import struct
import os
import re
from pathlib import Path
import tempfile

import local_settings

# Private application templates are supplied by the AC+ package.
TEMPLATES = {
    "default": "492fb89aa060f070bc3bf1498b200e3ee437be275700d336fdf1305af9169727",
    "tracker": "ee3bfa9121c03e6648cc091b3d6fdb4993e05c93dd3bb065e0d5456cd55cd0a5",
}
KEYS = {
    "default": {"none": 0, "wifi": 2, "mode": 3, "network": 4},
    "shared": local_settings.PANEL_OPTION_CODES,
    # Decode legacy firmware for integrity checks only. New assignments are restricted in local_settings.
    "tracker": {"none": 0, "previous": 1, "next": 2, "stop": 3, "start": 4, "elevation": 5},
}


PARTNER_TAG = b"NWAAT-PEER-V1".ljust(16, b"\0")


def _partner_bytes(mode, address):
    if address is None:
        return bytes(6)
    if mode != "tracker" or not isinstance(address, str) or not re.fullmatch(
            r"[0-9a-fA-F][02468aAcCeE](?::[0-9a-fA-F]{2}){5}", address) or address == ':'.join(['00'] * 6):
        raise ValueError("Enter the Elecrow Wi-Fi station MAC for a Tracker build.")
    return bytes.fromhex(address.replace(":", ""))


def _partner_offset(image):
    if image.count(PARTNER_TAG) != 1:
        raise ValueError("Expected one Tracker partner slot.")
    start = image.index(PARTNER_TAG) + len(PARTNER_TAG)
    cursor = 24
    for _ in range(image[1]):
        end = cursor + 8 + struct.unpack_from("<I", image, cursor + 4)[0]
        if cursor + 8 <= start - len(PARTNER_TAG) and start + 6 <= end:
            return start
        cursor = end
    raise ValueError("Tracker partner slot outside application data.")


def verify_image(image, mode):
    """Verify the application header, segments, profile, ESP checksum and digest."""
    if len(image) < 80 or image[0] != 0xe9 or image[12:14] != b"\x09\x00" or image[23] != 1:
        raise ValueError("Expected an ESP32-S3 application with an appended SHA-256.")
    # The Default build uses the capacity recorded by its MAX bench builder.
    if mode in ("default", "shared") and len(image) > 1852688:
        raise ValueError("Default image exceeds its MAX application build limit.")
    tag = ("NW5D-" + mode.upper() + "-V1").encode().ljust(16, b"\0")
    if image.count(tag) != 1:
        raise ValueError("Could not identify a unique joystick profile for this mode.")
    offset = image.index(tag) + len(tag)
    end = len(image) - 33
    cursor, checksum, found = 24, 0xef, False
    for _ in range(image[1]):
        if cursor + 8 > end:
            raise ValueError("Truncated ESP segment header.")
        length = struct.unpack_from("<I", image, cursor + 4)[0]
        cursor += 8
        if length > end - cursor:
            raise ValueError("Truncated ESP segment payload.")
        found |= cursor <= offset - len(tag) and offset + 5 <= cursor + length
        checksum = reduce(xor, memoryview(image)[cursor:cursor + length], checksum)
        cursor += length
    if (not found or (cursor | 15) != end or checksum != image[end]
            or hashlib.sha256(image[:-32]).digest() != image[-32:]):
        raise ValueError("Panel firmware segment or integrity check failed.")
    if any(value not in KEYS[mode].values() for value in image[offset:offset + 5]):
        raise ValueError("Joystick profile contains an unsupported action.")
    return offset


def _reviewed_template(mode):
    if not isinstance(mode, str) or mode not in TEMPLATES:
        raise ValueError("Choose a panel mode.")
    path = Path(__file__).with_name("panel-templates") / (mode + ".bin")
    if not path.is_file():
        raise ValueError("The firmware template for this mode is missing from this installation.")
    image = path.read_bytes()
    if hashlib.sha256(image).hexdigest() != TEMPLATES[mode]:
        raise ValueError("The installed firmware template differs from its reviewed revision.")
    return image


def inspect_build(image, mode, *, partner=None):
    """Read the actual button assignments and check the image against its template."""
    template = _reviewed_template(mode)
    offset = verify_image(image, mode)
    expected = bytearray(template)
    expected[offset:offset + 5] = image[offset:offset + 5]
    address = _partner_bytes(mode, partner)
    if mode == "tracker":
        start = _partner_offset(template)
        if any(template[start:start + 6]):
            raise ValueError("The reviewed template must have an empty AAT address.")
        expected[start:start + 6] = address
    if image[:-33] != expected[:-33]:
        raise ValueError("The application differs from the reviewed panel firmware.")
    action_by_key = {value: name for name, value in KEYS[mode].items()}
    return dict(zip(local_settings.PANEL_BUTTONS, (action_by_key[key] for key in image[offset:offset + 5])))


def _apply_edits(image, edits):
    for start, data in edits:
        for before, after in zip(image[start:start + len(data)], data):
            image[-33] ^= before ^ after
        image[start:start + len(data)] = data
    image[-32:] = hashlib.sha256(image[:-32]).digest()


# Development inputs from the shared sketch in firmware/front_panel with Tracker 1dabde1. Keep these separate
# from the reviewed templates accepted by transfer_image.
_CANDIDATES = {
    "C01": "ca92e7872a9c166355a9f8accea755502462b3cd850694054849ee99c716ed4b",
    "C02": "9e95a103ce043e04e7212e4430ab38958ea20236e55bd9d4dc347860c88c8ed8",
}


def _candidate_profile(template, costume, bindings):
    """Check the exact template and validate all five local action choices."""
    if costume not in local_settings.PANEL_COSTUMES or hashlib.sha256(template).hexdigest() != _CANDIDATES[costume]:
        raise ValueError("Unexpected panel costume or candidate revision.")
    # Shared action codes are distinct from the two legacy profiles.
    if not isinstance(bindings, dict) or set(bindings) != set(local_settings.PANEL_BUTTONS):
        raise ValueError("Expected five shared panel assignments.")
    keys = KEYS["shared"]
    if any(not isinstance(v, str) or v not in keys for v in bindings.values()):
        raise ValueError("Unsupported shared panel assignment.")
    return bytes(keys[bindings[k]] for k in local_settings.PANEL_BUTTONS)


def personalize_candidate(template, costume, bindings):
    """Reproduce a historical image with embedded choices for offline review."""
    replacement = _candidate_profile(template, costume, bindings)
    image = bytearray(template)
    offset = verify_image(image, "shared")
    _apply_edits(image, [(offset, replacement)])
    if verify_image(image, "shared") != offset or image[offset:offset + 5] != replacement:
        raise ValueError("Candidate profile verification failed.")
    return bytes(image)


def _candidate_image(template, costume, bindings):
    if costume != "C01":
        return personalize_candidate(template, costume, bindings)
    # C01 stores explicit edits in panel settings. Keep its running application
    # digest stable across button changes and both supported factory versions.
    _candidate_profile(template, costume, bindings)
    offset = verify_image(template, "shared")
    if template[offset:offset + 5] != bytes((0, 2, 3, 4, 0)):
        raise ValueError("Unexpected C01 startup assignments.")
    return bytes(template)


def selected_candidate(directory):
    """Build in memory from the saved appearance, independent of receiver startup."""
    if not local_settings.nightwitch_enabled():
        raise ValueError("Nightwitch is disabled.")
    costume = local_settings.panel_costume()
    template = (Path(directory) / (costume + ".bin")).read_bytes()
    return _candidate_image(template, costume, local_settings.shared_panel_profile()["bindings"])


_SHARED_DIR = Path(__file__).with_name("panel-templates")


# Only exact template revisions approved for deployment can leave the desktop.
from ascent_core.service_receiver import _C01_TEMPLATE, _c01_test_package

_RELEASED_TEMPLATES = ({"C01": _C01_TEMPLATE}
                       if _c01_test_package(Path(__file__).resolve().parents[1]) else {})


def _shared_image(costume, bindings):
    def check_selection():
        if (not local_settings.nightwitch_enabled() or costume != local_settings.panel_costume()
                or bindings != local_settings.shared_panel_profile()["bindings"]):
            raise ValueError("Panel settings changed. Refresh before checking the build.")

    check_selection()
    try:
        template = (_SHARED_DIR / (costume + ".bin")).read_bytes()
    except OSError:
        raise ValueError("The selected panel template is unavailable.") from None
    image = _candidate_image(template, costume, bindings)
    check_selection()
    return image


def released(costume):
    return costume in local_settings.PANEL_COSTUMES and _RELEASED_TEMPLATES.get(costume) == _CANDIDATES[costume]


def panel_options_release_pin(template, costume, factory, bindings):
    """Private release tooling only. Derive a pin without approving or writing it."""
    if factory not in ("1.18.4", "1.18.5") or not released(costume):
        raise ValueError("Expected a released template and a verified factory version.")
    # Use the original compile-time profile. Later NVS changes do not alter the image.
    image = _candidate_image(template, costume, bindings)
    return costume, factory, image[-32:].hex()


def shared_transfer_image(costume, digest):
    """Regenerate the reviewed bytes from the current profile, never a caller path."""
    if not released(costume):
        raise ValueError("This image is for review only.")
    image = _shared_image(costume, local_settings.shared_panel_profile()["bindings"])
    if hashlib.sha256(image).hexdigest() != digest:
        raise ValueError("Rebuild after changing the panel settings.")
    return image


def preview_shared(costume, bindings):
    image = _shared_image(costume, bindings)
    return {"ok": True, "mode": "preview", "deployable": released(costume), "costume": costume, "bindings": bindings,
            "sha256": hashlib.sha256(image).hexdigest(), "size_bytes": len(image)}


def _legacy_bindings(mode):
    if mode != "tracker":
        return local_settings.front_panel_profiles()[mode]["bindings"]
    # The reviewed recovery binary predates automatic forwarding. Removing its
    # original keys could strand a previously stopped receiver after recovery.
    saved = local_settings.load().get("panel_assignments")
    stored = saved.get(mode) if isinstance(saved, dict) else None
    result = {}
    for key, default in zip(local_settings.PANEL_BUTTONS, ("previous", "next", "stop", "start", "elevation")):
        value = stored.get(key) if isinstance(stored, dict) else None
        result[key] = value if isinstance(value, str) and value in KEYS[mode] else default
    return result


def build(mode, *, partner=None):
    image = bytearray(_reviewed_template(mode))
    offset = verify_image(image, mode)
    bindings = _legacy_bindings(mode)
    replacement = bytes(KEYS[mode][bindings[k]] for k in local_settings.PANEL_BUTTONS)
    address = _partner_bytes(mode, partner)
    edits = [(offset, replacement)]
    if mode == "tracker":
        edits.append((_partner_offset(image), address))
    _apply_edits(image, edits)
    digest = hashlib.sha256(image).hexdigest()
    directory = local_settings.save_root()
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / f"Nightwitch-{mode}-{digest[:16]}.bin"
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as temp:
        try:
            temp.write(image)
            temp.flush()
            os.fsync(temp.fileno())
            temp.close()
            written = Path(temp.name).read_bytes()
            assignments = inspect_build(written, mode, partner=partner)
            if assignments != bindings or hashlib.sha256(written).hexdigest() != digest:
                raise ValueError("The saved panel image differs from the selected assignments.")
            os.replace(temp.name, destination)
        finally:
            temp.close()
            Path(temp.name).unlink(missing_ok=True)
    return {"ok": True, "mode": mode, "sha256": digest, "size_bytes": len(image), "path": str(destination),
            "bindings": assignments, "partner": address.hex(":").upper() if partner else None}


def transfer_image(mode, digest, *, partner=None):
    """Resolve a build by digest only. Never accept a transfer path from the UI."""
    if (not isinstance(mode, str) or mode not in TEMPLATES or not isinstance(digest, str)
            or not re.fullmatch('[0-9a-f]{64}', digest)):
        raise ValueError("Choose a reviewed panel build.")
    path = local_settings.save_root() / f"Nightwitch-{mode}-{digest[:16]}.bin"
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1852688:
        raise ValueError("Rebuild the selected panel firmware.")
    image = path.read_bytes()
    if hashlib.sha256(image).hexdigest() != digest:
        raise ValueError("Saved firmware changed after build.")
    if inspect_build(image, mode, partner=partner) != _legacy_bindings(mode):
        raise ValueError("Joystick settings changed after build.")
    return image
