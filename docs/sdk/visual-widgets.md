# Reviewed visual widgets

This development interface lets the shared display owner composite an
independent visual layer. The public build has no registered visual worker.
A local SDK preview runs exactly as before. A ZIP cannot opt into the
receiver service or execute code on the desktop.

## Release inputs

A release engineer reviews the source, both receiver variants, the desktop
view and the exact executable. Use a fresh checkout and Zig 0.14.1.
The approved SHA-256 must come from the independent review of the inputs.
Computing it from a package at import time would defeat the approval check.

```sh
python tools/compose_vision.py "$REVIEW" "$APPROVED_SHA256" "$LIBRARY" "$OUTPUT"
```

Use a new output directory outside the source tree. The approval is a JSON
object with schema `ascent.vision.approval.v1`, a short display `label` and
one to 32 `releases` from one family. Each release contains the catalog
`entry`, `worker_bytes` and `worker_sha256`. The two profiles use the same
reviewed Linux AArch64 worker, limited to 2 MiB. Versions must have distinct
worker digests so installed bytes identify a single version. The builder
adds a generated registry and catalog to the staged desktop inputs, verifies
the packages again in a fresh interpreter and writes a host kit and receipt.
The output is a build input. It cannot install or launch a receiver service.

The optional top-level approval field `frame_age_ms` is an integer from
1 to 80. Omitting it keeps the 80 ms default. Choose a shorter interval
when an old mark could outlast its source. A new approval digest and host
build are required. One bound applies to all releases in the host,
including rollback. It is recorded in the receipt and compiled into the
supervisor, exported header, standalone reader and optional display build.
A ZIP or local setting cannot extend it.

Age is measured in monotonic milliseconds from the worker's sample stamp.
An age exactly at the limit is accepted. Zero and future stamps are
invalid. The reader checks again at presentation. The owner must request
a fresh composition even for an unchanged or missing video frame. A new
limit cannot clear an already scanned frame until the owner repaints it.
This check cannot establish camera capture time, display refresh rate or
the freshness of another input.

The outer package uses the existing reviewed catalog. The provider contains
its source and file manifest and a data-only `view.json` with schema
`ascent.vision.view.v1`, `display_name`, `summary` and optional `simulation`.
The latter describes bounded percentage, toggle and select controls. Values
are local, versioned by package digest, and saved with a revision check.
They never travel to the receiver. The bundle must enumerate both
`vrx.max.wf` and `vrx.max.hf`. Each inner archive has only
`package.json`, `receiver-profile.json` and `payload/worker`.
See [synthetic examples](../../tests/vision_samples.py) for the exact layout.

## First-party image and display integration

The optional `--platform vrx.max.wf` or `--platform vrx.max.hf` flag on
`compose_vision.py` emits a matching .17 image tree and graphics SDK.
The image tree contains only the supervisor. No worker, display probe,
map, startup script, selector setting or control interface is installed
by this build. Existing builds without the flag keep the original outputs.

1. Verify the approved build receipt independently. Check its `platform`
   model, board and firmware against the image target and validate each
   file hash. Keep the desktop registration and image together. Never use
   a widget manifest as the authority for the service identity.
2. Include `platform/root` in the platform image under its existing service
   owner. Preserve widget storage on upgrade. The platform must supervise
   the fixed foreground argument vector in `platform.service` after validating
   current boot identity and mounting storage. The profile in the receipt
   is a build target and cannot establish runtime identity.
3. Link `platform/sdk/libascent_vision.a` into the application responsible
   for presentation. Include `vision_output.h` directly for C or C++. Set
   the output callbacks to replace or clear only the dedicated layer on
   the UI thread. Return 1 only after submission. Use a separate, zeroed
   context per surface and a non-overlapping scratch buffer.
4. Call `ascent_vision_tick` on every tick. Pass 1 for visible video only.
   Menus and absent video require a blank tick. The result is 1 for ink,
   0 for a blank or -1 on failure. Suppress the layer on failure until a
   later successful tick. If a frame expires or loses its lease during
   submission, the adapter requests immediate clearing.
