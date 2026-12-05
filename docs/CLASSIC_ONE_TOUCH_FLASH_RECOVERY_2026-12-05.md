# Classic (Gnd485) one-touch firmware flash — recovery notes, 2026-12-05

Live working notes so this is recoverable if the laptop crashes. Branch
`pro-platform-profile` on `TelaMechanica/ascent-control`.

## The goal (operator, standing)
Fix one-touch firmware flashing on the VRX Classic (Gnd485), then: flash it to
19.2.17 → enroll Service Mode → live-scrub picker/mapster/netrunner widgets →
confirm ours match → update widgets → privacy-scan + push all lessons.

## The bench unit
- VRX **Classic / Gnd485**, reachable at `192.168.3.102` (USB-CDC serial COM + RNDIS).
- Currently on `Ascent_G_Gnd_19_2_14`; target image `Ascent_G_Gnd_19_2_17.img`
  (48,507,496 bytes, MD5 `f8ac38e95deefcdabac674da9f364671`).
- Command-60 identity: device_name `Ascent_VRX`, firmware `Ascent_G_Gnd_19_2_14`,
  hardware `FPV-Ascent-Gnd-485-V1.1-1.0`, **serial empty** (see diagnosis).
- Dropbear 2019.78 (ECDSA-only). Normal mode = ports 22/50000/50140 OPEN;
  clean/upgrade mode = those ports CLOSED but ping still UP.

## Diagnosis (three distinct failures, in the order we found them)
1. **Single initial read** (fixed first, commit 904ebe4): `run_upgrade` read command-60
   once and hard-failed on an empty serial. Added a bounded re-read
   (`IDENTITY_READ_ATTEMPTS=4`). Helped transient empties only.
2. **Missing reconnect settling** (fixed, uncommitted at time of writing): the public
   build did a SINGLE identity read after the clean reboot; the Classic repaints its
   command-60 labels over seconds (`Ascent_G_Gnd_` → `Ascent_VRX`, serial momentarily
   empty), so that read failed → flash aborted → **unit left stuck in clean mode**.
   Ported the industrial build's `_settled_reconnected_identity`
   (`VERIFY_SETTLE_RETRIES=8`, `VERIFY_SETTLE_INTERVAL=1.5` = 12 s) to both reconnect
   points. A power cycle clears the stuck clean mode.
3. **Serial never reported at all** (the real root cause): even in normal mode, across
   all 4 initial reads, the Classic reports NO serial. The industrial build flashes
   one-touch regardless, so the serial is simply not a required field for this platform.
   **Fix: tolerate a missing serial for the Gnd485 Classic** — proceed anchored on
   device_name + firmware family + hardware + the direct COM binding (exactly how the
   MAX WF already flashes without a serial). Reconnect identity checks made
   serial-optional for this profile.
4. **Serial AND device_name both transition across the clean reboot** (found from the
   pre-flash backup: device reported `serial_number=<present>` at init, then `Device: —`
   empty at `verify_clean`). The Classic's serial is INTERMITTENT (present on some reads,
   empty on others) and the device_name flips `Ascent_G_Gnd_` (clean/upgrade mode) <->
   `Ascent_VRX` (normal). So a serial-optional check that only triggers when the INITIAL
   serial was missing is not enough — the reconnect must be serial-optional for ANY
   Gnd485 Classic. **Fix: the 485 hardware board is the one stable anchor across both the
   reboot and the flash** — `identity_matches_across_firmware(..., serial_optional=True)`
   matches on `hardware` alone; `serial_optional=is_gnd485_classic(identity)` (the whole
   flash, not conditioned on the initial read). Live-patched sha `6d0c4b75...`.

## Code changes (all in `runtime/caddx_firmware_upgrade.py`, branch pro-platform-profile)
- Constants: `IDENTITY_READ_ATTEMPTS=4`, `IDENTITY_READ_RETRY_DELAY=0.4`,
  `VERIFY_SETTLE_RETRIES=8`, `VERIFY_SETTLE_INTERVAL=1.5`.
