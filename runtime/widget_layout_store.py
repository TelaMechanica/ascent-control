"""
Host-local persistence for authored VRX screen layouts.

`caddx_widget_config` owns the document and `caddx_display_profiles` owns the target
screen and the arithmetic. Neither touches a disk, and that separation is deliberate:
the editor's model must stay usable with no store and no device at all. This module is
the third piece -- where an authored layout lives on this computer.

It sits beside the naming master and the band plans in the same fixed application-data
root, resolved through `local_settings.config_root()` rather than a path assembled
here. A layout is a **setting**, not a save artefact, so it does not follow the
configurable save directory.

**This is not deployment.** Saving a layout puts JSON in a file on this laptop.
Nothing here opens a socket, names a device or applies anything to a VRX.
Actual sending belongs to the qualified runtime adapter. The canonical shared file
is distinct from both legacy source files; migration never rewrites those originals.

Custom display profiles are stored alongside the layout, because a layout authored
against an operator-supplied resolution is meaningless without it. They are the only
resolutions this application ever holds that it did not measure, and they are recorded
as `source: custom` so they can never be mistaken for an established panel size.
"""
from __future__ import annotations

import json
import os
import threading
import tempfile
import time
from pathlib import Path

import caddx_display_profiles as dp
import caddx_widget_config as wc
import local_settings

SCHEMA = wc.SCHEMA                      # ascent.widget_layout.v1 -- one schema, not a second
STORE_FILENAME = "ascent_shared_widget_layout.json"
LEGACY_WIDGET_FILENAME = "ascent_widget_layout.json"
LEGACY_OVERLAY_FILENAME = "ascent_overlay_layout.json"
MAX_STORE_BYTES = 512 * 1024
MAX_CUSTOM_PROFILES = 24
MAX_WIDGETS = 16

_LOCK = threading.RLock()


class LayoutStoreError(ValueError):
    def __init__(self, code: str, message: str, evidence: dict | None = None):
        super().__init__(message)
        self.code = code
        self.evidence = evidence or {}


def store_path() -> Path:
    return local_settings.config_root() / STORE_FILENAME


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def default_layout() -> wc.Layout:
    """
    An empty layout, not a pre-placed widget.

    Placing a rectangle for the operator would be inventing a position on a screen
    whose resolution this project has not established. The editor offers to add one.
    """
    return wc.Layout(display_profile="custom-1920x1080", widgets=[])


# --------------------------------------------------------------------------- #
# Custom profiles
# --------------------------------------------------------------------------- #

def _custom_from_dict(d: dict):
    """One stored custom profile, or None if it is unusable. Never coerced."""
    if not isinstance(d, dict):
        return None
    try:
        width = d.get("width")
        height = d.get("height")
        if isinstance(width, bool) or isinstance(height, bool):
            return None
        p = dp.custom_profile(int(width), int(height), name=d.get("name") or None)
    except (dp.ProfileError, TypeError, ValueError):
        return None
    if isinstance(d.get("id"), str) and d["id"].strip():
        p.id = d["id"].strip()
    return p


def _custom_as_dict(p) -> dict:
    return {"id": p.id, "name": p.name, "width": p.width, "height": p.height,
            "source": "custom"}


def _read_document(path=None) -> dict | None:
    path = path or store_path()
    try:
        if path.stat().st_size > MAX_STORE_BYTES:
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _load_document(doc) -> dict:
    """
    The stored layout and its custom profiles.

    A document that cannot be read, or that carries a schema this build does not know,
    yields the default rather than raising: a corrupt settings file must not make the
    page unopenable. Individual unusable widgets are dropped, not repaired.
    """
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        return {"layout": default_layout(), "custom_profiles": [],
                "stored": False, "updated_at": None}

    customs = []
    for raw in (doc.get("custom_profiles") or [])[:MAX_CUSTOM_PROFILES]:
        p = _custom_from_dict(raw)
        if p is not None:
            customs.append(p)

    widgets = []
    for raw in (doc.get("widgets") or [])[:MAX_WIDGETS]:
        try:
            w = wc.widget_from_dict(raw)
            w.validate()
        except (wc.WidgetConfigError, dp.ProfileError):
            continue
        widgets.append(w)

    profile_id = doc.get("display_profile")
    if not isinstance(profile_id, str) or not profile_id:
        profile_id = default_layout().display_profile
    return {"layout": wc.Layout(display_profile=profile_id, widgets=widgets),
            "custom_profiles": customs, "stored": True,
            "updated_at": doc.get("updated_at")}


