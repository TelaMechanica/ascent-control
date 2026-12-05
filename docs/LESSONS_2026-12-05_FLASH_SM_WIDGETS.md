# Lessons — one-button flash, Service Mode restore, widget update path (2026-12-05)

Session outcome: the one-button firmware flash and one-touch Service Mode were
repaired and verified on a Classic (Gnd485) bench unit (flash to 19.2.17,
verify MATCH; Service Mode ACTIVE). FCC mode was made version-agnostic. The map
build budget was traced and unblocked. The on-device widget *update* was scoped
and found to depend on a current desktop build, not on new backend code.

Nothing here contains device serials, BB IDs, host names, or operator identity.

## 1. One-button flash failed on three *stacked* regressions, not one bug

The symptom ("firmware upgrade glitch again") was a single visible failure with
three independent causes, each of which had to be fixed before the next surfaced:

1. **Incomplete initial identity.** The pre-flash command-60 read intermittently
   returns an empty serial. A single read is not enough — a bounded re-read
   (a few attempts with a short delay) settles it. Without it the flow aborts at
   `FIRMWARE_INITIAL_IDENTITY_INCOMPLETE` before sending anything.
2. **Clean-mode zeroes the hardware-version suffix.** After the reboot into the
   clean updater, the hardware string loses its version tail
   (`...-V1.1-1.0` becomes `...-V0.0-0.0`). Reconnect identity must therefore
   match on the **board prefix**, not the full hardware string, or it fails at
   `FIRMWARE_RECONNECT_IDENTITY_UNVERIFIED`.
3. **The reconnect needs settling.** The post-flash reconnect must be retried
   with an interval, and the absent serial tolerated, before declaring the
   identity unverified.

Lesson: when a "simple" flow keeps failing after each fix, suspect *stacked*
regressions and add logging that names which stage failed, rather than patching
one symptom at a time.

## 2. The real root cause was a silently reverted fix

The failures recurred because the public branch had **reverted whole fix
commits** that had been proven earlier (ssh-rsa host-key support; the
ecdsa-key-routing + first-access-retry change). Re-deriving the fix from scratch
wasted a cycle. Lesson: before re-solving a "new" failure, check whether a known
fix was reverted — compare against the last-good commit, don't assume forward
progress.

## 3. Service Mode on ECDSA receivers: route the right key

Classic/Gnd485 units run an ECDSA-only dropbear with an `ssh-rsa` host key.
In portable-key mode the credential selection must route an ECDSA receiver to the
ECDSA client key, not the default ed25519 key, or the handshake fails
`CLIENT_KEY_ALGORITHM_INCOMPATIBLE`. The host-key fingerprinting must also accept
`ssh-rsa` alongside ed25519 and ecdsa-nistp256.

## 4. Service Mode "ACTIVE" must mean a live auth, not a local record

A false-positive ACTIVE came from reporting the *local enrollment record*
(`enrolled()`) instead of a *live device auth probe*
(`enrollment_authenticated()`). A status endpoint that gates UI state must report
the signal it claims to report: if it says "the device accepts us," it must have
just proved that against the device.

## 5. FCC mode is a hardware-FAMILY property — gate on prefix, not exact version

The `bb_stb` unlock mechanism (which field, SD setter vs direct `fact_env` write,
the stock value) is a property of the hardware family, not the firmware number.
Gating on an exact firmware string (`..._19_2_4`) disqualifies the same unit the
moment the vendor ships a bump. Match on device name + board + firmware **family
prefix** (`Ascent_VRX_Max_`, `Ascent_VRX_Pro_`, `Ascent_G_Gnd_`) and everything
else fails closed. A vendor firmware update must never force this work to be
redone.

## 6. Map build budget: the gate was a default, not a cap

A "FAIL — OVER BUDGET" on map builds was a *default field value* (256 MB), not a
hard limit. `fits_budget` only checks `estimate <= budget` with no ceiling, and
the host takes whatever the widget sends. Raising the "Size budget (MB)" field
unblocks any size. The durable fix is raising the default
(`MAPS_DEFAULT_BUDGET_MB`) so operators do not re-hit it; the area still has a
separate longest-side limit that is unrelated to the byte budget.

## 7. The widget "Update" cog is a library+build problem, not a missing feature

The lifecycle already computes an `update` action when the approved release pins
contain a version newer than the one loaded on the device
(`update if requested > previous`). "The cog only shows Load" means the running
desktop build's **widget library** does not contain a *verified* newer archive,
or the running build predates the pins that name it. Diagnose in this order:
is the newer version in the approved pins → is the matching archive present in
the configured widget library → does its sha256 match the pin. Staging a zip into
a stale build whose pins do not know the version produces a button that does
nothing — avoid it.

## 8. Accountability: local work is not done until it is on the remote

Fixes that live only on a local branch are one disk failure from gone. Verify a
push actually landed with `git ls-remote` against the exact ref, not a
reassuring "Everything up-to-date." A privacy gate that passes only after
dispositioning findings is a *correct* pass when each disposition is a verified
false positive (string-literal key markers, binary-image coincidences, synthetic
test fixtures) — record the disposition with the current content hash so an edit
to the file re-opens the review instead of silently carrying a stale allow.
