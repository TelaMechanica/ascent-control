# Official widget release catalog preview

The distribution checker can describe reviewed unified ZIPs without rebuilding,
installing, or running them. Supply local artifacts from the distribution checks.

```sh
python tools/check_widget_distribution.py --sequence 1 --catalog \
  ascent-picker-1.2.9.zip ascent-netrunner-2.10.11.zip > catalog-1.json
python tools/check_widget_distribution.py --sequence 2 --previous catalog-1.json \
  --catalog ascent-netrunner-2.10.12.zip > catalog-2.json
```

Check the exit status before using the output. Missing widget inputs appear on
standard error. Earlier releases stay in the catalog. The generator accepts reviewed unified packages for
Mapster, NetRunner, Picker and Tracker. It checks the pinned Tracker ZIP before
opening it, checks the Home provider against its own pin, and verifies both
nested manifests. Standalone desktop ZIPs are ineligible.

To reconstruct the historical sequence 5 from the nine reviewed artifacts, run

```sh
python tools/check_widget_distribution.py --sequence 5 --catalog \
  ascent-mapster-1.2.3.zip ascent-mapster-1.2.4.zip \
  ascent-mapster-1.2.5.zip ascent-mapster-1.2.6.zip \
  ascent-netrunner-2.10.11.zip ascent-netrunner-2.10.12.zip \
  ascent-picker-1.2.9.zip ascent-picker-1.2.10.zip ascent-tracker-0.2.0.zip > catalog-5.json
```

Compare parsed JSON with the corresponding historical catalog. The command
writes compact JSON. Reformatting changes the digest and invalidates any
signature over the original bytes. Generation never activates a catalog.

The catalog records the official source repository, three-part release version,
outer ZIP name and digest, provider commit and digest, receiver bundle version
and digest, and the two accepted schema identifiers. The receiver bundle version
describes the bundle. Individual receiver variants can carry other versions.
Receiver status requires independent device evidence. The runtime capabilities
schema describes the existing host bridge. The provisional SDK 0.1 text preview
has a separate package format.

`ascent_core.widget_release_catalog.validate_catalog(data, previous=prior)`
checks immutable JSON bytes, catalog sequence and preservation of all previously
accepted identities. `verify_package(data, filename, package, previous=prior)`
also checks the exact archive, its three members and the component manifests.
The validator imports no compiled provider pin tables. The generator uses the
distribution review tables to decide which artifacts it may describe.

These are data checks only. A matching repository name or digest cannot prove
authorship. A caller must authenticate the catalog independently, keep the last
accepted bytes in protected storage and supply them on subsequent validations.
Without that history a first observation cannot detect replay. No automatic
download, trust decision, permission expansion, execution, receiver operation
or change to installed host admission is included. See [publisher trust](PUBLISHER_TRUST.md).

## Check an independently supplied release

```sh
python tools/check_widget_distribution.py --verify-catalog catalog.json ascent-tracker-0.2.0.zip
```

Supply `--previous FILE` to check an existing catalog history. Authenticate
the catalog through a trusted channel before using the result. A successful
integrity check grants no installation rights and does not run package code.

The Tracker adapter checks the Home view inventory, provider revision and
per-file hashes. The station bundle must carry the same release version as
the outer package. Only the `vrx.max.wf` profile is currently accepted.
The station source and both opaque archives are bound to that bundle.
The verifier checks their digests without unpacking or executing them.
Tracker packages have a 16 MiB limit to accommodate the runtime, grid and
station services. Other unified packages retain the 10 MiB limit.

### Offline station staging

After separate publisher and package review, use the following check on
the station package. It runs in memory and does not write any receiver files.

```sh
python tools/check_widget_distribution.py --verify-catalog catalog.json ascent-tracker-0.2.0.zip --stage-station
```