5. Start with a blank renderer before the first Widget Manager Load.
   Verify startup from stored state without a desktop after power loss.
   Check Hide, Show and Unload across separate boots and confirm that
   an earlier boot ID cannot authorize any operation.

For Qt 5 Widgets, include `vision_qt.h` and construct an
`ascent::VisionLayer` on the GUI thread with the video widget as its
parent. The parent owns the child's lifetime. Call `tick(visible)` at
each presentation, passing false for stock UI and absent video. The child
also suppresses itself on popups, modal dialogs, suspended updates or
unsupported geometry. It takes no keyboard focus or pointer events.
The supported scale is 1 to 6 with device pixel ratio 1. The return value
describes the Qt submission, without proving scanout or encoder behavior.

This path requires a first-party application that owns its surface and
a platform image integration. It does not retrofit a running receiver.
The application must provide a real presentation result. A timer or a
worker heartbeat cannot stand in for it.

### Qt application lifecycle

When the receiver application owns both startup and the video surface,
include `vision_session.h` in the Linux Qt 5 C++17 build. Use the generated
`vision_target.h` from the matching platform SDK and link the paired static
reader. Use one session per application. It owns the layer and the supervisor,
so do not start either separately in this configuration.

```cpp
auto *session = new ascent::VisionSession(videoWidget);
if (!session->start(verifiedBoot)) {
    delete session;
    return;
}
```

The trusted caller supplies `VisionBoot` with the independently verified
model, board, firmware, current Linux boot ID without the newline and
current authorization for this display. Never populate the runtime
identity from the compiled target constants. Start on the GUI thread after
storage is ready. Keep the service directory protected. The host checks a
private executable, its owner, size, link count and SHA-256, then launches
the open file with a fixed argument list and a minimal environment.

A successful start means the process launched. While Starting, the session
waits up to three seconds for a visible supported surface and verifies the
local endpoint belongs to that child. Ready requires a successful blank
submission. Confirm the Widget Manager status separately. Call
`session->picture(true)` for each newly presented unobscured picture and
`session->picture(false)` immediately on loss or menu entry. The session
returns to idle blank ticks after image expiry. Never use a periodic timer
to assert fresh video. If authorization changes, call `session->stop()`
immediately and reacquire the trusted identity before another start.

Surface failure or service exit withdraws the layer and enters Failed.
Call stop before any deliberate retry. Normal application exit stops
the service. A parent-death signal covers abrupt exit. No automatic
restart loop or modification of another display program is involved.
The application must itself be launched by the approved platform boot
owner. This integration does not supply a stock UI or a video decoder.

## Managed display application upgrades

Use this path for an approved Linux Qt 5 application that owns the video
surface. Build the application with the staged SDK above and use
`session->startManaged(verifiedBoot)` in place of `start`. Keep the same
picture, menu, revocation and shutdown calls. Review the application
binary and the platform receipt independently. A widget package, a
standalone overlay library or a status probe cannot serve as the application.

```sh
python tools/vision_platform.py "$OUTPUT" \
  --current "$BUILD" "$RECEIPT_SHA256" "$APP" "$APP_SHA256"
```

For an upgrade include `--previous` with the same four inputs for the
approved installed release. Keep the paired desktop registration for
each release. The builder checks the board, firmware, service location,
ARM64 entry points, application binding and approved digests. The embedded
binding checks compatibility. Only independent review of the executable
can establish that it owns video and calls the SDK correctly.

Compile the generated `vision_plan.h` and `vision_platform.h` into the
trusted boot owner. Verify this build via the normal product release
process. Keep the plan out of widget storage. The data for installation
consists only of the two approved byte arrays named `display` and
`visionctl`. The release tool never starts an application.

1. Mount the platform storage and ensure the existing runtime directory
   is owned by the service user and protected from other writers. Hold
   the product operation lock through verification and application launch.
   Call `VisionPlatform::acquire(model, hardware, firmware, bootId, authorized)`
   with current values from the platform. Never use the plan as the
   source of runtime identity or permission.
