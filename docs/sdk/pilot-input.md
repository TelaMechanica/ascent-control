# Side input owner simulation

The public release has no pilot input capability for widgets. The visual
service can observe an approved switch. It never opens a control endpoint.
The C contract in `tools/widget_sources/pilot` is compiled only by tests.
No installer, service, manifest or capability registry enables this code.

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
  unchanged during this wait. The first real image closes the wait, even
  when it contains no target. Missing or malformed samples still cancel.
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
