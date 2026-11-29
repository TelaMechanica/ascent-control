"""
Layout persistence, capability provenance, and the HTTP surface behind the editor.

`tests/test_widget_layout.py` covers the geometry and schema model. This file covers
what was added for the visual editor: where an authored layout lives, and the one
model change the UI forced.

### The model change, and why it was needed

`Capabilities` answers "what does this connected runtime offer right now". It cannot
answer "has this project ever demonstrated the mechanism on hardware", and with no
adapter connected every flag reads False -- so a UI driven by the flag alone shows
runtime zoom and widget positioning identically. That is wrong in a way that matters:
zoom IS proven on the bench VRX (the engine writes through /tmp/ascent_map_zoom, clamps
to the levels in the loaded database, and the physical display repaints), while
positioning has never worked at all (`QWidget::move NOT resolved`).

So provenance is recorded separately and the two combine into three states --
`available`, `awaiting_transport`, `not_proven`. The editor can then say "proven on the
VRX, waiting on a transport" instead of calling a working feature experimental.
`test_zoom_and_position_are_not_in_the_same_state` is the point of the whole change.

### What persistence is, and is not

Saving writes JSON to this computer. It is not deployment: nothing here opens a socket
or names a device, and `/api/widgets/layout/apply` goes through the runtime adapter and
is *expected* to be refused, because `NullAdapter` refuses everything. The apply route
exists so the button reports the transport boundary's own refusal rather than a message
the page invented.
"""

import json
import os
import pathlib
import re
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runtime"))

import caddx_display_profiles as dp        # noqa: E402
import caddx_widget_config as wc           # noqa: E402
import local_settings                      # noqa: E402
import caddx_layout_store as store        # noqa: E402


def a_widget(**kw):
    kw.setdefault("id", "map-main")
    kw.setdefault("geometry", dp.Geometry(1240, 680, 600, 340))
    kw.setdefault("display_profile", "custom-1920x1080")
    return wc.Widget(**kw)


def a_layout(*widgets):
    return wc.Layout(display_profile="custom-1920x1080",
                     widgets=list(widgets) or [a_widget()])


class Isolated(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="ascent-layout-")
        self._appdata = os.environ.get("LOCALAPPDATA")
        os.environ["LOCALAPPDATA"] = str(pathlib.Path(self._tmp) / "appdata")

    def tearDown(self):
        if self._appdata is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = self._appdata
        shutil.rmtree(self._tmp, ignore_errors=True)


# ----------------------------------------------------------------------------------
# Capability provenance -- the three-state model
# ----------------------------------------------------------------------------------