2. For a requested installation, stop the visual application and call
   `install(displayBytes, serviceBytes)`. The manager checks the existing
   pair, hashes both inputs, reads back the staged files, syncs storage and
   publishes with Linux renameat2. A filesystem without atomic exchange
   cannot upgrade. The shared map runtime and widget files are untouched.
3. At startup call `begin()`. Only Trial, Current and Previous allow
   the boot owner to launch the approved application at
   `/usrdata/ascent/runtime/vision-v1/display`. Release the manager's
   directory lock by destroying its instance before starting the application.
   Keep platform operations serialized until startup finishes. Use the
   matching desktop registration for the selected release. Absent and
   Blocked grant no launch. Stop on any error and recheck disk state.
4. The managed session holds a shared lock and checks its own installed
   location and trial ticket. It confirms the trial after the supervisor
   owns its endpoint and the renderer accepts a blank submission. A
   repeated unconfirmed start request to the manager in the same boot
   fails closed. At the next boot an unconfirmed trial restores the
   reviewed predecessor, or returns to Absent for a first installation.
5. With the application stopped, use `rollback()` for a deliberate
   reversal. Use `retry()` after explicit review to reactivate a retained
   candidate or resume an interrupted staged exchange. Unknown files,
   mismatched pairs and damaged backups forbid the affected transition.
   Keep retained versions for recovery. This SDK does not collect old
   releases or repair unknown installations.

This is a platform build interface. It adds no remote installer command,
stock UI modification, privileged startup hook or public widget approval.
A successful trial establishes service and blank rendering readiness only.

## Optional Max renderer build

