# Private AC+ composition

This branch is the private AC+ composition for the reviewed public base. Keep
its source, payload manifests and build artifacts inside approved private
storage. The public build continues to run its existing boundary verifier
against the unmodified public source and payload.

From PowerShell, first build the exact reviewed public source using
`tools/Build-Installer.ps1 -Edition acplus -PublishOnly`. Retain its complete
work directory and select the same revision for the private build. Run the
private source branch's `tools/Publish-PrivateACPlus.ps1 -PublicBuildDir <base
work directory> -WorkDir <new directory> -BuildRevision <same build revision>`.
The public base is verified again before staging. The composer verifies each
original and replacement hash and validates the output against the base's
complete publish inventory. A different core source revision needs a reviewed
overlay and refreshed base and replacement pins.

The private composition includes the Expanded RF (FCC) Mode control on Manage
RF. It uses the selected receiver's existing enrolled Service Mode lease and
accepts the exact older Ascent VRX Max WF hardware and 19.2.4 firmware tuple. Later Ascent VRX Max
firmware can use different mode values and remains unsupported here. The
operator reviews the receiver identity and the reboot action before submission.
Readback can confirm the requested vendor flag only on the same authenticated
unit with a changed boot identity. The vendor flag and expanded table presence
are separate observations. Physical RF behavior and restoration require the
authorized bench check.

Publish-only leaves a private audit manifest in `private-publish.json`. Any
installer packaging or release is a separate approval and verification step.
