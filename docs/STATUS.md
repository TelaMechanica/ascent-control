# Current status

## Shared display owner for #3 and #105

The original reader could advance on contention and drop a healthy picture.
A no-update poll could also expire a peer without requesting a repaint.
Version 2 stages a shared reader and headless lifecycle. Host tests cover
both copy boundaries, independent withdrawal, timer recovery, producer
replacement and menu transitions. The platform still supplies authorized
sources and output. Existing receiver and desktop release pins remain in
effect. Physical presentation and ARM ordering remain unverified.

## Graphics expiry timer for #3

The public SDK reports when the first active layer expires. C11 and C++17
checks cover a stopped layer beside a continuing one, rate limiting, menu
withdrawal and unload. The application owns the timer and physical repaint.
Receiver startup and distributed widgets are unchanged.

## Application graphics registry in #103

The optional Max SDK now stages an application-owned registry for up to
eight independently scheduled layers. Tests cover clipping, ordering,
alpha blending, menu withdrawal, expiry, rate limits and unload. Initial
host checks lacked Node and jsonschema. With both available the visual
suite passed. Keep the released shared display and startup pins unchanged.
The stock video application's integration and physical output remain open.

## Managed display upgrades in #103

The release builder pairs an independently reviewed display application
with its matching visual supervisor. The first-party boot owner can
install or exchange both files, verify a trial boot and restore the
previous release. The protected widget storage and original shared platform
remain independent. Linux tests cover interruption and explicit rollback.
The first ARM guest fixture omitted the input directories. Creating them
in the guest fixed staging. An approved application and boot owner are
still required on hardware. The receiver installer has no new live action.

## Visual recovery in #103

The shared visual reader could restore a previous outline after a brief
menu. A fixed-clock check and all six Qt scale tests reproduced it. The
reader now waits for a newer publication after coverage or snapshot loss.
The first rerun found a test reusing one frame across independent faults
and a missing Node and schema environment. With a new publication per
fault and the test dependencies available, all 209 visual checks passed.
Rebuild the SDK consumer with the matching header. The released receiver
display and its startup files remain unchanged.

## Receiver display lifecycle in #103

The Qt 5 application can supervise its matched visual service directly.
A verified runtime identity, active display permission and current boot
are required. The display stays blank until the application reports fresh
video. The native test covers actual Widget Manager service installation,
duplicate ownership, permission failure, drawing, source loss and restart.
A test argument initially conflicted with Qt session handling. The revised
ARM64 guest exercised application startup with stored widget state. No
released receiver UI binary or existing boot script changed.

## Optional visual platform image for #3

A visual build can stage a profile-specific .17 supervisor and matching
display SDK. The application-owned layer adapter clears on lost permission,
late submission, menu coverage and display failure. This change supplies
image inputs. A supported display application and a verified boot service
owner are required on the actual product. Shipping receivers are unchanged.

The initial Qt implementation expanded straight-alpha pixels before
format conversion. ARM64 emulation exposed late submissions on larger
surfaces. The adapter now premultiplies the source once before replicating
each row. Offscreen testing covered 960 by 540 through 1920 by 1080.
Installation, restart, hidden state and removal were exercised across
separate ARM64 boots with virtual storage. These checks do not establish
receiver timing, startup or physical output.

## MAX WF panel setup follow-up (#3)

On one MAX WF with AC+ 0.51.46.2, C01 reported MODE on line 1 while the receiver lacked the independent display files. Installing the files and starting the service through Manage Front Panel succeeded. A fresh status query and settings read confirmed independent ownership and the unchanged line assignment. Physical text and restart persistence remain unverified.

The desktop now explains both setup steps when the stock updater owns the panel and C01 files are absent. The render regression reproduced the missing guidance before the fix. Installation and startup still require separate confirmation.

## AC+ 0.51.46 · MAX Mapster transfer

Route oversized reviewed uploads through the existing verified stdin launcher after payload authorization. The MAX 1.2.10 engine load exceeds the direct command budget with recovery checks enabled. Preserve boot and journal checks, payload verification and single delivery.

The operator verified Mapster 1.2.10, Picker 1.2.20 and NetRunner 2.10.20 loaded together on one MAX WF running 19.2.14 with AC+ 0.51.46.2 (7de5338). Mapster reported a missing map file. The previous load failed with MAPSTER_LOAD_UNCONFIRMED. This test followed staged recovery on earlier builds. It did not exercise the entire one-button flow or verify persistence after reboot. See #3.

## AC+ 0.51.45 · MAX widget repair

Repair verifies the backup, disables shared startup and requests a receiver restart. The open manager can resume once the same transaction reports a fresh boot within five minutes. Completed cleanup returns Mapster and Picker to their normal menus, including upgrades from the 0.51.44 installation stage. Loading remains a separate operator action. Hardware validation is pending.

## AC+ 0.51.44 · guided MAX repair candidate

The shared installation has an explicit Repair action (0f8d28d). The host verifies nine program and startup files under enrollment, binds the backup to the receiver and validates the stored copy (edffe2a). The receiver journal retains the disabled startup, shared tree and mirror for rollback until the operator releases the installation paths (b3b2fe4). Requests require an active Service Mode session, an exact receiver selection and explicit confirmation for the displayed step (1b97980).

Power cycling remains manual. Maps and layout data stay in the old receiver tree. They are not included in the desktop program backup or automatically imported. Load the reviewed Mapster package and then Picker. Check both after restarting. A new platform requires its own recovery after the rollback cutoff. Host tests cover interruptions and a disposable filesystem. They cannot establish live reboot behavior or overlay compatibility. The first suite caught a missing native POST route. The host policy and its probe now include the exact repair endpoint.

## AC+ 0.51.43 · local recovery review candidate

Local scope on feature/max-legacy-recovery covers the MAX inventory and Widget Manager review (bef237e and dfb91cb), serial handback diagnostics (a58dbc1) and WebView2 GPU recovery (b448681). The legacy report exports only fixed categories. It cannot authorize removal, restore, installation or firmware changes. A shared layout requires separate ownership review and a tested rollback procedure before migration. The panel probe continues to withhold flash authorization when serial restoration is unverified. The desktop leaves the browser visible during WebView2 GPU recovery.

The first host run encountered an unset ARM tool directory and outdated UI pins. Focused rechecks passed with the tool directory configured and the two reviewed changes pinned. Retain full test and installer results with the candidate. Hardware behavior, upgrade and rollback remain unqualified. Hold publication for operator acceptance.
## Combined managed SDK review

The managed input composer and the visual display age review now share
one approval reader on the current product base. Managed ABI 2 requires
the default display age. A reviewed visual build can still compile a
shorter lifetime. The standard product registers no managed input host.

## Managed input release composition