class Provenance(unittest.TestCase):

    def test_proven_and_unproven_capabilities_are_not_in_the_same_state(self):
        """The whole reason provenance exists: a flag being False on THIS unit does
        not say whether the mechanism works at all. Zoom, position, resize and
        menu-hide are all bench-proven, so with no device reporting they read
        `awaiting_transport`. Opacity and live dataset selection never have been,
        so they read `not_proven`. Same False flag, different news."""
        caps = dp.Capabilities()
        for action in ("zoom", "move", "resize", "menu_hide"):
            with self.subTest(action=action, expect="awaiting_transport"):
                self.assertFalse(getattr(caps, dp.ACTION_CAPABILITY[action]))
                self.assertEqual(dp.gate_state(action, caps)["state"],
                                 dp.GATE_AWAITING_TRANSPORT)
        for action in ("opacity", "dataset"):
            with self.subTest(action=action, expect="not_proven"):
                self.assertEqual(dp.gate_state(action, caps)["state"],
                                 dp.GATE_NOT_PROVEN)

    def test_a_granted_capability_becomes_available(self):
        self.assertEqual(dp.gate_state("zoom", dp.Capabilities(dynamic_zoom=True))["state"],
                         dp.GATE_AVAILABLE)

    def test_the_hardware_proven_set_is_exactly_what_the_bench_has_shown(self):
        """The guard against claiming a capability nobody demonstrated. Adding a
        flag here REQUIRES a bench result, and the evidence string must name it.
        Grew on 2026-10-03: Phase2C-rev proved menu-hide, Phase2D proved position,
        Phase2E proved resize."""
        proven = {k for k, v in dp.CAPABILITY_PROVENANCE.items() if v["proven"]}
        self.assertEqual(proven, {"supports_custom_widgets", "dynamic_zoom",
                                  "widget_position", "widget_resize", "menu_hide"})

    def test_newly_proven_capabilities_cite_a_dated_bench_result(self):
        """A `proven: True` with hand-wavy evidence is how a stale claim gets in."""
        for flag in ("widget_position", "widget_resize", "menu_hide"):
            with self.subTest(flag=flag):
                ev = dp.CAPABILITY_PROVENANCE[flag]["evidence"]
                self.assertIn("2026-10-03", ev, f"{flag} evidence has no bench date")
                self.assertRegex(ev, r"Phase2[CDE]", f"{flag} evidence names no phase")

    def test_opacity_and_live_dataset_selection_are_still_not_claimed(self):
        """These two have NOT been demonstrated and must not drift true alongside
        the ones that were."""
        for flag in ("opacity", "map_datasets"):
            with self.subTest(flag=flag):
                self.assertFalse(dp.capability_proven(flag))

    def test_dataset_selection_is_not_claimed_from_package_loading(self):
        """Loading a package via the deploy sequence is not a live dataset call."""
        self.assertFalse(dp.capability_proven("map_datasets"))
        self.assertIn("deploy sequence",
                      dp.CAPABILITY_PROVENANCE["map_datasets"]["evidence"])

    def test_every_capability_carries_evidence(self):
        for flag, row in dp.CAPABILITY_PROVENANCE.items():
            with self.subTest(flag=flag):
                self.assertTrue(row["evidence"].strip(), flag)

    def test_both_gates_read_the_same_action_table(self):
        """`blocking` and `gate_state` cannot disagree about which flag governs what."""
        for action, flag in dp.ACTION_CAPABILITY.items():
            with self.subTest(action=action):
                self.assertEqual(dp.gate_state(action, dp.Capabilities())["capability"], flag)
                granted = dp.Capabilities(**{flag: True})
                self.assertIsNone(granted.blocking(action))

    def test_an_unknown_action_is_refused_by_both_gates(self):
        for call in (lambda: dp.Capabilities().blocking("teleport"),
                     lambda: dp.gate_state("teleport", dp.Capabilities())):
            with self.assertRaises(dp.ProfileError) as e:
                call()
            self.assertEqual(e.exception.code, "UNKNOWN_ACTION")

    def test_the_zoom_refusal_does_not_call_it_unsupported(self):
        why = dp.Capabilities().blocking("zoom")
        self.assertIn("proven on the VRX", why)
        for wrong in ("experimental", "unsupported", "not supported"):
            self.assertNotIn(wrong, why.lower(), wrong)

    def test_the_apply_plan_separates_the_two_kinds_of_blocked(self):
        plan = wc.apply_plan(a_widget(), dp.Capabilities())
        self.assertEqual({b["action"] for b in plan["awaiting_transport"]},
                         {"zoom", "move", "resize", "menu_hide"})
        self.assertEqual({b["action"] for b in plan["not_proven"]},
                         {"opacity", "dataset"})
        self.assertIn("waiting only on a runtime transport", plan["transport_note"])


# ----------------------------------------------------------------------------------
# Persistence
# ----------------------------------------------------------------------------------

