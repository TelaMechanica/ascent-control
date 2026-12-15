# Shared Ascent VRX Max front panel

Maintain the AC and AC+ sketch here. The build reads pinned Git objects for
the decoder, C01 bank, C02 media and Tracker provider. It never builds the
legacy applications. The private repositories must contain the commits in
build.py. Place the private ascent-panel-inputs archive in projects/panel-inputs.
The public Tracker widget has no display firmware. Fetch the private Nightwitch canon and feature/live-menu-wipes-r613
histories. The C01 opening comes from runtime/default.m1v in canon. The
builder requires its exact Git blob and SHA-256. Keep generated images and
media outside the public source package.

Use Windows Arduino CLI 0.35.3 and ESP32 2.0.14 from WSL. The C01 build uses
a separate toolchain under `/mnt/c/Temp/ACPanel`. Physically copy the Arduino
package and library indexes and signatures into `data`. Under `data/packages`
include builtin, esp32/hardware/esp32/2.0.14, the ESP32 tools
xtensa-esp32s3-elf-gcc, esptool_py, mklittlefs and mkspiffs, and
arduino/tools/dfu-util. Junctions can embed the original profile path in
the compiled core. Keep the build root outside user profiles.

Create empty downloads and user directories alongside data. Use the
following JSON in arduino-cli.yaml, adjusting all three paths together
for an alternate `--arduino-root`. Start with no stage directory. Retain
the first build separately before repeating with the same path.

```json
{"directories":{"data":"C:\\Temp\\ACPanel\\data","downloads":"C:\\Temp\\ACPanel\\downloads","user":"C:\\Temp\\ACPanel\\user"}}
```

Run from this directory. Use an
existing empty output directory. Pass --tracker and --nightwitch to override
the workspace defaults.

```sh
python3 -B build.py --costume C01 --output "$OUT/C01.bin"
# For optional two-costume media tests, move the C01 stage aside first.
python3 -B build.py --costume C02 --output "$OUT/C02.bin"
python3 -B check_tracker_provider.py
python3 -B check_boot.py
python3 -B check_media.py --images "$OUT"
python3 -B review.py --images "$OUT" --output "$OUT/review.html"
```

The review uses the host C decoder, a simulated wait and synthetic signal
bars. It needs GCC, G++ and FFmpeg. Keep generated media private pending
approval. The two firmware hashes in the player identify candidate files.
The player verifies media presence and isolation, without proving a physical
VRX ready signal, display timing or release approval. Exact application
digests can vary with the ELF build path. Preserve the full digest for
each build and compare the installed receipt to the personalized image.

## Runtime AAT pairing

The optional AAT can be replaced without a new image once the panel and
receiver bridge support this protocol. Existing PAIR? queries stay read-only.
A valid saved max-forward record wins on boot. An embedded peer seeds an
empty installation only. Invalid storage requires recovery. A panel without
an AAT still reports local Tracker sources.

The Tracker UART owner sends opcode 0xF7 and receives 0x77 in the existing
checksummed frame. Both payloads contain 38 bytes.

| Offset | Bytes | Meaning |
|---|---|---|
| 0 | 1 | Version 1 |
| 1 | 1 | Inspect 1 or replace 2 |
| 2 | 1 | Zero on request, result on reply |
| 3 | 1 | Reserved zero |
| 4 | 8 | Nonzero transaction ID echoed by the panel |
| 12 | 8 | Single-use challenge |
| 20 | 6 | Panel station address |
| 26 | 6 | Expected peer on request, effective peer on reply, zero for unpaired |
| 32 | 6 | Candidate station address |

Inspect sends zeros after the transaction ID. A fresh inspect invalidates
previous challenges. Within 60 seconds the host must present the returned
challenge and reviewed panel and current peer. Replacement probes the new
peer for up to 4.5 seconds without routing tracking data to it. Only a fresh
matching acknowledgment permits a write. The panel verifies the stored
record before switching, then waits for an ordinary heartbeat before forwarding.
The host must inspect again after a reply or timeout. Never retry blindly.

Results are 0 success, 1 invalid, 2 stale, 3 busy, 4 timeout, 5 radio failure,
6 storage failure and 7 uncertain rollback. On uncertain rollback, stop writes
and check storage before resuming. The presence sequence is an eight-bit
liveness check. The receiver must authorize writes and bind them to the
reviewed device. The protocol does not authenticate the radio peer.

Run python3 -B check_tracker_provider.py
python3 -B check_boot.py to test the controller, simulated
radio, UART framing and pinned Tracker host on a pipe. Hardware qualification
requires both boards and a power cycle.

## Network status alongside Tracker

The receiver process that holds the UART lock is the only writer. The C
encoder in `PanelNetwork.h` and the panel parser are ready for integration.
The pinned Tracker ingress does not yet schedule this feed.

Every two seconds, call `panel_wifi_line` with the observed NetRunner state
and the raw SSID bytes for an active hotspot (A) or connected client (C).
Use zero bytes for connecting (T), off (O), no profile (I) or unknown (?).
Use only the observed network name. Never supply credentials, derived keys
or configuration text. The status-only flag 2 tells the panel to show
Unavailable immediately on the password page without a follow-up query.

Pass a successful getifaddrs result and a new 16-bit generation number to
`panel_collect`, then release the list. On success send one
`panel_address_line` per index in order, including index zero for an empty
snapshot. If enumeration fails let the last complete snapshot expire.
Each encoder returns the exact byte count for a PANEL_NETWORK_LINE buffer.
Drop zero-length results. Queue complete lines between binary frames, with
priority for tracking data. Do not interleave bytes inside a frame.

Run `python3 -B check_tracker_provider.py
python3 -B check_boot.py` for the host exchange tests,
including an interleaved binary reply, duplicate addresses, an empty
snapshot and an SSID containing binary and delimiter bytes.


## Private C01 preview

Use a clean GitHub export matching the verified AC+ Windows publish.
From the product root, run `python3 -B tools/prepare_panel_preview.py
--baseline "$BASE" --image "$OUT/C01.bin" --output "$VARIANT"`.
The new directory holds three verified modules, C01, build tooling and
a private manifest. Run its `tools/Publish-PrivateACPlus.ps1` with
`-NightwitchPreview`, the same `-BuildRevision`, the public
`-PublicBuildDir` and a new `-WorkDir`. Run
`tests/check_private_panel_payload.py` with the preview's embedded
Python using `-I -B`. Check the image and every extracted file with the
workstation publication checker. Keep the variant outside public Git.
The preview does not authorize a flash. Vendor recovery is independent
of the two older custom applications, which are excluded.
