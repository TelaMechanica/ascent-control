# Releasing Ascent Control (AC / AC+)

The standard for cutting a public release and writing its GitHub release notes, so
every release reads the same. Applies to AC and the paired AC/AC+ line.

## Product name

The product is **Ascent Control** (title case), editions **AC** and **AC+**. Do not
write "ASCENT Control" (all caps) in release titles or notes.

## Version mechanics

`runtime/dev_harness.py` `APP_VERSION` and `release/public-payload.json` `version`
**must be equal** — the publish verifier rejects drift
(`tests/test_public_runtime_resources.py::test_public_msi_verifier_rejects_backend_version_drift`).
Any change to `runtime/dev_harness.py` (including the version string) must be re-pinned
in **both** places it appears in `release/public-payload.json`: the `files[]` entry and
the `source_files` map. `tools/check_public_runtime.py` must pass.

## Cut procedure

1. Branch from `main`; bump `APP_VERSION` + payload `version`; re-pin `dev_harness.py`
   (sha256 in `files[]` and `source_files`).
2. `python3 -m pytest tests/ -q` (green) and `python3 tools/check_public_runtime.py`.
3. PR → `main`; wait for `contracts` + `windows-publish` CI green; merge.
4. Annotated tag `vX.Y.Z` on the merge commit; push it. The tag triggers
   `windows-msi.yml`, which builds both MSIs + `SHA256SUMS.txt` as the
   `public-windows-msi` artifact.
5. Download that artifact; create the GitHub release from the notes template below,
   attaching both MSIs and `SHA256SUMS.txt`, `--latest`.

The tag push and the release creation are the only public/irreversible steps.

## Release-notes template

Sections appear in this order. Omit a section only when it is genuinely empty. No H1
heading in the body — the release **title** already carries "Ascent Control X.Y.Z".

```
<Bold one-line lead: what this release is + "built from one source at tag vX.Y.Z">
[Superseded banner here, bold, with a link to the successor — only if superseded]

## Downloads
<table: Installer | Edition | SHA-256>   (drop the Edition column for AC-only releases)
Verify downloads with `SHA256SUMS*.txt` (attached). The MSI(s) are unsigned;
Microsoft Edge WebView2 Runtime is required by the desktop host.
**Build validation:** <test/subtest counts, CI build, payload/privacy checks> — when reported.

## What's new
- terse change bullets; link (#PR) where useful

## Known limitations
- unqualified hardware, bench caveats, unsigned MSI
- for AC+: the Service Mode "functional, bench-proven *design*; re-qualify on your
  own receiver" language, verbatim (see below)

## Release pairing          (only when AC and AC+ ship on different version numbers)
- which AC+ build this AC release pairs with, and how AC+ is distributed

## Licensing & source
- Full block ONLY when license terms or source availability change (e.g. the GPL move
  in 0.43.57). Otherwise a one-line pointer: "GPL-3.0-only with the recorded
  firmware-linking additional permission; corresponding source is this release tag."

## Reporting
- file Issues with version/steps/sanitized error text; strip personal paths & device IDs
```

## Fixed language — do not soften

AC+ Service Mode is **functional, bench-proven *design*; re-qualify on your own
receiver.** A specific public build is **not** independently bench-proven end-to-end
unless a bench record for that exact build says so. Never write "proven on this build."
State plainly when a capability is withheld (e.g. automated receiver-side revocation) and
why ("recovery required" rather than claiming the receiver was restored).

## Pre-publish checklist

- [ ] `APP_VERSION` == payload `version`; `dev_harness.py` re-pinned in both spots
- [ ] `pytest tests/` green; `check_public_runtime.py` passes
- [ ] CI `contracts` + `windows-publish` green on the merge
- [ ] Tag is annotated, on the merge commit
- [ ] `windows-msi.yml` succeeded; MSIs + `SHA256SUMS.txt` downloaded
- [ ] Notes follow the template; title is "Ascent Control X.Y.Z" (title case)
- [ ] SHA-256 in the Downloads table matches the attached `SHA256SUMS`
- [ ] Honest-status language present and unsoftened for any AC+ release
- [ ] `--latest` set; superseded predecessors get a Superseded banner if appropriate