A first-party host can now use a public [SDK command](sdk/pilot-input.md#building-a-first-party-managed-input-release)
to pair one approved worker with its supervisor, static owner library and
headers. The widget cannot grant itself input settings. The command
verifies both Max profiles and publishes only a complete stage. Physical
input ownership, installation and hardware qualification remain separate.
The ordinary visual composer remains observation only.

## Verified repeats at a split serial read

An explicit stream option compares both pieces of a split pilot packet
with a preceding complete original. Both reads remain manual. One bit
of difference anywhere vetoes continuity. Only a whole neighboring
packet can update pilot state. All 4,048 single-bit payload changes
across the 23 typed split positions withdrew the selection. The same
option cancels on a checked radio discovery ping while preserving known
framing. A fresh signal check and LOW are required after cancellation.
Tests used generated data with no physical receiver.

## Cancellation while the supervisor is receiving a picture

An ordered two-process test reproduced a supervisor disconnect when an
end signal immediately followed a picture before reset. The supervisor
now publishes only the verified end in that ordering. It still rejects
two pictures, more messages, malformed data and duplicate ends. A fresh
request waits for reset and acknowledgement. All nine orderings passed
both normal and instrumented native checks. This fixture uses no hardware.

## Split link reports on an accepted stream

The input owner can opt in to keep an existing request through two
whole channel packets separated by one split status report. The first
read stays manual. A verified report keeps its initial receipt time.
The second packet still needs a fresh independent confirmation.
A status timeout also clears the stored activation time immediately.
Generated tests cover every typed split, quality byte, single-bit
corruption, and switch cancellation on either read. The source and
physical handoff still require independent qualification.

## Crossing reports during cancellation

A synthetic two-process test reproduced the supervised service
disconnecting when a picture and an independent end signal crossed
the same cancellation. The observer now discards the picture and
its matching terminal marker. The old request is already inactive.
The owner still requires an acknowledgement within the same deadline.
Two measurements, a repeated end, a mismatched ticket or traffic
after acknowledgement still fail. All 26 ordered reset cases passed.
No hardware was used.

## Receiver input settings

The optional managed host from #93 now has a settings path through the
existing switch panel. A separate build approval binds the package, worker,
allowed channels and supervisor. An assigned channel and a fresh response
from that launch are required. The receiver verifies the new selection
and returns a different launch identifier. Checked settings remain on
the receiver until restart or a new selection. Ordinary builds omit them.

The service and sidebar tests use synthetic replies. They cover stale
targets, ambiguous changes, each axis selection and a single weight.
They do not qualify a physical input path. The controller still needs
an authorized host for the original serial input.

## Opt-in managed input supervisor

Built on the accepted-read owner in `02deee2f` (#92). A separately
compiled [supervisor](sdk/pilot-input.md#opt-in-supervisor) now checks
the approved worker, selector, axes and shared percentage. The original
reader stays independent. Settings changes, loss and teardown retire the
old selection. The default visual build has no input actions.

Native tests exercise launch, checked readback, restart, stale settings,
withdrawal and worker exit. Native and emulated ARM64 checks agree on
synthetic serial deliveries. The tests exposed a heartbeat surviving
counter exhaustion and a rolling cancellation deadline. Both were fixed.
The host still needs an authorized source and verified handoff before
physical testing. No receiver was changed.

## Returning one accepted input

The [input owner](sdk/pilot-input.md#returning-the-current-read) can
apply a verified change before the caller consumes the original read.
A second check covers concurrent withdrawal, stale pilot updates,
expired link reports and configuration changes. The caller keeps its
original count and error state. Native, sanitizer and emulated ARM64
checks passed. The released service still observes input only.

## Retaining an input boundary in simulation

The optional [read cursor](sdk/pilot-input.md#following-a-known-boundary)
follows actual read lengths from an independent boundary. It never
searches a packet body or holds a pilot packet for a later decision.
A read touching a fragment remains manual. A gap, invalid packet or
counter mismatch requires another independent boundary.

Native, sanitizer and emulated ARM64 runs passed a 7,456-window
comparison, every single-bit change to a 54-byte group and all 25 splits
with a corrupted channel checksum. Source and link verification remain
separate requirements. This adds no installed component.

## Verifying grouped simulator input

A valid link report beside a channel packet reached the lower decoder
but caused the single-frame session to retire the request. A separate
[complete-read interface](sdk/pilot-input.md#one-verified-read-per-decision)
now checks the entire delivery twice. It accepts one independently
identified channel frame with up to two adjacent link reports and leaves
those reports unchanged. Missing boundaries and multiple channel packets
cancel the request. The existing single-frame calls still reject groups.

Native, sanitized and emulated ARM64 tests passed all six layouts,
including low, training, individual and combined overrides. They checked
all 25 channel splits, every offset, invalid link evidence and mutations
before and after staging. Rebuild the simulator with the updated header.
A trusted owner must still establish framing and control the original
delivery. This adds no installed capability or hardware access.

## Confirming a staged input in the simulator

The optional session API preserves the original input while calculating
a change. The owner must verify the active binding, worker, selected
settings, link, sequence and exact input bytes again before the change
can be applied once. Any intervening event retires the proposal. The
existing immediate interface is unchanged.

Native and sanitized tests compared 3,600 staged adjustments with
independent packed bytes. They exercised eight invalid staging cases
and 37 changes between staging and confirmation. The earlier delayed
switch reproduction stayed manual. No installed capability or hardware
path changed. An embedding simulator still has to provide independent
acceptance evidence and serialize the decision. See
[confirmation requirements](sdk/pilot-input.md#confirming-the-current-input).

## Delayed switch observations in the simulator

The previous input session counted a queued low captured 4.1 ms before
withdrawal and delivered 2 ms afterward. A subsequent high could start
another request with no later low. The isolated reproduction first
produced an adjustment and now stays manual. Both the switch and the
signal check must postdate withdrawal. The owner can supply an explicit
event time between input packets.

Native and sanitized tests covered 63 timing combinations across seven
withdrawal paths, activation, idle timer polls, a sequence gap and bad
clocks. Fresh low and high still permit a new selection. The change is
limited to the simulator and its tests. Review the caller's clock and
capture evidence before relying on these results in any other setting.
See [release ordering](sdk/pilot-input.md#release-ordering).

## Separating the input simulator from the manager

The new optional relay in the Linux simulator gives the manager one
observation link to its parent and one to the supervised child. A worker
can report an interval or loss. Neither link accepts a pilot packet or
correction. The manager cannot acknowledge a reset until the worker
acknowledges it. Failure ends the connection. The parent owns the
original input independently of the manager.

The native three-process fixture passed 21 cases in 36 normal and 12
sanitized runs. The first pytest invocation skipped without a compiler
on its search path. With the reviewed compiler selected explicitly it
passed in a fresh network namespace. There is no installed service or
firmware change. Review stop ordering, signal gaps and fallback in the
embedding simulator before drawing any integration conclusions.
See [the relay contract](sdk/pilot-input.md#separate-manager-process).

## Per-launch operator preferences in the managed simulation

A second explicit test build accepts roll and yaw choices and one
percentage for the current verified observer. The trusted owner receives
the selection at launch. The worker receives no new argument. A selector
change, restart or recovery resets both axes and the weight to zero.
The desktop library, standard manager, capability registry and installer
have no new action. No radio source or forwarding interface was tested.

The synthetic suite covers competing changes, malformed requests, stale
selectors, failed relaunches and a missing reply. The first instrumented
fixture exceeded the executable size limit. Stripping compiler symbols
brought it within the unchanged limit. The privacy check identified the
literal just beyond the unsigned integer bound as a possible identifier.
The test computes that same bound from the bit width. The race test
explicitly closes an empty input pipe on each call. Its previous standard
library constant overlapped a local identity token. Normal and sanitized
tests passed.
See [the test contract](sdk/pilot-input.md#operator-choices-for-one-test-launch).

## First observation deadline in the input simulation

An asynchronous report arriving on time could expire before the next
pilot packet at `bcd3af5d`. A failing regression reproduced the issue.
The first validated report now ends the startup wait at receipt. This
changes no configured limit. The first selection still needs a pilot
packet. A second distinct measurement is still required to adjust.

The regression covers 44,004 combinations of report time and kind,
including receipt on and immediately after the deadline. An expired
picture still cancels a request. Native sanitizer and ARM64 user
emulation checks produced the same expected packet.

## Cancelling a test observation

A reply already in flight can cross a cancellation. An optional reset
and acknowledgement now allow the owner to discard one such reply
without passing it to a new request. The original unacknowledged path
still rejects stale replies. Authority ends locally before any exchange.

Nineteen new reset cases and 31 existing channel cases passed under
native sanitizers and ARM64 user emulation. They cover crossed reports,
repeated actions, malformed data, ordering, wrong identity and a fresh
request. No installed kit enables this channel.

## Managed observation simulation

A separately compiled supervisor test can bind one private interval
channel to an approved release and selector. Ordinary launches retain
their original arguments and no extra descriptors. A fresh comparison
of the synthetic ARM64 host archive against `d3190655` was byte-identical.

Eight native tests passed in five repeat runs and under address and
undefined behavior sanitizers. They exercised both profiles, ordinary
launch, assignment and revision changes, replacement, rollback, stop,
failed start, invalid status, exit, unload and descriptor counts.
A ninth test exposed a flaw in `6a9a3edb`. The display heartbeat grace
period could preserve an interval binding after an invalid report. The
first invalid inspection now retires that binding. All nine tests passed
with and without sanitizers. Ordinary visual launches keep their grace
period.

This change registers no runtime capability and provides no path for
a widget to send pilot values. The test owner has to check its own
timing and original input on every decision.

## Weighted input contract

The simulated owner now supports an optional calculation for inputs with
a measured neutral band. A small packed edit can have no effective value.
The owner can allocate the request over the reachable interval outside
the band while keeping the original percentage cap and manual opposition
rule. The zero setting retains the existing packed calculation.

An independent enumerator checked 503,367 synthetic cases on native Linux,
a static ARM64 build under user emulation and a native address and undefined
behavior sanitizer build. Four focused tests passed. The public runtime,
widget permissions and installed services are unchanged. The calculation
needs independent evidence of calibration and cannot establish movement
or physical link behavior.

## Observation lifecycle test follow-up

Two hosted test jobs, one on `f22cb743` and one on `1b2c437d`, failed
the same replacement-frame assertion. The first passed on an unchanged
rerun. A local age sweep reproduced the rejection when the replacement
passed the 80 ms cutoff. The hosted jobs did not expose that frame's age.

The replacement test now links a private monotonic clock into just its
copy of the C display consumer. It explicitly checks a valid 80 ms frame,
expiry at 81 ms, a future timestamp, a stale sequence, and a new owner
before and after the lease changes. All other native tests use the system
clock. Production source, binaries and freshness policy are unchanged.

## Supervised observation fixture

The single-input simulator in `f22cb743` assumes that its caller has
verified the current observer. A separate Linux fixture now checks one
direct child on a private inherited socket. Its messages contain request
identities and interval measurements only. The supervisor owns process
lifetime, rejects an unusable child before consuming a queued result and
never waits for a worker to read.

The owner checks the socket filesystem, domain and inode on each decision.
A socket-cookie alternative failed under ARM64 user emulation and was
discarded. The 31 process and record cases passed natively, with address and
undefined-behavior sanitizers, and in ARM64 user emulation. Tests include
stop, exit, kill, a duplicate endpoint, sender identity, extra descriptors,
malformed records and a full queue. No worker, serial service, manifest
permission or installed image changed. An approved input owner, measured
timing and actual equipment qualification are still required. See
[the simulation contract](sdk/pilot-input.md) for integration order.

## One-frame pilot input session

The timing fixture at `a7d48a4c` accepted detached observations without a
request identifier and needed a new event to notice idle expiry. The
session fixture binds an accepted input to an owner and one request,
handles idle deadlines and verifies the allowed fields on a temporary
packet before committing a change. It remains outside installed builds.

The native and emulated ARM64 tests exercise all 4,848 combinations of
channel, axis selection and integer weight, including zero. Independent
desktop decoding, malformed frames, changed inputs, worker release,
cancellation and stale observations are covered. The host is responsible
for verifying the origin of each event. No hardware was used. Review the
single-owner boundary and lifetime of the source and worker bindings
before considering an adapter to a supported input provider.

A first Linux suite run exceeded the Unix socket path limit in three
unrelated panel fixtures. A narrower diagnostic run without loopback
also failed to connect to its local test endpoints. Enabling loopback
inside the isolated namespace and using a short temporary root gave
23 passes in the panel group, then 3,107 passes and 44 skips in the
full suite. All 23 display and startup tests passed with the optional
toolchain and pinned display sources available.

## Observation timing in the pilot simulator

The read-only schedule on `53819275` can drop a continuous observation
stream when an image arrives just before expiry and the next input is
later. The optional simulation event checks both images at their actual
receipt boundary. It has no packet interface. Selection still starts
on a verified input and only another verified input can be adjusted.

The tests compare 8,001 receipt times, rejected updates, cancellation and
expiry, using generated inputs. No installed feature or hardware behavior
is implied. Review event ordering and source verification independently
before considering any consumer of the simulation contract.

## Pilot input simulation

The initial fixture assumed a current picture on the first high input.
Starting with no picture reproduced a dropped request. A verified
worker can now report an explicit startup state, bounded by an optional
owner deadline. It never changes a packet. Native and emulated ARM64
tests covered timeout, malformed reports, override, return to low
and denial of a second startup period. Missing samples still cancel.

The host fixture checks one verified in-memory input read and one recent
typed observation. The default preserves opposing stick inputs. Native
and emulated ARM64 checks covered 4,848 selector, axis and weight
combinations, 4,096 raw opposition cases, timing faults, packet integrity,
override and release. The desktop codec decoded the synthetic result.
An initial local pytest run skipped because the compiler was absent from
the test environment. It passed with the native compiler configured.
See [scope and remaining evidence](sdk/pilot-input.md). No installed
component, published package or hardware permission changed.

## Optional visual frame expiry

The visual build approval can shorten the display lifetime below the
existing 80 ms ceiling. One reviewed value covers the host and optional
display build. No registry entry or installation path was added. An
initial test used a different label from the approved sample and failed
the catalog check. Using the actual synthetic label passed all 17 cases,
including the second time check at presentation.

This change builds on `6c82f775`. The next check is a supervised display
stall on each board. Measure the interval to a clean repaint and check
both rollback and loss of the source.

## Optional receiver switch under review

The visual host now supports a release-specific switch assignment.
The local browser, desktop service and receiver supervisor check the
chosen channel and its saved revision. The worker reports observed PWM
separately. The shared serial observer and shipping startup remain
unchanged. The public registry contains no workers.

Native fixtures checked restart, rollback, stale updates, withdrawal on
invalid settings, preservation of unknown files and unload. A cold boot
check identified an incompatibility with the new status suffix. The
launcher now checks the release-specific list and insists on zero PWM
before any renderer is active. All 13 startup cases passed for the
fixture profiles. No physical signal, reboot or actuator was tested.

The host suite passed 3,113 tests and 96 subtests, with 36 skips.
Earlier runs included helper modules outside the project suite, missed
the cross assembler, picked up an incomplete host linker configuration
and exceeded the archive limit with a debug fixture. The final run used
the project test directory, a configured cross toolchain and an optimized
Linux compiler. The package limits and existing tests were unchanged.

## Receiver graphics integration under review

Changes `bd19c10` and `a2d41f4` add a build-time visual package registry,
an independent receiver service, a transparent display layer and Widget
Manager lifecycle operations. The public registry is empty. See the
[visual host contract](sdk/visual-widgets.md) for integration and test scope.

Host tests on Linux passed 3,029 cases and 96 subtests with 56 skips.
Earlier runs exposed platform-dependent ownership fixtures, an Advanced
controls assumption, and the need to review two UI pins and the new local
route. The corrections retain the product access checks. Source privacy
review also caught reserved panel sentinel literals and a stale documentation
disposition. Change `5ae9490` generates the reserved values in the panel
source and preserves their rejection. Existing installation and recovery
digests remain pinned to their released inputs.

The optional Max renderer build compiles against the shared display
source at `e56042b`. Two ARM64 builds matched. Six offscreen Qt 5.15.19
cases checked every pixel across four input changes, menu priority,
source loss, conversion failure, parent replacement and a neighboring
widget. Host compilation initially exposed fortified libc substitutions.
The test now builds the reader with the same Zig toolchain as the ARM64
module. No hardware qualification or change to a shipping installer.

In an isolated ARM64 guest, the reviewed Max launcher from the 1.2.3
receiver archive skipped the display with the map widget unloaded and
with no map requested. The optional boot check exercises an independent
request using the real service before first load and after service restart.
The guest supplied the profile and firmware. This tests the choice to
request a renderer. It does not test a hardware boot or attach the display.

Review of `9ef81ad` identified a display acknowledgement race, an unresponsive
worker shutdown failure and two local settings defects. A separate interrupted
upload test reproduced an orphaned partial file. The follow-up covers
concurrent publication, expiry, service death, failed replacement, local
settings size and retry. Tests use isolated processes and generated data.

At `ff40884`, the Linux suite passed 3,047 tests and 96 subtests with
56 skipped. The review also found a delayed shutdown when an upload stalls.
A test paused an update after 128 bytes, stopped the previous heartbeat
and reproduced a lease that survived for more than three seconds. The
follow-up keeps supervision active during the transfer, limits input to
eight seconds and explains recovery when the display host is missing.
The five transfer cases cover loss of a renderer, loss of a heartbeat,
shutdown, a slow sender and a successful update.

## Mapster desktop library import

When the embedded Mapster view opens, AC+ checks the original maps folder under the fixed application data directory. Choose **Import missing maps** to copy new SQLite files and matching manifests into `WidgetViewData/Mapster/maps`, then **Reload Mapster to see maps**. Scanning is read-only. Copying leaves originals and existing destinations untouched. Neither step deploys maps to a receiver.

Windows may return different creation and change timestamps for the same file. The importer compares file identity and checks size and modification time across the copy. A temporary Windows fixture detected and copied nine map samples with no duplicates on a second scan. The existing desktop library separately displayed nine manually migrated maps. The new installed desktop workflow still needs end-to-end qualification.

## C01 live display setup (#3)

AC+ builds with C01 support now read installed options after a verified transfer, including verification through Check transfer status. On a MAX with the stock updater, AC+ offers to install missing display files and start the verified service. Each step requires confirmation. Declining leaves the firmware installed. Resume through Refresh panel status and Read installed options. Local line and button changes still require a separate save.

A MAX WF operator confirmed NORMAL after manual installation and startup on AC+ 0.51.46.2. The integrated workflow has synthetic coverage only. Physical upgrade and reboot persistence remain unverified.

## AC+ paired camera builds · 0.51.42 testing candidate

The experimental workflow accepts separate camera and Normal Sky images for Z8, Z40 and Hub. The single-image workflow still requires the exact Normal Sky 19.2.14 base.

Offline AC+ jobs produced verified images on Normal Sky 18.21.8 with Z8 17.5.16, Z40 19.2.13 and Hub 18.21.4 subversion 6. Each job used the supplied camera and stock images, plus the documented support pack. The image checks covered file contents and metadata, container integrity, and unchanged components. Native Windows jobs passed for all three pairs and for all three single-image builds on 19.2.14. The [qualification record](../release/windows-camera-qualification.json) identifies the inputs, expected manifests and verified outputs by hash. These offline results leave physical camera operation and installation untested.

Issue #70 remains open for the exact Normal Sky 18.21.7 image. A different build number alone no longer blocks a paired attempt. The application, updater and filesystem must pass their checks on that specific pair.

**Save compatibility report** exports selected hashes, versions and check results. Share only that reviewed JSON when reporting compatibility problems. Keep firmware and build directories private.

## EdgeTX Advanced · local development

Live displays one meter per reported HID axis and uses the reported controller name to select available SVG artwork. Unidentified inputs show IN numbers until mapped. Values use the normalized 0–2048 range. The direct EdgeTX preset requires the tested 17-Slider layout. Use Advanced USB Joystick, circular cut and inversion off, CH1–17 set to Axis / Slider and remaining entries disabled. Compare all 17 readings with the active model before confirming. Map CH1–16 explicitly for the current connection. CH17 is for monitoring in this preset. AC uses its normal calibration and CRSF scaling. Check the active model again after changes, since identical USB layouts cannot distinguish models. Turn on Advanced for legacy CGC keys, channel and hop, power, passthrough and positional axis fill. Manual binding remains available in normal mode. No automatic transmission. Host checks do not qualify installed or physical output.

## Desktop night preview · local development

The Live Video window offers Off, Normal, Strong and Monochrome on supported 8-bit SDR targets. Application Settings → Image Enhancement saves the default for new sessions, initially Off. In Live → Video, choose Night Preview before opening the window or while watching. The Live selector and video window follow each other. Stop or close to return to the saved default. The effect applies only to the desktop picture. Receiver HDMI, camera settings and recordings remain outside this feature.

On Windows x64 with .NET 8, run `dotnet run --project tests/night_preview -c Release` for software D3D11 pixel checks. Append `-- "<GStreamer root>"` for a synthetic WPF playback test using the bundled runtime. It samples the target before presentation. Physical output and live latency remain unverified.

## C01 and Ownship distribution

On December 18, 2026 the release owner authorized public distribution of C01 and Ownship, including bundled AC+ installers. The original private testing restriction below is superseded. Publication review still covers the exact installer and embedded components. Record hardware qualification separately for each build and receiver profile.

## AC+ 0.51.38 Picker test

Admit Picker 1.2.20 from 561a97e alongside 1.2.19. The Max receiver files are unchanged. Test applying a hidden rack with Nickname only saved and RC disabled. Physical switching and live identity require separate checks.

## AC+ 0.51.37 panel transfer test

On Ascent VRX Max WF 19.2.17, holding Left at power-on was followed by
a verified stock 1.18.5 reply. Tracker remained paused across restart.
The desktop maintenance pause requires the recent source list to clear.
One phone can contribute multiple CoT identifiers, retained for 90 seconds.

In 0.51.36 the final staging check replaced the verified image name with
a wildcard. The updater rejected it before opening the image. The stock
display remained active. The corrected job keeps the filename read-only.
The transfer fixture now opens the actual file passed to the updater.

For this exact rejection, stay on the same receiver boot. Use Check
transfer status to reconcile the receipt, then repeat Check factory
version and Check firmware build before reviewing a new transfer.
Other ambiguous attempts remain unresolved. Never retry automatically.
Physical C01 startup, controls and recovery require separate observations.

## AC+ 0.51.36 private Max panel test

The original 0.51.36 test used a private AC+ build with C01 and Ownship.
The builder checks the fixed image and three helpers at publication and
extraction. The test package supports explicit C01 review and settings
readback on recognized factory versions. Physical recovery, installation,
animation, five button actions and four display lines remain unverified.
Mapster stored map selection still requires panel integration. Picker rack
selection is exploratory. The 0.51.36 test did not distribute firmware or artwork publicly.

Max station recovery now sends backup and unload through the same verified
input stream as restore. Long inline requests could disconnect before the
receiver ran them. Physical upgrades remain open. Advanced shows the sprite
selector. New profiles default to Mild. Panel status can be refreshed without
leaving the page. A receiver reporting too many RTSP clients now identifies
the viewer conflict in the desktop window. Live Advanced allows selection
of live.ch01, live.ch02 or live.ch03 for an identified Max on 19.2.17.
The default is live.ch01. Manual URLs are preserved. Stream availability
and simultaneous playback still need physical testing.

## AC+ 0.51.35 background staging

Ascent VRX Ground 19.2.17 can stage a verified JPEG on a writable microSD
card in Service Mode. The stock receiver applies it at the next boot.
Physical display verification is pending.

## AC+ Ownship development for Ascent VRX

Ground 19.2.17 uses the existing passive telemetry mirror and an independent
startup entry on writable storage. In Application Settings, read Ownship
before installing. Installation leaves position sharing off. The service
starts on the next boot. A missing or unverified mirror prevents installation.
Existing Max startup and migration remain separate. Physical installation,
startup and aircraft position sharing on Ascent VRX await qualification.

## AC and AC+ 0.51.16 candidate

On Ascent VRX, Widget Manager distinguishes an idle Mapster engine waiting
for a map from an unavailable runtime. A receiver display fallback remains
visible after refresh. On 19.2.17 the engine and bridge survived reboot,
but the overlay failed and RC input remains unverified. This reporting
change does not replace the receiver components.

## AC and AC+ 0.51.15 candidate

Ascent VRX shared startup now handles the stock move utility without the GNU
no-target-directory flag. Fresh Mapster installs use the 1.2.6 release record
when imported. Tracker remains in the desktop library and appears in receiver
status only on supported families when the hardware profile is known.
Physical widget installation and switching remain to be verified.

## AC and AC+ 0.51.14 candidate

Manage Fleet restores USB aircraft enrollment. Connect one aircraft, read its
ID, save its name, then power-cycle to restore USB serial. Naming does not
pair the aircraft or write firmware. Picker reads the saved fleet names.

GT Pro final verification accepts the observed serial prefix only for the
matched board, correlated port and exact 18.21.3 to 19.2.17 transition.

## AC and AC+ 0.51.13 candidate

Background identification retries a failed read after three seconds and
backs off to a maximum of thirty seconds. USB inventory polling no longer
postpones the retry. The desktop distinguishes USB timeouts from pending
identification. No firmware writes are retried by discovery.

GT Pro starting on 18.21.3 with Sky 486 V1.0-1.0 can report the generic
486 V0.0-0.0 identity during clean reboot. Require the original nonempty
serial, same firmware, correlated port, successful status and unchanged
transfer size. Final verification still requires normal identity. The
clean transition was observed on hardware. Transfer and final readback
on this build still need physical qualification.

## AC and AC+ 0.51.12 candidate

At startup and on Widget Manager scans, AC+ copies the newest verified
catalog package for each widget from Downloads to the Widgets library.
The original ZIP and previous versions stay in place. Conflicting library
files require review. This does not approve new publishers or change the VRX.
Use LOAD, UPGRADE or UNLOAD for receiver changes.

Ascent VRX can report Picker status using an older verified copy with
identical receiver files. NetRunner only offers payload changes when the
source package needed for recovery is available.

## AC and AC+ 0.51.11 candidate

Widget Manager shows the signed desktop and receiver component identities.
Compatible packages may change receiver executables on supported profiles.
Keep the previous complete import for rollback. Review, restart and import
before choosing a receiver action. Hardware qualification is pending.

## AC and AC+ 0.51.10 candidate

Widget Manager reviews signed updates against independently supplied publisher fingerprints. Approval retains compatible packages for startup. Restart and import are separate from receiver changes. Existing receiver payload restrictions remain. Tracker checks display ownership after removal and identifies the matching package required before a station upgrade. Hardware qualification is pending.

## AC and AC+ 0.51.9 candidate

The AC+ installer can bundle the verified Max Ownship service. Settings uses the installed service archive before any legacy package location. Position sharing remains off on first installation. The base edition excludes the service.

## AC and AC+ 0.51.8 candidate

Tracker confirms removal with a per-operation receipt. Picker 1.2.11 shows only the connected transmitter. Settings can install the independent Max Ownship service from its verified archive. Sharing starts disabled.

## AC and AC+ 0.51.7 candidate

Tracker 0.2.2 runs on Max HF and WF without taking the factory display port.
Tracker fields and optional 5D actions require a running Tracker on the
selected receiver. Prior packages remain identifiable for removal.

## AC and AC+ 0.51.6 candidate

The Windows host now recognizes the dedicated Widget Manager status GET
from its trusted desktop view. A transient channel failure can repeat a
status read once. Widget actions are never replayed. Tracker explains
front panel ownership. Device Info no longer displays the clock row.
Background clock recovery remains enabled.

## AC and AC+ 0.51.5 candidate

Ascent VRX Max HF and WF on 19.2.17 use the same verified external
calendar and boot hook. The earlier 19.2.14 image retains system and
PMIC time synchronization. Cold power retention requires a separate
hardware check. HF V2.1 now shares the read-only regional profile.

Tracker can prepare an empty Max widget directory on first LOAD. The
manager checks compressed storage separately and preserves existing
clock helpers. Busy status reads back off without repeating actions.

## AC and AC+ 0.51.4 candidate

Both Ascent VRX Max HF and Ascent VRX Max WF use Tracker 0.2.1 and the
Mapster Max lifecycle on 19.2.14 and 19.2.17. The host keeps the WF
0.2.0 release for recovery. Each installation still verifies the actual
receiver, package, boot session and shared dependencies. Physical widget
qualification is pending. A first Mapster LOAD on an empty Max stages the
shared files and starts the bridge. The stock display remains running. The
overlay attaches on the next normal boot.

The operator completed the HF upgrade to 19.2.17 with AC+ 0.51.3.
A separate read confirmed the original normal identity and new firmware.

## AC and AC+ 0.51.3 candidate

The Ascent VRX Max HF on 18.21.7 can report a generic Max name and a
different SDK after a clean reboot. The desktop now captures the USB
parent before reboot and uses the same profile decision as the updater.
The observed V2.1 transition requires a matching serial, firmware, USB
parent and correlated control port. The final read must identify the
original normal receiver.

The normal and clean identities were observed on hardware. Transfer and
final reboot have only been tested in simulation for this transition.

## AC and AC+ 0.51.2 candidate

This source version distinguishes the current desktop from 0.51.1.
It includes the recent Widget Manager, portable restore, receiver
selection and Max panel changes. Widget package versions stay independent.
The public build excludes the optional display package.

Installer verification and physical acceptance remain open. No new
firmware approval or release tag accompanies this version change.

## Independent display package verification

The optional Max package checks a fresh C01 build receipt before starting
the display session. The supervisor can wait for the next explicit Tracker
handoff. Desktop and private packaging now require the matching file hashes.
Startup integration, maintenance handoff and physical testing remain open.
The firmware release lists are unchanged.

## Independent display files on Max

An approved C01 build with the exact file bundle can offer a separate
installation from Read installed options. The desktop checks the selected
Max profile, running image, panel revision, boot and receiver binding.
A lost acknowledgement triggers a fresh inventory without a second upload.
The existing inspection and save controls still work without a bundle.

The public build omits the bundle. Release lists remain closed. This
change stages files only. Independent startup, maintenance handoff and
physical qualification are open. No firmware or enrollment changes.

## Independent display after Tracker removal

Widget Manager can signal a separately authorized C01 status provider
after a verified standalone Tracker unload. Updates and rollback leave
the provider alone. If startup cannot be confirmed, Widget Manager keeps
the unload result, reports the display warning and reads status again.

The combined shell and serial tests use a simulated stock process and a
pseudo-terminal. This change does not provision the provider, enable a
firmware image or qualify physical display behavior.

## Tracker loading with an independent display

At 1caeea6, an active independent status bridge could hide Tracker LOAD.
Status now recognizes a compatible bridge without interrupting the display.
Only a confirmed operation can request the port. It waits for the original
stock process to regain exclusive ownership before continuing. Unknown
owners, changed leases and missing acknowledgements stop the change.

The shell and serial fixtures cover observation and handback. The provider
requires separate provisioning and physical qualification. No firmware,
installed application or widget release changes are included.

## Widget Manager after a receiver change

At 80c03a5, switching away and back during an upgrade or rollback could
show a verified result from a different selection. Widget Manager now
checks the original session before displaying the result of a change.
If the session changed, refresh the selected receiver before deciding
what to do next. The desktop test covers a changed or missing selection
and verifies a single write. Physical qualification remains open.

## NetRunner on Ascent VRX

Widget Manager checks Wi-Fi activity with the existing microSD observation.
The installed version remains visible while the radio is busy. Turn off Wi-Fi
before changing the package. LOAD requires 5 MiB free. An idle radio and a
writable card are still required to resume an interrupted change or unload
a verified package, even when free space is low. The receiver rechecks
conditions at the time of the action. Host and simulated card tests cover
these conditions. Live card and Wi-Fi qualification remains open.

## Tracker station updates

Widget Manager accepts compatible signed Tracker station updates for
Ascent VRX Max WF without a desktop rebuild. At startup it checks
`OfficialWidgetUpdates/reviewed-tracker-v1.json` against the signed store.
The approved ZIP must keep the existing Tracker Home provider and supply
a distinct station tree and settings identity. Keep both verified packages
imported for upgrades and rollback. Receiver status requires verification
of the installed tree. Import alone does not change the reported version.

The offline tests exercise upgrade, rollback and startup failure with
simulated receiver services. Physical qualification remains open.

## AC+ Service Mode feedback

ACTIVATE SERVICE MODE displays the setup disclosure inline. A saved
enrollment on this PC does not prove that the selected receiver accepts
the key. Only successful verification for this selection displays VERIFIED.
A disconnect clears the result. The separate unqualified first-access
decision and trust checks remain in effect.

The desktop host log records activation failure stages and categories.
It excludes device identifiers, transport output and key material from
these entries. Browser and HTTP tests use simulated receivers.

## Device header and RF reads

The receiver image and name stay left-aligned as battery telemetry appears
or clears. The voltage stays on the right. In Edge the image remained at
the same offset with three simulated header widths.

A requested FCC status read now waits for pending Widget Manager reads.
Leaving Manage RF or changing receivers cancels the queued read. A busy
serial port and a recent failed frequency table read have distinct messages.
READ FREQUENCY TABLE retries just the table and checks the active connection.
No write is queued or retried. Browser fixtures cover the read ordering and
receiver changes. The original physical table failure remains unconfirmed.

## Mapster on an Ascent VRX with Industrial AC

Import Mapster 1.2.6 in Widget Manager. An active legacy engine is shown as
Legacy. Leave it running. Its original supervisor cannot unload Mapster
independently. Service Mode activation does not migrate it.

For a verified, stopped Industrial installation, LOAD starts both Mapster and
Picker under the replacement supervisor. The host verifies the shared files
and the receiver boot before switching startup records. A successful import
alone never changes the receiver version. An existing 1.2.5 installation
remains recognizable.

If a switch is interrupted, refresh the receiver status before making another
choice. Use LOAD again only when offered. The worker can recover its own
interrupted transition. Leave unknown locks, settings, keys and maps intact.
A receiver showing no action requires inspection. The host does not force a
running installation to stop.

The switch and interrupted recovery have been exercised with archived inputs
on an isolated host. Physical transition and power-loss qualification remain
open.

## Ownship in AC+ Application Settings

The host reads and saves the settings of a recognized, enrolled Ownship v1 installation independently of loaded widgets. A blank CoT callsign uses the VRX serial. A custom name changes the display name while the UID continues to include the serial. A stopped service remains stopped when saving. The startup check applies to a stopped, recognized Max provider. The existing daemon, legacy supervisor, startup owner, telemetry dependency and configuration must all match. Installation on a receiver without Ownship is outside this migration.

For migration, place the verified ascent-ownship-max-1.0.0.zip under services in the AC+ configuration directory. Save any edits first. Read Ownship, check startup and select independent startup to remove the Mapster boot dependency. The original startup hook is retained for rollback. The process stays stopped until a subsequent boot. If sharing is enabled it may then broadcast position without Mapster. Never assume that a stopped process means sharing is disabled.

After an interruption, read and check startup again. Resume or restore only from a recognized state. Do not remove an unknown lock or rerun a write on an unconfirmed response. Filesystem fixtures exercise both directions. Receiver boot and telemetry still require hardware qualification.

The configuration tests use a temporary filesystem and synthetic receiver identity. They cover serial binding, stale edits, readback and preserving the telemetry direction. The browser fixture exercises session replacement and failed saves. These checks do not establish live broadcasts, independent startup or receiver compatibility.

## Retaining signed widget releases

The [offline checker](sdk/RELEASE_CATALOG.md#retain-and-restore-signed-releases) can retain a signed release and restore an exact package to a local library. It requires an independently approved publisher fingerprint. Library admission still requires a compatible host adapter. This workflow leaves the receiver and its running version alone.

## Tracker packages and catalog verification

The distribution tool can regenerate the bundled catalog from all nine reviewed ZIPs across the four canonical widgets. This offline check does not install or launch a widget.

The [SDK checker](sdk/RELEASE_CATALOG.md) verifies catalog signatures offline
when supplied an independently trusted fingerprint. Tracker staging separates
application files from the elevation grid and operator settings. Synthetic
tests exercise first setup, migration, interruption and rollback. Widget Manager
still requires a retained archive for Tracker restoration. Neither a test
catalog nor a verified signature grants receiver access.

## Picker operation recovery

Picker configuration, dependency adoption and managed installation share an expiring receiver lock.
After a stopped operation, allow six minutes before retrying. A legacy empty lock has no known owner.
AC records it on the first attempt and can recover it after a receiver restart if the same directory
remains empty and unchanged. Do not restart during an active operation. Unknown contents remain protected.
Recheck widget status after recovery. Releasing the lock does not establish that an interrupted installation completed.

## Receiver hardware inventory

The shared catalog includes board- and firmware-scoped observations for Ascent VRX,
Ascent VRX Pro and both identified Ascent VRX Max variants. `python tools/widget_sdk.py hardware`
prints the offline catalog, including family-only observations. Hosts attach
matching historical facts to the current selection and the SDK can consume
them on an identified receiver and boot. Existing widgets retain their live
operation checks. Hardware qualification remains with the operator.

Revision 4 of the Ascent VRX, Ascent VRX Pro and Ascent VRX Max HF definitions adds scoped storage
observations. Ascent VRX reports firmware-described controller interfaces, Ascent VRX Pro
reports SPI NAND, and HF reports NAND and its observed logical extent. Ascent VRX Max WF
retains its measured flash capacity. Generic Ascent VRX Max has no verified medium.

Hardware profile revision 3 introduced the Service Mode client key type for each
identified receiver. Ascent VRX selects ECDSA P-256. Ascent VRX Pro, Ascent VRX Max, Ascent VRX Max WF and Ascent VRX Max HF
select Ed25519. The same choice applies when firmware is missing or new.
The advanced manual credential view uses the profile for its initial choice.
Individual receiver enrollment still determines which credential is trusted.

The embedded NetRunner status read can report an active Ascent VRX Max access point from
the persistent startup service's own wlan0 control socket. The receiver boot
and live radio observations must agree. The hardware profile still describes
the recorded module and driver. Each operation retains its ownership checks.

Video diagnostics also consult the shared profile and a separate stock-image
reference for the selected firmware. An unqualified model and firmware pair
leaves the reference unknown. Live streaming status requires its own evidence.

The distribution checks build Picker and NetRunner from public commits with
the same Git trees as their reviewed revisions. Each job verifies the original
commit object and the complete source tree before rebuilding. The package
importer checks the desktop and receiver archives against their pinned digests.

## Receiver model profiles in AC and AC+

Implementation `eadf0e4` adds one revisioned catalog for Ascent VRX, Ascent VRX Pro, Ascent VRX Max,
Ascent VRX Max WF and Ascent VRX Max HF. The desktop reports the selected receiver model. Reviewed
Picker and NetRunner can receive the same description for their current receiver
and boot. Widget authors can inspect the catalog offline with
`python tools/widget_sdk.py profiles`. See the [SDK contract](sdk/README.md#receiver-hardware-profiles).

The desktop captures the selected identity and its session generation together.
A material refresh, replacement or disconnect withdraws the profile from an
in-flight observation, including a swap back to the original receiver.
The host suite passed 1,314 tests with 25 skips and 96 passing subtests.
Both edition stamps passed an isolated payload check. The reviewed Picker and
NetRunner revisions passed the session fixtures. Their current standalone
checkouts still need reconciliation before repinning. Physical qualification
and release review are pending.

Widget Manager uses the shared model profile to select the Picker inventory
provider. Ascent VRX Max-specific release offers require a matching receiver session and
a positive inventory result. A missing model or conflicting identity leaves
the affected package actions unavailable. The sidebar shows receiver-owned
Picker and NetRunner pages from the same inventory used by Widget Manager.
The manager reads Picker overlay actions and their release IDs from that report.
A host-only Picker preview can open independently of receiver inventory.

## Embedded Picker recovery

The embedded Picker restores the enrolled receiver path for manual selection, the Industrial candidate-slot read behavior, one-time migration of
existing desktop preferences, and separate Ascent VRX Max overlay visibility. The reviewed
widget process resolves the aircraft and confirms target power before the host
checks the exact enrolled receiver and current fleet. The host sends one
receiver-owned switch request with no retry. The widget validates the receiver
receipt before showing the result.

The Ascent VRX Max Widget Manager visibility action changes only the receiver's
`display_hidden` flag. Normal Picker configuration Apply preserves current
receiver visibility. Ascent VRX visibility remains outside this change.

The pinned Picker ZIP passed an isolated desktop-to-host SELECT test with a
synthetic receiver receipt. The receiver and video overlay still require bench
verification. No hardware operation was performed for this recovery.

## Widget SDK contract discovery

The SDK CLI exposes the local validator contract as JSON. Validation and
runtime authorization continue to use their existing boundaries. The generated
example and validator share the same schema, manifest SDK and view type.
Conformance tests validate packages built from the discovered contract.

## 0.50.1 core test candidate

Issue #66 tracks a Windows AC prerelease for general desktop and receiver
feedback. The MSI version and runtime version are pinned to 0.50.1. Release
assets require inspection of the final installer before upload. The public
AC+ profile lacks the first-access provider, so factory-fresh one-click AC+
activation is outside the test scope.

## Ascent VRX Max HF device artwork

The exact Ascent VRX Max HF identity now uses the operator-approved Caddx PC Tool
3.0.6 C image with exact artwork provenance. The PNG matches the vendor bundle
byte-for-byte. Ascent VRX Max WF and generic Ascent VRX Max retain their existing artwork. The image
is part of the reviewed Windows publish inventory.

## Windows publish verification on pull requests

Changes to the reviewed Windows build inputs run the pinned publish and payload
verification on the hosted Windows runner. This workflow uses public downloads
and read-only repository permissions. The shared builder exits before WiX and
product MSI creation in publish-only mode.

## Widget Manager action feedback

Missing and unverified NetRunner downloads identify the exact ZIP the operator
can add or replace. Widget Manager explains changed receiver state and returns
keyboard focus to the result after an action removes its buttons. The receiver
selection, enrollment and archive verification contracts are unchanged.

## NetRunner release archive status

Widget Manager verifies each profile-approved local archive before offering
an install, update or rollback. Missing and invalid downloads have separate
status. Deployment verifies the selected archive again before it enters
receiver enrollment. The catalog preview remains independent.
The public host suite passed 1,034 tests and 55 subtests with 25 skips. An
isolated Windows publish verified all 395 pinned files, and the packaged
reader accepted a real pinned ZIP and refused its replacement with a simulated
receiver. Physical receiver behavior was outside this review.

## Windows source staging and Widget SDK regression

The Windows source-copy inventory includes the six files already listed in the
reviewed shipping payload and refreshes stale source hashes. A regression checks
that every shipped source is staged and every pinned source matches the checkout.
A separate HTTP regression verifies that a declarative preview at a pinned
NetRunner filename is refused before receiver enrollment. The focused suite
passed 47 tests. The full public host suite passed 1,033 tests and 55 subtests
with 25 skips. These changes update the build inventory and tests.

## Repeater Ethernet bind

HF Bind and MF Bind accept fresh status with either radio linked. Reverse Roles
requires both radio links to be idle. Host regression checks cover every
active/idle combination for both bind requests and refusal of Reverse Roles
with an active link. Bind acknowledgments do not verify pairing.

## Current public checkpoint

PRs #24 and #25 are merged. Public `main` contains the reviewed AC+ service-mode
foundations and non-executing widget SDK preview. The reviewed follow-up is
`8e5691c39d6b06287904bcacbf05daa024a44659`; the verified post-merge main checkpoint
is `a6d87d63887fe46ab7b956de1ed649df0f0dddcc`.

The downloadable public ASCENT Control release is 0.43.63. Its Widget Manager
inspects local SDK preview packages. Receiver widget deployment remains part of
private AC+.
See [transition status](PUBLIC_TRANSITION_STATUS.md) for the remaining work.

The operator-supplied independent follow-up review reports no blocking findings
on 8e5691c. Prior host validation was 865 tests/55 subtests with 21 compiled native
policy cases; these are host evidence, not browser isolation or hardware approval.
The privacy-cleared source snapshot was checked against 39 local identifiers with
zero known matches across 982 source/history/metadata items. CI has no private
operator denylist; every subsequent publication needs its own local check.

## Public transition cleanup validation

Tracking issue: [#26](https://github.com/TelaMechanica/ascent-control/issues/26).
The README now separates current public source from the released 0.43.62 MSI and
uses the release tag for release-build instructions. Current queue/transition docs
supersede stale publication holds without deleting historical evidence.

Synthetic HID private-configuration/inventory checks were added; runtime behavior
is unchanged. Targeted checks: 140 passed. Full host suite: 846 passed, 24 skipped,
55 subtests passed in 43.16 seconds. The first sandbox run could not open test
sockets (16 failures/55 errors); its evidence is retained locally. The unrestricted
host retest passes. Optional platform/SSH/native checks remain skipped in this
run; prior opt-in Windows/native results above are separate historical evidence.
Runtime/camera inventories, source privacy, local documentation links and whitespace
checks pass. Local privacy review uses 39 identifiers, zero known matches and the
same seven exact-current-source dispositions. No new suppression is introduced.
No browser isolation, receiver operation, production MSI or hardware PASS is claimed.

## SDK candidate compatibility check

Widget repositories can run `python tools/widget_sdk.py check ZIP` against a
pinned desktop source revision. The command uses the same SDK inspector as
desktop catalog discovery and emits the whole archive digest and validated
metadata from one immutable read. An optional `--sha256` compares that
snapshot with an independently recorded digest. A passing check establishes
declarative package compatibility. Publisher admission and executable
runtime capability require their own contracts.

## Reviewed Picker and NetRunner desktop views

The desktop can load the pinned standalone Picker e37f654 and NetRunner
ebd26a0 bench archives through Widget Manager. Each view runs as a child on
its own loopback origin. Picker works with host configuration and projection,
and NetRunner works with the host USB handoff draft. Receiver operations stay
gated. Mapster and general executable SDK admission remain separate. See the
[SDK package notes](sdk/README.md).

## Standalone widget inventory profile

Picker/Netrunner extraction now has an explicit source-inventory profile in the
existing runtime checker. Desktop checks remain the default. The profile refuses
file/hash drift, unsafe paths/links, ambiguous or escaping includes, runtime-to-test
dependencies and undeclared Python imports. Native subsets still report
release_approved:false. See STANDALONE_WIDGET_INVENTORY.md. This changes tooling,
not the shipped runtime, and does not publish any extracted widget source.

The operator-supplied independent review corroborates the r4 native-core privacy
and artifact checks; complete widgets remain NOT READY. Mapster extraction is
currently deferred. Tracking issue: #28. Standalone targeted tests: 46 passed;
combined inventory/shared-source/license/resource checks: 60 passed, 27 subtests.
Full host regression: 892 passed, 24 skipped, 55 subtests in 43.42 seconds. Desktop,
camera and tree checks pass. Actual local native-subset exports pass the explicit
profile, tree and generic/local privacy gates; they still have no release approval.
The complete-tree personal-identifier gate and outgoing history/metadata review
remain mandatory. Extra widget-only exclusions apply to candidate exports and the
new tooling delta; they do not waive ordinary product vocabulary in the old tree.
No extracted native payload, capture or private integration is in this change.

## Read-only local widget catalog preview

The operator selected catalog discovery from a local Widgets folder at startup.
This increment adds a bounded source/CLI scanner over the existing declarative
SDK ZIP inspector. It does not wire startup/UI, register/activate packages or
install receiver software. Links/reparse points/hardlinks, file/folder changes,
ambiguous identities and scan limits cannot become automatically trusted entries.
See sdk/LOCAL_CATALOG.md. Native Picker/Netrunner package composition remains open.

Initial Linux catalog/SDK checks pass. Actual Windows owned-file/junction/sharing
fixtures pass after replacing a cross-API ctime comparison with native identity/
change-time snapshots. Failed setup and ordinary-file runs remain private evidence.
A deterministic malformed-ZIP screen reproduced an uncaught negative seek value;
path/byte regressions now reject it as PackageInvalid while preserving the original
malformed-package error text. All 500 mutations are handled with no descriptor growth.
Tracking issue: #30. Final combined catalog/SDK checks: 74 passed. Full host regression
with the actual Windows catalog fixture: 925 passed, 24 skipped and 55 subtests in 41.93 seconds.
The Windows fixture passes 18 owned-file/junction/sharing cases. Runtime/camera/tree
and whitespace checks pass. Exact source/history/privacy review and source CI are
required on the frozen head. A failed-snapshot reservation regression also prevents stale reads from evading
the total byte limit. Earlier setup, Windows metadata and error-text failures
are retained locally. No startup UI, private source, receiver operation, production
MSI or executor is introduced.

## Historical checkpoint log

The entries below retain their original temporal scope. Earlier statements that
publication is held, a branch is local or PR #24 is draft are superseded by the
current checkpoint above. Earlier packaging and test counts remain historical.

The 0.43.62 maintenance candidate includes shared Ascent VRX Max Ethernet functions and
withholds the defective HD Pro tester build. See RELEASE_0.43.62.md for scope.
Local full host regression: 620 passed and 55 subtests passed. Source/privacy,
runtime inventory and camera-boundary checks passed. Windows package and fresh
GitHub source checks must pass before publication. Tracking issue: #20.

Original public code remains GPL-3.0-only with the recorded firmware permission.
AC+ now ships functional Service Mode publicly under sustained, direct, and explicit
vendor (Caddx) approval (operator-authorized 2026-11-27); dependent private receiver
widgets remain private. Host checks
and package validation do not establish hardware qualification.

Repeater Ethernet identity/role/QoS and guarded bind/role requests remain public.
Desktop publish inputs now include the Ascent VRX Max Ethernet worker and coverage document;
manifest-to-publish regression checks guard against future omissions.

## AC+ and SDK development review

Local review branch starts from published public v0.43.62. The Service Mode host
boundary, empty product-base manifest and non-executing SDK inspector are review
scaffolds only. No private runtime, installer change or hardware operation is
included. See ACPLUS_SERVICE_MODE_REVIEW.md and sdk/README.md. Publication is held
for the requested Claude review checkpoint. GitHub issue/PR creation is deferred
until publication is authorized; this candidate is kept local.

Review verification: 647 host tests and 55 subtests passed; the 27 new scaffold
cases pass. Source privacy, public runtime inventory, camera dependency checks
and whitespace validation passed. A separate local scan checked 35 known identity
tokens from earlier contaminated data and found none in 789 candidate files.
The initial sandbox run could not open synthetic localhost sockets; its failed
record is retained separately from the passing unrestricted host retest. These
checks do not establish hardware qualification or production widget isolation.
Implementation checkpoint: 25899cdfce29a42eacf09d7cdfc91e1aff08ff9c.

## Conditional-GO review follow-up

Corrupt DEFLATE and EOF now produce PackageInvalid. Cooperative ServiceLease.check
observes revocation/selection changes between bounded steps and rejects closed
leases. Synthetic backend tests cover absent enrollment, pinned-key mismatch,
independent binding refusal and liveness; they do not verify actual enrollment or
SSH. Final full host suite: 658 passed and 55 subtests passed. Combined scaffold
checks: 38 passed. Public privacy/runtime/camera checks remain green. The proposed
open publisher-trust contract is documented before any signing implementation.
No publication, installed app change, credential access or receiver action.

## Offline Service Mode record backend

Actual record parsing and host-key pin comparison now connect to ServiceAccess,
using fixture-fed trusted host suppliers. The backend has no SSH, enrollment/key
writes, command dispatch or installed app wiring. Full suite: 682 passed and 55
subtests passed; new backend tests: 24 passed. Public privacy/runtime/camera checks
pass. Fingerprint output agrees with an independent offline OpenSSH utility test.
Legacy abbreviated pins and unsupported key algorithms are explicitly refused;
compatibility migration remains open. See SERVICE_MODE_OFFLINE_BACKEND.md.

## R4 localhost authenticated SSH proof

Loopback-only OpenSSH integration now proves pinned host-key possession and
synthetic client-key authentication, with a fresh connection per guarded step.
The channel opens/closes internal read-only SFTP with no file requests or user
shell. This is a fixture mechanism, not receiver SFTP support or transport release.
Opt-in full suite: 690 passed and 55 subtests passed. Eight new fixture cases pass
(six real integration, two injected error paths); default targeted run skips all
eight as designed. Source privacy/runtime/camera checks pass; 35 known identity
tokens across797files, zero findings. No installed state, receiver or MSI change.
Expected supplier exceptions and session-registry strong-reference ownership are
now documented. See SERVICE_MODE_LOOPBACK_SSH.md for limits and opt-in command.

## Windows localhost client parity

Five Windows worker cases pass with OpenSSH9.5p2 and packaged Python3.12.7: fresh
handshakes, impostor host/client rejection, provider revocation and revision-change
refusal. Windows requires a task-owned ProgramData and a discard pipe for stderr
on this setup. R4 comments and writable-ancestor fixture handling are addressed.
See SERVICE_MODE_WINDOWS_PARITY.md. The transport remains outside the shipped app;
real credentials, receiver binding and installer/bench gates remain open.

Final combined Linux/Windows opt-in suite:698passed/55subtests,36.88seconds.
Source privacy/runtime/camera checks pass;35known identity tokens across801files,
zero findings. Seven new environment/process unit checks plus the Windows parity
integration test are included. Results are host proofs, not hardware qualification.

## Service Mode local preparation integrated — internal0.43.63-dev.1

Settings now owns check/create of a new current-user DPAPI credential. Receiver
setup remains unavailable and service_mode_available remains false. The trusted
desktop proves backend possession of a fresh launch secret before loading its
page; local preparation requests require that secret and explicit creation consent.
No key import, raw fallback, alternate session key or receiver write is included.

Final full host suite:724passed/55subtests,52.86seconds, including real temporary
Windows DPAPI, actual packaged-backend HTTP preparation and Linux/Windows SSH
fixtures. Actual C# BackendHost separately passed authenticated startup, impostor
backend refusal, denied anonymous HTTP, real local preparation, existing-credential
preservation, no secret in logs and clean shutdown. Post-run payload verification
passes with no bytecode caches. The initial old UI digest failure is retained;
previous pin preserved and scoped render/HTTP tests accompany the new pin.

Portable development publish and376explicit payload entries verify. Source privacy,
runtime/camera checks pass. Across807source and921package files,35known identity
tokens have zero matches. Two vendor test-path strings in the unchanged pinned
CPython DLL are the same reviewed literals from the previous public package;
no new/operator identity finding or old private repository URL remains. GUI visual
acceptance, receiver enrollment/transport, legacy migration, extra key types,
installer/provider/data preservation, signing and widget execution remain open.
The MSI script refuses the internal-development channel; publication stays held.

## Receiver readiness controller — host qualification in progress

The next increment captures receiver identity and fresh source/interface binding
from the existing DeviceSession owner, invalidates material identity changes,
and adds strict P-256 host-key parsing alongside Ed25519. Protected receiver
records are immutable and are saved by the host controller only after a live
pinned SSH no-op and final context checks. This controller is not yet connected
to application routes or Settings; no receiver access is enabled by these files.

Owned Linux fixtures: 90 targeted checks pass. The new Windows P-256 key,
transient-key cleanup and actual DPAPI record checks pass alongside existing
Windows SSH/application checks. Full retest: 775 passed, 55 subtests passed.
The preceding full run had one Windows SSH authentication failure; independent
Windows runs and the full retest pass, but its cause remains unestablished. Failed
evidence is retained privately; this intermittent result remains an investigation
item rather than an inferred fix. No hardware test or publication occurred.

Local artifact directories are excluded from Git/source snapshots. Next: native
source-interface socket qualification, guarded application/Settings integration,
packaged-build and privacy validation, then operator bench qualification and
consolidated pre-publication review. Existing preparation build remains dev.1.

### Receiver readiness connected — internal 0.43.63-dev.2 host validated

The previously host-only controller now has authenticated host routes and a
Settings flow for explicit fingerprint observation/confirmation and a fixed SSH
no-op. Credential type selects fixed separate Ed25519/P-256 stores; no path, login,
command or endpoint is accepted from requests. The existing device-operation lock
excludes readiness from firmware/RF work. No first-access installation or receiver
mutation is implemented. Combined new HTTP/SSH/render checks:34passed. Actual
Windows loopback source/interface socket pinning passes; USB receiver behavior
remains NOT TESTED. Full regression passes: 787 tests and 55 subtests, including
Windows SSH and the isolated packaged backend. Fresh internal portable output
passes source/payload verification with 382 explicit files and 19 camera payloads.
No GUI or receiver qualification is inferred. Documentation and delivery inventory
are being reconciled before the frozen internal dev.2 delivery.

## Public AC+ and widget SDK destination

The operator-selected destination is the public AC repository, with AC+ and the
widget SDK developed in the shared application. Every proposed new or changed
publication file, attachment and commit metadata requires sanitization for personal
names, account/computer names, personal paths, BBIDs/device identifiers, credentials
and other personal data. Review source and extracted binaries/archives, including
UTF-16 strings. Keep local denylist values and raw findings outside public history.
Record bounded scan evidence and review unresolved findings before posting.
The SDK remains a non-executing inspector; confinement, updates and release
composition are unfinished. A public destination does not establish release readiness.

## Static/security follow-up — 2026-11-16

Two bounded findings reproduced and repaired: oversized JSON integer conversion
now becomes PackageInvalid in the SDK inspector, and open SSH relay channels
recheck provider/selection liveness while idle and before forwarding each chunk.
These cooperative checks do not make blocking socket calls instantly cancellable.
Failed reproductions remain local; no hardware operation was used.

Targeted scaffold/channel checks:39passed. Full Linux/Windows opted-in host suite:
792passed/55subtests in63.82seconds with the fresh isolated package. Static parsing:
150Python,31JSON,11JavaScript,5XML/project and4PowerShell files pass. Deterministic
SDK malformed-manifest screening:1000rejected, zero unexpected errors. Package
verification382files/19camera payloads and source/runtime/camera checks pass.
The earlier internal dev.2 ZIP is preserved and does not contain these two fixes.
Installer inspection finds no credential/settings removal rule; actual upgrades,
rollback, GUI acceptance and hardware compatibility remain unqualified. SDK
confinement/execution/updates and final publication review remain open.

## Publication privacy gate and installer boundary — 2026-11-16

The public-source CI now runs tools/privacy_review.py with exact-content reviewed
findings. It scans filenames/content, UTF-8/UTF-16 binary strings, bounded nested
ZIP contents and optionally commit metadata/new historical blobs. Reports contain
hashes/categories rather than matched values or names. Incomplete scans cannot
be waived; changed content cannot inherit a prior disposition. Private operator
identifier lists remain local and ignored. See PRIVACY_REVIEW.md.

Current-source review retains seven documented false-positive/synthetic findings.
The outgoing committed range adds three instances of the same validation/prose/
synthetic-fixture patterns. Local scan with36known identifiers found zero known
personal-identifier matches. Source CI has no private denylist; final local review
remains mandatory. Historical screening is separate from current-tree screening.

New installer tests preserve the existing public UpgradeCode, bound authored
removal to the shortcut folder, reject user-data/custom-action cleanup and verify
settings remain available after changing the application location. These are
static/host contracts; actual installed transitions remain unqualified.

## Bounded interpreter probing — internal 0.43.63-dev.3 candidate

Actual owned Windows executable tests reproduced two startup stalls in the
interpreter probe: a child that never exits and a child that fills stderr while
the parent reads stdout to EOF. The host now drains both pipes concurrently,
limits captured version output to64characters and applies the existing5second
probe deadline before waiting indefinitely for either pipe. All6fixture modes
pass after the fix; hung/excessive-output cases return in about5.1seconds.
The test harness compiles the actual BackendHost/BoundedLogWriter sources and
uses no Python, installed application state, credentials or receiver. Original
failed/watchdog evidence is preserved. A new isolated desktop build and final
combined regression are required before the consolidated candidate is frozen.

## Consolidated dev.3 source review candidate — 2026-11-16

Final853host tests/55subtests pass, including the actual owned C# probe. The fresh
Windows desktop publish verifies382payload files/19camera payloads; a separate
actual C# host workflow verifies authenticated backend startup, impostor/anonymous
refusal, real disposable-profile credential preparation/preservation, clean
shutdown and no secret/bytecode persistence. See CONSOLIDATED_REVIEW_0.43.63_DEV3.md.

The operator's current destination is AC+ and SDK development in public AC GitHub,
with an identifying-information scrub for all posted files. This candidate is
prepared for a draft source-review PR. Merge, product release, MSI, production
widget execution and hardware gates remain separate. Earlier local-review hold
notes describe prior checkpoints; they do not establish a production release.

Reviewed implementation commit:6eb6d0273523001e0146c71d7a220ae1338aa41f.
It commits45explicitly selected files; the isolated candidate tree is clean.
Completion notes/source inventory are recorded separately. Final outgoing source,
historical blobs, commit metadata and PR text are rechecked after committing.

Public draft review PR: https://github.com/TelaMechanica/ascent-control/pull/24.
The first push and pull-request source checks both passed at
77efdaabb07c66998a78492eae635a6e0d768c04. The PR stays draft; no merge, release tag,
MSI or public binary artifact was created. Final documentary checkpoint is
rechecked separately; implementation remains6eb6d0273523001e0146c71d7a220ae1338aa41f.

## Consolidated Claude review follow-up

Operator-supplied review of a11ed1b5 found no HIGH defect and gave GO for a source
checkpoint/proposal, with execution/production/MSI NO-GO. See
CLAUDE_REVIEW_RESPONSE_DEV3.md and SDK_CONFINEMENT_PROPOSAL.md. Historical packaging
prose is superseded; the three machine-label dispositions were re-inspected as
actual comments, not workstation names. A real denylist recheck invalidates an old
exact-content disposition when the label becomes a known identifier.

The native hook now delegates to the actual compiled ServiceHostRequestPolicy:
exact trusted-view identity, main document, Fetch/XHR and five method/path pairs.
21native cases pass, plus source wiring/JS absence checks and2actual widget-origin
HTTP negatives. Real initiating-frame/header-visibility behavior is NOT PROVEN.
No executor is introduced. Contextual eight-hex identity fields and additional
private-key markers are screened; anonymous hex/non-GitHub tokens still require
local denylist/manual review. The private pre-post pass remains mandatory.

Final follow-up:865host tests/55subtests in82.07seconds, Windows desktop compile
and explicit package verification pass. Owned fixture evidence is not receiver
qualification, browser confinement, an operator merge decision or production GO.
Prior evidence, accepted UI pins and dev.3 delivery remain intact.

Follow-up implementation commit:cf6b2b0e1c386b2125c2f39f3d1b33c5bf8f314e.
The private pre-post history/metadata check covers978items/36known identifiers,
with zero known matches and the same12reviewed generic findings. The confinement
proposal is awaiting an operator decision; no worker/executor was implemented.


## Trusted catalog coordinator source checkpoint

Tracking issue: #32. A single-worker source-only coordinator now wraps the bounded
folder scanner. It coalesces rescans, rejects obsolete results/failures, invalidates
observations on close, exposes delayed scans honestly and returns detached JSON
snapshots. Folder ownership is supplied by trusted host code, never a request.
No startup, HTTP/native hook, UI, packaged runtime or receiver change is included.

Validation: 45 targeted catalog/coordinator checks; 937 full host tests and
55 subtests pass, with 25 optional checks skipped. This run does not repeat the
prior Windows filesystem parity qualification. Source/runtime inventories and
privacy checks pass. Complete package verification is not available in this
source-only worktree because downloaded dependency payloads are absent; no
packaged-build claim is made. Failed invocation evidence remains private.


## Trusted startup catalog integration

Tracking issue: #34. Native-session startup captures the fixed application-data
Widgets folder once and schedules discovery. Authenticated exact status/rescan
routes reject caller paths, body parameters, foreign origins and wrong methods.
Shutdown invalidates observations. Four read-only SDK/catalog modules are explicit
desktop inputs; the private widget import guard retains a narrow importer/module
allowlist and also rejects qualified private imports. Native token policy now has
seven exact pairs. No package content enters the WebView; browser isolation and
third-party execution remain unproven. No Widget Manager or Open folder UI yet.

Validation: 55 combined catalog/HTTP/package-boundary checks pass. Final full suite
with actual compiled Windows probe opt-in: 968 passed, 23 skipped, 55 subtests
passed. Native policy: 34 cases passed. A fresh Windows development publish and
complete 386-file payload verification pass. An owned packaged Windows backend
proves boot discovery, authentication/path refusal, current-version rescan and
normal shutdown without receiver operations or installed application state.
The initial added discovery test used a non-provisional 1.x fixture; correcting
it to the existing SDK 0.x contract passed without changing inspector behavior.
The privacy gate rejected a stale backend byte pin. Two ordinary comments were
clarified to remove ambiguous identifier-shaped prose; the obsolete disposition
was removed, reducing current-source dispositions from seven to six. No new
disposition or known-identifier waiver is added. Failed runs remain local.


## Local Widget Manager development interface

Tracking issue: #37. WIDGET MANAGER is reachable without a receiver and outside
Advanced. It displays host catalog observations and scan times using text nodes,
with explicit missing/empty/refused/delayed/failed states. Rescan schedules only
discovery. Open Widgets folder is an authenticated fixed-folder host action; it
can create only the final ordinary Widgets directory and reports opening requested.
No package is opened, rendered, installed or run. Native eligibility now has eight
exact pairs; browser/frame isolation remains separate. Existing unrelated Settings
navigation/copy debt is intentionally deferred under approved UI governance.

The next full legacy-key flow must also retain the compatibility repair tracked
in issue #36. The current public preview does not implement legacy conversion,
and this catalog interface does not change key handling.

Validation: 56 combined host/DOM/HTTP/package checks pass, including 22 actual
Windows filesystem/folder-opening cases with fake openers. Final full regression
with actual Windows interpreter/native/catalog opt-ins: 985 passed, 22 skipped,
55 subtests passed. The 40-case compiled request policy, fresh Windows development
publish and 387-file package verification pass. No Explorer launch, actual WebView
visual/accessibility acceptance or hardware qualification is claimed by these tests.
An old fixture sending a GET body was corrected to a supported bodyless GET;
separate tests keep body parameters, duplicate lengths and transfer coding refused.
Rendered tests preserve folder-opening acceptance separately from a later failed
status read, reject prototype-property labels and ignore invalid observation time.
Failed/intermediate evidence and the first build are retained locally.

Final URI negative fixtures also reject semicolon path parameters before catalog
or folder adapters. Three tests reproduced the earlier ignored-parameter behavior;
the fixed root was never selectable, and the strict rejection now passes.


## Receiver client-key compatibility

Tracking issue: #39; full legacy migration remains #36. The pure host policy
recommends a retained compatible key without generating/replacing one. Known
Ascent VRX Ground identity restricts readiness to ECDSA P-256; unknown compatibility
remains unknown. Readiness refuses incompatible selection before credential load
and independently checks the actual loaded public-key algorithm before SSH or
enrollment lookup. Settings explains the restriction, while server gates remain
authoritative. No private conversion/bootstrap or credential data is imported.

Validation: 15 pure/controller policy cases and Settings render checks pass.
Final full suite with owned Windows interpreter/native/catalog opt-ins: 1000 passed,
22 skipped, 55 subtests passed. Widget Manager remains intact. Fresh isolated
Windows development publish and complete 388-file payload verification pass.
No retained credential was read or changed; fixtures use synthetic material.
Legacy conversion/initial access and actual receiver qualification remain open.

## AC and AC+ Windows installer migration — issue #57

The installer declares one Windows product identity and recognizes the
retired separate Plus upgrade code. The offline paired verifier requires
that shared upgrade code and distinct MSI product codes. This change covers
installer authoring and review. Replacing an installed product and reading
its saved settings still need Windows testing.

### Guided VTX Recovery

AC and AC+ expose VTX Recovery under Advanced, including when disconnected. Place the
matching vendor kit in `%LOCALAPPDATA%\Ascent Control\RecoveryKit`. The page
lists the required layout, sizes, and SHA-256 digests. Obtain the kit through
your approved vendor or support channel. Each tool action prepares a fresh
working copy under `%LOCALAPPDATA%\Ascent Control\RecoveryRuns`. ToolPlatform
requires one present USBBurn device and the libusb-win32 driver. The vendor
tool performs the manual writes. This application reports tool launch and kit
verification. Hardware qualification for this restoration is pending.

### NetRunner receiver bundle in Widget Manager

The reviewed NetRunner receiver ZIP lists its Ascent VRX, Ascent VRX Max and Ascent VRX Pro variants
during the local package scan. Ascent VRX is available in the archive only. The
existing Receiver Manager admits the Ascent VRX Max and eligible Ascent VRX Pro variants after its
normal enrollment and target checks. A scan does not contact the receiver.
Import checks for a conflicting library file before writing any variant, then
publishes the complete receiver ZIP after its admitted files. Receiver
deployment and standalone desktop activation are outside this compatibility
increment.

### Declarative widget views

Widget Manager can load a validated provisional SDK text view from the local
Widgets library. Loading checks that the archive still matches the scanned
digest. The desktop session holds one view per widget identity until Unload
or shutdown. The view is displayed as text. The action does not verify the
publisher, execute package code, or change a receiver. Receiver-only releases
are still separate from SDK desktop packages.

### Shared firmware bridge and USB reconnect verification

AC and AC+ refuse a declared version above 16.4.4 or an unknown target
version when the selected VTX reports the reviewed 16.1.33 firmware identity.
The updater repeats the guard on a fresh identity before the clean reboot.
Each Windows reconnect correlates the serial interface using the selected USB
ContainerId and VID/PID, then checks the raw device identity again before
transfer or final verification. Device-reported flash completion remains
visible when final verification is incomplete. The existing timing budget is
retained. The target version is inferred from the filename, and physical bridge
and reconnect qualification is pending.

## Nightwitch shared panel candidate

The Ascent VRX Max WF and HF panel preview includes C01 Mild. Its approved interim
idle cycles through ten six-second Gen 1 actions. The opening waits for
receiver readiness. Menu exit resumes from rest. Finishers are excluded.
The four default display lines are Mode, Frequency, Power and RX MCS.
Missing readings show a dash. The panel keeps the configured selectors
when Tracker reporting stops. Saved three-line layouts gain Mode at the top.

Windows AC and AC+ composition checks and the host bridge simulation passed
against the PR 5 candidate. Live telemetry, peer replacement, deployment and
factory return still require physical qualification. The private preview
keeps the shared firmware transfer gate closed.

Both editions expose local panel preferences in Settings. AC+ shows Manage
Front Panel after verified Service Mode setup on a supported Max. It remains
available offline. Use Default Front Panel hides the manager and preserves
the saved assignments. Returning to factory firmware requires a separate
confirmed action. C02 is deferred.

Private firmware templates and a compatible receiver bridge are required
for hardware deployment. Panel settings, display assignments and 5D profiles
can be edited offline. The paired link and station controls still require
hardware qualification.

## Picker source workflow

The job on `b3122d6` stopped at the catalog comparison. The reviewed
catalog and distribution tool use 1.2.20. The workflow still checked
1.2.18. The corrected step matched the package, digest and source at
`561a97e`. The catalog test passed. The clean source checkout passed
76 tests and 36 subtests with GCC available, and both JavaScript checks
passed. The first local projection test lacked GCC. No changes to
published packages or distribution build inputs.
