# Persistent Ascent VRX Max panel settings

This extension requires one deliberate installation of compatible firmware.
The firmware supports changing assignments without rebuilding. Use the enrolled transport and its
single serial owner. The checksum and echoed values provide correlation only.
Never log station addresses or raw frames.

## Desktop behavior

AC+ keeps one C01 firmware image across button and display choices. Editing
local settings does not flash or change the panel. After installing a supported
image, choose **Read installed options**. Compare all five buttons and four
lines before choosing **Save buttons and lines to panel**. Existing settings
remain on the panel until an explicit save succeeds.

When Tracker is active, its bridge handles the request. With Tracker absent,
the desktop checks for an idle updater and a stock display owner, requests
exclusive access for one operation and checks that ownership returns. A paused,
partial or unknown installation cannot use this direct path. These operations
do not supply continuous station data.

Saving requires an approved running application digest and factory version.
A deployment approval is separate. After an uncertain save, read the options
again before deciding whether another change is necessary.

## Version 1

Use the existing FE EF frame with opcode F8 for requests or 78 for replies,
big-endian 16-bit payload length, payload, big-endian 16-bit sum of payload
bytes, CR LF. Request length is 38 bytes. Reply length is 46 bytes.
Offsets are zero-based within the payload. All ranges include both endpoints.

| Bytes | Request | Reply |
|---|---|---|
| 0 | 1 | 1 |
| 1 | 1 GET or 2 SET | Echo operation |
| 2–9 | Fresh nonzero random transaction ID | Echo ID |
| 10–15 | Station MAC | Current panel station MAC |
| 16–23 | Boot nonce | Current boot nonce |
| 24–27 | Expected generation, unsigned big-endian | Current generation |
| 28–32 | Up, down, left, right, center actions | Current actions |
| 33–36 | Four rows, top first | Current rows |
| 37 | Zero | Status |
| 38–45 | Absent | First eight bytes of running app digest |

GET requires zeros throughout bytes 10–37. SET copies bytes 10–27 from the
most recent verified GET and supplies all nine selectors. A successful SET
increments generation even for identical options. Generation never wraps.
The panel stores a single versioned blob in NVS under nw-options/profile.
It verifies the committed value before applying it. A failed or uncertain
commit disables further edits until restart. Verify state again after restart.

Status 0 means success, 1 invalid input, 2 different panel, 3 different boot,
4 generation conflict or exhaustion, 5 storage failure, 6 identity unavailable.
Reject nonzero statuses. After timeout or conflict read again before editing.
Correlate each response by transaction and operation. Verify full F6/76
build receipts before and after the operation, matching the prefix, costume,
stock patch and approved digest. Read back with a fresh GET and compare the
panel, boot, generation and all nine selectors before reporting success.

Actions use 0 disabled, 2 WiFi, 3 mode, 4 network, 6 Tracker sources,
10 Tracker MSL and 11 NetRunner IP. Rows use 0 blank, 1 Tracker link,
2 sources, 3 forwarding, 4 mode, 5 MCS, 6 MSL, 7 frequency and 8 power.
Unavailable widgets retain assignments. Physical LEFT held for three seconds
at boot still requests the recognized factory partition.

## Station snapshots

Generation zero uses flashed buttons and legacy MSL1 kinds 15/16 for rows.
The initial rows are 4, 7, 8, 5 until a valid layout arrives. Generation zero
GET reports those current rows, which may change when the station connects.
After SET the panel owns the layout. It sends kind 17 with zero metres, the
four selectors in the first four revision bytes and all remaining bytes zero.
The 57-byte kind 18 response uses the kind 16 value and validity encoding,
echoing the exact selectors and sequence with a valid CRC. Unsupported power
stays unavailable. Poll every two seconds. Reject replies aged one second or
more. Clear measurements immediately on SET and after 3.5 seconds without
fresh data. A legacy station cannot replace the saved layout.

A panel can leave the loading hold on receiver readiness alone. Loss of
Tracker after idle does not start the opening again. Receiver readiness and
standalone measurement delivery are separate dependencies.

Run python3 check_boot.py and python3 check_tracker_provider.py in this
directory for host simulation. Device storage, power interruption, serial
ownership, live RF and physical recovery require a separate hardware pass.
