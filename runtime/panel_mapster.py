"""Experimental 5D adapter for Mapster's stored-map API. No direct receiver writes."""
from copy import deepcopy


class Tilesets:
    def __init__(self, service):
        self.service = service
        self.rows = []
        self.index = 0

    def open(self, direction):
        self.rows = []
        self.index = 0
        self.previous, self.next, self.back = {
            "up": ("left", "right", "down"), "down": ("left", "right", "up"),
            "left": ("up", "down", "right"), "right": ("up", "down", "left"),
            "center": ("up", "down", "right"),
        }[direction]
        doc = self.service.map_storage_document()
        catalog = doc.get("catalog") or {}
        target = doc.get("catalog_expected_target")
        if not isinstance(target, dict) or not target or catalog.get("catalog_schema") != 1:
            return []
        self.target = deepcopy(target)
        rows = [r for r in catalog["maps"] if r.get("selectable") is True
                and r.get("id") in ("0", "1", "2", "3")
                and isinstance(r.get("token"), str) and r["token"]]
        if len({r["id"] for r in rows}) != len(rows):
            return []
        self.rows = deepcopy(rows)
        return [f"{int(r['id']) + 1}  " + str(r.get("package_name") or r.get("active_map_name")
                or r.get("name") or "Stored map")[:21] for r in rows]

    def press(self, key):
        if key == self.back:
            self.rows = []
            return "closed"
        if not self.rows:
            return "unavailable"
        if key == "center":
            row = self.rows[self.index]
            self.rows = []  # consume once, even if the call times out
            # Mapster rechecks target, id and token and waits for renderer readback.
            # This call starts the job. Never treat acceptance as activation.
            return self.service.map_select_stored({
                "expected_target": self.target, "id": row["id"], "token": row["token"]})
        self.index = (self.index + (key == self.next) - (key == self.previous)) % len(self.rows)
        return self.index