Staging bounds both archives before processing files. It checks the station
source and checksums, preserves only known relative library links and skips
dependency bytecode only when its matching source is present. The station
settings directory uses its payload digest. The operator's position file
stays outside the package. The reported tree hash covers regular file
contents and relative names. The staging archive hash also covers modes
and links. Neither proves that the receiver has enough space or that either
service can start. A caller must verify hardware, session, authorization and
rollback independently before deployment.

The staged file count includes the elevation grid. The separate application
inventory excludes the grid and any saved position. Its paired release digest
binds the desktop provider, bundle, version and installed program files.
Recovery also verifies the expected directories and relative links. The grid
is checked independently and retained across unload. A clean installation
starts without a configured elevation. The shell tests use a synthetic
receiver with shared RTC and lock prerequisites already present.

### Optional offline publisher verification

Use the system OpenSSH verifier with a detached SSHSIG signature over the
exact catalog bytes. The namespace is `ascent.widget.release-catalog.v1`.
The key must be an Ed25519 OpenSSH public key. Obtain its SHA256 fingerprint
through a separate trusted channel. A fingerprint copied from the same
download cannot establish publisher identity.

```sh
python tools/check_widget_distribution.py --verify-catalog catalog.json widget-package.zip \
  --authenticate publisher.pub "$APPROVED_FINGERPRINT" catalog.json.sig \
  --previous previously-accepted.json
```

Substitute the release ZIP filename listed in the catalog. Retain the last
accepted catalog independently for sequence and rollback checks. On first
use the caller must establish which catalog is current. The command does
not store trust, change a receiver, enable executable plugins or enroll a
Service Mode key. A result of `integrity-only` means publisher verification
was omitted. For offline station staging the publisher field is null unless
the check succeeded. See [publisher trust](PUBLISHER_TRUST.md).

## Widget Manager acceptance

Bundled sequence 8 includes Picker 1.2.11, Mapster 1.2.6, NetRunner
2.10.12 and Tracker 0.2.2, with earlier releases retained for recovery.
At startup and on a Widget Manager scan the host selects the newest
approved unified ZIP per widget across Downloads and the library. It
automatically copies a newer Downloads package into the library after
rechecking its full digest. Equal versions already in the library win.
A conflicting library file stays untouched. Discovery grants no new trust
and sends no receiver commands. A new import triggers a status refresh
when Widget Manager is connected.

Choose Upgrade to apply an available release to a receiver. The update
requires the same receiver, selection, boot, running version and an exact
offer for the imported release. If any check fails, the import stays local.

Mapster 1.2.4 through 1.2.6 pair new desktops with the same Max 1.2.3 engine. A verified
upgrade records the paired release without replacing the engine or restarting
its process. The receiver file digests and paired receipt must agree. An
unknown receipt cannot be inferred from the engine version alone. The
connected sidebar follows the verified release while an upgrade is pending.
Keep the previous ZIP until upgrade and readback have succeeded.

Both status offers and action requests consult the same catalog and check the host adapter before dispatch. The first-party receiver remains responsible for the exact selected target, permissions, release inventory and transaction state. A NetRunner recovery suffix identifies a pending transaction, so it is checked against the observed pending record separately from versioned updates. A retained Tracker generation uses its own verified recovery archive.

The embedded catalog is authenticated by its build digest. Reviewed Mapster desktop updates can use the same Max receiver adapter under the startup policy below. A successfully verified new ZIP alone does not imply it can be deployed by this build.

## Retain and restore signed releases

Use an existing private directory on a local filesystem outside the scanned widget
folders. Keep a separate copy of the latest accepted catalog and the publisher
fingerprint for disaster recovery. Use a fingerprint obtained independently of
the ZIP, catalog and signing key file. The tool does not choose a publisher for you.