class Persistence(Isolated):

    def test_the_store_sits_beside_the_other_local_settings(self):
        import vtx_nicknames
        self.assertEqual(store.store_path().parent, local_settings.config_root())
        self.assertEqual(store.store_path().parent, vtx_nicknames.store_path().parent)
        self.assertEqual(store.store_path().name, "ascent_shared_widget_layout.json")

    def test_it_reuses_the_existing_schema_rather_than_declaring_a_second(self):
        self.assertEqual(store.SCHEMA, wc.SCHEMA)
        self.assertEqual(store.SCHEMA, "ascent.widget_layout.v1")

    def test_an_empty_store_yields_an_empty_layout_not_a_placed_widget(self):
        """Placing a rectangle would be inventing a position on an unmeasured screen."""
        state = store.load()
        self.assertFalse(state["stored"])
        self.assertEqual(state["layout"].widgets, [])

    def test_save_and_load_round_trip(self):
        store.save(a_layout())
        state = store.load()
        self.assertTrue(state["stored"])
        self.assertEqual(len(state["layout"].widgets), 1)
        self.assertEqual(state["layout"].widgets[0].geometry.as_dict(),
                         {"x": 1240, "y": 680, "w": 600, "h": 340})

    def test_the_saved_document_carries_both_geometries(self):
        doc = store.save(a_layout())
        w = doc["widgets"][0]
        self.assertEqual(w["geometry_px"], {"x": 1240, "y": 680, "w": 600, "h": 340})
        self.assertAlmostEqual(w["geometry_norm"]["x"], 1240 / 1920, places=5)
        self.assertAlmostEqual(w["geometry_norm"]["h"], 340 / 1080, places=5)

    def test_it_writes_atomically_and_leaves_no_temp_file(self):
        store.save(a_layout())
        self.assertEqual(list(store.store_path().parent.glob("*.tmp")), [])

    def test_a_corrupt_canonical_store_refuses_instead_of_reviving_legacy(self):
        store.store_path().parent.mkdir(parents=True, exist_ok=True)
        store.store_path().write_text("{ not json", encoding="utf-8")
        with self.assertRaises(store.LayoutStoreError) as exc:
            store.load()
        self.assertEqual(exc.exception.code, "LAYOUT_STORE_DAMAGED")

    def test_an_unusable_widget_row_is_dropped_and_the_rest_survive(self):
        store.save(a_layout(a_widget(id="good"),
                            a_widget(id="other", geometry=dp.Geometry(0, 0, 100, 100))))
        doc = json.loads(store.store_path().read_text(encoding="utf-8"))
        doc["widgets"].append({"id": "broken", "type": "teleporter"})
        store.store_path().write_text(json.dumps(doc), encoding="utf-8")
        self.assertEqual([w.id for w in store.load()["layout"].widgets], ["good", "other"])

    def test_duplicate_widget_ids_are_refused(self):
        with self.assertRaises(store.LayoutStoreError) as e:
            store.save(a_layout(a_widget(id="map-main"), a_widget(id="map-main")))
        self.assertEqual(e.exception.code, "WIDGET_ID_DUPLICATED")

    def test_an_invalid_widget_refuses_the_whole_save(self):
        """All or nothing: a partial write would leave a layout nobody authored."""
        bad = a_widget(id="bad")
        bad.display.refresh_hz = 999
        with self.assertRaises(wc.WidgetConfigError):
            store.save(a_layout(a_widget(), bad))
        self.assertFalse(store.load()["stored"])

    def test_custom_profiles_persist_with_the_layout(self):
        custom = dp.custom_profile(1280, 720)
        store.save(wc.Layout(display_profile=custom.id, widgets=[]), [custom])
        state = store.load()
        self.assertEqual([p.id for p in state["custom_profiles"]], ["custom-1280x720"])
        self.assertIn("custom-1280x720", [p.id for p in store.available_profiles()])

    def test_a_layout_may_target_a_profile_with_no_established_resolution(self):
        """The operator may be waiting on auto-detect. It simply cannot be range-checked."""
        store.save(wc.Layout(display_profile="ascent-max-vrx", widgets=[]))
        self.assertEqual(store.load()["layout"].display_profile, "ascent-max-vrx")

    def test_the_store_names_no_device_host_or_path(self):
        store.save(a_layout(), [dp.custom_profile(1280, 720)])
        raw = store.store_path().read_text(encoding="utf-8")
        for leaked in ("COM", "192.168.", "bb_id", "serial", "LOCALAPPDATA", "/home/", "C:\\\\"):
            self.assertNotIn(leaked, raw, leaked)


