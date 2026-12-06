# Independent receiver widget updates: implementation contract

This document describes a proposed developer contract. It does not add an
update action, establish support for a receiver, or announce a new payload.
An update is offered only when the host contains an implemented, reviewed
transaction for the exact source and target versions and receiver profile.

## Scope and ownership

Widget Manager owns inventory, offers, explicit user actions and result
presentation. Each widget owns its receiver code, configuration and lifecycle.
Mapster and Picker updates must not stop, replace or change configuration for
another widget. Headless operation must not depend on the PC after activation.
MAX HF and MAX WF share a MAX profile; Pro and Classic require separate reviewed
profiles. A legacy shared-runtime updater is not an independent update path.

Shared components such as a UART telemetry tap require an explicitly named,
separately managed provider and ownership contract. Merely using a shared ring
does not establish that the provider survives unloading its current installer.
Until provider ownership and migration are implemented and verified, do not
claim that a consumer remains functional after removing that provider.

## Reviewed release record

Each supported receiver release needs a trusted host-side record containing:

* Stable widget ID, receiver component version and exact supported profile.
* Exact archive hash, bounded archive size, full safe-path file inventory and
  per-file hashes; the package version and PC view version remain separate.
* Allowed predecessor records, each with an exact receiver inventory digest and
  lifecycle/installation version. Unknown, mixed or modified files are not a
  predecessor merely because their version string appears compatible.
* A reviewed transaction implementation and its fixed command/transfer
  fingerprints, plus explicit configuration and shared-provider boundaries.
* Startup and runtime compatibility, free-space requirements and documented
  interruption/reboot behavior. Semantic version ordering alone is not a
  compatibility or rollback guarantee.

The current host's exact hash allowlist is not publisher authentication. Signed
metadata and independently distributed third-party updates require a separate
trust design. No example below is an approved release or an executable package.

## Offer and explicit action

The host reads a fresh bound receiver identity, boot identity, per-widget file
inventory, observed runtime state and startup intent. It compares these with an
available verified release record. Only an exact supported transition yields an
Update offer. A running widget with matching bytes should be reported as current;
an unavailable, modified or incompatible target should explain why no update is
offered. Importing a package does not mutate the receiver.

An offer is bound to its selected target, boot, observed predecessor inventory,
widget ID and target release. The explicit Update request carries that identity
and is checked again immediately before device mutation. A changed target,
reboot, changed predecessor, busy widget or missing/conflicting package refuses
the action. A UI version string is never authorization to run receiver code.

## Transaction and recovery

1. Verify the whole package and all component bytes before making a receiver
   change. Stage the new widget-owned files to a unique private location on the
   same filesystem; reject links, unexpected paths and insufficient space.
2. Acquire a bounded receiver-side per-widget lock and any separately specified
   shared-provider lock. Recheck boot, exact predecessor and runtime state while
   holding the locks. Concurrent processes and unknown ownership are refusals.
3. Preserve the prior reviewed widget files, startup intent and widget-owned
   configuration. Never reset, delete or silently migrate configuration. Do not
   touch another widget or shared provider outside its documented transaction.
4. Write a durable transaction record before changing activation state. Switch
   only the owned widget's activation pointer or other explicitly reviewed atomic
   boundary. A versioned side-by-side layout is one possible design, but existing
   layouts require an individually reviewed migration; a pointer alone cannot
   make existing programs reload safely.
5. If previously running, activate and verify the new process, executable
   identity, service health and resulting inventory. If previously unloaded,
   preserve that intent and do not silently start it. Recheck target and boot.
6. Keep the previous version until successful readback and explicit retention
   policy permits removal. A supported rollback is its own reviewed action and
   must restore configuration and startup intent, not merely replace files.

Recovery must be specified and tested for interruption at each step, including
power loss, a full filesystem, stale locks and failed or partial activation. A
known local failure can use a documented rollback only while ownership and boot
remain verified. An interrupted SSH response or changed boot yields an
**outcome unknown** state: reconcile the receiver read-only and do not repeat,
delete staging or attempt a blind rollback. Physical confirmation and a fresh
readback are separate from a command acknowledgement.

## Required checks before admission

Tests must exercise each widget and profile separately: recognized and unknown
predecessors, corrupted/conflicting packages, boot and selection changes before
and during staging, concurrent attempts, disk-full and partial writes, activation
failure, crash/power-loss recovery, and a retained unloaded state. Verify that
the other widget's processes, configuration, display and startup intent remain
unchanged. Test shared-provider upgrade/removal independently with both consumers
present, one present and neither present. Host tests do not qualify a receiver;
the exact package and profile need explicit bench evidence before a supported
Update offer is shipped.