```sh
python tools/check_widget_distribution.py --verify-catalog catalog.json "$ZIP" \
  --authenticate publisher.pub "$APPROVED_FINGERPRINT" catalog.json.sig \
  --retain "$PRIVATE_DIRECTORY"

python tools/check_widget_distribution.py --restore-retained "$PRIVATE_DIRECTORY" \
  "$APPROVED_FINGERPRINT" "$ZIP_FILENAME" "$FULL_PACKAGE_SHA256" \
  --output-directory "$WIDGET_LIBRARY"
```

Use the ZIP basename and full SHA-256 returned by verification for the restore.
The catalog must retain all bundled releases. Reusing the same sequence requires
identical catalog bytes, including whitespace. A newer sequence may add releases
without replacing old records. Supply a trusted prior catalog with `--previous`
when initializing from an existing deployment. The store commits the catalog,
signature, public key and selected ZIP together. Repeat the first command for
each wanted package. Retaining a catalog alone does not save every ZIP it lists.

Restore checks the publisher again, checks the selected bytes and runs the
host's normal component checks. It preserves other versions and rejects a
conflicting file. Repeat a restore after interruption to complete missing files.
The operation does not launch a provider, change grants, or install anything on a
receiver. An incompatible release can be retained for a later host. Widget
Manager still requires a supported adapter for deployment.

A local database cannot detect replacement of the entire store with an older
backup. Before using a restored store, compare the catalog against an independent
current receipt. Keep development publishers in separate directories. Changing
the approved key cannot authorize an existing store signed with another key.


## Reviewed Mapster updates on an unchanged desktop

The Mapster adapter accepts a newer first-party desktop provider with the
same reviewed file layout and SDK contract. A compatible Max update may
replace the map engine while keeping the startup hook, startup script,
runtime bridge and overlay library byte-identical. AC+ validates the old
receipt and live engine, checks the replacement bytes before stopping the
old process and requires fresh status from the new engine. The engine and
manifest are restored on a failed switch while the shell can still run its
cleanup. Power loss requires a fresh inventory before further action.
Tracker station updates use the separate checks below.

1. Verify and retain the signed package as above. Use the
   `OfficialWidgetUpdates` directory beneath the fixed application configuration
   directory. Keep it separate from the widget library and downloads.
2. Review the package, provider and receiver digests in Widget Manager.
   Confirm the publisher fingerprint independently. Approval records the
   selected package in the local policy. Keep earlier approvals and imports
   for rollback. Never accept a policy file supplied by a widget.
3. Restart the desktop. Startup uses the system OpenSSH verifier, checks
   the signed catalog against the bundled history and checks every selected
   ZIP before registering any new provider. A failed check leaves only the
   bundled releases available and writes a diagnostic to standard error.
4. Leave the matching ZIP in Downloads for automatic import, or use the restore command
   above while the desktop is closed. Retention alone changes no installation.
   Keep the previous complete import. Choose Upgrade for a verified running
   receiver. Verify both the sidebar version and the receiver readback.

A same-engine upgrade checks the old receipt under the receiver lock and
atomically replaces it without restarting the shared engine. After a lost
reply, refresh status before choosing another action. Roll back selects a
retained earlier paired release without lowering the catalog sequence.
Retain the policy, database, previous packages and catalog receipt in private
recovery storage. No test signing key is a production trust root.


## Reviewed Picker updates on an unchanged desktop

Use the same signed catalog and private retention directory with a separate
`reviewed-picker-v1.json` file. Use the same policy fields as Mapster and
independently review the selected Picker package hashes. Keep all approved
releases in the current catalog. All active policies must resolve to the same
authenticated catalog snapshot. Restart with the selected ZIP in Downloads.

The Max adapter allows changes to the Picker runtime and overlay executables.
The two shared libraries, startup script, host workers and command templates
remain pinned. Identical executable sets require only a receipt change.
When the executables differ, keep both complete imports available. AC+
checks library use and operates under one lease through unload, verified
absence, installation and readback. An interrupted switch can leave Picker
absent. Refresh before choosing LOAD or RECOVER. A receipt must match the
observed files before AC+ reports the new release as loaded.

