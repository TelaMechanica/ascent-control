# Managed side input

The standard visual service observes an approved switch. The released
widget SDK grants no pilot input capability. An application building
the [opt-in supervisor](#opt-in-supervisor) must own the input, approve
the worker and supply the binding. The standard builder and installer
omit it. The simulation interfaces remain available for testing.

## Boundary

A simulation has one owner of a single pilot stream. A widget may supply a
time-stamped observation of one selected target with signed contributions
in thousandths of the permitted roll or yaw limits. It cannot supply pilot
channels, choose the protocol, define its own limits or verify itself.
The owner configures an allowed AUX channel, axis mask, shared integer
percentage, raw caps, neutral bands, time limits and override threshold.
Reinitialize the owner after any change. An empty policy authorizes nothing.

The fixture calls `ac_pilot_read` on the current, complete in-memory read.
The caller must independently authenticate the source, worker generation,
protocol, time base and packet boundaries. A checksum or a matching AUX
value alone is insufficient. Only verified full packed CRSF channel data
with the conventional channel 1 and 4 mapping qualify. The fixture does
not handle other protocols or mix two inputs.

## Observable behavior

- Startup, cancellation, loss, discontinuity and changed generation require
  a fresh low observation. The same low read always stays intact.
- Mid is observation only. A transition through mid from low is allowed.
  Returning from high to mid ends the session.
- A worker that starts on high can explicitly report `AC_STARTING` with
  its verified identity and all measurement fields zero. The owner may
  opt into a first-frame wait no longer than its input freshness limit.
  Zero disables this option. The clock starts on the first high pilot
  packet. A new message cannot move the deadline. Every packet stays
  unchanged during this wait. In a session, receipt of the first valid
  report closes the wait immediately, including a search with no target.
  The next pilot packet may arrive after the startup deadline if all
  normal freshness checks still pass. A late first receipt, stale picture
  or malformed sample still cancels the request.
  Low, override, cancellation and all input checks remain in force.
- High waits for two distinct, consecutive, fresh post-switch observations
  of one target. Repeated reads of the same observation cannot confirm it.
  After selection, a missing observation or a different target releases
  the session. Holding high cannot select another target after release.
- Each selected axis adds its signed fraction of the weighted cap to the
  current pilot value. The same percentage applies to both axes.
  Outside the owner's calibrated dead zone the default keeps an opposing
  pilot input intact. An explicit simulation variant permits reducing it
  while retaining at least half the effective pilot motion in its original
  direction.
  Decisive stick input disables that axis until low. These are simulation
  hypotheses with no qualified thresholds.
- No setting can change any other channel. Only an actual adjustment
  recomputes the channel checksum. Unsupported packets, partial reads and
  two channel vectors in one read cancel the session without changing any
  bytes. Complete link statistics may accompany a single channel vector.
  They cannot renew the pilot deadline.

## Between input reads

Calling `ac_pilot_read` alone retains the original timing behavior.
A single-threaded simulator can also call `ac_pilot_observe` when its
owner receives a new observation after selection. Pass the current owner
clock, verified generation, worker verification and new sample. The
clock comes from the receiver of the event. Never substitute the image
stamp or a sender's estimate of delivery.

Before selection this call does nothing. After selection it checks both
observations at receipt, requires the same worker, target and generation
and accepts only the next image with an increasing sample time. A failed
active update cancels the request. A successful one can confirm the
second image. It cannot change a packet, grant a switch transition, extend
a pilot or hold deadline, or clear a manual override. Keep events in
clock order. At the next input read, supply the current observation again.
That read independently verifies freshness and the new pilot input.

For example, with a 12 ms frame limit, an observation received at 11 ms
can replace a sample captured at 0 ms. A read at 16 ms may use the
replacement if it remains fresh. Receipt at 13 ms is too late. The
simulator must record the real event time to tell those cases apart.

Run `python -m pytest -q tests/test_pilot_contract.py` with a Linux C
compiler. The fixture uses synthetic vectors. Its sample is checked by
the existing desktop codec. The test supplies the trust flags directly.

Physical input ownership, source identification, stream framing, failsafe
semantics, observation provenance, user authorization, independent bypass,
bounded timing and hardware behavior remain unverified. The tests do not
grant a device any new capability.

## One accepted frame per decision

`session.h` adapts the simulator to a caller that already owns an ordered
sequence of accepted side input frames. It never reads or writes a device.
The host keeps one zero-initialized session on one event loop. It provides
the verified source identity, generation, settings revision, channel map
and worker identity at open. The map must be roll 1, pitch 2, throttle 3
and yaw 4. Allocate a unique nonzero instance on every bind, including
after shutdown or a settings change. The session rejects reuse during
an in-place change. The host owns uniqueness across lifetimes.

- Supply exactly one accepted packet to `ac_session_frame` with the
  authoritative sequence, capture time and time of the last independent
  signal check. Input metadata comes from the host. Never derive it from
  an observer copy, the worker or packet contents. A healthy link requires
  an explicit status. A link report cannot keep a stopped pilot stream
  alive. Zero or out-of-range uplink quality revokes the request.
- Full packed channel frames and status frames are the only accepted
  forms. Arbitrary reads, split frames and batches cannot request a
  change. The session never queues pilot input. It checks an adjustment
  on a private copy and verifies the allowed fields and bounds before
  committing the result. Deliver the caller's buffer exactly once on
  every result. A dropped request leaves the original frame intact.
- A valid low enables one high request. Mid is observation only, even
  at zero weight. Weight zero or an empty axis set prevents any request.
  Each request has a pair of identifiers consisting of the session
  instance and the sequence of the first eligible high frame. Its
  startup wait must be finite and positive. Only the host can announce
  startup. Opposing effective stick input always wins in this adapter.
- Pass a worker message to `ac_session_observe` only after independently
  establishing the sender identity and message integrity. The message
  contains the pair and a single observation. Before selection, multiple
  images can update the candidate without confirming it. A later pilot
  frame selects it. Only the next continuous image can confirm it.
  Capture and receipt must both be current. A different target, a missing
  picture after selection, a release or an invalid report cancels the
  request, including while the first candidate is pending.
- Call `ac_session_tick` on idle timers as well as processing input and
  observation events. Use a single monotonic microsecond clock. Reject
  unknown source health. Call `ac_session_cancel_at` with the owner's
  current time for explicit withdrawal between events. Use
  `ac_session_cancel` only within an event whose time is already set.
  Close the session when the worker dies,
  the origin changes or the binding expires. Never cache a correction
  outside the session. Holding high after release cannot renew authority.

### Release ordering

The simulator can receive a switch packet captured before an asynchronous
withdrawal. LOW still returns the original bytes and turns assistance off.
It can qualify the next HIGH only when capture and independent signal
verification both occurred strictly after withdrawal. Equal times fail
this check. Repeated idle polls cannot move that boundary. Zero or
backwards time on an explicit withdrawal invalidates the binding.

Apply `ac_session_cancel_at` immediately after opening if the owner could
have queued packets from before activation. A sequence gap, an expired
request, a rejected observation, link loss or an override ending a
request also requires fresh evidence. A normal transition from an active
request to a fresh LOW remains sufficient. The lower-level mixer alone
cannot establish this ordering. Callers need the input session and a
trusted source of measurement times.

The session checks a simulation contract. It cannot authenticate a
process, establish the physical source, qualify thresholds, identify
packet boundaries in a byte stream or prove that a downstream device
accepted the result. The caller must independently establish those
properties. No widget permission or installed receiver operation is added.
Run `python -m pytest tests/test_pilot_session.py tests/test_pilot_contract.py`
with a Linux C compiler to exercise both interfaces.

## Supervised measurements in the Linux simulator

`observer.h` defines an optional channel between an owner and one child.
The only data the owner sends is a request identity. The only replies are
search, measured horizontal interval and end of observation. There is no
transport for pilot packets, settings, axis choices or adjustment values.
The owner interprets measurements according to a separately reviewed
source and coordinate system.

1. Call `ac_observer_pair` before forking the approved worker. Close the
   unused ends. Only the child end may be passed explicitly across exec.
   Both ends default to nonblocking and close on exec. There is no
   filesystem socket, listener or peer lookup.
2. Call `ac_observer_owner` with the direct child PID and use
   `ac_observer_child` in the child. Keep one owner and a single reaper.
   The supervisor must close the session before reaping, changing the
   assignment or replacing the child. The caller retains descriptor
   ownership and closes its end on any fault.
3. Only after the pilot session opens a request, issue an `ac_ticket`
   using its instance, request, worker and opening time plus the approved
   image stream. The child uses `ac_observer_next` to accept the ticket.
   Clear all measurement history on a new ticket. An all-zero ticket
   ends the request. Reusing an old request identity is prohibited.
4. The child publishes one `ac_interval` per observation. Searching has
   no interval or target. A measurement has two ordered unsigned image
   coordinates and a nonzero target. An end record carries only the
   ticket and kind. All observations except end carry a frame number
   and capture time in monotonic microseconds.
5. Call `ac_observer_take` at most once per decision. `AC_EMPTY` means
   healthy with nothing to read. Check `ac_observer_poll` again before
   accepting a change. If a new message arrived during the decision,
   keep the original input. An owner that retains the connection must
   require that pending record on its next read. A disappeared record,
   second queued observation, or fault closes the session. Never wait
   for a picture, infer one from a previous ticket, or authorize from
   worker status. Service a separate timer even without input.
6. Validate source, age, bounds, sequence and geometry on the owner side.
   The channel authenticates a sending process against its parent-child
   relationship and kernel credentials. It cannot establish that a
   measurement is accurate. Terminate the request immediately on loss,
   end, expiry or manual cancellation.

Request and reply records are fixed at 40 and 72 bytes with explicit
little-endian fields. Malformed or extra data, foreign credentials,
unexpected file descriptors, a stopped or exited child, descriptor
replacement and a full send queue cause a terminal fault. The checks
use an unreaped child with `waitid` and `WNOWAIT`. A check only describes
the instant of observation. It cannot make a later operation atomic with
a process exit. A supported owner would still need to bound its entire
decision and preserve the original input on failure.

The fixture trusts its supervisor, executable verification and operating
system. It is neither a sandbox for arbitrary programs nor a source of
radio authority. It is excluded from installed builds. Run
`python -m pytest tests/test_pilot_observer.py` on Linux to exercise the
process and record contract.

## Ending a request with a report in flight

The original all-zero ticket is still available. A reply crossing that
ticket invalidates the old connection. Owners needing another request
on the same child can use the following optional reset sequence. Rebuild
both processes against the same header.

1. Cancel authority locally and discard the pending proposal immediately.
   The owner calls `ac_observer_revoke` once for its active ticket.
   The private request record names this exact ticket. Start a bounded
   reset deadline on the owner's clock.
2. On `AC_RESET` from `ac_observer_next`, the child forgets the previous
   observation, clears history and calls `ac_observer_ack` once. It may
   publish nothing else until it receives a fresh ticket.
3. The owner keeps all pilot inputs unchanged. Use `ac_observer_drain`
   at most once per tick, including ticks with no pilot input. `AC_EMPTY`
   means no progress. `AC_DISCARDED` consumes one record without giving
   it to the caller. A picture can cross a cancellation. The child can
   then independently observe loss and send a matching, data-free
   `AC_ENDED` before it sees the reset. Drop at most one picture and
   one end marker in that order. Neither extends any deadline.
   A second picture, a record after an end marker other than the exact
   acknowledgement, malformed data, a mismatched acknowledgement,
   extra data behind it or a missed deadline closes the connection.
   A reset cannot restore authority.
4. Only `AC_READY` confirms retirement. Require a fresh pilot selection
   after low and a strictly greater request number on the same launch.
   If high arrived before retirement, reject it and require low again.

The fixed-size reset and acknowledgement records use the same peer
and credential checks as observations. This handshake only establishes
ordering between two trusted processes. It cannot establish what the
worker saw or whether an upstream radio accepted any packet.

## Optional neutral band calculation

The trusted simulation owner chooses `scale` once when opening a session.
Rebuild all callers against the same header. A zero-initialized policy
uses `AC_PACKED_TICKS`. The optional `AC_AFTER_DEADBAND` calculation is
for a measured 1500 µs center, symmetric neutral bands and the packed
conversion `880 + floor(5 × ticks / 8)`. Use it only if an independent
readback confirms the mapping and calibration. Rebinding clears the
request. Unknown modes and combinations with reduced pilot opposition
are rejected. The observation channel cannot change these settings.

1. Calculate the same maximum packed adjustment as the session validator,
   rounding the axis cap times the shared percentage to the nearest tick.
   Clip that endpoint to the permitted channel range.
2. Keep an opposing effective pilot input intact. From the current input
   in the requested direction, measure the available PWM change outside
   the neutral band up to that endpoint. A cap too small to reach that
   band permits no change from center.
3. Multiply the available change by the requested fraction and round
   down to whole microseconds. Zero leaves the original packet intact.
   Otherwise use the closest packed value to the pilot that yields the
   calculated PWM. The session independently verifies the packed cap.

For instance, a synthetic center of 992 ticks and a positive allowance
of 64 ticks give an endpoint of 1540 µs. With a 20 µs neutral band, 20 µs
are available. A half request produces 1530 µs. The raw change can exceed
half the tick allowance, while never exceeding the full allowance. Small
weights can still produce zero. This option changes the meaning of the
request fraction. It makes no claim about response after filtering,
flight mode selection, saturation or downstream mapping.

## Supervised child in a test build

A separate test build may compile `vision/supervisor.c` with
`AC_SIMULATE_MANAGED`, `pilot/managed.c` and `pilot/observer.c`.
The normal host builder includes none of these test bindings. The
[synthetic test](../../tests/test_pilot_managed.py) runs the real
store, manager and supervisor against a private directory.

The trusted test entry point registers a single lower-case executable
SHA-256, allowed channel mask and local start and stop functions before
the first launch. Registration is immutable. The supervisor performs
all existing release, file and switch validation. It makes a socket pair
only for an exact registered digest and an assigned channel within the
mask. On that launch alone, the child gets an additional
`interval=<descriptor>` argument. It must restore close-on-exec and
check its private peer before using the descriptor. A child with no
argument must continue to work as an ordinary visual observer.

The start function runs only after a valid child status and matching
configuration. The host supplies the process, instance, increasing launch
generation, selector revision, channel and borrowed descriptor. The stop
function must synchronously withdraw all outstanding work and finish
using the descriptor before returning. It is called even if start fails
partway. The supervisor closes the descriptor before signaling or
reaping the child. A stopped child cannot regain this connection by
continuing. The first failed status inspection retires an active
connection, even while the old display heartbeat is recent. A launch
without this channel retains its original display grace period. A new launch still needs its own input authorization.

Only the synthetic test waits for an interval at startup. Do not use
the manager polling interval or display acknowledgement as a signal
health clock. The owner needs an independent bounded execution path and
must keep the original input on any doubt. A passing launch test does
not establish physical source identity, delivery, timing, isolation
from malicious code or a supported forwarding operation.

## Operator choices for one test launch

Compile the manager and supervisor with both `AC_SIMULATE_MANAGED` and
`AC_SIMULATE_CHOICES` only in the Linux simulator. Both ends of that local
test connection require the same executable. The ordinary host rejects
both operations. There is no new widget permission, receiver transport,
persistent setting or desktop command. Saving a local simulation profile
alone never changes a running manager.

The [test client](../../tools/widget_sources/pilot/choices.py) accepts a
trusted simulator exchange. It supplies a tuple of arguments and expects
one bounded ASCII reply as bytes. Only the host supplies the binding.
The exchange must keep the verified machine, service, boot, approved
release and caller fixed throughout the operation. A new launch nonce
distinguishes stale operations. It cannot authenticate a caller.

1. Bind a current approved release and an assigned selector. The manager
   checks the profile, live child, release, display and selector. Without
   a registered test owner there is nothing to read or change.
2. Read the current choice using `read`. A fresh launch starts with both
   axes off and weight zero. The manager supplies the switch revision,
   channel and launch nonce. The client verifies the worker digest.
3. Call `apply` with the prior reading, explicit roll and yaw booleans and
   a shared integer percentage from 0 through 100. There are no other
   axes. The client checks the reading again. The manager validates it
   independently, revokes the old session and starts a new child.
4. Only the new owner callback receives the new choices. Empty axes or
   zero weight permit no contribution. No choice grants a pilot request.
   The owner must open a fresh input session at each start, validate the
   source independently, and require a new low then high transition.
5. The client verifies the applied reply and a separate inventory read.
   If a reply is lost the outcome is unknown. Never repeat a write to
   resolve it. Read again. Two requests against one launch can commit
   at most once. Failed startup cannot leave a queued authorization.

The test operations are `sim-read` and `sim-choose`. They use a distinct
request layout only in this build. No settings are written to the widget
directory or passed to a child. Reassigning the switch, selecting another
release, unloading, restarting or recovering a worker ends the choice.

Run `python -m pytest tests/test_pilot_choices.py` on Linux. The suite
compares the manager response with an independent recording at the
test owner and also checks the unmodified build behavior.

## Separate manager process

The simulated input owner must be able to keep processing manual input
if the whole manager stops. The optional [relay](../../tools/widget_sources/pilot/relay.h)
lets a Linux fixture make the manager its direct child. The manager
remains the parent of the approved worker. This is test code guarded
by `AC_SIMULATE_MANAGED`. The ordinary visual host does not include it.

- Before forking the manager, the owner creates an observer pair and
  retains its own end. Each process closes the opposite end. Bind the
  parent to its direct child, the manager. Never allow the worker to
  inherit the upstream pair.
- In the approved launch callback, call `ac_relay_start` with the other
  endpoint and the current launch. Only after both links are verified
  may the parent issue a ticket bearing the current worker identity,
  instance and its own unique request. Bind the choices independently.
  The relay neither transports nor grants those choices.
- Call `ac_relay_step` from one supervisor context. A call performs at
  most one ticket, observation or retirement step, with no wait for a
  reply. The manager checks the actual child while the owner checks the
  manager. The parent is still responsible for checking observation
  times, input timing, source, order, contents and the pilot switch.
  A hung but running process can only be detected through these bounds.
- On withdrawal the parent stops assistance immediately. The manager
  asks the worker to clear its state. One crossing measurement may be
  discarded. Only a matching acknowledgment can retire the old request.
  A deadline, termination, invalid report or backlog ends the connection.
- A zero return is terminal. The host must close its parent link
  immediately, finish using the worker endpoint and stop the relay
  before returning control to the supervisor. Use new pairs for another
  launch. Never wait on the manager to pass through a pilot input.

The transport carries requests and measurements only. It supplies
neither the original accepted input nor an operation to forward it.
Run `python -m pytest tests/test_pilot_relay.py` with a Linux C compiler.

## Confirming the current input

A simulator that rechecks its accepted input after calculation can use
`ac_session_stage` and `ac_session_confirm` in place of
`ac_session_frame`. Only the trusted owner may perform these calls.
Keep the current accepted frame under exclusive owner control.

1. Read the active binding, selected settings, worker and accepted frame
   metadata from the owner. Set `single` to one only for a single,
   independently accepted frame. A read length or valid checksum cannot
   establish this. Use the current monotonic time for staging.
2. Stage against the unmodified input. Every result leaves the bytes
   intact. Only `AC_PENDING` warrants a second check. The original remains
   available if the check cannot run or the application exits.
3. Recheck worker health, authorization, ordering, link and frame identity.
   Supply the owner's current state and clock to confirmation. A new
   switch reading, settings change, superseding frame or loss must be
   reflected in the new evidence. Reject an unavailable reading. Never
   construct the second reading by copying back the session's own state.
4. Only `AC_ADJUSTED` from confirmation changes the caller's buffer.
   Failure consumes the proposal. An intervening observation, frame,
   cancellation, tick or close also erases it. There is no retry.
   A later frame requires its own decision.

The simulator owns serialization from the last check through use of the
accepted input. Neither the session nor a worker can perform that task
for another process. Keep independent loss handling and never supply
a cached vector in place of missing input. This API has no sender, live
binding or public widget permission.

## One verified read per decision

A simulator owner may instead stage and confirm the **entire** current
read with `ac_session_stage_read` and `ac_session_confirm_read`. Rebuild
the host and library together. The session now reserves more space for
the original bytes. The single-frame functions keep their semantics.

Use this mode for an entire binding. Count one delivery per read,
including standalone status. Never turn portions from different reads
into one accepted delivery. The owner must know that both ends are
packet boundaries, identify exactly one accepted input and supply the
actual extent and offset. Set `complete` and `selected.single` only
with that independent evidence. Neither the length, a checksum nor a
copy of the stream establishes it.

Within the 64-byte limit, a read can contain one 26-byte channel frame
and up to two 14-byte link reports in any order. Use the offset of the
channel frame. One standalone link report at offset zero is also valid.
It cannot keep pilot input current. Every report needs a valid checksum
and quality from 1 to 100. Healthy reports cannot authorize a change
without a separate fresh signal check.

A fragment, another channel frame, unknown message or ambiguous boundary
cancels the request. Pass the original through immediately. Do not scan,
join, wait or retry. A new low is required before another request.
Confirmation checks the whole original read again, including neighboring
reports. A successful change replaces only the selected channel frame.
An owner cannot confirm a whole read through the single-frame function
or vice versa. The owner still controls final use of the bytes. This
interface provides no I/O or receiver binding.

## Following a known boundary

The optional cursor lets a simulator classify one returned read without
knowing the test layout. Only the trusted input owner may use it.

1. Establish a packet boundary from the source independently. Pass its
   position to `ac_cursor_anchor`. A new stream has a fresh nonzero epoch.
   Its counters cover every nonempty read and every byte since the start
   of the stream. A zero position is appropriate only for a source known
   to start on a boundary. Attaching a reader provides no such guarantee.
2. Pass each original read exactly once to `ac_cursor_advance`, with the
   epoch and both cumulative counters **after** that read. Read sizes
   must be between 1 and 64 bytes. A position jump, unsupported type,
   invalid checksum or malformed input returns `AC_NO_BOUNDARY` and
   invalidates the cursor. Require an independent boundary to start again.
3. On `AC_NO_BOUNDARY` or `AC_MANUAL_READ`, cancel the session and leave
   the entire original read unchanged. Retire the worker request. A
   complete read containing several channel records also stays manual.
   Both halves of a split are manual, even when another complete packet
   shares the second read. Partial length and checksum state can identify
   the following boundary. They cannot recover an earlier input.
4. A lone link report returns `AC_STATUS_READ`. One complete channel
   packet with only valid neighboring link reports returns
   `AC_CHANNEL_READ`. Check the extent against the current delivery.
   Only an independently authorized owner can use that length and offset
   in the [complete-read checks](#one-verified-read-per-decision). Verify
   the cursor still describes that delivery before confirmation.

The cursor retains no pilot payload and has no access to session state.
It cannot authenticate a stream, infer link health, change an input,
or detect data lost before the source counts it. A valid layout does
not remove any of the owner checks above.

## Returning the current read

The host can bind a new session to one trusted input with
`ac_side_attach`. Only the host supplies the initial stream position,
the current delivery and policy, monotonically increasing observation
revision, and time of the pilot update. Repeated deliveries from the same
update retain its time. Equal channel values do not establish its age.
The inspect function must be a bounded local operation and must report
withdrawal even when no new image arrived.

Use `ac_reader_receive` for a caller that passes its existing read to
the owner. Alternatively, a caller that already performed that read uses
`ac_reader_complete` once on the same buffer, preserving the original
error state. Make any passive copy first. Dispatch that buffer once with
the original result. Never use both entry points on the same read.

The owner checks the current evidence and the complete span, then
rechecks source, position, switch authorization, settings, observation
revision, pilot age and link state before committing. Only
`AC_ADJUSTED` can change bytes. Split records, multiple vectors and
ambiguity preserve the entire read. A positive status deadline adds a
separate veto for missing, stale or invalid link statistics. It cannot
replace current signal evidence. A repeated delivery of the initial
high cannot authorize a correction.

Call `ac_side_tick` on idle intervals. An interrupted or would-block
result consumes no input. EOF, other errors, a lost boundary or failed
inspection detach the owner. Detach before a worker, binding or settings
change. Reading remains available without an active owner. These calls
provide no source of their own or widget transport.

## Opt-in supervisor

A trusted host can build the visual manager with `AC_MANAGED_INPUT`,
`pilot/host.c`, `managed.c`, `observer.c` and `exchange.c`. This option
excludes the simulation switches. Supply a new zeroed `ac_exchange` in
private memory shared only by the two trusted owners. Use the same ABI
and monotonic clock for both. Do not expose the allocation to a widget.

1. Before `ac_managed_main` serves requests, call `ac_host_register`
   with the exchange, approved worker hash, permitted selectors and
   local clock. The supervisor verifies the launch. The child receives
   a private observation descriptor. No control bytes travel on it.
2. Use `read_managed` and `apply_managed` from `pilot/choices.py` on the
   authenticated management path. The settings include a roll bit, a yaw
   bit and one percentage. A change requires the active profile, worker,
   switch revision and launch nonce. It stops the old worker and verifies
   new settings independently. Restart and reassignment default to zero.
3. On the input side, use `ac_exchange_load` and match every assignment
   field against the approved route. Confirm the heartbeat and version
   at use. The caller must withdraw on any missed event, unverified
   snapshot or changed identity. Issue a ticket with
   `ac_exchange_select` only for an authorized request. Cancel locally
   before publishing a null ticket. The supervisor orders any new grant
   after acknowledgement of the old reset. A worker fault ends the link.
4. Consume the four-entry interval history in order, once per row.
   A timed receipt is stamped by the supervisor after validation. It
   cannot renew the image clock. Recheck the acquisition time against
   current time before using a proposed change.

### Cancellation before reset

The supervisor can receive a final picture and a data-free end for
the same active request together. In this case only the verified end
reaches the input owner. Both messages must pass their individual
checks and the queue must then be empty. A second picture or any
further message fails the entire binding. The worker must acknowledge
reset before a new request can start. During retirement neither
message can reach the input owner.

### Source timing

`ac_stream_record` validates the original bytes against an independently
established boundary and cumulative counts. Its timestamps refer to the
local serial stream. Its link evidence is the most recent valid positive
uplink report. It cannot verify a transmitter, cut-on-loss configuration,
applied route, queued input age or remote receipt. The owner must verify
the active source separately. The optional `max_signal_age` is bounded
by 125 ms and the hold limit. Zero uses the input deadline. Never
update the signal timestamp from repeated channel data. The input
deadline remains independent.

Use `ac_stream_track` before any delivery to restrict change detection
to the selector and chosen axes. A payload difference or repetition
alone cannot prove a remote update. A delayed sample entirely within an
earlier release interval stays manual without moving that interval.
No default settings, callback, installation or forwarding mechanism is
supplied for a physical receiver. Rebuild both sides after header changes.


### One split link report between two complete channel packets

The default cursor policy above is unchanged. An owner with both parsers
at the same unused boundary may call `ac_stream_pair_reports` after
`ac_stream_track` and `ac_side_attach`. Check for success before starting.

The first read must contain a whole channel packet followed by 3 to
13 bytes of one link report. LOW, training and pilot override apply
immediately. The entire read is returned unchanged. Neither the prefix
nor a timeout can refresh signal evidence. The next read must finish
that report and contain exactly one complete channel packet. The
validated report uses the earlier bound. Both inspectors must agree
on the report time and the original bytes before the current channel
packet can change. An expired request stays cancelled.

No payload is queued. A split channel packet, untyped prefix, extra
record, lost boundary, bad checksum or invalid quality cannot use
this path. The fixture covers both parsers with generated inputs.
Rebuild the owner and stream library together.

### Identical repeat between a report and another pilot packet

`ac_stream_guard_repeats` is the stricter comparison option for two
independent parsers. Call it in place of `ac_stream_pair_reports` at
the unused boundary. It includes that report handling. Any separate
boundary cursor must enable `discovery` at the same anchor.

The first read can contain a complete valid link report and 3 to 25
bytes of a channel packet. Compare the available payload bytes with
a previous complete original. Check the remaining bytes against the
same reference on the next read, which must finish the checksum and
contain exactly one more whole channel packet. Never construct a pilot
packet from fragments. Never extend the input clock with a repeat.
Only the link report and separate whole packet can update their own
state. Both original reads pass unmodified. If any compared bit differs,
the request ends. The next change still needs an eligible complete read.

With this option a six-byte radio discovery ping to the broadcast
address cancels any request. Its exact header, addresses and checksum
must be valid to preserve framing. Unknown layouts do not trigger
a search for a new boundary. A second signal check can be necessary
when the first after a gap also records the withdrawal.

### Configuring an approved launch

The first-party receiver settings panel can configure the
[opt-in supervisor](#opt-in-supervisor). The standard build has no
input settings. A release engineer must supply a separate tuple to
`_registration(..., managed_inputs=...)` at build time. Each item
pins the widget identifier, version, package SHA-256, worker SHA-256,
ordered AUX allowlist and service SHA-256 in that order. The release
must already be in the host's reviewed catalog. Neither a widget
manifest nor local preferences can extend these pins.

On a bound Max WF or HF running 19.2.17, select an approved switch
channel first. A running, verified service on the same receiver and
boot can then report the choices for this launch. The operator selects
roll, yaw or both and an integer weight from 0 to 100. Clearing the
axes or choosing zero disables contributions. Pitch and throttle have
no settings. The channel selection is persistent. Axes and weight
return to zero on the next ordinary launch.

The manager accepts one `input` action under the existing receiver
binding and operation lock. Its selection contains only `revision`,
`channel`, `nonce`, `roll`, `yaw` and `weight`. The nonce is a decimal
string to preserve the full unsigned 64-bit identifier. Before the
single change the service checks the current release, switch and
launch. Afterwards it checks the supervisor's new launch identifier,
reads current status and independently reads the choices again. An
ambiguous response requires a fresh inspection. Never retry a change
automatically.

A settings confirmation describes the new launch only. The owner
still requires LOW before HIGH. No steering data travels through the
desktop, and no desktop process needs to stay connected. A physical
port, verified route and dispatch integration remain the responsibility
of the receiver host.

## Building a first-party managed input release

Use the SDK's [managed input composer](../../tools/compose_managed_input.py)
when the application team owns the receiver service. The widget follows
the ordinary visual package contract. A widget author cannot activate
input settings through a manifest field. The release engineer separately
approves one complete host kit. The ordinary visual builder remains
available without this capability.

```sh
python -I -B tools/compose_managed_input.py "$HOST_KIT" "$NEW_STAGE" \
  --reviewed-sha256 "$APPROVED_BUILD_SHA256"
```

Obtain the expected digest of `build.json` from the independent host review.
Keep both directories outside the source tree. Use a fresh output directory.
The digest binds the following ABI 2 inputs together.

- `build.json` has the integer `abi` 2, `firmware` "19.2.17", `profiles`
  ["vrx.max.wf", "vrx.max.hf"], `manager` "visionctl", `input`
  "managed-side-crsf", `physical_qualification` false, the exact widget
  `version`, lowercase 40-digit Git revisions `ac` and `source`, and
  `files`. The source revision must match the provider. Record the AC
  revision that built the host. The separate base digest in the output
  identifies the desktop inventory used for composition.
- `files` maps each relative input name to its lowercase SHA-256 digest.
  Include `approval.json` with one reviewed visual release and an explicit
  ordered AUX list, `library/<package name>`, the matching `worker`,
  `visionctl`, `lib<widget>_input.a` and `include/reader.h`. Additional
  flat header files under `include/` are allowed. Exclude the receipt
  itself. Unlisted files stay outside the stage.
- Omit `frame_age_ms` or use 80 in the ABI 2 approval. The supplied
  supervisor is already compiled. Check the display lifetime when
  reviewing the host build. The visual composer can compile a shorter
  display lifetime from source. This setting never changes input expiry.
- The ARM64 manager, static library and headers belong to the application.
  Only the approved worker goes through the widget upload operation.
  The composer checks digests and basic file formats without running
  supplied programs. Review and verify the actual build and ABI before
  approving its digest.

The composer verifies both profiles with the staged desktop code before
publishing the directory. `receipt.json` identifies the exact host approval
and generated registration. The new build still requires a receiver
application that owns the original input, links the library, supervises
the manager and supplies a verified display. Composition grants no
physical control authority and makes no change to receiver startup.
