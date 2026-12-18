# Ascent VRX Max WF panel bench, 2026-12-18

AC+ 0.51.37, receiver firmware 19.2.17, C01 Mild, installed Tracker 0.2.0.
Control source reference for the follow-up work is 5dbd2ad. No replacement
firmware, desktop application or widget was installed during this check.

## Receiver mode and panel readback

The stock Device menu calls Normal **Standard**. With the aircraft disconnected,
the operator authorized a Service Mode settings change in each direction.
Each change preserved a backup, changed only the selected mode and used the
manufacturer restart. Each restart produced a new boot identity.

| Stage | Saved mode | Active board relay flag | Observation |
| --- | --- | --- | --- |
| Initial Normal | 0 | false | Stock menu showed Standard |
| Relay | 2 | true | Operator confirmed Relay. The physical MODE field still showed a dash. |
| Restored Normal | 0 | false | Operator visually confirmed Normal. Final panel text unverified. |

The earlier field failure reproduced with independently verified Relay state.
Tracker still owned the panel serial port. The independent service socket was
absent. The existing status provider stops sending mode and network information
when another process owns the port. The panel expires mode after 4.5 seconds.
C01 animation continuing through a receiver restart cannot verify mode.

## Other observations

- The operator confirmed C01 boot and idle animation. Frequency and power
  remained blank. Numeric MCS appeared while linked. Graphical quality bars
  require separate evidence from the modulation index.
- Simulated panel controls selected the other stored SD map and restored the
  original. Renderer readback confirmed both changes.
- With the overlay hidden and RC switching off, Picker accepted two eligible
  aircraft in a six-slot rack. The runtime confirmed slot 4 followed by slot 3
  using one-based numbering. Radio link was present after each transaction.
  Live aircraft identity remained inconclusive. The operator did not have a
  coordinated opportunity to confirm the camera changes.

## Next physical acceptance

AC+ must own the panel independently. Start with no widgets, verify mode,
signal quality, frequency, power and interfaces, then check that loading,
pausing and removing each provider leaves the owner unchanged. Verify the
5D confirmation and cancellation paths, reboot and compare the panel with
both receiver readings. Verify factory recovery and the C01 transitions.
Arrange a visible video feed and announce each Picker target before selection.
Wait for operator confirmation before moving on. Check the Ascent VRX Max HF
separately. This record does not qualify a new installer or physical 5D action.