Use a local repository containing the shared display sources from
[the pinned revision](https://github.com/TelaMechanica/ascent-mapster/tree/e56042bdee66fe463365327849b4d9da0db4fd00/vrx/map_runtime/src).
This is a build input only. The operator does not need a map, running
producer or another widget to use the independent visual channel.

```sh
python tools/compose_vision.py "$REVIEW" "$APPROVED_SHA256" "$LIBRARY" "$OUTPUT" \
  --display-source "$ASCENT_DISPLAY_SOURCE"
```

The builder reads 15 Git blobs at the fixed revision and checks the tree
and content hashes. It compiles a reference library and a second version
with the visual reader. Both must export the same entry points and require
the same symbols. Ten additional C runtime bindings are optional. If any
are missing, the visual reader stays off. Both builds use Zig 0.14.1 and
the comparison uses GNU readelf.

The optional `display-probe` directory is separate from the desktop and
host ZIP. Its receipt records the input and output digests. This step
leaves the shipping startup and display digests unchanged. It never
modifies an installed library or writes to a receiver.

The directory also contains an offline `boot-check.sh` for a fixture root.
The shared Max launcher at the pinned revision skips display attachment
when Mapster is unloaded or no map is requested. The check takes the two
original decisions from those verified sources and exercises a separate
visual request before them. A platform owner must already have verified
the current profile, firmware and boot ID and started the service.
The check verifies the service and display files and asks for a cold
status with a two-second deadline. It can request a renderer before the
first worker is installed. An existing renderer needs no second request.
No map, marker change or neighboring worker is required for that path.

The check stops at the display decision. It has no code to attach a
display, launch a service or change startup. The production boot owner
still needs a trusted current identity source and an approved installation
and recovery path for the shared platform. A fixture identity cannot
qualify a receiver. Never copy the probe or its inputs to a device.

The new child uses the existing GUI thread. It takes no focus or mouse
events and has its own visibility. The owner must first confirm a full
screen with an exact integer scale of 320 by 180. The child hides on
stock menus and must receive fresh pixels when video returns. A screen
size change requires a new display owner. A valid blank tick reports
renderer availability without claiming a visible mark.

## Returning from a menu or source interruption

A covered tick or failed snapshot withdraws the last accepted publication.
When visibility returns, the reader keeps that publication blank even if
its timestamp is still fresh. A higher sequence from the same worker or
a valid newer instance can resume drawing. Repeated ticks during continuous
visibility may reuse the current fresh frame. This rule cannot detect
video loss that the owner never reports.

Rebuild consumers with the matching header and static library. The reader
context gained a withdrawal flag. Mixing a smaller context from an older
SDK with the new reader is unsupported.

## Independent graphics on a cooperating display

The staged `sdk/graphics.h` provides a C11 or C++17 registry. A trusted
application owns each zero-initialized `ac_graphics` and serializes all
calls on its display thread. The registry holds up to eight independently
removable layers. Registration is local to the application. No package
may nominate itself for a layer, choose a privileged position, supply
process addresses or replace a display library.

1. Approve the producer, assign a fresh nonzero ID per lease and choose
   `ac_graphics_config` fields in this order — ID, x, y, width, height, z,
   maximum updates per second (1–240) and lifetime in ms (1–5000).
   Call `ac_graphics_register` once. Larger z is above smaller z. Lower ID
   wins ties. Positions are clipped. Display and source sizes are at most
   1920 by 1080. The renderer scales by nearest neighbor.
2. Use `ac_graphics_tick` with Linux monotonic milliseconds before changing
   state. Call `ac_graphics_visible` to hide or show one participant. Report
   both menu and video transitions through `ac_graphics_surface` even when
   skipping a paint. Covered frames retire all publications. Resume with
   captures strictly newer than the return to visibility.
3. Verify the source generation and snapshot before `ac_graphics_publish`.
   Supply straight-alpha ARGB32 pixels, dimensions, stride **in pixels**,
   increasing sequence, original capture time and current time. A return
   of 1 borrows the immutable storage. Keep it until the next successful
   replacement, withdrawal or unregister. A rate-limited frame returns 0
   and leaves the earlier deadline intact. Use the layer's `sequence` for
   the accepted frame. The separate `seen` counter includes skipped frames.
4. Give `ac_graphics_draw` a disposable copy of the clean UI on each
   paint, including ticks without publications. Supply disjoint, validated
   storage with at least `(height - 1) * stride + width` pixels for every
   source and destination. Any existing UI coverage stays above all layers.
   The function returns 1 for composed ink, 0 for clean and -1 for error.
   Recheck visibility, authority and `ac_graphics_current` immediately
   before submitting the copy. Otherwise present the untouched original.
   After presenting, call `ac_graphics_expiry_delay_ms(&registry, now)`
   with a fresh monotonic timestamp. Arm one timer for a positive delay
   in milliseconds, repaint immediately for zero and cancel the timer for
   -1. Invalid time requests clearing first and a bounded retry once blank.
   On timer expiry repaint from a clean surface even if no producer has
   published. Rearm after the repaint. The query leaves pixels untouched.
   Physical presentation and reporting belong to the display application.
5. Call `ac_graphics_withdraw` on target loss or missed heartbeat.
   On unload, stop delivery for that lease and call `ac_graphics_unregister`
   before releasing buffers. Repaint immediately. Reject queued frames
   from prior instances at the application boundary.

The API is compiled into the application. Stage, review, upgrade and
roll back that application with its service as described above. Keep
preferences in the existing widget store. Rebuild the registry from
approved live participants at startup. This API adds no stock firmware
entry point and changes no released shared display pins.

## Display ownership

The platform owns one service, its supervised lifetime and one independent
visual channel. The service accepts a fixed set of local operations.
It admits only the worker built into its approved release table. The host
must start the service with the verified receiver profile. Workers have no
desktop callback, user-controlled command or display ownership. Admission
does not sandbox a native executable. Review the entire executable before
trusting it.

Link the kit's `libascent_vision.a` into a compatible display owner, or build
the consumer from source for that owner's C runtime. Keep one zeroed
`ascent_vision` context per surface. Call the following on every presentation
tick, including hidden, idle and lost-video ticks.

1. Call `ascent_vision_layer` on a separate straight ARGB buffer, or
   `ascent_vision_compose` on a freshly initialized opaque video buffer.
   The surface must be a 1× to 6× integer multiple of 320 by 180. Stride is
   in bytes. Pass false for video visibility when menus obscure the video.
2. A positive result has ink. A zero result requires clearing or hiding the
   previous layer. A negative result indicates invalid output geometry.
   Never reuse the last painted image after an error.
3. Submit the resulting image through the existing renderer. Immediately
   call `ascent_vision_present` with its success flag. Only the display owner
   can report submission. This does not prove physical output.

The frame-v3 reader validates a three-plane snapshot, the active instance,
publication sequence, geometry and monotonic time. The 80 ms limit starts
at the producer's observation stamp. It excludes camera and transport delay
before observation. Missing, expired and withdrawn frames leave no ink.
A missing display acknowledgement blocks new loads. Acknowledgements expire
after 750 ms. A missed publication cannot extend that deadline or prove an
outline was submitted. A missed worker heartbeat withdraws the drawing lease.
The worker has up to one second from its last verified heartbeat to recover.
Hidden state survives replacement and unload.

The service limits receipt of the request, payload and final marker to
eight seconds in total. The sender also stops waiting for input when the
service disconnects. During transfer the receiver polls at most 100 ms at
a time and checks the active worker and renderer. A stalled transfer cannot
renew the deadline by sending a byte at a time.

Uploads require unnamed temporary files, a same-filesystem link and atomic
rename support in the widget store. The service verifies bytes before the
first link. If those primitives are unavailable, loading fails and the active
worker stays in place. Resume checks the active worker first. If it cannot
start, the service can exchange it with the other reviewed copy identified
in the request. Both files survive until a worker and the display are
verified. If neither works, both copies remain available for repair.
The reply and the fresh inventory must identify the same release.
With no active release, Discard incomplete install removes the verified
staging file even if the display is unavailable. With an active release
the display must return before Resume interrupted update is available.
Widget Manager shows the release verified after recovery.
Shutdown signals only the supervisor's own unreaped child, with a 500 ms grace period before
forced termination and a second bounded wait for exit.

## Optional receiver switch

An independent release approval can include an optional
`aux_channels` array alongside `worker_sha256`. List one or more unique
channel numbers in ascending order, from 5 through 16. Use only channels
reviewed for that worker. Omit the field for the original interface. No
package field, user-entered command or desktop preference can enable this
extension. The public registry remains empty.

The receiver service starts a participating worker with
`worker observe CHANNEL`. Zero means unassigned. The worker must operate
independently of the desktop and must treat missing or invalid observations
as off. Append ` aux-v1 CHANNEL PWM` before the newline of each worker
heartbeat. Report zero for no fresh sample, otherwise report an integer
between 800 and 2200 microseconds. The service requires the selected
channel on every heartbeat. Legacy workers retain their two arguments
and original heartbeat. This service supplies no serial device or output
path. A worker that needs input must independently verify its read-only
source. A stored selection is no evidence of a radio signal.

The sidebar offers the approved channels and Unassigned on a running
worker with matching identity. A confirmed operation stops that worker,
atomically persists the setting, verifies it and starts the same executable.
The service binds the selection to the worker digest. The record survives
unload. A different executable starts unassigned and can replace the
previous setting only through a new selection.

The service adds ` aux-v1 REVISION CHANNEL PWM` to the status line for
an opted-in installed release. Apply requires the previous revision and
a changed value. The response and a new inventory must both report the
next revision and requested channel. A notification lost after persistence
requires a refresh. Never retry an unconfirmed change automatically.
An unreadable or inconsistent record withdraws the drawing lease and
prevents launch. The service reports ` aux-v1 invalid` with a stopped
worker. A verified installation can still be unloaded. Unload preserves
the record for repair.

## Widget Manager

Verified receiver identity, selection, Service Mode and current boot are
required at the operation boundary. The integration targets the reviewed
Ascent VRX Max WF and HF board reports on 19.2.14 and 19.2.17. A matching
model label alone is insufficient. An unsupported host must be reported as
unavailable. No alternate widget, shell command from a package or streaming
input is used as a fallback.

Loading, updating and rolling back re-open the imported package. Showing,
hiding, recovering and unloading use the installed identity. A fresh
inventory must confirm any requested change. A missing acknowledgement
must never trigger an automatic retry of a mutation.

## Verification

Run `python -m pytest tests -q` on Linux with the project test dependencies
and a C compiler. The synthetic suite exercises package validation, actual
local HTTP settings, the manager controller, native process lifetime,
interruption, malformed and stale frames, padded surfaces, layer withdrawal
and neighbor preservation. The public suite uses no hardware.

For the optional display checks, set `ASCENT_DISPLAY_SOURCE` to the local
repository and `ZIG` to the toolchain executable. Install a C++17 compiler,
pkg-config and the Qt5 Widgets development files. Run
`python -m pytest tests/test_vision_display.py tests/test_vision_startup.py -q -rs`
and check for skips.
The suite compares two ARM64 builds and exercises the layer through real
Qt widgets offscreen at six sizes. It uses an isolated test process and
synthetic source data. Qt tests do not load the receiver library.

A release requires the supported shared display and startup builds. Verify
the service independently of every other widget, across upgrade and reboot.
Test the selected model and firmware on a stationary setup, confirm stock
menu priority, withdraw the producer, and verify no residual pixels. Verify
each HDMI and network output directly. A compositor acknowledgement cannot
show which downstream encoders include that layer.

## Headless shared display owner

The opt-in Linux C++17 host in `graphics_host.h` uses version 2 of
`graphics.h`. Recompile all participants together. The registry gained
a dirty flag and a stable ordering key. A reader returning zero can still
expire a peer. Repaint whenever the registry becomes dirty, including
after removal, and before calculating the next wait. A clock fault clears
the screen once and retries after 100 ms. Recovery requires new pixels.

1. The approved application implements `GraphicsOutput`. Submit a copy
   of the transparent overlay below stock menus. Clear only this overlay.
   Supply an exclusive, tightly packed ARGB canvas sized to the actual
   video rectangle and a bounded polling interval to `GraphicsHost`.
   Start covered. Call `surface(true)` on unobscured video and
   `surface(false)` immediately on menu entry, video loss or revocation.
2. Restore each approved widget independently using `load(layout, source)`.
   Use stable, nonzero layout IDs. Equal z values favor the lower layout ID
   even after restart. The service owns settings, worker supervision and
   verified current identities. A failed start rolls back its own resources.
   Keep all objects alive through unload or shutdown. Use `show(id, false)`
   to hide and `unload(id)` to detach before stopping that producer.
3. Call `run(fd, dispatch)` on the display thread with a trusted local
   event descriptor. Dispatch drains pending transitions and returns false
   to stop. Alternatively call `step()` after each operation or timer wake
   and schedule its returned delay. A negative delay waits for an event.
   Keep callbacks synchronous, bounded and non-reentrant. Recreate the
   host for a different clock origin or display size.
4. For approved v3 streams, link one matching frame transport. Include
   `graphics_v3_source.h` with the reviewed `ascent_frame.h` on the include
   path. Give each `GraphicsV3Source` its own `GraphicsChannel`, verified
   private publication path, reader function and pixel budget. Budget two
   buffers per producer. Only the platform can grant these inputs. The
   channel must bind the current producer to a trusted regular file and
   report zero on loss. Publication uses replacement by rename. Never
   shrink a mapped file. File metadata checks supplement the channel grant.
5. The SDK retries a concurrent copy once into non-visible storage. It keeps
   the last accepted pixels and deadline on contention. Rate limiting defers
   the copy. The v3 publication time describes the rendered graphic. Target
   timing and cross-core ordering need independent hardware qualification.

This host consumes platform callbacks. It does not install a new service,
open a physical display, grant widget code execution or replace a released
receiver package. Keep the approved archives pinned. Rebuilt desktop ZIPs
require separate review even when only the source revision changes.