## Reviewed NetRunner updates on an unchanged desktop

Use the same signed catalog and retention procedure with a separate
`reviewed-netrunner-v1.json` policy. Review the complete provider and approve
the exact package hash. Keep the prior import and its approval for rollback.
The host checks the signed receiver bundle, desktop file inventory and
three modules used to generate the Max Wi-Fi startup script. The host
rechecks the generated script against its existing pin before use.

The Max and Pro adapters select the newest compatible complete import.
Roll back requires a retained, complete release. When the executable set
matches, the host changes only the receipt. A changed tool set requires
verified old and new packages. The transaction records both release digests
and stages only changed tools. Recovery checks the journal, selected boot,
tool hashes and paired receipt before completing the transaction.
Refresh after an uncertain result and check the reported receiver version
before acting again. The Ascent VRX storage handoff remains separate.


## Reviewed Tracker station updates

Use `reviewed-tracker-v1.json` in the same private directory. Approve the
exact station package only after reviewing its contents. Use the same policy
for startup and for `--restore-retained` in a fresh process. The desktop checks
the approved Tracker Home digest and the pinned server and companion workers.
A new station must preserve the optional display startup contract. Front Panel
Manager stays under AC+ control. A Tracker update may change the Home view
and station executable without claiming the stock display. Keep the prior import and approval for rollback where the
selected profile supports that release. Tracker 0.2.0 targets Ascent VRX Max WF.
A newer station must declare both Max profiles explicitly to be considered
on Ascent VRX Max HF. The selected hardware and firmware still have to match.
The Ascent VRX and Ascent VRX Pro do not support Tracker.

## After upgrading the desktop

Keep the retained ZIPs and approval files. On startup each adapter verifies
the publisher, catalog history, ZIP bytes and approval digest for every
selected release. When a release now matches a bundled catalog entry exactly,
the desktop keeps its built-in registration and continues checking the other
approvals. This lets a later compatible version load without removing a prior
approval. A missing or altered retained ZIP, a mismatched digest or an entry
for another widget still invalidates that widget's update batch. The bundled
releases remain available. Restore the matching package and recheck the
approval before restarting.

## Reviewing a signed release in Widget Manager

For an update outside the bundled catalog, place the official widget ZIP, catalog.json,
catalog.json.sig and publisher.pub directly in Downloads. Obtain the publisher's
OpenSSH SHA256 fingerprint independently. Never copy it from the update download.

1. Under WIDGET PACKAGES expand Review a signed widget update. Enter the ZIP
   filename and trusted fingerprint. Select Verify update.
2. Check the displayed filename, publisher and full digest. Approve only a
   provider whose executable code you trust. Approval repeats signature and
   compatibility checks and requires the identical catalog and package.
3. Restart the desktop. Import the verified ZIP from Downloads. Use WIDGET
   STATUS to upgrade the connected receiver when a compatible offer appears.

The review uses the installed startup adapter in a disposable process. It does
not load a widget into the current application. The approved archive and prior
approvals remain in OfficialWidgetUpdates. Recovery still uses the retained
release procedure above. A restart rechecks the files before registration.
Neither approval nor import changes the receiver. Existing restrictions on
receiver bundle changes still apply. Local declarative widgets use their
existing import path and do not require publisher review.

### Shared Ascent VRX startup

Picker 1.2.12 and Mapster 1.2.7 include the same version 1.2.11 startup
archive. Compare the inner archive digest across both distributions. The
widget version alone does not identify the installed input reader. Retain
the exact older package and receiver receipt for an upgrade or rollback.

The shared launcher selects a passive reader for known Ground builds.
The reader starts with Ground, so saving a startup change cannot confirm
channel reception during the same boot. Verify channel freshness, a visible
map zoom change and Picker selection on hardware. Verify display startup
separately. An interruption between the launcher, manifest and checksum
updates requires a fresh observation before recovery. Do not remove shared
files when unloading one widget.
