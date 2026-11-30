# Widget SDK 0.1 development preview

The provisional SDK 0.1 describes declarative widget previews. Its package
inspection tool runs offline using Python's standard library. The example
contains only a text view.

From the repository root:

```sh
python tools/widget_sdk.py example hello-widget.zip
python tools/widget_sdk.py validate hello-widget.zip
```

A read-only [local folder catalog preview](LOCAL_CATALOG.md) is also available:

```sh
python tools/widget_sdk.py catalog ./Widgets
```

It lists supported declarative ZIP packages without extraction, registration or
execution. ASCENT Control 0.43.63 scans the app-owned Widgets folder at boot. Open **WIDGET MANAGER**, choose **Open Widgets folder**, place supported ZIPs
there and choose **Rescan**. Folder opening is a Windows host action; it does not
open a package. This workflow discovers and validates packages only. It supplies
no registration, installation, activation or third-party execution. Receiver
widget deployment requires AC+ and an authorized receiver session.

The example command creates a new file and refuses to overwrite one. It produces
identical bytes on repeat builds with the same source. Keep generated archives
outside source commits. Validation reports `publisher_verified: false` and
`executable: false`; success does not mean a publisher or runtime is trusted.

Independent widget repositories can check a candidate ZIP against this exact
host revision before submitting it for integration.

```sh
python tools/widget_sdk.py check hello-widget.zip
python tools/widget_sdk.py check hello-widget.zip --sha256 "$EXPECTED_SHA256"
```

The check reports the whole archive digest and validated SDK metadata from
the same bounded read. Pass the expected digest from a separately reviewed
release record to compare it against the candidate. A successful check
establishes declarative SDK compatibility. Publisher verification and executable
widget admission are separate. Packages that carry a receiver or private
executable payload need their respective package and runtime contracts.

The provisional manifest has exactly these fields:

| Field | Meaning |
|---|---|
| schema | `ascent.widget.v0` |
| id | Stable lowercase package identity |
| version | Three-part 0.x development version |
| sdk | `0.1`, provisional compatibility contract |
| display_name | Human-readable package name |
| capabilities | Declared subset of documented host operations |
| files | Exact payload inventory with SHA-256 digests |
| view | JSON file containing a text view |

The prototype recognizes `host.version.read` as a reserved API declaration, but
has no execution dispatcher. The example requests no capabilities. Only a JSON
text view is admitted; there is no Python, JavaScript, native or WASM execution.
Future renderers must render text as text, never as HTML. Package inspection does
not extract files, install, replace, migrate or remove packages.

Validation rejects unsafe Windows/ZIP paths, case collisions, links, extra files,
duplicate JSON keys, unsupported fields, undeclared/mismatched payloads and
oversized archives. These protections are not a completed installer security
review. Atomic updates, rollback, signed provenance, user-grant persistence,
confinement and independently released end-to-end updates remain unimplemented.

## Required receiver widget lifecycle

Every widget that AC or AC+ can load onto a receiver must support **Load**,
**Update**, **Unload**, and receiver status through the SDK. This applies to
headless widgets as well as widgets with a desktop view. A receiver widget
is eligible for Load only when its version supplies a reviewed Unload
implementation and verification for the same receiver profile.

- **Load** applies the widget and its dependencies to the selected receiver.
- **Update** replaces the installed widget with a newer supported version.
- **Unload** stops the widget and removes its receiver files, services, and
  startup hooks. Shared or pre-existing dependencies stay in place. Unload
  preserves the imported ZIP in the PC's Widgets library.
- **Status** reports receiver observations for that widget and receiver. AC
  shows **Unloaded** and removes the widget's tab after verification succeeds.
  A partial failure must be reported as such. Retrying Unload must be safe.

The widget author supplies the profile-specific cleanup and proves that it
removes the widget's owned resources. The host binds every lifecycle operation
to the selected receiver and owns authorization, action labels, and status
presentation.

Run `python tools/widget_sdk.py receiver-lifecycle lifecycle.json` to check a
receiver lifecycle descriptor. The descriptor has schema
`ascent.widget.receiver-lifecycle.v1`, the widget `id` and `version`, and a
`profiles` object keyed by receiver profile. Each profile maps `load`, `update`, `unload` and
`status` to named host adapters. Adapter names contain lowercase letters,
digits and hyphens. Receiver profile names may also contain dots. Validation checks that all four are present on every
profile. The desktop must separately review and register the implementations for that exact release. AC+ checks those registrations when admitting a NetRunner receiver release.

The provisional text-view manifest does not expose these operations. NetRunner
in AC+ stops its identified processes and removes its receiver-side settings,
approved startup hook, tool backups, and temporary files. If process or file
ownership cannot be verified, including a legacy DHCP client without an owner,
the operation refuses cleanup. The reviewed Picker adapter handles Unload
on an independent MAX installation with verified, detached libraries. A
registered worker checks Picker state and requests only individually reviewed
receiver commands. The host retains receiver credentials and rechecks the
selected receiver for each command. Import keeps the verified Picker adapter
outside the catalog, so removing the library ZIP does not prevent Unload.
Picker Load uses the reviewed MAX bundle and verifies the receiver runtime after launch. Additional Picker releases and other receiver widget adapters need their own reviewed lifecycle integration.

