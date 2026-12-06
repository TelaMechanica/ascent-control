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

## Reviewed first-party desktop views

Widget Manager can explicitly load two independently distributed, exact
public-source bench builds.

| Package filename | Source revision | Host scope |
| --- | --- | --- |
| `ascent-picker-bench-e37f654.zip` | [Picker e37f654](https://github.com/TelaMechanica/ascent-picker/commit/e37f654dbacb2ad2076068d9a7492f241e762cb6) | Host configuration and projection |
| `ascent-netrunner-bench-ebd26a0.zip` | [NetRunner ebd26a0](https://github.com/TelaMechanica/ascent-netrunner/commit/ebd26a00890a6528a4f153f839ddd63594395a4a) | Local USB handoff draft and unavailable receiver status |

Place the exact bytes in the Widgets library, or import them through Widget
Manager. Use **Load desktop view**, then open the view from Widgets. The app
verifies the whole ZIP against its trusted inventory and stages only the
reviewed host and view files. Each process serves its own loopback origin,
keeps its local settings under the app's `WidgetViewData` directory and exits
on unload or app shutdown. The launch supplies neither receiver parameters nor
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

## Presentation in the desktop shell

The host renders declarative SDK views using the application's typography and
preferences. The manifest validator requires no theme or Advanced fields.

Reviewed desktop views follow the host's Day/Night and Advanced preferences
when embedded. The parent sends `ascent:widget:presentation` with a `theme` of
`day` or `night` and a boolean `advanced`. Embeddable views accept that
message only from their parent at the expected loopback origin. Local
presentation controls belong to the standalone view. These settings confer no
receiver permissions.

## Widget Manager lifecycle offers

The authenticated Widget Manager status response includes
`ascent.widget.lifecycle.v1`. It identifies the selected receiver and lists the
observed state, imported desktop package versions, verified receiver payload
version, and offered Load, Update, Unload and Rollback operations for each widget.
Its `receiver_session` identifies the receiver boot and the observation time.
The host discards the status if the receiver or boot changes during inventory.
An available operation carries the exact release ID and receiver payload version
for that offer. An unavailable operation carries a reason code.

Widget Manager submits an explicit confirmation, the expected receiver
identity and the offer's `expected_boot_id`. The host rejects an offer from
an earlier boot before dispatching the action. The host still validates the current receiver, release and operation
during execution. A fresh inventory read verifies the result. Importing a ZIP
establishes library presence only.

### Desktop preparation and replacement

A reviewed combined ZIP already in the Widgets library can be prepared there:
the host verifies its pinned components, checks for conflicting filenames and
copies missing components without replacing different files. This does not
install or update receiver software. The PC widget tools section separately
shows the desktop package and, when known, the active desktop build. Opening or
updating a desktop view starts the selected reviewed archive. Its receiver
callbacks remain inactive during startup; if startup fails or the previous view
is handling a request, the previous view remains active. On success the old
view's callbacks are revoked and that view is closed. Other widget families and
receiver payloads are unaffected by this host operation.

This is not a general atomic data migration. The replacement process can read
or write its widget-owned PC data while starting; data migration, crash recovery,
signed remote update discovery and general automatic rollback remain separate
work. A receiver update still requires its own supported lifecycle operation and
current target, boot, package and runtime checks.

For reviewed MAX Mapster and Picker releases, receiver lifecycle operations can
read the exact pinned provider and receiver component from a verified combined
ZIP when its separate component files are absent. Availability checks do not
extract or install anything. A present but invalid component is rejected rather
than replaced or silently bypassed. This supports the existing reviewed MAX
Load and Unload operations; it does not add a receiver update transaction for
an unreviewed or newer payload.

## Independent widget requirements for developers

A widget is an independently distributed unit. Its package identifies the
widget, package version, compatible host and receiver profiles, and the exact
desktop and receiver components it contains. A package version identifies the
whole release; component versions identify the actual executable payloads and
may differ from the package version. Hashes bind component bytes to their
reviewed identities. The host must not infer installed receiver software from
the package version or from a successful desktop launch. MAX HF and MAX WF
share a MAX profile; Classic and Pro require their own declared compatibility.

The host owns Widget Manager's inventory and lifecycle. An imported package,
a running PC view and an installed or running receiver component are separate
observations. A widget must be loadable, unloadable and updatable without
replacing or stopping other widgets. Receiver update offers require an observed
target and boot, a compatible reviewed component, explicit action, bounded
activation and an observed result. Preserve settings and identify any shared
dependencies or interruptions. An unavailable or unverified update is not a
successful update. Widgets own their feature settings and must not create a
second lifecycle manager.

Widget Layout is a shared host capability. It must discover which widgets are
loaded through the Widget Manager or receiver and query their declared layout
capabilities. Each layout-capable widget exposes independently addressable UI
elements and the supported operations for each, such as moving, resizing and
opacity. The host only offers operations reported for that element, and must
bind changes to the selected receiver and current widget state. Mapster and
Picker are the current layout participants. A widget's ordinary page is not
the owner of Widget Layout.

These are developer requirements, not a claim that the open SDK already
provides a stable general-purpose receiver update or capability-discovery API.
The currently implemented reviewed lifecycle and package checks are described
above; general third-party receiver execution, signed update distribution,
atomic migrations and universal rollback remain future work.

The proposed [independent receiver update contract](RECEIVER_UPDATE_DESIGN.md)
describes the release metadata, preimage, activation, recovery and evidence
needed before a future Mapster or Picker receiver update can be offered.

## Tracker home elevation

The admitted Tracker desktop view owns the elevation field and its units. In AC+
the view asks its embedding host for the selected USB MAX's setting using
`ascent:tracker:home` window messages. Both sides check the sending window and
exact origin. The request contains a UUID `requestId` and an `action` of `read`
or `set`. A set also supplies finite `home_msl_m` in metres above mean sea
level and the opaque `revision` returned by the preceding read. The host
returns `ascent:tracker:home:result` with the same request ID. A successful
set includes `readback_verified: true`; a changed revision requires a fresh
read. The existing geoid configuration, CRSF altitude setting and receiver
service run state are preserved. Receiver credentials stay with AC+.
