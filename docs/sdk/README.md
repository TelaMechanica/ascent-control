# Widget SDK 0.3 development preview

Build a desktop widget with Python’s standard library and a ZIP file.
You can develop and preview local views in AC or AC+ without an account,
signing key or receiver. Choose the smallest contract your view needs.

| Goal | Start here | What the host provides |
|---|---|---|
| Display a message | [SDK 0.1 text](#build-a-text-widget) | Literal text |
| Collect local input | [SDK 0.2 checklist](#build-an-interactive-checklist) | Text fields, checkboxes and window-local saves |
| Show receiver details | [SDK 0.3 profile form](#request-read-only-receiver-model-information) | An optional, user-approved AC+ catalog lookup |
| Test controls offline | [Browser demo](#run-the-offline-reference) | Simulated responses, including stale sessions |

Run `python tools/widget_sdk.py contract` from the checkout you target.
The SDK version describes the package format. Your widget has its own version.
The desktop host renders these views and runs no code from the ZIP.

## Reviewed Max integrations

[Managed SDK integration #102](https://github.com/TelaMechanica/ascent-control/pull/102)
adds a separate build path for application teams. The default worker registry
is empty. A widget manifest cannot authorize a worker or enable pilot input.

- **[Visual layer](visual-widgets.md#release-inputs)** — Review the worker and
  package for Max WF and HF, then compose the host kit. The application owns
  the display and removes expired frames. The standard visual service can
  observe an approved switch.
- **[Managed input](pilot-input.md#building-a-first-party-managed-input-release)** —
  The optional first-party build pairs an approved worker with a supervisor
  and owner library. Settings apply to the reviewed release and launch.
  The application owns the original input and dispatch. Missing or stale
  evidence leaves control manual. The precompiled ABI 2 host requires the
  default frame lifetime. A visual host built from source can use a shorter
  lifetime for display frames.

The kit provides build inputs. Receiver installation, production input
forwarding and hardware qualification remain separate work.
[PR #103](https://github.com/TelaMechanica/ascent-control/pull/103) proposes
optional 19.2.17 image staging and an application-owned display adapter with
an optional Qt 5 layer. Its guest and offscreen tests cover software behavior
only.

## Build an interactive checklist

Copy [build_checklist.py](build_checklist.py) into an empty directory and run
`python build_checklist.py`. It creates `desk-checklist-1.0.0.zip` without any app
imports or network access. Move the ZIP to Downloads. From your AC checkout, run
`python tools/widget_sdk.py check "$HOME/Downloads/desk-checklist-1.0.0.zip"`.

Choose **Scan for widgets**
and **Import** in Widget Manager, then select **Desk checklist** in the sidebar.
Enter a task, tick the relevant boxes and choose **Keep checklist**. The status
counts completed fields. Return through the sidebar to see your saved values.
**Clear checklist** clears only this copy's values.

A form has type `form`, a literal `text` introduction of up to 200 characters,
a `fields` list of 1–12 entries and a `buttons` list. Each field has a `label`
and a `type` of `text` or `checkbox`. Text input is limited to 120 characters.
Provide exactly two buttons, each with a `label` and an `action`, in the order
`save`, `reset`. Labels and the form's display name must be printable, nonblank
and at most 64 characters. The host owns the controls and status. Local forms use
`sdk` set to `0.2` and an empty `capabilities` array. Choose an ID distinct from
the built-in widget IDs. Use a new version and ZIP filename for each update.

This window keeps the 16 most recent saves in memory, isolated by the exact ZIP
digest. Unsaved edits can be lost when switching pages. Closing or refreshing
the window clears saved values. A changed package starts with empty fields.
Never enter credentials. No field value is sent to a server, a receiver or the
widget author. Packages contain only the manifest and declarative view.


## Request read-only receiver model information

For an optional AC+ profile panel, change the last line of the example to
`print(build(Path.cwd(), '1.1.0', request_profile=True).name)`. This sets the
manifest SDK to `0.3` and declares exactly `["receiver.profile.read"]`. The same
local fields and buttons remain available without a receiver. Import the new ZIP
and open its sidebar page.

The host displays the package ID, version, full ZIP digest and scope above the
form. With a selected receiver and an existing AC+ Service Mode enrollment,
choose **Allow and read profile**. This permits only the selected session's
model and hardware definition lookup. **Read profile again** repeats the check.
**Revoke access** clears the grant and the displayed result. The grant is
temporary. Changing package bytes, closing the view, disabling Service Mode,
changing receiver selection or detecting a reboot invalidates it. Refresh a
stale view before granting again.

The host verifies the current receiver boot and resolves the model against its
hardware definitions. Displayed facts come from that catalog. They do not
establish live component presence. Unqualified firmware yields a warning
without hardware facts. The host renders the result directly. Form data,
receiver identifiers, credentials, raw transport and write access stay outside
this operation. No package code runs.

## Build a text widget

1. Clone the public Ascent Control repository and choose the host revision your
   widget targets. Run the commands from that checkout with Python 3.12.
2. Build the example below and validate it. The contract command reports what
   this checkout accepts. Use its schema, SDK version, and view types when
   authoring for a different host revision.
3. Choose a stable lowercase package ID, a display name, and a three-part
   development version. Edit the message in the recipe below and save it as
   `build_widget.py` in your own project. The script writes both package
   files and derives the SHA-256 digest from the exact bytes in the ZIP.
4. Place your ZIP in Downloads and choose **Scan for widgets** in Widget
   Manager. Choose **Import** next to the ZIP and select the widget in the sidebar.
   Navigation manages its desktop view automatically.
5. To try receiver-aware controls with simulated data, [run the offline
   reference](#run-the-offline-reference). It opens in a browser and needs
   no private source or receiver.

The public third-party preview accepts declarative text and forms. If the requested
widget needs executable code, live receiver data, or receiver writes, prototype
its presentation with the offline reference and describe the exact host
operation it needs. Reviewed executable widgets use separate host admission.
Keep receiver credentials and commands on the host.

From the Ascent Control checkout:

```sh
python tools/widget_sdk.py contract
python tools/widget_sdk.py example hello-widget.zip
python tools/widget_sdk.py validate hello-widget.zip
```

Save this recipe in your own project:

```python
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo

def encode(value):
    return json.dumps(value, sort_keys=True).encode("utf-8")

view = encode({"type": "text", "text": "Hello from Field Notes"})
manifest = {
    "schema": "ascent.widget.v0",
    "sdk": "0.1",
    "id": "field-notes",
    "version": "0.1.0",
    "display_name": "Field Notes",
    "capabilities": [],
    "files": {"view.json": sha256(view).hexdigest()},
    "view": "view.json",
}
with Path("field-notes.zip").open("xb") as destination, ZipFile(destination, "w") as archive:
    for name, content in (("widget.json", encode(manifest)), ("view.json", view)):
        entry = ZipInfo(name)
        entry.external_attr = 0o100644 << 16
        archive.writestr(entry, content)
```

Run the recipe in your project, then use the SDK from the public checkout to
validate the output. For a handoff, send the ZIP, the target AC revision,
the digest printed by `check`, and any required host operation.

```sh
python build_widget.py
python /path/to/ascent-control/tools/widget_sdk.py check field-notes.zip
```

A read-only [local folder catalog preview](LOCAL_CATALOG.md) is also available:

```sh
python tools/widget_sdk.py catalog ./Widgets
```

The CLI catalog lists supported declarative ZIP packages in a folder without
extracting or loading them. Use it to check discovery when the desktop app is
unavailable. Widget Manager imports packages. Selecting a sidebar entry loads its view.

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
| version | Widget release in numeric major.minor.patch form, independent of the SDK revision. Use at most 64 ASCII characters. |
| sdk | `0.1` for legacy text, `0.2` for local views, `0.3` for profile forms |
| display_name | Human-readable package name |
| capabilities | Declared subset of documented host operations |
| files | Exact payload inventory with SHA-256 digests |
| view | JSON file containing a literal text view or local form |

The prototype recognizes `host.version.read` as a reserved API declaration, but
has no execution dispatcher. The local examples request no capabilities. The
optional 0.3 profile example requests a single host-rendered read. The host
renders the JSON view using literal text and fixed controls. It does not execute
Python, JavaScript, native code or WASM supplied by a declarative package. Package inspection does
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

AC and AC+ share a core. AC+ offers Service Mode. The host checks the
selected receiver, enrollment and operation permissions independently of
the edition label. Widget packages have their own distribution and review
process.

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
[PUBLISHER_TRUST.md](PUBLISHER_TRUST.md).


## Read the local package contract

Run `python tools/widget_sdk.py contract` to get the manifest version,
accepted capability names, and view types as JSON. Use the command from
the AC source revision your widget targets. It reads no package and has
no receiver or application dependency. Its capability list describes
package validation. It confers no runtime access.

## Runtime capability observations

Use the [runtime capability JSON Schema](runtime-capabilities.schema.json) to
validate read-only status fixtures. It covers the response envelope, session
identity, and per-operation reason. A null boot ID or receiver session requires
all operations to be unavailable. The ZIP inspection command describes the
separate package contract.


Reviewed NetRunner and Picker views expose `runtime_capabilities` in their
read-only status responses. Use `GET /status` for NetRunner and
`GET /api/picker/runtime` for Picker. Picker reports `picker.select` and
`picker.config.apply` bindings separately. The `ascent.widget.runtime-capabilities.v1` document
contains a receiver session and a map from operation IDs to availability and
reason codes. The session contains `receiver_id`, `boot_id`, and the host
receipt time `observed_at_unix_ms`. An absent boot ID disables the reported
operations. Compare receiver and boot identity before reusing an observation.
Discard it when the selection or receiver boot changes.

This document describes the host binding and its observed prerequisites.
The operation handler must still verify its target, authorization and device
state at execution. The offline package contract can be queried independently.

### Receiver hardware profiles

AC and AC+ can attach an optional `receiver_profile` to the runtime document
for the observed receiver and boot. The field is omitted when the host cannot
bind a profile observation to that session. Hosts predating this extension also
omit it. Widgets can continue to read `operations` in either case.

The AC and AC+ desktop endpoint `/api/device-capabilities` also reports the model
of the selected USB receiver using the same catalog. It reads the identity
already held by the current connection. Widgets use their reviewed runtime
document for receiver and boot binding and their offered operations.

| Profile status | Meaning |
| --- | --- |
| `matched` | The host matched a model definition and recognized its firmware for that definition. |
| `unqualified_firmware` | The model is identified. Its firmware is unknown or lacks qualification for that definition. |
| `unknown` | The observations did not identify a model. |
| `ambiguous` | The observations support conflicting definitions. |

Ascent VRX, Ascent VRX Max WF and Ascent VRX Max HF target 19.2.14 and 19.2.17. Ascent VRX Pro stays on
18.21.10. Matching an Ascent VRX Max target lets
widgets use the shared Ascent VRX Max platform references. HF 19.2.17 has no live
board-specific qualification in this catalog. Check operation availability
separately for each session.

Both identified outcomes carry `family`, `definition_id` and
`definition_revision`. A `variant` string gives the variant when resolved.
The field can be absent or null. Unknown and ambiguous observations carry
only their status. Treat the definition ID and revision as opaque strings.
A future definition can describe a family or variant your widget has never seen.
The host owns the model catalog. To inspect the definitions packaged with a
source revision offline, run `python tools/widget_sdk.py profiles` in that
checkout.

An identified model can also carry `service_client_key_type`. This is the
host’s preferred client key algorithm for that model. The host checks
compatibility when selecting an algorithm for a Service Mode credential. The current values are `ecdsa` and `ed25519`. An older host
can omit it. A widget can display a recognized value and ignore a missing or
unrecognized one. The host verifies existing enrollment and current access
independently. Use the named operation offer to decide whether to show a
control.

Use the [reference consumer](runtime_reference.py) to scope both the model
and the operation to the current selection. Here `request_generation` was
captured when the request began, while the other context values come from
the widget's current selection at response time.

```python
from runtime_reference import receiver_hardware, receiver_profile, scan_control

observation = status_reply.get('runtime_capabilities')
context = dict(request_generation=request_generation, current_generation=current_generation,
               receiver=selected_receiver_id, boot=selected_boot_id)
model = receiver_profile(observation, **context)
hardware = receiver_hardware(observation, **context)
scan_available, scan_reason = scan_control(observation, **context)
```

`model` supplies descriptive metadata and can be `None`. Use `scan_available`
and `scan_reason` to offer Scan. On selection change or reboot, discard the
old observation and read the host again. Hardware support, live state, edition
policy and authorization remain separate inputs to operation handling.

The embedded NetRunner status document may also carry
`observed_access_point: {"interface":"wlan0","state":"enabled"}` for an Ascent VRX Max
receiver. This live field requires a current hostapd status reply on the
persistent AP control socket and a verified receiver boot. Missing evidence
leaves the AP state unknown. Use the runtime capability document for available
actions. AP ownership and saved startup settings are separate observations.

### Receiver hardware inventory

Use `python tools/widget_sdk.py hardware` to inspect the packaged inventory
offline. A reviewed host may attach `receiver_hardware` alongside
`receiver_profile` in the runtime observation. Its schema is
`ascent.receiver-hardware.v1`. Its opaque `definition_id` and
`definition_revision` must exactly match the accompanying identified profile.
The reference consumer checks both values and the current receiver, boot and
request generation. A missing inventory, a mismatched revision or an
unidentified receiver yields `None`. Older hosts can omit the field.

Each entry in `facts` has a `kind`, a string `value`, an evidence `basis` and
an opaque `evidence` identifier. Optional `firmware`, `board` and `role`
strings describe the scope of that fact. Keep these qualifiers with the value
when displaying it. A widget can select the kinds it understands and ignore
future kinds. An empty list or an absent kind leaves that detail unknown.

For a matched model, the host combines observations for its firmware with
documented platform facts. A `family_reference` applies across the family.
Ascent VRX Max WF and HF share the RK3568, Picker RC input on UART2 and NetRunner's
AIC8800 family and aic8800_fdrv driver reference. A scoped observation takes
precedence, such as the AIC8800DC module on WF 19.2.17. Baseband and RF board
observations retain their variant scope. Read current AP state separately.

A `regional_mode_evidence` row records a past qualification. On Ascent VRX Max WF
19.2.17 the host read the FCC flag and expanded table status twice. Use a
fresh receiver observation for current state. The shared WF and HF read
path does not transfer a result between variants or authorize changes.

A board qualifier identifies the board in that source.
It does not establish that the connected unit has that board revision. The
offline catalog also includes records whose source did not establish a firmware
version. For example, `wifi_driver` identifies software, `wifi_module` identifies
an observed module and `wifi_module_family` can be less specific than either.
A `service_credential_class` records documented compatibility, while a
`service_mode_prerequisite` with basis `host_policy` describes the named host
operation. Neither reports a credential installed on the connected receiver.

For onboard flash, `storage` describes the observed medium and includes capacity
only when the source established it. `storage_controller` describes interfaces
in the firmware device tree. `storage_logical_extent` gives the size of the
addressable medium on the observed unit. Read the current mount and free-space
report for available space on a selected volume.

A recorded hardware fact describes evidence for a definition. Use live
`operations` for controls, including when a fact concerns a Service Mode
prerequisite. The host owns current selection, authorization and execution.

## Widget Manager lifecycle offers

The authenticated Widget Manager status response includes
`ascent.widget.lifecycle.v1`. It identifies the selected receiver and lists the
observed state, imported desktop package versions, verified receiver payload
version, and offered Load, Update, Unload and Rollback operations for each widget.
Its `receiver_session` identifies the receiver boot and the observation time.
The host discards the status if the receiver or boot changes during inventory.
The Picker record can carry `page_source`. A value of `receiver` requires a
bound `running` observation for the desktop shortcut. A value of
`local_preview` permits a local desktop preview. The desktop can also obtain
this preview choice from the current selection's `picker_page_source` in
`/api/device-capabilities`. NetRunner's receiver shortcut follows its bound
`present` observation, including a verified Ascent VRX handoff with unknown
payload version. A reviewed Ascent VRX Max Picker with an observed overlay visibility
can offer the corresponding `show` or `hide` operation.

An available operation carries the exact release ID and receiver payload version
for that offer. An unavailable operation carries a reason code.

Widget Manager submits an explicit confirmation, the expected receiver
identity and the offer's `expected_boot_id`. The host rejects an offer from
an earlier boot before dispatching the action. The host still validates the current receiver, release and operation
during execution. A fresh inventory read verifies the result. Importing a ZIP
establishes library presence only.

## Run the offline reference

From the root of a public AC checkout, use Python 3.12 or later:

```sh
python tools/widget_sdk.py contract
python docs/sdk/runtime_reference.py --html widget-capability-demo.html
```

The first command describes which packages the SDK validator accepts. The
second writes a browser demo and runs its Scan control policy against synthetic host
responses. It shows Scan for the selected receiver's current boot when the
host offers the action. It hides Scan for a late response, a different
receiver, a previous boot, or an absent binding. No receiver, private source,
credentials, or Python dependencies are required. Open the generated HTML file
in your browser and choose a host response to see the controls change.

Use the host's current selection and boot observation as the comparison
values. Capture a request generation when starting a read and invalidate
pending responses when starting a newer read or changing selection. Clear
cached offers during a refresh or disconnect. Keep the host reason code for
diagnostics and show an appropriate message in the widget. Repeat the check
after a transport or receiver restart. An offer controls presentation only.
The host decides whether a submitted action can run and whether its result
was verified.

For a recorded-video consumer such as Pixler, exercise the same policy with
a local recorded source and synthetic status. Keep the identity of that
recording separate from receiver and boot identity. A recorded source can
prove the widget's playback and status handling. Live Ascent VRX Max frame access
requires a separately qualified host binding.

## Tracker home elevation

The admitted Tracker desktop view owns the elevation field and its units. In AC+
the view asks its embedding host for the selected USB Ascent VRX Max's setting using
`ascent:tracker:home` window messages. Both sides check the sending window and
exact origin. The request contains a UUID `requestId` and an `action` of `read`
or `set`. A set also supplies finite `home_msl_m` in metres above mean sea
level and the opaque `revision` returned by the preceding read. The host
returns `ascent:tracker:home:result` with the same request ID. A successful
set includes `readback_verified: true`; a changed revision requires a fresh
read. The existing geoid configuration, CRSF altitude setting and receiver
service run state are preserved. Receiver credentials stay with AC+.
