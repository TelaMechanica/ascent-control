# Service Mode recovery for receivers sharing USB identity

Service Mode previously kept one receiver trust record per USB container. When
two receivers share that host identity, the selected receiver can present a
different host key from the saved record. The manual fingerprint check now
offers a separate receiver-scoped trust record without replacing the older
container record. It requires the selected receiver's model, serial and hardware,
a fresh USB-bound observation, explicit confirmation, authenticated SSH with an
already authorized compatible credential, and matching read-only boot checks.

The preferred confirmation compares the fingerprint against an independent
trusted reference. For an operator who does not have one, a separate action
requires two explicit confirmations that USB selection and observation alone
do not authenticate the receiver. This choice trusts the first observed key and
carries the risk of trusting an impostor. Neither action installs a client key.

In portable-key mode, when the portable key is not ECDSA, an already present
protected P-256 credential can be selected for an ECDSA request without replacing
the portable key. This supports recovery of a separately retained credential.
It does not provide general per-receiver credential selection when multiple
keys use the same algorithm.

The current unit-scoped record is immutable: a later host-key change for that
same scoped unit is blocked and still needs a separate reviewed rotation workflow.
A saved enrollment records a previous setup. The manual check displays a changed
receiver identity when it observes a different host key. If a pinned connection
receives an explicit public-key refusal, an administrator with working access to
that receiver can authorize the existing PC public key displayed in AC+. A timeout
leaves client authorization unknown. An authenticated boot read must return a
valid boot identifier for the recovery to complete.
The workflow is host-tested and the runtime was exercised during a selected MAX
recovery; it is not a factory-fresh enrollment or a multi-platform hardware
qualification. Selection and boot checks reduce races but cannot make a physical
receiver operation atomic with a local trust-record write.
