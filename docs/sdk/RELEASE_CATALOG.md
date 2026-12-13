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
standard error. Earlier releases stay in the catalog. Mapster, NetRunner and
Picker have reviewed unified packages. Tracker still needs a reviewed unified
package adapter. Standalone desktop ZIPs are ineligible.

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