class NoTransport(unittest.TestCase):

    SOURCE = (ROOT / "runtime" / "caddx_layout_store.py").read_text(encoding="utf-8")
    CODE = "\n".join(line.split("#")[0] for line in
                     re.sub(r'(?s)""".*?"""', "", SOURCE).splitlines())

    def test_the_store_holds_no_transport(self):
        for forbidden in ("socket", "urllib", "http.client", "subprocess", "serial",
                          "192.168", "wget", "ssh"):
            self.assertNotIn(forbidden, self.CODE, forbidden)

    def test_the_widget_model_still_holds_no_transport(self):
        code = (ROOT / "runtime" / "caddx_widget_config.py").read_text(encoding="utf-8")
        for forbidden in ("import socket", "urllib", "subprocess", "/dev/fb0"):
            self.assertNotIn(forbidden, code, forbidden)

    def test_no_framebuffer_path_appears_anywhere_in_the_editor(self):
        for path in (ROOT / "runtime" / "caddx_layout_store.py",
                     ROOT / "runtime" / "caddx_widget_config.py",
                     ROOT / "runtime" / "caddx_display_profiles.py",
                     ROOT / "runtime" / "www" / "app.js"):
            self.assertNotIn("/dev/fb0", path.read_text(encoding="utf-8"), str(path))


# ----------------------------------------------------------------------------------
# HTTP surface
# ----------------------------------------------------------------------------------

