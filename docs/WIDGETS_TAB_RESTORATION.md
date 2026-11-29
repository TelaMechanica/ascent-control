# WIDGETS tab restoration — plan & status

The public build was stripped of the entire **WIDGETS tab** and its four per-widget pages
(MAPSTER, NETRUNNER, PICKER, WIDGET LAYOUT) during public-ization. This document is the
authoritative roadmap for bringing them back full-fat, with tabs that appear/disappear as
widgets load/unload. Widgets ARE meant to be public.

## Architecture (confirmed)
Widgets are maintained as their own public repos — `TelaMechanica/ascent-picker`,
`TelaMechanica/ascent-netrunner` — which ship **host-side Python modules** (imported into this
app's `runtime/`, renamed per each repo's `SOURCE_MANIFEST.json`) plus **receiver-side native
binaries**. **The tab/page UI is the HOST APP's responsibility** — it is NOT in the widget
repos. There is no generic plugin loader to build: the page UI was present in the host app and
was stripped from public `app.js`. Restoration = faithful port of that UI (plus the backend
routes and the host-module imports), using the reference host tree as the source of truth.

Reference host tree (the proven "industrial experience"): `~/ascent-consolidated-2026-10-05`
(`runtime/www/app.js` 13058 lines vs public 4628; `runtime/dev_harness.py` carries every
`/api/<widget>` route). Treat it as the port source.

Dynamic "tabs appear as widgets load/unload": `widgetHostPageAvailable(view)` checks
`state.widgetCatalog.widgets[].{host_available,enabled}`; `applyWidgetMenu()` shows each
`#widgetsMenu .nav.sub` only when visible and auto-hides the whole `#widgetsRow` group when none
are.