## Reviewed first-party desktop views

Widget Manager can explicitly open the following independently distributed,
reviewed public-source bench builds.

The reviewed Tracker 0.1.4 archive opens the read-only desktop monitor
and uses the application's local Tracker status file. Its standalone
CrowPanel build and flash tools are outside this desktop view.


| Package filename | Source revision | Host scope |
| --- | --- | --- |
| `ascent-picker-bench-b2019b0.zip` | [Picker b2019b0](https://github.com/TelaMechanica/ascent-picker/commit/b2019b04bb9485cfec271e1320e5c001a2ec6896) | Host configuration, read-only offline discovery and projection |
| `ascent-netrunner-bench-5bf2b88.zip` | [NetRunner 5bf2b88](https://github.com/TelaMechanica/ascent-netrunner/commit/5bf2b882fc01fa413747da717e6fc04a20758669) | Host USB handoff draft and updated network status page |
| `ascent-picker-bench-e37f654.zip` | [Picker e37f654](https://github.com/TelaMechanica/ascent-picker/commit/e37f654dbacb2ad2076068d9a7492f241e762cb6) | Host configuration and projection |
| `ascent-netrunner-bench-ebd26a0.zip` | [NetRunner ebd26a0](https://github.com/TelaMechanica/ascent-netrunner/commit/ebd26a00890a6528a4f153f839ddd63594395a4a) | Local USB handoff draft and unavailable receiver status |

Place the exact bytes in the Widgets library, or import them through Widget
Manager. On AC+, the Widgets menu follows the selected VRX and shows its verified loaded widgets. A widget page can open its matching standalone desktop view when the reviewed ZIP is in the library. The app
verifies the whole ZIP against its trusted inventory and stages only the
reviewed host and view files. Each process serves its own loopback origin,
keeps its local settings under the app's `WidgetViewData` directory and exits
on unload or app shutdown. Opening another reviewed build for the same widget
closes its previous view. The launch supplies neither receiver parameters nor
session tokens. Receiver selection, commands and deployment require their
existing supported workflows.

This first-party admission applies to these exact archives. A passing SDK
candidate check is a declarative check and does not grant executable admission.
The installer carries the review digests and host launcher, with widget ZIPs
distributed independently.

## Service Mode boundary

`ascent_core/service_access.py` is a trusted host adapter contract. Packages must
never receive its backend, session, credentials or raw receiver commands. It
requires application-owned provider/enabled state and a current receiver binding,
and rechecks both after acquiring a session. The selected-device lock is held
through the lease. A production backend must retain verified enrollment, pinned
host keys and existing device/transport guards. The shared application now has a
separate guarded [receiver-readiness no-op](../SERVICE_MODE_LOCAL_PREPARATION.md);
that host controller is not exposed to SDK packages. This inspector has no widget
operation dispatcher and does not activate Service Mode on a receiver.

Revocation during an already running operation requires cancellation and bounded
operation semantics in the eventual backend; the lease alone does not solve that
problem. A same-user process or limited Python object API is not confinement.

## Public and private ownership

The proposed public release family has AC and an empty AC+ base using one core.
`release/product-bases.json` records this intent; it does not modify the existing
MSI or grant privileges through an edition label. Service Mode is the first AC+
capability to integrate. Widgets are optional and remain private until the
operator selects particular versions for publication. No private implementation
is imported in this scaffold.

No payment, activation licensing, account requirement or license server is added.
Distribution decisions are separate from operation authorization and the existing
source license. Publisher trust is also separate from capabilities: an open SDK
must permit independently developed packages. The production trust model remains
an explicit review decision: vendor roots, user-managed publisher trust, or a
hybrid. Development trust must never silently become production trust. A valid
signature will not authorize access to credentials or unrestricted operations.

The 0.x contract may change with documented migration notes. A stable SDK release
requires an independently authored example, production isolation findings,
per-operation authorization, updates/rollback and conformance tests. Receiver-side
third-party execution is outside this preview.

## Review follow-up: cooperative session liveness

A trusted host lease now yields `ServiceLease(session, check)`. The backend calls
`check()` before each bounded step. It observes provider/enablement or selection
changes at that boundary and refuses use after the lease closes. It cannot abort
a blocking operation or undo an already committed device change. Owned synthetic and localhost SSH
backend tests exercise this lease contract. The application's separately tested
readiness controller does not make the lease or a package manifest a widget
execution authority. The proposed open publisher-trust contract is in
PUBLISHER_TRUST.md.


## Read the local package contract

Run `python tools/widget_sdk.py contract` to get the manifest version,
accepted capability names, and view types as JSON. Use the command from
the AC source revision your widget targets. It reads no package and has
no receiver or application dependency. Its capability list describes
package validation. It confers no runtime access.