class Endpoints(Isolated):

    def setUp(self):
        super().setUp()
        import dev_harness
        self.dh = dev_harness
        self.server = dev_harness.AscentHTTPServer(("127.0.0.1", 0), dev_harness.Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        super().tearDown()

    def get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}") as r:
            return r.status, json.load(r)

    def post(self, path, body):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}",
                                     data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"},
                                     method="POST")
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    BODY = {"display_profile": "custom-1920x1080",
            "widgets": [{"id": "map-main", "type": "map", "enabled": True,
                         "display_profile": "custom-1920x1080",
                         "geometry_px": {"x": 1240, "y": 680, "w": 600, "h": 340},
                         "display": {"opacity": 1.0, "refresh_hz": 15,
                                     "hide_during_system_menu": True},
                         "map": {"dataset": "default", "default_zoom": 15,
                                 "show_scale": True, "show_aircraft": True,
                                 "show_waypoints": True, "show_external_objects": True}}]}

    def test_the_empty_layout_is_served_and_says_saving_is_not_deployment(self):
        status, doc = self.get("/api/widgets/layout")
        self.assertEqual(status, 200)
        self.assertFalse(doc["stored"])
        self.assertIn("needs a runtime configuration transport", doc["deployment"])

    def test_save_then_read_back(self):
        self.assertEqual(self.post("/api/widgets/layout", self.BODY)[0], 200)
        _, doc = self.get("/api/widgets/layout")
        self.assertTrue(doc["stored"])
        w = doc["widgets"][0]
        self.assertEqual(w["geometry_px"], {"x": 1240, "y": 680, "w": 600, "h": 340})
        self.assertEqual({a["action"] for a in w["apply_plan"]["awaiting_transport"]},
                         {"zoom", "move", "resize", "menu_hide"})

    def test_the_layout_route_does_not_shadow_the_capabilities_route(self):
        for path in ("/api/widgets/profiles", "/api/widgets/capabilities",
                     "/api/widgets/layout"):
            with self.subTest(path=path):
                self.assertEqual(self.get(path)[0], 200)

    def test_migrate_previews_without_committing(self):
        self.post("/api/widgets/layout",
                  {**self.BODY, "custom_profiles": [{"id": "custom-1280x720",
                                                     "name": "Custom 1280×720",
                                                     "width": 1280, "height": 720}]})
        status, m = self.post("/api/widgets/layout/migrate",
                              {"to_profile": "custom-1280x720", "mode": "scale"})
        self.assertEqual(status, 200)
        self.assertFalse(m["committed"])
        self.assertEqual(m["widgets"][0]["to"], {"x": 827, "y": 453, "w": 400, "h": 227})
        # The saved layout is untouched until commit.
        _, doc = self.get("/api/widgets/layout")
        self.assertEqual(doc["display_profile"], "custom-1920x1080")

    def test_each_adapt_mode_produces_its_own_result(self):
        self.post("/api/widgets/layout",
                  {**self.BODY, "custom_profiles": [{"id": "custom-1280x720",
                                                     "name": "Custom 1280×720",
                                                     "width": 1280, "height": 720}]})
        seen = {}
        for mode in ("keep_pixels", "scale", "recenter_fit"):
            _, m = self.post("/api/widgets/layout/migrate",
                             {"to_profile": "custom-1280x720", "mode": mode})
            seen[mode] = m["widgets"][0]["to"]
        self.assertEqual(seen["keep_pixels"], {"x": 1240, "y": 680, "w": 600, "h": 340})
        self.assertNotEqual(seen["scale"], seen["keep_pixels"])
        self.assertNotEqual(seen["recenter_fit"], seen["scale"])

    def test_migrate_commits_only_when_asked(self):
        self.post("/api/widgets/layout",
                  {**self.BODY, "custom_profiles": [{"id": "custom-1280x720",
                                                     "name": "Custom 1280×720",
                                                     "width": 1280, "height": 720}]})
        _, m = self.post("/api/widgets/layout/migrate",
                         {"to_profile": "custom-1280x720", "mode": "scale", "commit": True})
        self.assertTrue(m["committed"])
        _, doc = self.get("/api/widgets/layout")
        self.assertEqual(doc["display_profile"], "custom-1280x720")
        self.assertEqual(doc["widgets"][0]["geometry_px"],
                         {"x": 827, "y": 453, "w": 400, "h": 227})

    def test_apply_is_refused_by_the_transport_boundary_not_faked(self):
        self.post("/api/widgets/layout", self.BODY)
        status, a = self.post("/api/widgets/layout/apply", {})
        self.assertEqual(status, 200)
        self.assertFalse(a["applied"])
        self.assertEqual(a["adapter"], "null")
        self.assertIn("No VRX runtime configuration transport is connected", a["blocker"])
        self.assertEqual(a["note"], "Nothing was sent to a device.")
        self.assertEqual(a["results"][0]["applied"], [])

    def test_error_codes_and_statuses(self):
        self.post("/api/widgets/layout", self.BODY)
        for path, body, status, code in [
            ("/api/widgets/layout", {"widgets": []}, 400, "DISPLAY_PROFILE_REQUIRED"),
            ("/api/widgets/layout", {"display_profile": "x"}, 400, "WIDGETS_INVALID"),
            ("/api/widgets/layout",
             {"display_profile": "custom-1920x1080",
              "widgets": [{"id": "m", "geometry_px": {"x": 0, "y": 0, "w": 0, "h": 10}}]},
             400, "GEOMETRY_EMPTY"),
            ("/api/widgets/layout",
             {**BODY_CUSTOM_BAD}, 400, "CUSTOM_PROFILE_SIZE_INVALID"),
            ("/api/widgets/layout/migrate", {"mode": "scale"}, 400, "TARGET_PROFILE_REQUIRED"),
            ("/api/widgets/layout/migrate", {"to_profile": "nope"}, 400, "PROFILE_UNKNOWN"),
            ("/api/widgets/layout/apply", {"widget_id": "absent"}, 409, "WIDGET_NOT_FOUND"),
            ("/api/widgets/layout/nonsense", {}, 404, "UNKNOWN_LAYOUT_ACTION"),
        ]:
            with self.subTest(path=path, code=code):
                got_status, got = self.post(path, body)
                self.assertEqual(got_status, status, got)
                self.assertEqual(got["error"], code)

    def test_a_custom_resolution_is_refused_rather_than_rounded(self):
        for bad in ({"width": 1920.5, "height": 1080}, {"width": "1920", "height": 1080},
                    {"width": True, "height": 1080}):
            with self.subTest(bad=bad):
                status, got = self.post("/api/widgets/layout",
                                        {**self.BODY, "custom_profiles": [bad]})
                self.assertEqual(status, 400)
                self.assertEqual(got["error"], "CUSTOM_PROFILE_SIZE_INVALID")

    def test_the_document_never_asserts_an_ascent_panel_resolution(self):
        _, doc = self.get("/api/widgets/layout")
        for p in doc["profiles"]:
            if p["id"].startswith("ascent-"):
                with self.subTest(profile=p["id"]):
                    self.assertFalse(p["usable"])
                    self.assertNotIn("width", p)
                    self.assertEqual(p["label"], "RESOLUTION NOT ESTABLISHED")


BODY_CUSTOM_BAD = {"display_profile": "custom-1920x1080", "widgets": [],
                   "custom_profiles": [{"width": "wide", "height": 1080}]}


if __name__ == "__main__":
    unittest.main(verbosity=2)