## Done
- **Framework** (commit in PR #77): `#widgetsRow`/`#widgetsMenu` markup; `WIDGET_VIEWS` +
  `PORTED_WIDGETS` registry; `widgetHostPageAvailable()`; auto-hiding `applyWidgetMenu()`;
  `#widgets` toggle; `pageVisible` gating; exclusion test inverted. A widget's tab is hidden
  until its page is added to `PORTED_WIDGETS`, so no broken tabs ship. Full suite 1083 passed.

## Per-widget port table (reference line ranges in ~/ascent-consolidated-2026-10-05/runtime/www/app.js)

| Widget | view | render fn | frontend closure | backend routes | host modules | coupling |
|---|---|---|---|---|---|---|
| Widget Layout | `widgetlayout` | `renderWidgetLayout` L11823 (20) | `layoutState` L8005, `reloadLayout` L8012, `reloadLayoutMap` L8023, `reloadRuntime` L8406, `bindRuntime` L8472, `renderLayoutEditor` L8502, `bindLayoutEditor` L8626, `pickerResultContext` L12087 (~650 lines, self-contained) | **MISSING — port from consolidated**: `/api/widgets/layout[/map-status]`, `/api/vrx-runtime`; modules `widget_layout_store.py`, `caddx_widget_config.py` | none | Picker (cells geometry, degrades), Fleet (nicknames) |
| Mapster | `maps` | `renderMaps` L8802 (310) | mapsState/mapsFormPanel/mapsLibraryPanel/mapsBuildPanel/mapsDeployPanel/mapsEstimatePanel/mapsPickerPanel/mapStoragePanel/cotPanel/cotState/rcZoomPanel + bindMaps/bindDeploy/bindCot/bindMapsView/bindRcZoom/initMapPicker/mapRedraw/mapSetCentre + setup* (large) | **MISSING — port from consolidated**: `/api/maps[/tile|/deploy/server]`, `/api/cot[/interfaces]`; modules `caddx_map_tiles.py` + tiles sources | from consolidated | COT, Service Mode (setup), layout |
| NetRunner | `netrunner` | `renderNetrunner` L10800 (150) | netrunnerPanel/netrunnerBootModal/bindNetrunner + the **widget-manager** closure: widgetManagerState/Card/PrimaryAction/SharedRuntime/Verified/ActionButton/ActionStatus, reloadWidgetManager, receiverReadToken | **missing**: `/api/netrunner`, `/api/netrunner/usb-handoff`, `/api/netrunner/standard[/operation]`, `/api/netrunner/rtsp-encoding` | import `netrunner_config.py`→`runtime/netrunner.py` (**note:** `network_validation.py` imports `ipaddress`, which the desktop widget import-closure `{__future__,math,re,struct}` forbids — relax or avoid) | Widget-manager deployment subsystem (receiver), Pro radio |
| Picker | `picker` | `renderPicker` L11843 (1217) | the largest page; config/fleet/layout surface is host-side (works with no receiver); switch needs connected receiver | **missing**: `/api/picker[/save|/ack|/projection|/runtime|/discover|/rc]` | import `cells_projection.py`→`runtime/caddx_picker_cells.py`, `picker_projection.py`→`runtime/caddx_picker_projection.py` (pure, `re` only — import-closure OK) | Fleet (nicknames), layout, receiver switch transport |

## Port recipe (per widget, each a green commit)
1. Port the render fn + its full transitive helper closure from the reference into public `app.js`
   (base helpers pageHead/notice/esc/kv/panel/loadingValues already exist).
2. Add the view's `state` keys to the state object; add VIEW_RELOADS entry + setNav handling.
3. Add the render fn to the `views` map; add the view to `PORTED_WIDGETS`.
4. Port the backend routes into `dev_harness.py`; import the widget repo's host modules into
   `runtime/` with `docs/SHARED_SOURCE_IMPORT.json` + `release/public-payload.json` pins (validate
   with `tools/check_public_runtime.py --widget-inventory`); port the modules' tests.
5. Allow the new `/api/<widget>` paths in `tests/public_ui_render_check.cjs` `reviewedLocalPaths`.
6. Verify: `node tests/public_ui_render_check.cjs` renders the view with no ReferenceError;
   `python3 -m pytest tests/`; `tools/check_public_runtime.py`. Re-pin locked UI.

## Reconciliation of trees (settled)
Public (`ascent-control-public`) has **NO** widget backend routes and **NO** widget runtime
modules — every widget is a full-stack port. The **consolidated tree**
`~/ascent-consolidated-2026-10-05` is the authoritative reference: its `app.js` was updated
**2026-11-26**, it carries all four widget views AND all backend routes
(`/api/picker/*`, `/api/netrunner/*`, `/api/maps[/tile|/deploy/server]`, `/api/cot`,
`/api/widgets/layout[/map-status]`, `/api/vrx-runtime`), and it is internally self-consistent.
The firmware monorepo `/home/operator/ascent` is **stale for widgets** (app.js 2026-09-30,
`renderMaps` only, no picker/netrunner) — do NOT port widgets from it. Picker/NetRunner host
Python modules come from their repos (`ascent-picker`, `ascent-netrunner`); their page UI +
routes come from the consolidated tree.

## Recommended order
Widget Layout (frontend closure self-contained; backend `/api/widgets/layout` small;
pickerResultContext reads optional state so it degrades cleanly) → Mapster (bigger map/COT/deploy
closure) → Picker (host-side config, pure `re`-only modules, 1217-line page) → NetRunner
(widget-manager subsystem + `ipaddress` import-closure issue — do last). Backend ports are
pytest-verifiable; frontend ports are node-DOM-shim-verifiable; full runtime verification needs
the Windows app.

## Verification constraint (important)
The WPF app runs on Windows only; this workstation is WSL. Every step here is verified via the
Python suite + the node DOM-shim render checks (which execute `app.js` and catch
missing-helper/syntax errors) — **not** runtime-verified on Windows. Each widget page must be
rendered + exercised on a Windows build before the restoration is trusted. The restoration PR is
intentionally left unmerged for that reason.
