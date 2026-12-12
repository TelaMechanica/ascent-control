"""Packaged receiver model identities for the read-only widget profile field."""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class _Profile:
    family: str
    variant: str | None
    observed_versions: tuple[str, ...]
    revision: str = "1"

    def descriptor(self):
        definition_id = f"vrx.{self.family}"
        if self.variant:
            definition_id += f".{self.variant}"
        return {
            "definition_id": definition_id,
            "definition_revision": self.revision,
            "family": self.family,
            "variant": self.variant,
        }


# Keys are complete reported model names. The version lists describe observed
# model/firmware pairs and carry no evidence about supported operations.
_MODELS = {
    "ascent_vrx": _Profile("classic", None, ("19.2.14",)),
    "ascent_vrx_pro": _Profile("pro", None, ("18.21.10",)),
    "ascent_vrx_max": _Profile("max", None, ()),
    "ascent_vrx_max_wf": _Profile("max", "wf", ("19.2.4", "19.2.14", "19.2.17")),
    "ascent_vrx_max_hf": _Profile("max", "hf", ("18.21.7", "19.2.14")),
}

_FIRMWARE_FAMILIES = {
    "ascent_g_gnd": "classic",
    "ascent_vrx_pro": "pro",
    "ascent_vrx_max": "max",
}
_TAGGED_FIRMWARE = re.compile(r"([a-z_]+)_([0-9]+_[0-9]+_[0-9]+)")
_BARE_FIRMWARE = re.compile(r"v?([0-9]+\.[0-9]+\.[0-9]+)")


def profile_definitions():
    """List public model descriptors from this build, independent of selection."""
    return [profile.descriptor() for profile in _MODELS.values()]


def _firmware_identity(raw):
    if not isinstance(raw, str) or not raw.isascii():
        return None, None
    value = raw.strip().lower()
    tagged = _TAGGED_FIRMWARE.fullmatch(value)
    if tagged and tagged.group(1) in _FIRMWARE_FAMILIES:
        prefix, version = tagged.groups()
        return _FIRMWARE_FAMILIES[prefix], version.replace("_", ".")
    bare = _BARE_FIRMWARE.fullmatch(value)
    return None, bare.group(1) if bare else None


def resolve_receiver_profile(raw_name, firmware=None):
    """Resolve observations from one receiver session to a public descriptor."""
    if not isinstance(raw_name, str) or not raw_name.isascii():
        return {"status": "unknown"}
    name = raw_name.strip().lower().replace("-", "_").replace(" ", "_")
    profile = _MODELS.get(name)
    if profile is None:
        return {"status": "unknown"}
    family, version = _firmware_identity(firmware)
    if family is not None and family != profile.family:
        return {"status": "ambiguous"}
    status = "matched" if version in profile.observed_versions else "unqualified_firmware"
    return {"status": status, **profile.descriptor()}