def load() -> dict:
    """One current store; original legacy records are never rewritten by migration."""
    with _LOCK:
        current = _read_document()
        if current is None and store_path().exists():
            raise LayoutStoreError("LAYOUT_STORE_DAMAGED",
                "The shared layout file cannot be read. Its bytes are preserved; review it before recovery. Legacy layouts were not revived.")
        if current is not None:
            if not isinstance(current, dict) or current.get('schema') != SCHEMA or not isinstance(current.get('widgets'), list):
                raise LayoutStoreError("LAYOUT_STORE_DAMAGED", "The shared layout schema is invalid; preserved for review.")
            return _load_document(current)
        legacy = _load_document(_read_document(local_settings.config_root() / LEGACY_WIDGET_FILENAME))
        overlay = _read_document(local_settings.config_root() / LEGACY_OVERLAY_FILENAME)
        legacy['migration'] = {'required': False, 'conflict': False, 'choices': []}
        if overlay is None:
            return legacy
        if not isinstance(overlay, dict) or not isinstance(overlay.get('widgets'), list):
            legacy['migration'] = {'required': True, 'conflict': True,
                'choices': ['map_layout'], 'reason': 'Legacy overlay document is damaged; preserve it for review.'}
            return legacy
        converted = []
        for raw in overlay['widgets']:
            if not isinstance(raw, dict) or raw.get('id') not in ('map', 'picker'):
                continue
            try:
                widget = wc.widget_from_dict({'id': 'map-main' if raw['id']=='map' else 'picker',
                    'type': 'map' if raw['id']=='map' else 'picker',
                    'display_profile': 'custom-1920x1080',
                    'geometry_px': {k: raw[k] for k in ('x','y','w','h')}})
                widget.validate()
                converted.append(widget)
            except (KeyError, ValueError, TypeError):
                legacy['migration'] = {'required': True, 'conflict': True,
                    'choices': ['map_layout'], 'reason': 'Legacy overlay geometry is incomplete.'}
                return legacy
        old_map = next((w for w in legacy['layout'].widgets if w.type=='map'), None)
        new_map = next((w for w in converted if w.type=='map'), None)
        conflict = bool(legacy["stored"] and old_map and new_map and (old_map.geometry != new_map.geometry or
                        legacy['layout'].display_profile != 'custom-1920x1080'))
        legacy['migration'] = {'required': True, 'conflict': conflict,
            'choices': ['map_layout', 'overlay_layout'],
            'overlay_widgets': [w.as_dict() for w in converted],
            'reason': 'Two saved layouts disagree. Choose which map placement to retain; original files remain unchanged.' if conflict else 'Import existing geometry into the shared layout. Historical overlay coordinates use a 1920×1080 authored profile, not a detected panel resolution.'}
        if not legacy['stored']:
            legacy['layout'] = wc.Layout(display_profile='custom-1920x1080', widgets=converted)
        elif not conflict:
            legacy['layout'].widgets.extend(w for w in converted if w.type=='picker')
        return legacy


def available_profiles(customs=None) -> list:
    """Built-ins plus the operator's own, with no duplicate ids."""
    if customs is None:
        customs = load()["custom_profiles"]
    seen = {p.id for p in dp.BUILTIN_PROFILES}
    extra = [p for p in customs if p.id not in seen]
    return dp.profiles(extra)


def resolve_profile(profile_id: str, customs=None):
    return dp.get_profile(profile_id, [p for p in (customs if customs is not None
                                                   else load()["custom_profiles"])
                                       if p.id not in {b.id for b in dp.BUILTIN_PROFILES}])


def save(layout: wc.Layout, custom_profiles=None) -> dict:
    """Persist a layout atomically. Validates every widget first; all or nothing."""
    if not isinstance(layout, wc.Layout):
        raise LayoutStoreError("LAYOUT_INVALID", "a Layout is required")
    if len(layout.widgets) > MAX_WIDGETS:
        raise LayoutStoreError("TOO_MANY_WIDGETS",
                               f"a layout holds at most {MAX_WIDGETS} widgets")
    ids = [w.id for w in layout.widgets]
    if len(set(ids)) != len(ids):
        raise LayoutStoreError("WIDGET_ID_DUPLICATED",
                               "two widgets share an id; ids must be unique in a layout")
    customs = list(custom_profiles or [])
    if len(customs) > MAX_CUSTOM_PROFILES:
        raise LayoutStoreError("TOO_MANY_PROFILES",
                               f"at most {MAX_CUSTOM_PROFILES} custom profiles")
    for w in layout.widgets:
        w.validate()

    # Geometry is checked against the target only when that target has an established
    # resolution. Authoring against a profile whose size is unknown is allowed -- the
    # operator may be waiting on auto-detect -- it simply cannot be range-checked.
    try:
        profile = resolve_profile(layout.display_profile, customs)
    except dp.ProfileError:
        profile = None
    if profile is not None and profile.usable:
        for w in layout.widgets:
            dp.validate_geometry(w.geometry, profile, allow_offscreen=True)

    doc = {
        "schema": SCHEMA,
        "schema_version": wc.SCHEMA_VERSION,
        "updated_at": _utc_now(),
        "display_profile": layout.display_profile,
        "custom_profiles": [_custom_as_dict(p) for p in customs],
        "widgets": [w.as_dict(profile) for w in layout.widgets],
    }
    with _LOCK:
        path = store_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = None
        try:
            # Independent processes must not share staging bytes. The existing
            # lock still owns in-process serialization; document writes retain
            # their existing last-replacement semantics across processes.
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".",
                    suffix=".tmp", mode="w", encoding="utf-8", delete=False) as handle:
                tmp = Path(handle.name)
                handle.write(json.dumps(doc, indent=2, sort_keys=True))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
            tmp = None
            if os.name != "nt":
                try:
                    directory = os.open(path.parent, os.O_RDONLY)
                    try:
                        os.fsync(directory)
                    finally:
                        os.close(directory)
                except OSError as exc:
                    raise LayoutStoreError("LAYOUT_DURABILITY_UNKNOWN",
                        "Layout file was replaced, but durable storage could not be confirmed. Read the saved layout before retrying.",
                        {"replaced": True, "durability": "unknown"}) from exc
        finally:
            if tmp is not None:
                try:
                    tmp.unlink()
                except FileNotFoundError:
                    pass
    return doc


def clear() -> None:
    with _LOCK:
        try:
            store_path().unlink()
        except OSError:
            pass


def selftest() -> None:
    assert store_path().parent == local_settings.config_root()
    assert store_path().name == STORE_FILENAME
    assert SCHEMA == "ascent.widget_layout.v1"