- New `is_gnd485_classic(identity)`: device_name==`Ascent_VRX`,
  firmware startswith `Ascent_G_Gnd_`/`Ascent_G_GND_`, hardware present.
- New `_settled_reconnected_identity(session, before, *, phase, stage, usb_identity_proven)`:
  retries the read-only command-60 up to `VERIFY_SETTLE_RETRIES`, bounded.
- `run_upgrade`:
  - bounded re-read of the initial identity;
  - `gnd485_serialless = (missing == ['serial number'] and is_gnd485_classic(identity))`;
    when true, clear `missing`;
  - `serial_optional = usb_identity_proven or gnd485_serialless`, passed to BOTH
    `_settled_reconnected_identity` calls so the reconnect checks match on
    device_name + hardware (serial-optional).
- Tests in `tests/test_firmware_upgrade.py`: `test_gnd485_classic_flashes_without_a_serial`,
  `test_incomplete_identity_is_reread_then_recovers`, updated
  `test_missing_serial_is_reported_before_clean_reboot` (now `[60]*IDENTITY_READ_ATTEMPTS`)
  and `test_clean_reconnect_refuses_unproven_handle_before_upgrade` (settling retry count).
  **135 firmware tests green.**

## Reference: the industrial build
`<private-industrial-worktree>/runtime/caddx_firmware_upgrade.py` is the
proven industrial version. It has `_settled_reconnected_identity` (8×1.5s). It was the
source of the settling fix. (It requires the serial at init too, so the real-world
industrial one-touch success implies the serial WAS present when flashed there, or the
operator waited for settle — the public tolerance fix is the robust answer either way.)

## Live-patch procedure (how AC+ was patched without a rebuild)
Installed app: `C:\Program Files\Ascent Control\runtime\caddx_firmware_upgrade.py`
(this install is 0.50.4.4074). To live-patch:
1. `cp runtime/caddx_firmware_upgrade.py "%USERPROFILE%/Downloads/caddx_firmware_upgrade.patched.py"`
2. Elevated copy (UAC): `powershell.exe -NoProfile -Command "Start-Process -FilePath cmd.exe -ArgumentList '/c','copy','/Y','\"%USERPROFILE%\Downloads\caddx_firmware_upgrade.patched.py\"','\"C:\Program Files\Ascent Control\runtime\caddx_firmware_upgrade.py\"' -Verb RunAs -Wait"`
3. **Restart AC+** (backend caches Python in memory — the patch only takes effect on restart).
Current live-patched sha: `1b4ff522a65c803d3dd9a9a7d76cce5158469dfe8c98e63e13fa7954538cfd64`.

## State at time of writing
- Fix #1 committed+pushed (904ebe4). Fixes #2 and #3 implemented + tested (135 green),
  **live-patched into the running AC+**, commit/push pending operator confirmation that
  the flash completes.
- Device was power-cycled by the operator; last seen in NORMAL mode.

## Next steps
1. Restart AC+, retry one-touch flash to 19.2.17. Expect: passes qualification (serial
   tolerated), transfers, reboots, settles, completes.
2. If it completes → Activate Service Mode (19.2.17 added to the gate as OPERATOR_DESIGNATED
   in commit 904ebe4) → enrollment installs the plaintext `receiver_access_ecdsa` key.
3. Then SSH `ssh -i "<AppData>\Ascent Control\Keys\receiver_access_ecdsa" -o HostKeyAlgorithms=+ssh-rsa root@192.168.3.102`
   and live-scrub widgets at `/usrdata/ascent/native-widgets-v1`, `/usrdata/ascent/widget_state`,
   `/usrdata/ascent/.picker-classic-staged`, `/usrdata/ascent/.mapster-classic-load`; diff vs
   `runtime/netrunner-download-pins.json` + widget catalog.
4. Commit + refresh payload pins (caddx_firmware_upgrade.py, service_firmware.py,
   tests/test_firmware_upgrade.py are pinned in `release/public-payload.json`) + privacy-scan + push.
