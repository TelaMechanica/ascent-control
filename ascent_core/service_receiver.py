"""Host-owned receiver enrollment/readiness controller. No bootstrap implementation.

Caller must already have an authorized client key on the receiver. First-access
installation remains a separate private adapter, not implied by this controller.
"""
from base64 import b64decode
from contextlib import closing, contextmanager
from dataclasses import dataclass
import hashlib
import json
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
from pathlib import Path
import re
from subprocess import TimeoutExpired
from typing import Callable
import secrets
import shlex
import sqlite3
import subprocess
from threading import RLock
import time
from . import netrunner_card
from .picker_unload import PICKER_MAX_FILES as _PICKER_MAX_FILES, PICKER_MAX_ROOT, PICKER_RELEASE
from .receiver_profiles import receiver_profile_fields, reported_receiver_family, resolve_receiver_profile
from .service_access import AccessDenied
from .service_credentials import CredentialError
from .service_enrollment import ReceiverEnrollment
from .service_records import host_key_fingerprint
from .service_key_policy import CLIENT_KEY_TYPES, compatible_key_types, require_compatible_key_type


# Internal widget footprints are du totals. UBIFS can compress these files,
# so only df is authoritative for available capacity. Never walk recordings.
_MAX_STORAGE_READ = r"""(
export LC_ALL=C
space() {
    df -Pk "$2" 2>/dev/null | awk -v tag="$1" -v dev="$3" '
        NR>1 && NF==6 && (dev=="" || ($1==dev && $6=="/usrdata/record")) {
            print tag,$2,$3,$4
        }'
}
space internal /usrdata ""
card=$(awk '$2=="/usrdata/record" {device=$1;n++}
    END {if (!n) print "absent"; else if (n==1 && device ~ /^\/dev\/mmcblk[0-9]+(p[0-9]+)?$/) print device}' /proc/mounts)
case "$card" in
    absent) echo "sd absent";;
    /dev/mmcblk*) space sd /usrdata/record "$card";;
esac
awk '$1=="MemTotal:" && $3=="kB" {t=$2} $1=="MemAvailable:" && $3=="kB" {a=$2}
    END {if (t!="" && a!="") print "ram",t,a}' /proc/meminfo
footprint() {
    if [ -L "$2" ]; then return; fi
    if [ ! -e "$2" ]; then echo "$1 0"; return; fi
    [ -d "$2" ] && [ "$(readlink -f "$2")" = "$2" ] || return
    size=$(du -skx "$2" 2>/dev/null) || return
    printf '%s %s\n' "$1" "${size%%[[:space:]]*}"
}
footprint tracker /usrdata/ascent/widgets/tracker
footprint tracker_preserved /usrdata/ascent/widgets/.tracker-preserved
footprint picker /usrdata/ascent/widgets/picker
footprint mapster /opt/ascent
footprint netrunner /usrdata/ascent/netrunner
footprint panel /usrdata/ascent/panel-service-v1
echo STORAGE_END
)"""


def _max_storage_report(reply):
    """Keep only bounded numeric fields from a complete, same-boot observation."""
    widget_keys = ('tracker', 'tracker_preserved', 'picker', 'mapster', 'netrunner', 'panel')
    raw = reply.get('stdout')
    if reply.get('rc') != 0 or not isinstance(raw, str) or len(raw) > 1024 or not raw.endswith('STORAGE_END\n'):
        return None
    rows = {}
    for line in raw.splitlines()[:-1]:
        parts = line.split()
        if not parts or parts[0] in rows or parts[0] not in ('internal', 'sd', 'ram', *widget_keys):
            return None
        rows[parts[0]] = parts[1:]

    def values(key, n):
        fields = rows.get(key, ())
        if len(fields) == n and all(re.fullmatch('[0-9]{1,12}', v) for v in fields):
            return tuple(map(int, fields))
        return (None,) * n

    def disk(key):
        total, used, available = values(key, 3)
        if not total or used > total or available > total or used + available > total + 1:
            return None
        return dict(total_kib=total, used_kib=used, available_kib=available)

    sd = disk('sd')
    if sd:
        sd['mounted'] = True
    elif rows.get('sd') == ['absent']:
        sd = {'mounted': False}
    total, available = values('ram', 2)
    ram = dict(total_kib=total, available_kib=available) if total and available <= total else None
    return dict(internal=disk('internal'), sd=sd, ram=ram,
                widgets_kib={k: values(k, 1)[0] for k in widget_keys})


# Fixed receiver paths from Tracker's MAX installer. Inspect startup intent
# independently of whether the Tracker bridge has produced its first report.
_TRACKER_PAIRING_READ = """set -eu
root=/usrdata/ascent/widgets/tracker
test -S /tmp/ascent-tracker/panel-reply.sock
cd "$root/station-settings/current/host"
export PYTHONHOME="$root/python" LD_LIBRARY_PATH="$root/python/lib"
exec "$root/python/bin/python3.11" -Bs -c 'import json, panel_station; print(json.dumps(panel_station.read_pairing()))'
"""

_PANEL_RECOVERY_READ = _TRACKER_PAIRING_READ.replace('panel_station.read_pairing()', 'panel_station.read_recovery()')

# Only the private release build may pin exact (costume, factory, running
# application SHA-256) tuples. Template hashes and local previews are ineligible.
_C01_TEMPLATE = "0c40a8b304e60ba0ec65789881a54dff95d6138576eb0f6940767ccc1ff6042a"
_C01_APP = "8a9e11912adb9e2803f1e4bcb17f6adc6ea5363e0ea06cac8779da92f74abc73"


def _c01_test_package(root):
    """Only the private Max test package carries both the opt-in and fixed image."""
    try:
        if ((root / 'ascent_edition.txt').read_bytes() != b'acplus'
                or (root / 'ascent_c01_test.txt').read_bytes() != _C01_TEMPLATE.encode('ascii')):
            return False
        image = root / 'runtime/panel-templates/C01.bin'
        return (image.stat().st_size == 1132976 and not image.is_symlink()
                and hashlib.sha256(image.read_bytes()).hexdigest() == _C01_TEMPLATE)
    except OSError:
        return False


_APPROVED_PANEL_OPTIONS = (frozenset(('C01', version, _C01_APP) for version in ('1.18.4', '1.18.5'))
                           if _c01_test_package(Path(__file__).resolve().parents[1]) else frozenset())
_PANEL_STATION_SHA256 = '7431bfefb02b3fb7a1614bca6aa4fbbea148f1e82263a24cfd3a178dff816e03'


def _valid_panel_selectors(values):
    return (type(values) is list and len(values) == 9 and all(type(i) is int for i in values)
            and all(i in (0, 2, 3, 4, 6, 10, 11, 12, 13) for i in values[:5])
            and all(0 <= i <= 9 for i in values[5:]))


def _panel_receipt(reply):
    raw = reply.get('stdout')
    if reply.get('rc') != 0 or type(raw) is not str or len(raw) > 1024:
        raise AccessDenied('PANEL_OPTIONS_UNVERIFIED')
    try:
        doc = json.loads(raw)
    except ValueError:
        raise AccessDenied('PANEL_OPTIONS_UNVERIFIED') from None
    if (type(doc) is not dict or set(doc) != {
            'revision', 'digest', 'factory', 'costume', 'generation', 'buttons', 'fields'}
            or any(type(doc[k]) is not str or not re.fullmatch('[a-f0-9]{64}', doc[k])
                   or doc[k] == '0' * 64 for k in ('revision', 'digest'))
            or doc['factory'] not in ('1.18.4', '1.18.5') or doc['costume'] not in ('C01', 'C02')
            or type(doc['generation']) is not int or not 0 <= doc['generation'] <= 0xffffffff
            or type(doc['buttons']) is not list or len(doc['buttons']) != 5
            or type(doc['fields']) is not list or not _valid_panel_selectors(doc['buttons'] + doc['fields'])):
        raise AccessDenied('PANEL_OPTIONS_UNVERIFIED')
    pin = (doc['costume'], doc['factory'], doc['digest'])
    doc['writable'] = pin in _APPROVED_PANEL_OPTIONS and doc['generation'] < 0xffffffff
    return doc


_PANEL_MAINTENANCE = r"""set -eu
umask 077
lock=/tmp/esp/lock
uart=/dev/ttyS0
stage=/ar8030soc/fw
test -d /tmp/esp && test ! -L /tmp/esp || exit 2
test -c "$uart" && test ! -L "$lock" && test ! -e "$lock" || exit 2
for tool in pidof awk od tr stty dd mktemp ls grep; do command -v "$tool" >/dev/null || exit 2; done
clear_path() {
  test "$(cat /proc/sys/kernel/random/boot_id)" = '@BOOT@' || exit 2
  test -z "$(pidof esp_upgrade || true)" || exit 2
  if test -e /etc/init.d/S99ztracker || test -L /etc/init.d/S99ztracker || pidof tracker-ingress >/dev/null; then
    test "$(sha256sum /usrdata/ascent/widgets/tracker/uart-session | cut -d' ' -f1)" = 938a2016c6259e5cd7406b866d8d6d19146a4e689423c41246249dbf38600637 || exit 2
    ingress=$(pidof tracker-ingress) || exit 2
    case "$ingress" in ''|*[!0-9]*) exit 2;; esac
    tr '\000' '\n' <"/proc/$ingress/cmdline" | grep -qx -- --no-panel || exit 2
  fi
  test -d "$stage" && test -r "$stage" && test -x "$stage" || exit 2
  for staged_file in "$stage"/esp_fw_*_*_*.bin; do
    if [ -e "$staged_file" ] || [ -L "$staged_file" ]; then exit 2; fi
  done
}
clear_path
gui=$(pidof GlassesUI)
case "$gui" in ''|*[!0-9]*) exit 2 ;; esac
gui_owns_uart() {
  ls -l "/proc/$gui/fd" 2>/dev/null | grep -F " -> $uart" >/dev/null
}
gui_owns_uart || exit 2
work=''; reader=''; owned=0; old=''; restored=1
stop_read() {
  if [ -n "$reader" ]; then
    kill "$reader" 2>/dev/null || true
    wait "$reader" 2>/dev/null || true
    reader=''
  fi
}
finish() {
  stop_read
  if [ -n "$old" ]; then stty -F "$uart" "$old" || restored=0; fi
  if [ -n "$work" ]; then rm -f "$work/raw"; rmdir "$work" || restored=0; fi
  if [ "$owned" = 1 ]; then
    if [ "$(cat "$lock")" = "panel-return:$$" ]; then rm -f "$lock" || restored=0
    else restored=0; fi
  fi
  if [ "$owned" = 1 ] && [ "$restored" = 1 ]; then
    tries=0
    until gui_owns_uart; do
      tries=$((tries+1))
      if [ "$tries" -ge 30 ]; then restored=0; break; fi
      sleep 0.2
    done
  fi
  if [ "$restored" = 1 ]; then echo RELEASED; else echo RELEASE_UNKNOWN; fi
}
trap finish EXIT
trap 'exit 1' HUP INT TERM
( set -C; echo "panel-return:$$" > "$lock" )
owned=1
work=$(mktemp -d /tmp/panel-return-XXXXXX)
free_uart() {
  ! ls -l /proc/[0-9]*/fd/ 2>/dev/null | grep -F " -> $uart" >/dev/null
}
i=0
until free_uart; do
  i=$((i+1)); [ "$i" -lt 40 ] || exit 2
  sleep 0.1
done
clear_path
old=$(stty -F "$uart" -g)
stty -F "$uart" 115200 raw -echo
capture() {
  dd if="$uart" of="$work/raw" bs=256 count=128 2>/dev/null &
  reader=$!
  sleep 0.1
  printf '%b' "$1" > "$uart"
  sleep 0.6
  stop_read
  hex=$(od -An -v -tx1 "$work/raw" | tr -d ' \n')
}
"""


def _panel_packet(opcode, data):
    frame = bytes((254, 239, opcode, 0, len(data))) + data + sum(data).to_bytes(2, 'big') + b'\r\n'
    return ''.join('\\%03o' % byte for byte in frame)


def _direct_save_program(expected, selectors, first, header, update, verify):
    """Check the whole inspected state on the receiver under the same UART lease."""
    pins = [bytes((1, 1, patch)) + bytes.fromhex(digest)
            for costume, factory, digest in _APPROVED_PANEL_OPTIONS
            for patch in (4, 5) if costume == 'C01' and factory == f'1.18.{patch}'
            and re.fullmatch('[0-9a-f]{64}', digest) and digest != '0' * 64]
    if not pins:
        raise AccessDenied('PANEL_OPTIONS_READ_ONLY_OR_CHANGED')
    allowed = '|'.join((pin[:3] + first + pin[3:]).hex() for pin in pins)
    # Only a fixed approved build and an exact GET may supply panel-specific
    # bytes. Keep those bytes out of the command and out of the browser.
    return r"""
case "$before" in @ALLOWED@) ;; *) exit 2 ;; esac
build=$(printf '%s' "$before" | cut -c1-6,15-78)
test "$(printf '%s' "$state" | cut -c1-20)" = '@HEADER@'
test "$(printf '%s' "$state" | cut -c75-92)" = "00$(printf '%s' "$build" | cut -c7-22)"
snapshot=$(printf '%s' "$state" | cut -c21-74)
case "$snapshot" in ?[13579bdf]*|000000000000*|????????????0000000000000000*) exit 2 ;; esac
test "$(printf '%s' "$snapshot" | cut -c29-36)" != ffffffff || exit 2
# Octal escapes preserve zero bytes through shell command substitution.
octets() {
  awk -v data="$1" -v frame="$2" 'BEGIN {
    digits="0123456789abcdef"
    if (frame) printf "\\376\\357\\370\\000\\046"
    for(i=1;i<=length(data);i+=2) {
      a=index(digits,substr(data,i,1)); b=index(digits,substr(data,i+1,1))
      if(!a || !b) exit 1
      value=(a-1)*16+b-1; sum+=value
      printf "\\%03o", value
    }
    if (frame) printf "\\%03o\\%03o\\015\\012",int(sum/256),sum%256
  }'
}
binary=$(octets "$build$snapshot" 0)
revision=$(printf '%b' "$binary" | sha256sum)
test "${revision%% *}" = "@EXPECTED@" || exit 2
binding=$(printf '%s' "$snapshot" | cut -c1-36)
packet=$(octets "@UPDATE@${binding}@VALUES@00" 1)
read_reply "$packet" 120 46
read_reply '@VERIFY@' 120 46
""".replace('@ALLOWED@', allowed).replace('@HEADER@', header.hex()).replace(
        '@EXPECTED@', expected).replace('@UPDATE@', update.hex()).replace(
        '@VALUES@', bytes(selectors).hex()).replace('@VERIFY@', _panel_packet(0xf8, verify + bytes(28)))


def _direct_panel_query(boot_id, expected=None, selectors=None):
    """Inspect or save while the stock owner has yielded and Tracker is absent."""
    if type(boot_id) is not str or not re.fullmatch('[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', boot_id):
        raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
    first, last, txn = secrets.token_bytes(4), secrets.token_bytes(4), secrets.token_bytes(8)
    if not all(map(any, (first, last, txn))) or first == last:
        raise AccessDenied('PANEL_OPTIONS_UNVERIFIED')
    header = b'\x01\x01' + txn
    script = _PANEL_MAINTENANCE.replace('@BOOT@', boot_id) + r"""
read_reply() {
  clear_path
  test -d /usrdata && test -x /usrdata && test -x /etc/init.d || exit 2
  for parent in /usrdata/ascent /usrdata/ascent/widgets; do
    if [ -e "$parent" ] || [ -L "$parent" ]; then
      test -d "$parent" && test -x "$parent" && test ! -L "$parent" || exit 2
    fi
  done
  tree=/usrdata/ascent/widgets/tracker
  settings=/etc/init.d/S99ztracker-settings
  if test -e "$tree" || test -L "$tree" || test -e "$settings" || test -L "$settings"; then
    test -d "$tree" && test ! -L "$tree" || exit 2
    test "$(readlink "$settings")" = "$tree/station-settings/current/receiver/S99ztracker-settings" && test -f "$settings" || exit 2
    if ! test -e /etc/init.d/S99ztracker; then
      test "$(readlink /etc/init.d/.acplus-tracker-paused)" = "$tree/S99ztracker" && test -f "$tree/S99ztracker" || exit 2
    fi
  fi
  for absent in /tmp/ascent-tracker/panel-reply.sock; do
    test ! -e "$absent" && test ! -L "$absent" || exit 2
  done
  test -f "$lock" && test ! -L "$lock" || exit 2
  test "$(cat "$lock")" = "panel-return:$$"
  free_uart || exit 2
  capture "$1"
  parsed=$(od -An -v -tu1 "$work/raw" | awk -v op="$2" -v size="$3" '
    { for(i=1;i<=NF;i++) b[++n]=$i }
    END {
      for(i=1;i+8+size<=n;i++) {
        if(b[i]!=254 || b[i+1]!=239 || b[i+2]!=op || b[i+3]!=0 || b[i+4]!=size) continue
        if(b[i+7+size]!=13 || b[i+8+size]!=10) continue
        sum=0; s=""
        for(j=0;j<size;j++){ sum+=b[i+5+j]; s=s sprintf("%02x", b[i+5+j]) }
        if(b[i+5+size]*256+b[i+6+size]!=sum || found) exit 1
        found=1; answer=s
      }
      if(!found) exit 1
      print answer
    }') || exit 2
  echo "$parsed"
}
"""
    script += f"""read_reply '{_panel_packet(0xf6, first)}' 118 39
before=$parsed
read_reply '{_panel_packet(0xf8, header + bytes(28))}' 120 46
state=$parsed
"""
    challenge = (first, header, last)
    if expected is not None or selectors is not None:
        if (type(expected) is not str or not re.fullmatch('[a-f0-9]{64}', expected)
                or not _valid_panel_selectors(selectors)):
            raise AccessDenied('PANEL_OPTIONS_INVALID')
        update, verify = b'\x01\x02' + secrets.token_bytes(8), b'\x01\x01' + secrets.token_bytes(8)
        if not any(update[2:]) or not any(verify[2:]) or len({header[2:], update[2:], verify[2:]}) != 3:
            raise AccessDenied('PANEL_OPTIONS_UNVERIFIED')
        script += _direct_save_program(expected, selectors, first, header, update, verify)
        challenge += (update, verify, expected, bytes(selectors))
    script += f"read_reply '{_panel_packet(0xf6, last)}' 118 39\n"
    return script, challenge


def _direct_panel_receipt(reply, challenge):
    raw = reply.get('stdout')
    saving = len(challenge) == 7
    pattern = r'[a-f0-9]{78}\n' + r'[a-f0-9]{92}\n' * (3 if saving else 1) + r'[a-f0-9]{78}\nRELEASED\n'
    if reply.get('rc') != 0 or not isinstance(raw, str) or not re.fullmatch(pattern, raw):
        raise AccessDenied('PANEL_OPTIONS_UNVERIFIED')
    first, state, *results, last = map(bytes.fromhex, raw.splitlines()[:-1])
    build = first[:3] + first[7:]
    if (first[3:7] != challenge[0] or last[3:7] != challenge[2] or state[:10] != challenge[1]
            or build != last[:3] + last[7:] or first[0] != 1 or first[1] not in (1, 2)
            or first[2] not in (4, 5) or state[10] & 1 or not any(state[10:16]) or not any(state[16:24])
            or state[37] or state[38:] != build[3:11] or not _valid_panel_selectors(list(state[28:37]))):
        raise AccessDenied('PANEL_OPTIONS_UNVERIFIED')
    if saving:
        update, verify, expected, selectors = challenge[3:]
        generation = int.from_bytes(state[24:28], 'big')
        if (generation == 0xffffffff or hashlib.sha256(build + state[10:37]).hexdigest() != expected
                or build[1] != 1 or ('C01', f'1.18.{build[2]}', build[3:].hex()) not in _APPROVED_PANEL_OPTIONS):
            raise AccessDenied('PANEL_OPTIONS_UNVERIFIED')
        wanted = state[10:24] + (generation + 1).to_bytes(4, 'big') + selectors + state[37:]
        if results != [update + wanted, verify + wanted]:
            raise AccessDenied('PANEL_OPTIONS_UNVERIFIED')
        state = results[1]
    doc = dict(revision=hashlib.sha256(build + state[10:37]).hexdigest(), digest=build[3:].hex(),
               costume=f'C0{build[1]}', factory=f'1.18.{build[2]}', generation=int.from_bytes(state[24:28], 'big'),
               buttons=list(state[28:33]), fields=list(state[33:37]))
    result = _panel_receipt(dict(rc=0, stdout=json.dumps(doc)))
    result['writable'] = result['writable'] and doc['costume'] == 'C01'
    return result


def _factory_transition_command(boot_id, *, probe_only=False):
    """One exclusive MAX maintenance session. No image transfer or widget changes."""
    if not isinstance(boot_id, str) or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', boot_id):
        raise AccessDenied('WIDGET_BOOT_UNVERIFIED')

    def frame(op, data):
        return bytes((254, 239, op, 0, len(data))) + data + sum(data).to_bytes(2, 'big') + b'\r\n'

    def packet(op, data):
        return ''.join('\\%03o' % byte for byte in frame(op, data))

    nonce = secrets.token_bytes(4)
    cases = []
    for mode in (1, 2):
        for patch in (4, 5):
            scan = frame(0x74, bytes((1, mode, patch)) + nonce).hex()
            request = packet(0xf5, nonce + bytes((mode, patch)) + b'FACT')
            cases.append(f"  *{scan}*) patch={patch}; request='{request}' ;;")
    # Vendor version request and lock handshake from the MAX stock-panel bench probe.
    script = (_PANEL_MAINTENANCE + ("" if probe_only else r"""capture '@PROBE@'
case "$hex" in
@CASES@
  *) echo NO_MATCH; exit 3 ;;
esac
clear_path
test "$(cat "$lock")" = "panel-return:$$"
free_uart || exit 2
printf '%b' "$request" > "$uart"
echo "REQUESTED $patch"
sleep 1
""") + r"""i=0
while [ "$i" -lt 4 ]; do
  capture '@VERSION@'
  # Validate complete byte-aligned vendor frames, including contradictory versions.
  version=$(od -An -v -tu1 "$work/raw" | awk '
    { for(i=1;i<=NF;i++) b[++n]=$i }
    END {
      for(i=1;i+12<=n;i++) {
        if(b[i]!=254 || b[i+1]!=239 || b[i+2]!=97 || b[i+3]!=0 || b[i+4]!=4) continue
        if(b[i+11]!=13 || b[i+12]!=10 || b[i+9]*256+b[i+10]!=b[i+5]+b[i+6]+b[i+7]+b[i+8]) continue
        if(b[i+5]!=0 || b[i+6]!=1 || b[i+7]!=18 || (b[i+8]!=4 && b[i+8]!=5) || (v && v!=b[i+8])) bad=1
        v=b[i+8]
      }
      if(bad) print "conflict"; else if(v) print v
    }')
  case "$version" in
    conflict) exit 4 ;;
    4|5) echo "VERSION $version"; break ;;
  esac
  i=$((i+1))
done
[ "$i" -lt 4 ] || exit 4
""")
    return script.replace('@BOOT@', boot_id).replace('@PROBE@', packet(0xf4, nonce)).replace(
        '@CASES@', '\n'.join(cases)).replace('@VERSION@', packet(0xe1, b''))


def _panel_transfer_job(boot_id, mode, patch, digest, *, app_digest=None):
    """Detached MAX job. The only image path is inside the private transaction directory."""
    shared = mode in ('C01', 'C02')
    if shared and (not isinstance(app_digest, bytes) or len(app_digest) != 32):
        raise AccessDenied('PANEL_TRANSFER_INVALID')
    if not (shared or mode in ('default', 'tracker')) or patch not in ('4', '5') or not re.fullmatch('[a-f0-9]{64}', digest):
        raise AccessDenied('PANEL_TRANSFER_INVALID')
    script = _factory_transition_command(boot_id, probe_only=True)
    nonce = secrets.token_bytes(4)
    payload = bytes((1, 1 if mode in ('default', 'C01') else 2, int(patch))) + nonce
    if shared:
        payload += app_digest
    def frame(op, data):
        return bytes((254, 239, op, 0, len(data))) + data + sum(data).to_bytes(2, 'big') + b'\r\n'
    query = ''.join('\\%03o' % byte for byte in frame(0xf6 if shared else 0xf4, nonce))
    # Run inside a subshell so the UART cleanup trap runs before the receipt is published.
    return (r"""umask 077
(
""" + script + r"""
test "$version" = '@PATCH@'
readonly image=esp_fw_1_19_0.bin
updater=/usr/bin/esp_upgrade
test "$(uname -m)" = aarch64
test -x "$updater" && test ! -L "$updater" || exit 2
test "$(sha256sum "$updater" | cut -d' ' -f1)" = c44dd5f5f81142d323c5d3c76ac7986a5e704e2606c10732ebd3fbe8a9f5088c
test -f "$image" && test ! -L "$image" || exit 2
test "$(sha256sum "$image" | cut -d' ' -f1)" = '@DIGEST@'
clear_path
test "$(cat "$lock")" = "panel-return:$$"
free_uart || exit 2
(set -C; echo started > attempted)
"$updater" "$image" > updater.log 2>&1
grep -qi 'upgrade success' updater.log
echo ACCEPTED
sleep 8
stty -F "$uart" 115200 raw -echo
capture '@QUERY@'
# Match a complete receipt on a byte boundary, including its fresh request ID.
while [ -n "$hex" ]; do
  case "$hex" in @REPLY@*) break ;; esac
  hex=${hex#??}
done
test -n "$hex" || exit 5
echo VERIFIED
) > report
rc=$?
rm -f esp_fw_1_19_0.bin
if test -e attempted; then echo ATTEMPTED; else echo REFUSED; fi >> report
echo "RC $rc" >> report
mv report result
""").replace('@PATCH@', patch).replace('@DIGEST@', digest).replace(
        '@QUERY@', query).replace('@REPLY@', frame(0x76 if shared else 0x74, payload).hex())


_PANEL_UPDATER_INVENTORY = r"""set -eu
stage=/ar8030soc/fw
wrapper=/ar8030soc/esp_upgrade.sh
if test -S /tmp/ascent-panel/panel-reply.sock && test -f /tmp/esp/lock && ! test -L /tmp/esp/lock &&
   grep -Eq '^panel-service-v1:[1-9][0-9]*:[1-9][0-9]*$' /tmp/esp/lock && ! pidof esp_upgrade >/dev/null; then
    pid=$(cut -d: -f2 /tmp/esp/lock)
    test "$(readlink /proc/$pid/exe)" = /tmp/ascent-panel-v1/python/bin/python3.11 || exit 2
    test "$(sha256sum /tmp/ascent-panel-v1/host/panel_main.py | cut -d' ' -f1)" = 275b6832dfe03e8a9318cdf567d44d092e5a1bc96b72e09356dfe0aa25dfeca3 || exit 2
    ls -l /proc/$pid/fd | grep -F ' -> /dev/ttyS0' >/dev/null || exit 2
    echo independent
    exit 0
fi
if [ -e /tmp/esp/lock ] || [ -L /tmp/esp/lock ] || pidof esp_upgrade >/dev/null 2>&1; then
    if [ ! -L /tmp/esp/lock ] && [ -f /tmp/esp/lock ] &&
       [ -S /tmp/ascent-tracker/panel-reply.sock ] && ! pidof esp_upgrade >/dev/null 2>&1 &&
       grep -Eq '^tracker:[0-9]+$' /tmp/esp/lock; then
        root=/usrdata/ascent/widgets/tracker
        # Pre-readback release d81a3e7, reproduced from its receiver sources.
        bridge=$(sha256sum "$root/tracker-ingress" 2>/dev/null || true)
        station=$(sha256sum "$root/station-settings/current/host/panel_station.py" 2>/dev/null || true)
        if [ "${bridge%% *}" = fc18f8f5958379d7f3bd3641b4fa101afa068d80d7040088749775325e6a3d13 ] &&
           [ "${station%% *}" = 2702f1cacad9c5c100ebcc33cbebf8081b172e797643c6218c7d41a818bb86ab ]; then
            echo tracker_legacy
        else
            echo tracker
        fi
    else
        echo busy
    fi
    exit 0
fi
test -d "$stage" && test -r "$stage" && test -x "$stage" || exit 1
for image in "$stage"/esp_fw_*_*_*.bin; do
    if [ -e "$image" ] || [ -L "$image" ]; then
        echo staged
        exit 0
    fi
done
command -v pidof >/dev/null || exit 1
tool=$(command -v esp_upgrade) || exit 1
test -f "$tool" && test -x "$tool" && test -f "$wrapper" && test -r "$wrapper" || exit 1
test -c /dev/ttyS0 && test -x /ar8030soc/GlassesUI || exit 1
digest=$(sha256sum "$wrapper") || exit 1
printf 'present %s\n' "${digest%% *}"
"""

_TRACKER_PANEL_COMMAND = r"""set -eu
root=/usrdata/ascent/widgets/tracker
test "$(readlink -f "$root")" = "$root"
test "$(sha256sum "$root/S99ztracker" | cut -d' ' -f1)" = cc203d6197b61b40046f6b2b686b831ccb641ed47d9a401a5c409f02213d5e4c
cd "$root/station-settings/current/host"
test "$(sha256sum station_msl.py | cut -d' ' -f1)" = 913842abb1a0f9d91cac34161bb3708b489a24f8060a25c19016d16cb68caca4
export PYTHONHOME="$root/python" LD_LIBRARY_PATH="$root/python/lib"
exec "$root/python/bin/python3.11" -Bs - """

# Run under the same receiver-side directory lock as station changes. No upload
# to persistent storage. Preserve the original startup link across maintenance.
_TRACKER_PANEL_PROGRAM = rb"""
import fcntl, json, os, signal, subprocess, sys, time
from pathlib import Path
import station_msl as station
from station_msl import ROOT, RUNTIME, HOOK, PROC

action, boot = sys.argv[1:]
saved = HOOK.with_name('.acplus-tracker-paused')
lock = Path('/tmp/esp/lock')
stage = Path('/ar8030soc/fw')
def check(condition):
    if not condition:
        raise RuntimeError()
def current():
    check((PROC/'sys/kernel/random/boot_id').read_text().strip() == boot)
    check(not RUNTIME.is_symlink() and not lock.is_symlink())
    check(stage.is_dir() and not any(stage.glob('esp_fw_*_*_*.bin')))
    check(subprocess.run(['pidof','esp_upgrade'], stdout=subprocess.DEVNULL).returncode == 1)
def owns(exe):
    owners = []
    for process in PROC.glob('[0-9]*'):
        try:
            for fd in (process/'fd').iterdir():
                if os.readlink(fd) == '/dev/ttyS0':
                    owners.append((process/'exe').resolve(strict=True))
                    break
        except (FileNotFoundError,ProcessLookupError):
            continue
    return owners == [exe]
def ready(running):
    if running:
        return (lock.is_file() and lock.read_text().startswith('tracker:') and
                owns(ROOT/'tracker-ingress'))
    return not lock.exists() and owns(Path('/ar8030soc/GlassesUI'))
def wait(running):
    for _ in range(40):
        if ready(running):
            return
        time.sleep(.2)
    raise RuntimeError()
def link(source, dest):
    check(source.is_symlink() and source.resolve(strict=True) == ROOT/'S99ztracker')
    check(not os.path.lexists(dest))
def idle():
    path = RUNTIME/'status.json'
    check(path.is_file() and not path.is_symlink() and path.stat().st_size <= 262144)
    data = json.loads(path.read_bytes())
    check(data['schema'] == 'ascent.tracker.sources.v1' and abs(time.time()-data['observed_at']) < 3)
    if data['sources'] != []:
        print('ACTIVE')
        sys.exit(3)
def apply():
    current()
    pause = action == 'pause'
    check(action in ('pause','resume'))
    src, dst = (HOOK,saved) if pause else (saved,HOOK)
    link(src,dst)
    raw = station.read_config()
    before = station.runtime_state()
    expected = station.parse_config(raw)[0]
    check(before == ((True,expected) if pause else (False,None)))
    check(ready(pause))
    if pause:
        idle()
    moved = False
    try:
        if pause:
            station.stop()
            wait(False)
        current()
        check(ready(False))
        link(src,dst)
        src.rename(dst)
        moved = True
        if not pause:
            station.start(expected)
            wait(True)
        link(dst,src)
        check(station.read_config() == raw)
        check(station.runtime_state() == ((False,None) if pause else (True,expected)))
        check(ready(not pause))
    except Exception:
        try:
            if moved:
                link(dst,src)
                if not pause:
                    station.stop()
                    wait(False)
                dst.rename(src)
            if pause and not station.runtime_state()[0]:
                station.start(expected)
            wait(pause)
            link(src,dst)
            check(station.runtime_state() == before and station.read_config() == raw)
            print('ROLLED_BACK')
        except Exception:
            print('UNKNOWN')
        sys.exit(4)
    print('PAUSED' if pause else 'RESUMED')

signal.signal(signal.SIGHUP, signal.SIG_IGN)
guard = os.open(ROOT,os.O_DIRECTORY)
try:
    fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
    apply()
except Exception:
    print('UNVERIFIED')
    sys.exit(2)
finally:
    os.close(guard)
"""


_TRACKER_BOOT_INVENTORY = r"""set -eu
root=/usrdata/ascent/widgets/tracker
hook=/etc/init.d/S99ztracker
test -r /etc/init.d && test -x /etc/init.d || exit 1
if [ ! -e "$root" ] && [ ! -L "$root" ]; then
    test -d /usrdata && test -x /usrdata || exit 1
    for parent in /usrdata/ascent /usrdata/ascent/widgets; do
        if [ -e "$parent" ] || [ -L "$parent" ]; then
            test -d "$parent" && test -x "$parent" && test ! -L "$parent" || exit 1
        fi
    done
    test ! -e "$hook" && test ! -L "$hook" || exit 1
    echo absent
else
    test "$(readlink -f "$root")" = "$root" || exit 1
    for name in S99ztracker tracker-ingress python/bin/python3.11 uart-session; do
        test -f "$root/$name" && test -x "$root/$name" || exit 1
    done
    test -f "$root/host/receiver_ingress.py" || exit 1
    if [ ! -e "$hook" ] && [ ! -L "$hook" ]; then
        saved=/etc/init.d/.acplus-tracker-paused
        if [ -L "$saved" ]; then
            test "$(readlink -f "$saved")" = "$root/S99ztracker" || exit 1
            echo paused
        else
            test ! -e "$saved" || exit 1
            echo installed
        fi
    else
        test -L "$hook" && test "$(readlink -f "$hook")" = "$root/S99ztracker" || exit 1
        echo startup
    fi
fi"""


_PICKER_MAX_INVENTORY = r"""set -e
    if [ -f /tmp/fpvdata/bin/GlassesUI ] ||
       [ -f /usrdata/ascent/native-widgets-v1/native-start.sh ]; then
        echo PICKER_SHARED_NATIVE
        exit 0
    fi
    test ! -L /usrdata/ascent/widgets/picker
    if [ -e /usrdata/ascent/widgets/picker ]; then test "$(readlink -f /usrdata/ascent/widgets/picker)" = /usrdata/ascent/widgets/picker; fi
    for name in ascent_picker_rt ascent_picker_overlay libascent_uart_mirror_tap.so libascent_frame_overlay.so picker-start.sh; do
        path=/usrdata/ascent/widgets/picker/$name
        test ! -L "$path"
        if [ -f "$path" ]; then
            digest=$(sha256sum "$path")
            printf '%s %s\n' "$name" "${digest%% *}"
        elif [ ! -e "$path" ]; then printf '%s absent\n' "$name"
        else exit 7
        fi
    done
    startup=no
    if [ -f /etc/init.d/S99zascentpicker ]; then startup=yes
    elif [ -e /etc/init.d/S99zascentpicker ] || [ -L /etc/init.d/S99zascentpicker ]; then exit 7
    fi
    if [ -f /etc/init.d/S99ar8030 ]; then
        if grep -Fq 'LD_PRELOAD=/usrdata/ascent/widgets/picker/libascent_uart_mirror_tap.so' /etc/init.d/S99ar8030; then startup=yes
        else test "$?" -eq 1
        fi
    fi
    command -v pidof >/dev/null
    running=no
    if pidof ascent_picker_rt ascent_picker_overlay >/dev/null; then running=yes
    else test "$?" -eq 1
    fi
    mapped=no
    pids=$(pidof GlassesUI ar_ldy_gnd) || test "$?" -eq 1
    for pid in $pids; do
        case "$pid" in *[!0-9]*) exit 7;; esac
        if [ ! -r "/proc/$pid/maps" ]; then
            if [ ! -d "/proc/$pid" ]; then continue; fi
            exit 7
        fi

        maps=/proc/$pid/maps
        shared=/usrdata/ascent/widget-deps-v1/libascent_uart_mirror_tap.so
        if grep -Fq /usrdata/ascent/widgets/picker/libascent_frame_overlay.so "$maps"; then mapped=overlay
        else test "$?" -eq 1
        fi
        if grep -Fq /usrdata/ascent/widgets/picker/libascent_uart_mirror_tap.so "$maps"; then
            if [ "$(readlink -f "$shared")" = "$shared" ] && [ -f "$shared" ] &&
               [ "$(sha256sum "$shared" | cut -d' ' -f1)" = 35b27ea25dc1189bedacfcf15b4193103092bec0cb66421b2e0b3c62e9b5b4b7 ] &&
               grep -Fq "LD_PRELOAD=$shared nice -n -6 /ar8030soc/ar_ldy_gnd" /etc/init.d/S99ar8030 &&
               { if command -v stat >/dev/null; then
                   meta=$(stat -c '%d %i' "$shared") &&
                   awk -v meta="$meta" -v old="/usrdata/ascent/widgets/picker/libascent_uart_mirror_tap.so" '
                     BEGIN {
                       split(meta,m," ")
                       dev=sprintf("%02x:%02x",int(m[1]/256)%4096,m[1]%256+int(m[1]/1048576)*256)
                     }
                     index($0,old) {
                       seen++
                       if ($4!=dev || "i"$5!="i"m[2] || $6!=old) bad=1
                     }
                     END {exit (!seen || bad)}' "$maps"
               else
                   ranges=$(awk -v old="/usrdata/ascent/widgets/picker/libascent_uart_mirror_tap.so" '
                      index($0,old) {
                        if ($6!=old || $1 !~ /^[0-9a-f]+-[0-9a-f]+$/) exit 7
                        print $1
                      }' "$maps") && [ -n "$ranges" ] && (
                       for range in $ranges; do
                           test "$shared" -ef "/proc/$pid/map_files/$range" || exit 7
                       done
                   )
               fi; }; then :
            elif [ "$mapped" = no ]; then mapped=uart
            fi
        else test "$?" -eq 1
        fi
    done
""" + PICKER_RELEASE.probe() + r"""
    # Require the reviewed startup entry as well as the five live files.
    if [ "$previous" != absent ] && [ -e /usrdata/ascent/widgets/picker/picker-start.sh ]; then
        test ! -L /etc/init.d/S99zascentpicker
        test -x /etc/init.d/S99zascentpicker
        cmp -s /etc/init.d/S99zascentpicker /usrdata/ascent/widgets/picker/picker-start.sh
    fi
    printf 'running %s\nmapped %s\nstartup %s\nPICKER_INVENTORY_COMPLETE\n' "$running" "$mapped" "$startup"
"""

_PICKER_CLASSIC_IPC_CHECK = r"""
client=/usrdata/ascent/native-widgets-v1/ascent_picker_ipc_client
if [ -e "$client" ] || [ -L "$client" ]; then
    [ -f "$client" ] && [ ! -L "$client" ] || exit 8
    digest=$(sha256sum "$client") || exit 8
    [ "${digest%% *}" = 88972c8684f66cd860fc30bd0f271686e44e1e8b0597df8615cae6eea1c99302 ] || exit 8
fi
"""
_PICKER_OSD_OWNER_SHA256 = '3701136b25f2a0c0fe997d4c43f7e9416f8a958042c51696398bd806b016b50c'
_PICKER_CLASSIC_OWNER_SHA256 = '52a7c762d95dc13da22810e6c2b2c745a9d4dc7df02de8d77f38de11541a1ced'
_PICKER_CLASSIC_OWNER_STATUS = r"""
pids=$(pidof ascent_picker_rt 2>/dev/null) || exit 0
set -- $pids
[ "$#" -eq 1 ] || exit 0
case "$1" in *[!0-9]*) exit 0;; esac
executable="/proc/$1/exe"
expected=/usrdata/ascent/native-widgets-v1/ascent_picker_rt
[ "$(readlink "$executable")" = "$expected" ] || exit 0
digest=$(sha256sum "$executable") || exit 0
[ "$(readlink "$executable")" = "$expected" ] || exit 0
printf 'PICKER_CLASSIC_OWNER %s\n' "${digest%% *}"
"""


_PICKER_RUNTIME_STATUS = 'if [ -x /usrdata/ascent/native-widgets-v1/ascent_picker_ipc_client ]; then (cd /usrdata/ascent/native-widgets-v1 && sha256sum -c payload.sha256 >/dev/null 2>&1) || exit 8; printf \'%s\\n\' STATUS | /usrdata/ascent/native-widgets-v1/ascent_picker_ipc_client; else for tool in timeout bash; do command -v "$tool" >/dev/null 2>&1 || { printf \'PICKER_IPC_UNAVAILABLE missing=%s\\n\' "$tool"; exit 0; }; done; timeout 3 bash -c \'exec 3<>/dev/tcp/127.0.0.1/50126 || exit 7; printf \'"\'"\'%s\\n\'"\'"\' STATUS >&3; cat <&3\'; fi'

_NETRUNNER_RTSP_ENCODER_SHA256 = '313102f1bfdf3be77a90e2b6bb17eacd94431aeb40ccf54cdcf8c349038e0bef'
_NETRUNNER_CLASSIC_HANDOFF = r"""printf '\n__CLASSIC_SD__\n';
awk '$1=="/dev/mmcblk2p1" && $2=="/usrdata/record" {
    if ($3!="vfat" && $3!="exfat") print "unsupported"
    else if ($4 ~ /(^|,)rw(,|$)/) print $3 ":rw"
    else if ($4 ~ /(^|,)ro(,|$)/) print $3 ":ro"
    else print "unknown"
}' /proc/mounts && echo END
# A missing card exposes the parent filesystem at the same directory.
# Only count the exact card device and mount point together.
df -k /usrdata/record 2>/dev/null | awk '
    $1=="/dev/mmcblk2p1" && $NF=="/usrdata/record" && $4 ~ /^[0-9]+$/ { print "FREE_KIB",$4 }'
printf '__CLASSIC_STREAM__\n'
if pids=$(pidof ar_ldy_gnd 2>/dev/null); then
    set -- $pids
    if [ "$#" -eq 1 ]; then
        case "$1" in
            *[!0-9]*) ;;
            *) if sum=$(sha256sum "/proc/$1/exe" 2>/dev/null); then
                printf '%s\n' "${sum%% *}"
            fi ;;
        esac
    fi
fi
echo END
echo __CLASSIC_WIFI_ASSETS__
root=/usrdata/record/ascent/netrunner-vrx-v1
if [ -L /usrdata/record ] || [ -L /usrdata/record/ascent ] || [ -L "$root" ]; then
    echo UNVERIFIED
elif [ ! -e "$root" ]; then
    echo ABSENT
elif [ -d "$root" ]; then
    for name in 8188fu.ko hostapd hostapd_cli busybox; do
        file=$root/$name
        if [ -f "$file" ] && [ ! -L "$file" ] && [ "$(wc -c < "$file")" -le 8388608 ]; then
            if sum=$(sha256sum "$file"); then printf '%s %s\n' "${sum%% *}" "$name"; fi
        fi
    done
fi
echo END
"""

_NETRUNNER_RTSP_FIELDS = {'rtsp_br': (1024, 51200, 4096), 'venc_gop': (10, 120, 30)}


_OWNED_CONFIG_ROOT = (
    'test "$(readlink -f "$root")" = "$root"; test -d "$root"; '
    'engine="$root/ascent_picker_rt"; test -f "$engine"; test ! -L "$engine"; '
    'sum=$(sha256sum "$engine"); test "${sum%% *}" = ' + '34f764af63d5a37e5823b6bd32e8a6ed115d5ec60ad83612f7d135fbb2069f66'
)

_CLASSIC_CONFIG_OWNER = r"""
native=/usrdata/ascent/native-widgets-v1
[ "$(readlink -f "$native")" = "$native" ] && [ -d "$native" ] || exit 1
engine=$native/ascent_picker_rt
[ ! -L "$engine" ] && [ -f "$engine" ] || exit 1
pids=$(pidof ascent_picker_rt) || exit 1
set -- $pids
[ "$#" -eq 1 ] && [ "$(readlink "/proc/$1/exe")" = "$engine" ] || exit 1
sum=$(sha256sum "/proc/$1/exe") || exit 1
[ "${sum%% *}" = """ + _PICKER_CLASSIC_OWNER_SHA256 + r""" ] || [ "${sum%% *}" = """ + _PICKER_OSD_OWNER_SHA256 + r""" ] || exit 1
"""
_CLASSIC_CONFIG_PATH = r"""
for path in /usrdata/ascent /usrdata/ascent/widgets "$root"; do
    if [ -e "$path" ] || [ -L "$path" ]; then
        [ -d "$path" ] && [ "$(readlink -f "$path")" = "$path" ] && [ -x "$path" ] || exit 1
    fi
done
"""
_CLASSIC_CONFIG_GUARD = (_CLASSIC_CONFIG_OWNER + _CLASSIC_CONFIG_PATH).strip()


_CONFIG_DIGEST_COMMAND = (
    "set -e; root=/usrdata/ascent/widgets/picker; "
    + _OWNED_CONFIG_ROOT + '; '
    'file="$root/config.txt"; test ! -L "$file"; '
    'if [ -f "$file" ]; then sha256sum "$file" | cut -d " " -f1; '
    'elif [ ! -e "$file" ]; then echo absent; else exit 1; fi'
)


_CONFIG_READ_COMMAND = (
    "set -e; root=/usrdata/ascent/widgets/picker; "
    + _OWNED_CONFIG_ROOT + '; '
    'file="$root/config.txt"; test ! -L "$file"; test -f "$file"; head -c 2049 "$file"'
)


def _picker_config_guard(target):
    if target.device_name == 'Ascent_VRX':
        if target.hardware != 'FPV-Ascent-Gnd-485-V1.1-1.0':
            raise AccessDenied('PICKER_PROFILE_UNSUPPORTED')
        return _CLASSIC_CONFIG_GUARD
    return _OWNED_CONFIG_ROOT


def picker_configuration_candidates(text):
    if not isinstance(text, str) or not text.isascii() or len(text) > 2048 or not text.endswith('\n'):
        raise AccessDenied('PICKER_CONFIG_INVALID')
    lines = text.replace('\r\n', '\n')[:-1].split('\n')
    if len(lines) < 9 or lines[0] != 'ascent_picker_rt v1':
        raise AccessDenied('PICKER_CONFIG_INVALID')
    ranges = [('hold_ms', 0, 5000), ('rc_channel', 1, 16), ('rc_enabled', 0, 1),
              ('cooldown_ms', 0, 300000), ('iconscale', 25, 400), ('theme', 0, 1)]
    for line, (name, lower, upper) in zip(lines[1:7], ranges):
        field = re.fullmatch(name + r' ([0-9]{1,6})', line)
        if field is None or not lower <= int(field[1]) <= upper:
            raise AccessDenied('PICKER_CONFIG_INVALID')
    if not re.fullmatch(r'iconstyle [a-z][a-z0-9_-]{0,23}', lines[7]) or lines[8] not in (
        'display_hidden 0', 'display_hidden 1',
    ):
        raise AccessDenied('PICKER_CONFIG_INVALID')
    first = 9
    if len(lines)>9 and re.fullmatch(r'osd_mode [01] [01]', lines[9]):
        first += 1
    cells = iter(lines[first:])
    seen = set()
    for count, line in enumerate(cells, 1):
        if count > 8:
            raise AccessDenied('PICKER_CONFIG_INVALID')
        if line == 'empty':
            continue
        cell = re.fullmatch(r'cell ((?:[0-9A-F]{2}:){3}[0-9A-F]{2}) [ -~]{1,23}', line)
        if (cell is None or cell[1] in seen or bytes.fromhex(cell[1].replace(':', '')) in (bytes(4), bytes([255]) * 4) or
                not re.fullmatch(r'glyph ' + cell[1] + r' [a-z-]{1,23}', next(cells, ''))):
            raise AccessDenied('PICKER_CONFIG_INVALID')
        seen.add(cell[1])
    return seen


def picker_config_command(text, expected_digest, *, classic=False):
    from .picker_unload import inline_claim
    if expected_digest is not None and (
        not isinstance(expected_digest, str) or not re.fullmatch(r'[a-f0-9]{64}', expected_digest)
    ):
        raise AccessDenied('PICKER_CONFIG_DIGEST_INVALID')
    expected = expected_digest or 'absent'
    digest = hashlib.sha256(text.encode('ascii')).hexdigest()
    guard = _CLASSIC_CONFIG_GUARD if classic else _OWNED_CONFIG_ROOT
    prepare = guard + '\numask 077\nmkdir -p "$root"\n' + _CLASSIC_CONFIG_PATH if classic else ''
    return f"""
set -e
root=/usrdata/ascent/widgets/picker
{prepare}
test "$(readlink -f "$root")" = "$root"
{inline_claim()}
stage=
trap 'if [ -n "$stage" ]; then rm -f "$stage"; fi; unlock_picker' EXIT
{guard}
file="$root/config.txt"
test ! -L "$file"
old=absent
if [ -f "$file" ]; then
    sum=$(sha256sum "$file")
    old=${{sum%% *}}
elif [ -e "$file" ]; then
    exit 1
fi
[ "$old" = {expected} ] || {{ echo PICKER_CONFIG_CONFLICT; exit 8; }}
if [ "$old" != {digest} ]; then
    stage=$(mktemp "$root.config.XXXXXX")
    printf '%s' {shlex.quote(text)} > "$stage"
    chmod 644 "$stage"
    mv -f "$stage" "$file"
    stage=
    sync
fi
sum=$(sha256sum "$file")
[ "${{sum%% *}}" = {digest} ] || exit 7
echo PICKER_CONFIG_OK
"""


@dataclass(frozen=True, repr=False)
class Observation:
    target: object
    public_key: str
    fingerprint: str
    expires: float
    recovery: bool = False
    prior_record: object = None


@dataclass(frozen=True, repr=False)
class EnrolledReceiver:
    target: object
    host_public_key: str
    credential: object
    check: Callable[[], None]


class ReceiverService:
    def __init__(self, *, selector, credentials, enrollments, transport, enabled, rtsp_baseline_db=None,
                 panel_status_enabled=None):
        self._selector = selector
        self._credentials = credentials
        self._enrollments = enrollments
        self._transport = transport
        self._enabled = enabled
        self.panel_status_enabled = panel_status_enabled
        self._rtsp_baseline_db = rtsp_baseline_db
        self._observations = {}
        self._lock = RLock()

    def _require(self):
        if self._enabled() is not True: raise AccessDenied('SERVICE_MODE_PROVIDER_UNAVAILABLE')

    def sync_max_clock(self, *, selection_check):
        """Set selected enrolled MAX UTC/RTC from this PC and verify readback."""
        from .receiver_clock import sync_max_clock
        self._require()
        selection_check()
        target = self._selector.capture()
        if (not target.serial_number or target.device_name.lower() not in
                ('ascent_vrx_max', 'ascent_vrx_max_hf', 'ascent_vrx_max_wf')):
            raise AccessDenied('RECEIVER_CLOCK_PROFILE_UNSUPPORTED')
        with self.enrolled(target, key_type=None) as enrollment:
            def check():
                selection_check()
                enrollment.check()
            def execute(command, timeout):
                return self._transport._run_reviewed_widget_command(enrollment, command, timeout)
            from . import max_wf_rtc
            if max_wf_rtc.max_calendar_supported(target.device_name, target.hardware, target.firmware):
                def rtc_execute(command, timeout, *, source_data=None):
                    check()
                    return self._transport._run_reviewed_widget_command(
                        enrollment, command, timeout, source_data=source_data)
                return max_wf_rtc.recover(enrollment, rtc_execute)
            return sync_max_clock(execute, check)

    def _unit_identity(self, target):
        facts = (getattr(target, 'device_name', None), getattr(target, 'serial_number', None),
                 getattr(target, 'hardware', None))
        if not all(isinstance(v, str) and v.strip() for v in facts):
            raise AccessDenied('RECOVERY_RECEIVER_IDENTITY_REQUIRED')
        return 'unit-v1:' + hashlib.sha256(json.dumps(facts, separators=(',', ':')).encode()).hexdigest()

    def _record_identity(self, target):
        # Prefer an explicitly recovered unit record; retain existing container
        # records without moving or replacing them.
        try:
            scoped = self._unit_identity(target)
        except AccessDenied:
            return target.binding.receiver_identity
        return scoped if self._enrollments.lookup(scoped) is not None else target.binding.receiver_identity

    def _recovery_boot_id(self, target, host_key, credential, check):
        # Two separate strictly host-pinned authenticated read-only checks bracket
        # the readiness proof. Never turn this into a caller-provided command.
        enrollment = EnrolledReceiver(target, host_key, credential, check)
        result = self._transport._run_reviewed_widget_command(
            enrollment, 'cat /proc/sys/kernel/random/boot_id', 5)
        if result.get('rc') == 255:
            raise AccessDenied('SSH_READINESS_NOT_VERIFIED')
        value = (result.get('stdout') or '').strip().lower()
        if result.get('rc') != 0 or not re.fullmatch(
                r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', value):
            raise AccessDenied('RECOVERY_BOOT_UNVERIFIED')
        return value

    def inspect(self, *, allow_recovery=False):
        self._require()
        target = self._selector.capture()
        def check():
            self._require(); self._selector.check_selection(target)
        public_key = self._transport.observe(target, check)
        self._selector.check(target)
        fingerprint = host_key_fingerprint(public_key)
        identity = self._record_identity(target)
        existing = self._enrollments.lookup(identity)
        recovery = bool(existing and host_key_fingerprint(existing.host_public_key) != fingerprint)
        if recovery:
            if not allow_recovery: raise AccessDenied('HOST_KEY_CHANGED')
            # Refuse a second replacement of an existing per-unit record.
            scoped = self._unit_identity(target)
            if self._enrollments.lookup(scoped) is not None: raise AccessDenied('HOST_KEY_CHANGED')
        token = secrets.token_urlsafe(24)
        now = time.monotonic()
        with self._lock:
            self._observations = {k:v for k,v in self._observations.items() if v.expires > now}
            if len(self._observations) >= 8: self._observations.clear()
            self._observations[token] = Observation(target, public_key, fingerprint, now+60, recovery, existing)
        return {'observation_id':token, 'host_fingerprint':fingerprint,
                'host_key_algorithm':public_key.split()[0], 'receiver_name':target.device_name,
                'firmware':target.firmware, 'trusted_record_present':existing is not None and not recovery,
                'ssh_authenticated':False, 'initial_access_available':False, 'trust_recovery': recovery,
                'compatible_client_key_types':compatible_key_types(target.device_name, target.firmware)}

    def _load_compatible_credential(self, target, key_type, *, fingerprint=None):
        require_compatible_key_type(key_type, target.device_name, target.firmware)
        from .service_credentials import PortableEcdsaStore
        store = self._credentials(key_type)
        credential = (store.load_for_enrollment(fingerprint)
                      if fingerprint and isinstance(store, PortableEcdsaStore) else store.load())
        public_key = getattr(credential, 'public_key', None)
        parts = public_key.split() if isinstance(public_key, str) else []
        actual_type = {'ssh-ed25519':'ed25519', 'ecdsa-sha2-nistp256':'ecdsa'}.get(parts[0] if parts else None)
        require_compatible_key_type(actual_type, target.device_name, target.firmware)
        if actual_type != key_type:
            raise AccessDenied('CLIENT_KEY_ALGORITHM_MISMATCH')
        return credential

    @contextmanager
    def enrolled(self, target, *, key_type, retained_stores=()):
        """Bind a trusted host operation to existing enrollment and selection."""
        self._require()
        self._selector.check(target)
        identity = self._record_identity(target)
        record = self._enrollments.lookup(identity)
        if record is None:
            raise AccessDenied('RECEIVER_ENROLLMENT_REQUIRED')
        if key_type is None:
            kinds = compatible_key_types(target.device_name, target.firmware) or CLIENT_KEY_TYPES
        else:
            kinds = (key_type,)
        for kind in kinds:
            try:
                credential = self._load_compatible_credential(target, kind, fingerprint=record.client_fingerprint)
            except CredentialError as error:
                if str(error) != 'CREDENTIAL_NOT_PRESENT':
                    raise
                continue
            if host_key_fingerprint(credential.public_key) == record.client_fingerprint:
                break
        else:
            for store in retained_stores if key_type is None else ():
                try:
                    credential = store.load()
                except CredentialError as error:
                    if str(error) != 'CREDENTIAL_NOT_PRESENT':
                        raise
                    continue
                if host_key_fingerprint(credential.public_key) != record.client_fingerprint:
                    continue
                algorithm = credential.public_key.split()[0]
                kind = {'ssh-ed25519':'ed25519', 'ecdsa-sha2-nistp256':'ecdsa'}.get(algorithm)
                require_compatible_key_type(kind, target.device_name, target.firmware)
                break
            else:
                raise AccessDenied('ENROLLMENT_CREDENTIAL_CHANGED')
        active = True

        def check():
            if not active:
                raise AccessDenied('SERVICE_LEASE_CLOSED')
            self._require()
            self._selector.check_selection(target)
            if self._enrollments.lookup(identity) != record:
                raise AccessDenied('RECEIVER_ENROLLMENT_CHANGED')

        check()
        try:
            yield EnrolledReceiver(target, record.host_public_key, credential, check)
        finally:
            active = False

    def recover_industrial_enrollment(self, legacy_fingerprint):
        """Bind a proven Industrial credential to this unit without changing the receiver.

        The USB container and factory server key can be shared. Preserve the
        container record and use the existing boot-bracketed recovery path.
        """
        self._require()
        target = self._selector.capture()
        from .receiver_ssh import _allows_classic_rsa_host
        if not _allows_classic_rsa_host(target):
            return False
        scoped = self._unit_identity(target)
        prior = self._enrollments.lookup(target.binding.receiver_identity)
        if (prior is None or not prior.host_public_key.startswith('ssh-rsa ')
                or prior.client_fingerprint == legacy_fingerprint
                or self._enrollments.lookup(scoped) is not None):
            return False
        credential = self._load_compatible_credential(target, 'ecdsa', fingerprint=legacy_fingerprint)
        if host_key_fingerprint(credential.public_key) != legacy_fingerprint:
            raise AccessDenied('ENROLLMENT_CREDENTIAL_CHANGED')

        def check():
            self._require()
            self._selector.check_selection(target)

        key = self._transport.observe(target, check)
        self._selector.check(target)
        if key != prior.host_public_key:
            raise AccessDenied('HOST_KEY_CHANGED')
        observation = Observation(target, key, host_key_fingerprint(key), time.monotonic()+60, True, prior)
        result = self._verify_observed(observation, 'ecdsa', recovered_client=legacy_fingerprint)
        return result['ssh_authenticated'] and result['trust_record_saved']

    def enrollment_authenticated(self):
        """True iff the CONNECTED receiver actually authorizes our enrolled client key.

        The only per-unit truthful "Service Mode active" signal. The SSH host key is
        static in the Classic (Gnd485) firmware -- shared across units -- and the canonical
        receiver id is not unit-unique, so a local trust record proves nothing about THIS
        physical unit. A real SSH authentication with our client credential does: the device
        only answers 0 to `ssh ... true` when our authorized_keys line is live on THIS unit.
        Read-only: it authenticates and discards, writing nothing and saving no record. A
        missing record, missing credential, or a device that rejects the key all read False;
        transport/selection failures propagate as AccessDenied.
        """
        self._require()
        target = self._selector.capture()
        identity = self._record_identity(target)
        record = self._enrollments.lookup(identity)
        if record is None:
            return False
        kinds = compatible_key_types(target.device_name, target.firmware) or CLIENT_KEY_TYPES
        credential = None
        for kind in kinds:
            try:
                cand = self._load_compatible_credential(target, kind, fingerprint=record.client_fingerprint)
            except CredentialError as error:
                if str(error) != 'CREDENTIAL_NOT_PRESENT':
                    raise
                continue
            if host_key_fingerprint(cand.public_key) == record.client_fingerprint:
                credential = cand
                break
        if credential is None:
            return False
        def check():
            self._require(); self._selector.check_selection(target)
        public_key = self._transport.observe(target, check)
        self._selector.check(target)
        if identity != target.binding.receiver_identity and public_key != record.host_public_key:
            raise AccessDenied('HOST_KEY_CHANGED')
        proof = None
        try:
            proof = self._transport.authenticate(target, public_key, credential, check)
            check()
            self._selector.check(target)
            if self._enrollments.lookup(identity) != record:
                raise AccessDenied('RECEIVER_ENROLLMENT_CHANGED')
            return True
        except AccessDenied:
            return False
        finally:
            if proof is not None:
                self._transport.discard(proof)

    def capture_mapster_view(self):
        self._require()
        target = self._selector.capture()
        classic = (target.device_name, target.hardware) == ('Ascent_VRX', 'FPV-Ascent-Gnd-485-V1.1-1.0')
        if not target.serial_number or not (classic or target.device_name.lower() in (
                'ascent_vrx_max_hf', 'ascent_vrx_max_wf', 'ascent_vrx_max')):
            raise AccessDenied('MAPSTER_PROFILE_UNSUPPORTED')
        return target.binding, self._widget_target_document(target)

    def mapster_forward_cot(self, *, reviewed_target, check_view, payload):
        from .mapster_status import forward_mapster_cot
        if not isinstance(payload, str) or len(payload) > 43692:
            raise AccessDenied('MAPSTER_COT_PACKET_INVALID')
        try:
            data = b64decode(payload, validate=True)
        except (ValueError, TypeError):
            raise AccessDenied('MAPSTER_COT_PACKET_INVALID') from None
        if reviewed_target != self.capture_mapster_view():
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        with self.enrolled(target, key_type=None) as enrollment:
            def check():
                check_view()
                enrollment.check()
            return forward_mapster_cot(target, check, data)

    def mapster_clear_markers(self, *, reviewed_target, check_view, scope='markers'):
        from .mapster_status import clear_mapster_markers
        if reviewed_target != self.capture_mapster_view():
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        with self.enrolled(target, key_type=None) as enrollment:
            def check():
                check_view()
                enrollment.check()
            check()
            result = clear_mapster_markers(target, check, scope=scope)
            check()
            return result

    def mapster_rc_control(self, *, reviewed_target, check_view, configuration=None):
        """Use the selected enrolled receiver's RC zoom record with view revocation."""
        from .mapster_status import apply_mapster_rc_control, read_mapster_rc_control

        if reviewed_target != self.capture_mapster_view():
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        with self.enrolled(target, key_type=None) as enrollment:
            def check():
                check_view()
                enrollment.check()
            check()
            if configuration is None:
                result = read_mapster_rc_control(target, check)
            else:
                if not isinstance(configuration, dict) or set(configuration) != {'revision', 'values'}:
                    raise AccessDenied('MAP_RC_BAD_CONFIG')
                result = apply_mapster_rc_control(target, check, **configuration)
            check()
            return result

    def mapster_catalog(self, *, reviewed_target):
        from .mapster_status import read_mapster_catalog

        if reviewed_target != self.capture_mapster_view():
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        with self.enrolled(target, key_type=None) as enrollment:
            return read_mapster_catalog(target, enrollment.check)

    def mapster_deploy_package(self, *, reviewed_target, library, filename,
                               digest, projection, tile_count, centre, check_view):
        from .mapster_status import deploy_mapster_dataset

        if (not isinstance(filename, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,89}\.sqlite', filename)
                or '..' in filename or Path(filename).name != filename or Path(filename).is_reserved()):
            raise AccessDenied('MAPSTER_DATASET_INVALID')
        package = library / filename
        if package.resolve().parent != library.resolve():
            raise AccessDenied('MAPSTER_DATASET_INVALID')
        if reviewed_target != self.capture_mapster_view():
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        with self.enrolled(target, key_type=None) as enrollment:
            def check():
                check_view()
                enrollment.check()

            return deploy_mapster_dataset(target, check, package, digest=digest,
                                          projection=projection, tile_count=tile_count, centre=centre)

    def mapster_select_stored(self, *, reviewed_target, slot_id, token, check_view):
        from .mapster_status import select_mapster_dataset

        if reviewed_target != self.capture_mapster_view():
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        with self.enrolled(target, key_type=None) as enrollment:
            def check():
                check_view()
                enrollment.check()

            return select_mapster_dataset(target, check, slot_id=slot_id, token=token)

    def mapster_set_visibility(self, *, reviewed_target, visible, check_view):
        from .mapster_status import (CLASSIC_SHOW_OVERLAY_COMMAND, CLASSIC_HIDE_OVERLAY_COMMAND,
                                     SHOW_OVERLAY_COMMAND, HIDE_OVERLAY_COMMAND)

        if type(visible) is not bool:
            raise AccessDenied('MAPSTER_REQUEST_INVALID')
        if reviewed_target != self.capture_mapster_view():
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        classic = target.device_name == 'Ascent_VRX'
        if visible:
            command = CLASSIC_SHOW_OVERLAY_COMMAND if classic else SHOW_OVERLAY_COMMAND
        else:
            command = CLASSIC_HIDE_OVERLAY_COMMAND if classic else HIDE_OVERLAY_COMMAND
        with self.enrolled(target, key_type=None) as enrollment:
            check_view()
            enrollment.check()
            reply = self._transport._run_reviewed_widget_command(enrollment, command, 60 if visible and not classic else 15)
            enrollment.check()
            check_view()
        receipt = reply.get('stdout', '').strip()
        if reply.get('rc') == 0 and receipt in ('MAPSTER_RUNTIME_UNAVAILABLE', 'MAPSTER_RECEIVER_LOCK_HELD'):
            raise AccessDenied(receipt)
        expected = 'MAPSTER_OVERLAY_ATTACHED' if visible else 'MAPSTER_VISIBILITY_HIDDEN'
        if reply.get('rc') != 0 or receipt != expected:
            raise AccessDenied('MAPSTER_OVERLAY_UNCONFIRMED' if visible else 'MAPSTER_VISIBILITY_UNCONFIRMED')
        if visible:
            return {'ok': True, 'overlay_attached': True,
                    'message': 'The receiver confirmed the Mapster overlay is attached to GlassesUI.'}
        return {'ok': True, 'requested_visibility': 'hide'}

    def layout_bridge_capabilities(self, *, reviewed_target):
        """Observe layout commands using the selected, enrolled receiver binding."""
        from .mapster_status import _bridge_request

        if reviewed_target != self.capture_mapster_view():
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        with self.enrolled(target, key_type=None) as enrollment:
            reply = _bridge_request(target, enrollment.check, {'cmd': 'get_capabilities'}, timeout=4)
            enrollment.check()
        if reviewed_target != self.capture_mapster_view():
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        return reply

    def mapster_renderer_status(self, *, reviewed_target):
        from .mapster_status import CLASSIC_OVERLAY_STATUS_COMMAND, read_mapster_renderer

        if reviewed_target != self.capture_mapster_view():
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        overlay_failed = False
        with self.enrolled(target, key_type=None) as enrollment:
            report = read_mapster_renderer(target, enrollment.check)
            if target.device_name == 'Ascent_VRX':
                overlay = self._transport._run_reviewed_widget_command(enrollment, CLASSIC_OVERLAY_STATUS_COMMAND, 10)
                enrollment.check()
                overlay_failed = (overlay.get('rc') == 0
                                  and overlay.get('stdout') == 'MAPSTER_OVERLAY_FAILED\n')
                report = {**report, 'overlay_attached': overlay.get('rc') == 0
                          and overlay.get('stdout') == 'MAPSTER_OVERLAY_ATTACHED\n'}
        cot = report.get('cot')
        counters = ('joined_interfaces', 'mesh_datagrams', 'contacts')
        if (not isinstance(cot, dict) or type(cot.get('observed')) is not bool
                or any(type(cot.get(k)) is not int or not 0 <= cot[k] <= 2**64 - 1 for k in counters)):
            cot = None
        else:
            cot = {k: cot[k] for k in ('observed', *counters)}
        return {'connected': True, 'widget_active': False, 'cot': cot,
                **({'overlay_failed': overlay_failed} if target.device_name == 'Ascent_VRX' else {}),
                'overlay_attached': report.get('overlay_attached') is True,
                'engine_publishing': report['renderer'] == 'ACTIVE', 'renderer': report['renderer'],
                'map': report.get('active_map_name') or None, 'zoom_min': report.get('min_zoom'),
                'zoom_max': report.get('max_zoom'), 'map_file_missing': report.get('map_file_missing') is True}

    @staticmethod
    def _layout_family(target):
        # capture_mapster_view has already matched the receiver and board.
        profile = resolve_receiver_profile(target.device_name, target.firmware)
        family = profile.get('family')
        if family not in ('classic', 'max'):
            raise AccessDenied('LAYOUT_PROFILE_UNSUPPORTED')
        return family

    def apply_mapster_layout(self, *, reviewed_target, expected_boot_id, geometry, opacity):
        """Send a reviewed Mapster rectangle and opacity through the enrolled bridge.

        A bridge reply acknowledges control-file writes, not visible output. In
        particular, geometry is two device writes and a failure can be partial.
        """
        from .mapster_status import _bridge_request, read_mapster_renderer

        if (not isinstance(expected_boot_id, str)
                or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', expected_boot_id)
                or not isinstance(geometry, dict) or set(geometry) != {'x', 'y', 'w', 'h'}
                or any(type(geometry[k]) is not int for k in geometry)
                or not 160 <= geometry['w'] <= 1920 or not 90 <= geometry['h'] <= 1080
                or type(opacity) not in (int, float) or not 0 <= opacity <= 1):
            raise AccessDenied('LAYOUT_REQUEST_INVALID')
        binding = self.capture_mapster_view()
        if binding[1] != reviewed_target:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        target = self._selector.capture()
        if binding != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        self._layout_family(target)
        with self.enrolled(target, key_type=None) as enrollment:
            reply, session = self._read_widget_session(enrollment, target, ':', 5)
            if reply.get('rc') != 0 or session.get('boot_id') != expected_boot_id:
                raise AccessDenied('WIDGET_BOOT_CHANGED')
            request = lambda doc: _bridge_request(target, enrollment.check, doc, timeout=4)
            caps = request({'cmd': 'get_capabilities'})
            if caps.get('version') != '0.2.0' or caps.get('supports_custom_widgets') is not True:
                raise AccessDenied('LAYOUT_RUNTIME_UNQUALIFIED')
            if read_mapster_renderer(target, enrollment.check).get('renderer') != 'ACTIVE':
                raise AccessDenied('MAPSTER_RUNTIME_UNAVAILABLE')
            targets = caps.get('widget_geometry_targets')
            if (caps.get('supports_widget_position') is not True
                    or caps.get('supports_widget_resize') is not True
                    or not isinstance(targets, list) or 'map-main' not in targets):
                raise AccessDenied('MAPSTER_GEOMETRY_UNAVAILABLE')
            if caps.get('supports_opacity') is not True:
                raise AccessDenied('MAPSTER_OPACITY_UNAVAILABLE')
            reply, session = self._read_widget_session(enrollment, target, ':', 5)
            if reply.get('rc') != 0 or session.get('boot_id') != expected_boot_id:
                raise AccessDenied('WIDGET_BOOT_CHANGED')
            replies = {}
            for action, doc in (
                    ('geometry', {'cmd': 'set_widget_geometry', 'widget_id': 'map-main',
                                  'x': geometry['x'], 'y': geometry['y'],
                                  'width': geometry['w'], 'height': geometry['h']}),
                    ('opacity', {'cmd': 'set_map_opacity', 'widget_id': 'map-main',
                                 'opacity': round(opacity * 255)})):
                try:
                    if action == 'opacity':
                        boot_reply, boot_session = self._read_widget_session(enrollment, target, ':', 5)
                        if boot_reply.get('rc') != 0 or boot_session.get('boot_id') != expected_boot_id:
                            raise AccessDenied('WIDGET_BOOT_CHANGED')
                    reply = request(doc)
                    if reply.get('widget_id') != 'map-main':
                        raise AccessDenied('LAYOUT_ACK_INVALID')
                    replies[action] = reply
                except (AccessDenied, OSError, TimeoutError, TimeoutExpired) as exc:
                    return {'acknowledged': replies, 'failed_action': action,
                            'error': str(exc) if isinstance(exc, AccessDenied) else 'LAYOUT_TRANSPORT_FAILED',
                            'effects': 'unknown'}
            try:
                enrollment.check()
                reply, session = self._read_widget_session(enrollment, target, ':', 5)
                if reply.get('rc') != 0 or session.get('boot_id') != expected_boot_id:
                    raise AccessDenied('WIDGET_BOOT_CHANGED')
            except (AccessDenied, OSError, TimeoutError, TimeoutExpired) as exc:
                return {'acknowledged': replies, 'failed_action': 'session',
                        'error': str(exc) if isinstance(exc, AccessDenied) else 'LAYOUT_TRANSPORT_FAILED',
                        'effects': 'unknown'}
        return {'acknowledged': replies}

    def tracker_home(self, request, *, selection_check, retained_stores=()):
        from .tracker_home_worker import elevation
        self._require()
        if not isinstance(request, dict) or not (
            request in ({'action': 'read'}, {'action': 'status'}) or
            (request.get('action') == 'set' and set(request) == {'action', 'revision', 'home_msl_m'}
             and isinstance(request['revision'], str) and re.fullmatch('[a-f0-9]{64}', request['revision'])
             and elevation(request['home_msl_m']))):
            raise AccessDenied('TRACKER_HOME_INVALID')
        target = self._selector.capture()
        profile = resolve_receiver_profile(target.device_name, getattr(target, 'firmware', None))
        if not target.serial_number or profile.get('definition_id') not in ('vrx.max', 'vrx.max.wf', 'vrx.max.hf'):
            raise AccessDenied('TRACKER_HOME_PROFILE_UNSUPPORTED')
        selection_check()
        with self.enrolled(target, key_type=None, retained_stores=retained_stores) as enrollment:
            # Bind the opaque configuration revision to this receiver and its saved host key.
            scope = (self._unit_identity(target), enrollment.host_public_key, enrollment.credential.public_key,
                     target.binding.selection_epoch, target.binding.receiver_identity)
            seed = hashlib.sha256(json.dumps(scope, separators=(',', ':')).encode()).hexdigest()
            run = ('r=/usrdata/ascent/widgets/tracker; '
                   'test -x "$r/python/bin/python3.11" || { echo TRACKER_ABSENT; exit 0; }; '
                   'test "$(readlink -f "$r/python/bin/python3.11")" = "$r/python/bin/python3.11" || exit 1; '
                   'cd / && LD_LIBRARY_PATH="$r/python/lib" PYTHONHOME="$r/python" PYTHONPATH= '
                   'exec "$r/python/bin/python3.11" -P -s -S -B - ' + seed)
            if request['action'] == 'set':
                run += ' ' + request['revision'] + ' ' + repr(float(request['home_msl_m']))
            status = request['action'] == 'status'
            worker = Path(__file__).with_name('tracker_status_worker.py' if status else 'tracker_home_worker.py').read_bytes()
            enrollment.check()
            reply = self._transport._run_reviewed_widget_command(enrollment, run, 8 if status else 50, source_data=worker)
            enrollment.check()
            selection_check()
            if reply.get('rc') == 0 and reply.get('stdout', '').strip() == 'TRACKER_ABSENT':
                raise AccessDenied('TRACKER_HOME_NOT_INSTALLED')
            if reply.get('rc') != 0:
                raise AccessDenied('TRACKER_HOME_STATE_UNVERIFIED')
            try:
                if status:
                    from .tracker_status_worker import validate
                    if len(reply['stdout']) > 256 * 1024 or self._selector.capture().binding != target.binding:
                        raise AccessDenied('RECEIVER_BINDING_CHANGED')
                    return validate(json.loads(reply['stdout']))
                result = json.loads(reply['stdout'])
                if result.get('ok') is False and result.get('error') in {
                        'TRACKER_HOME_BUSY', 'TRACKER_HOME_CHANGED', 'TRACKER_HOME_CONFIG_INVALID',
                        'TRACKER_HOME_INVALID', 'TRACKER_HOME_NOT_INSTALLED', 'TRACKER_HOME_GEOID_REQUIRED',
                        'TRACKER_HOME_STATE_UNVERIFIED', 'TRACKER_HOME_ROLLBACK_UNCONFIRMED',
                        'TRACKER_HOME_PREVIOUS_RESTORED'}:
                    raise AccessDenied(result['error'])
                keys = {'ok', 'home_msl_m', 'geoid_mode', 'crsf_msl', 'running', 'revision'}
                if request['action'] == 'set':
                    keys.add('readback_verified')
                    if result.get('readback_verified') is not True or result.get('home_msl_m') != request['home_msl_m']:
                        raise ValueError()
                if (set(result) != keys or result['ok'] is not True or
                        not isinstance(result['revision'], str) or not re.fullmatch('[a-f0-9]{64}', result['revision'])
                        or result['geoid_mode'] not in ('fixed', 'egm96', 'unset')
                        or not (result['home_msl_m'] is None or elevation(result['home_msl_m']))
                        or type(result['crsf_msl']) is not bool or type(result['running']) is not bool):
                    raise ValueError()
                return result
            except (KeyError, ValueError, TypeError, AttributeError):
                raise AccessDenied('TRACKER_HOME_STATE_UNVERIFIED') from None


    def read_network_inventory(self, target, *, key_type):
        """Read NetRunner's interface inputs through the selected trust binding."""
        with self.enrolled(target, key_type=key_type) as enrollment:
            return self._transport.read_network_inventory(enrollment)

    def panel_ap_secret(self, *, reviewed_target, binding, boot_id, action, phrase):
        self._require()
        target = self._selector.capture()
        if (target.binding != binding or reviewed_target != self._widget_target_document(target)
                or not target.serial_number or target.device_name.lower() not in
                ('ascent_vrx_max_hf','ascent_vrx_max_wf') or target.firmware!='Ascent_VRX_Max_19_2_17'
                or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', boot_id)
                or not isinstance(phrase,str) or not ((action=='remember-ap' and re.fullmatch('[ -~]{8,63}',phrase))
                or (action=='forget-ap' and phrase==''))):
            raise AccessDenied('PANEL_OPTIONS_INVALID')
        command = """set -eu
test "$(cat /proc/sys/kernel/random/boot_id)" = "@BOOT@"
cd /tmp/ascent-panel-v1
test "$(pwd -P)" = /tmp/ascent-panel-v1
test ! -e host/__pycache__
sha256sum -c - >/dev/null <<'PINS'
a46d2313a6c66c7cf13d0535ddbb22fc34fbc026eba7a5e208099b81d6be064d  host/approved
6499cb7bab92c3c31c430fd2128d6e269d0a6a538406a60b803047d315210aa0  host/caddx_picker_runtime.py
33f61cf92e8ed9eea7e23b622e61476036707b1e03dc9874787915948fcc7852  host/own_ap.py
5a410178d11a2e79d14a2820dd447e47927a040e057d2e66cfe71b890758dcdc  host/panel_actions.py
275b6832dfe03e8a9318cdf567d44d092e5a1bc96b72e09356dfe0aa25dfeca3  host/panel_main.py
554a0fb648006d729631f067986e1ccc4b11ecf768edaaab81821ddf96bf54a6  host/panel_mapster.py
1d0edba3615d6981ad48dace83c655190adcf8167ce066c3bd0f703075d95615  host/panel_mode.py
f7c3214a949fbb009e494ad629f0de0b9df43f80a50807ac572d12285f640518  host/panel_observations.py
160bb31cd221998014be80426c48bcee3cc1a08ed7f70feeb3bd66212d120222  host/panel_quality.py
df0cf012e1bb42754f1929615fce41f2eb6e0858b9ce39d0614dca789061707f  host/panel_service.py
5ed1d455ec45860679327ad8c12244092bd8e7ac98cee686b5c165e6012c4bb0  host/panel_startup.py
beee775c0b1aa9454b8c3157863ada9ac3315a469c2e55a0f0ef086dc4428ce7  host/panel_station.py
304aa87a76ebb13fd22d253ac157f14980ff2cdb23e6274f3b045571405e07dc  python/bin/python3.11
4da3eb8010076d0c9ca494ca3d7a179d1697093ceb7fdc05ca701bb2a4359fff  python/lib/libexpat.so.1
ffb1ab496e6eced03ab679075f9f2c415c7728a145cc7f63d614497102d73822  python/lib/libz.so.1
3db6d7c099f9aef410e52240fc419eae5125bf8f3a75a1f00327b42ff245f735  python/lib/python3.11/lib-dynload/termios.cpython-311-aarch64-linux-gnu.so
e9f59f093cd7758729e8b1c8764bb831472c0d46c6975b9528c4772f4ed79500  python/lib/python311.zip
PINS
export LD_LIBRARY_PATH="$PWD/python/lib"
exec "$PWD/python/bin/python3.11" -IBS -c '
import sys,os
sys.path.insert(0,os.path.abspath("host"))
import panel_observations as p
try:
    data=sys.stdin.buffer.read(65)
    if data==b"C":
        p.own_password("clear")
        if os.path.lexists("/usrdata/ascent/panel-settings/own-ap.secret"):sys.exit(2)
    elif data[:1]==b"S" and 9<=len(data)<=64:
        p.own_password("save",data[1:])
        if p.own_password("show")!=data[1:]:sys.exit(2)
    else:sys.exit(2)
except Exception:
    sys.exit(2)
print("AP_CONFIRMED")
'""".replace('@BOOT@',boot_id)
        data = b'C' if action=='forget-ap' else b'S'+phrase.encode('ascii')
        with self.enrolled(target,key_type=None) as enrollment:
            enrollment.check()
            reply=self._transport._run_reviewed_widget_command(enrollment,command,16,source_data=data)
            enrollment.check()
            if (self._selector.capture().binding!=binding or reply.get('rc')!=0
                    or reply.get('stdout','').strip()!='AP_CONFIRMED'):
                raise AccessDenied('PANEL_OPTIONS_UNVERIFIED')

    def panel_options(self, *, reviewed_target, binding, boot_id, expected=None, selectors=None, direct=False, independent=False):
        """Read through the UART owner. A save requires the exact inspected revision."""
        self._require()
        target = self._selector.capture()
        if (target.binding != binding or reviewed_target != self._widget_target_document(target)
                or not target.serial_number or target.device_name.lower() not in
                ('ascent_vrx_max_hf', 'ascent_vrx_max_wf') or type(boot_id) is not str
                or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', boot_id)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        saving = expected is not None or selectors is not None
        if direct:
            command, challenge = _direct_panel_query(boot_id, expected, selectors)
            with self.enrolled(target, key_type=None) as enrollment:
                enrollment.check()
                reply = self._transport._run_reviewed_widget_command(enrollment, command, 24)
                enrollment.check()
                if self._selector.capture().binding != binding:
                    raise AccessDenied('RECEIVER_BINDING_CHANGED')
                return _direct_panel_receipt(reply, challenge)
        if saving and (type(expected) is not str or not re.fullmatch('[0-9a-f]{64}', expected)
                       or not _valid_panel_selectors(selectors)):
            raise AccessDenied('PANEL_OPTIONS_INVALID')

        station_pin = 'beee775c0b1aa9454b8c3157863ada9ac3315a469c2e55a0f0ef086dc4428ce7' if independent else _PANEL_STATION_SHA256
        prefix = """set -eu
root=/tmp/ascent-panel-v1
cd "$root/host"
export PYTHONHOME="$root/python" LD_LIBRARY_PATH="$root/python/lib"
test -S /tmp/ascent-panel/panel-reply.sock
test "$(sha256sum "$root/python/bin/python3.11" | cut -d' ' -f1)" = 304aa87a76ebb13fd22d253ac157f14980ff2cdb23e6274f3b045571405e07dc
""" if independent else _TRACKER_PAIRING_READ.split('exec "', 1)[0]

        def exchange(args=''):
            # Execute only the exact source bytes verified here. Ignore station
            # bytecode caches and do not import siblings from the receiver.
            program = (
                'import hashlib, json, sys\n'
                'source = open("panel_station.py", "rb").read(262145)\n'
                f'if hashlib.sha256(source).hexdigest() != "{station_pin}": sys.exit(2)\n'
                'station = {"__name__": "panel_station"}\n'
                'exec(compile(source, "panel_station.py", "exec"), station)\n'
                f'print(json.dumps(station["panel_options"]({args})))')
            command = ('test "$(cat /proc/sys/kernel/random/boot_id)" = "' + boot_id + '" || exit 2\n'
                       + prefix
                       + 'exec "$root/python/bin/python3.11" -PBsS -c ' + shlex.quote(program))
            self._require()
            enrollment.check()
            reply = self._transport._run_reviewed_widget_command(enrollment, command, 16)
            enrollment.check()
            return _panel_receipt(reply)

        with self.enrolled(target, key_type=None) as enrollment:
            current = exchange()
            if not saving:
                return current
            if current['revision'] != expected or not current['writable']:
                raise AccessDenied('PANEL_OPTIONS_READ_ONLY_OR_CHANGED')
            # The pinned bridge compares the full revision, checks the panel
            # generation and reads it back. Never retry an ambiguous mutation.
            saved = exchange(json.dumps(expected) + ', ' + json.dumps(selectors))
            wanted = dict(current, revision=saved['revision'], buttons=selectors[:5], fields=selectors[5:],
                          generation=current['generation'] + 1, writable=current['generation'] + 1 < 0xffffffff)
            if saved['revision'] == expected or saved != wanted or exchange() != saved:
                raise AccessDenied('PANEL_OPTIONS_UNVERIFIED')
            return saved

    def stage_panel_fields(self, *, reviewed_target, binding, boot_id, fields):
        """Save a persistent layout with the existing UART owner, without flashing."""
        self._require()
        target = self._selector.capture()
        if (target.binding != binding or reviewed_target != self._widget_target_document(target)
                or not target.serial_number or target.device_name.lower() not in
                ('ascent_vrx_max_hf', 'ascent_vrx_max_wf')):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        allowed = ("none", "tracker.link", "tracker.sources", "tracker.forwarding",
                "receiver.mode", "receiver.mcs", "tracker.msl", "receiver.frequency", "receiver.power", "picker.name")
        if (not isinstance(fields, list) or len(fields) != 4 or any(f not in allowed for f in fields)
                or not isinstance(boot_id, str)
                or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', boot_id)):
            raise AccessDenied('PANEL_FIELDS_INVALID')
        # Pass only validated identifiers and recheck the boot on the receiver.
        command = _TRACKER_PAIRING_READ.replace(
            'panel_station.read_pairing()', 'panel_station.save_field_layout(' + json.dumps(fields) + ')')
        command = 'test "$(cat /proc/sys/kernel/random/boot_id)" = "' + boot_id + '" || exit 2\n' + command
        with self.enrolled(target, key_type=None) as enrollment:
            enrollment.check()
            reply = self._transport._run_reviewed_widget_command(enrollment, command, 7)
            enrollment.check()
        raw = reply.get('stdout')
        if reply.get('rc') != 0 or not isinstance(raw, str) or len(raw) > 256:
            raise AccessDenied('PANEL_FIELDS_UNVERIFIED')
        try:
            result = json.loads(raw)
        except ValueError:
            raise AccessDenied('PANEL_FIELDS_UNVERIFIED')
        if (not isinstance(result, dict) or result.get('persistent') is not True
                or result.get('fields') != fields):
            raise AccessDenied('PANEL_FIELDS_UNVERIFIED')

    def tracker_panel_control(self, *, reviewed_target, boot_id, action):
        self._require()
        target = self._selector.capture()
        if (reviewed_target != self._widget_target_document(target) or not target.serial_number or
                target.device_name.lower() not in ('ascent_vrx_max_hf','ascent_vrx_max_wf')):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if (action not in ('pause','resume') or not isinstance(boot_id,str) or
                not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', boot_id)):
            raise AccessDenied('TRACKER_REQUEST_INVALID')
        with self.enrolled(target, key_type=None) as enrollment:
            enrollment.check()
            reply = self._transport._run_reviewed_widget_command(enrollment,
                _TRACKER_PANEL_COMMAND + action + ' ' + boot_id, 65, source_data=_TRACKER_PANEL_PROGRAM)
            enrollment.check()
        result = reply.get('stdout','').strip()
        if result == 'ACTIVE':
            raise AccessDenied('TRACKER_SOURCES_ACTIVE')
        if result == 'ROLLED_BACK':
            raise AccessDenied('TRACKER_ROLLED_BACK')
        if reply.get('rc') != 0 or result != ('PAUSED' if action == 'pause' else 'RESUMED'):
            raise AccessDenied('TRACKER_CONTROL_UNVERIFIED')
        return {'ok': True, 'startup': action == 'resume'}

    def tracker_boot_inventory(self, *, reviewed_target):
        self._require()
        target = self._selector.capture()
        if reviewed_target != self._widget_target_document(target):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if target.device_name.lower() not in ('ascent_vrx_max_hf', 'ascent_vrx_max_wf'):
            return None
        with self.enrolled(target, key_type=None) as enrollment:
            reply = self._transport._run_reviewed_widget_command(enrollment, _TRACKER_BOOT_INVENTORY, 5)
            enrollment.check()
        if reply.get('rc') != 0:
            return None
        return {'absent': {'installed': False, 'startup': False},
                'installed': {'installed': True, 'startup': False},
                'paused': {'installed': True, 'startup': False, 'paused': True},
                'startup': {'installed': True, 'startup': True}}.get(str(reply.get('stdout')).rstrip('\r\n'))

    def tracker_pairing_inventory(self, *, reviewed_target):
        self._require()
        target = self._selector.capture()
        if reviewed_target != self._widget_target_document(target):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if target.device_name.lower() not in ('ascent_vrx_max_hf', 'ascent_vrx_max_wf'):
            return None
        with self.enrolled(target, key_type=None) as enrollment:
            reply = self._transport._run_reviewed_widget_command(enrollment, _TRACKER_PAIRING_READ, 7)
            enrollment.check()
        output = reply.get('stdout')
        if reply.get('rc') != 0 or not isinstance(output, str) or len(output) > 512:
            return None
        try:
            result = json.loads(output)
        except ValueError:
            return None
        if isinstance(result, dict) and set(result) == {'status_only'}:
            status = result['status_only']
            if (not isinstance(status, dict) or set(status) != {'local', 'ready', 'linked', 'forwarding', 'sources'}
                    or any(type(status[k]) is not bool for k in ('ready', 'linked', 'forwarding'))
                    or type(status['sources']) is not int or not 0 <= status['sources'] <= 255
                    or (not status['ready'] and (status['local'] is not None or status['linked']))):
                return None
            mac = status['local']
            if mac is not None and (not isinstance(mac, str) or
                    not re.fullmatch(r'[0-9A-F][02468ACE](?::[0-9A-F]{2}){5}', mac) or mac == ':'.join(['00'] * 6)):
                return None
            return {**status, 'status_only': True}
        if not isinstance(result, dict) or set(result) != {'local', 'effective', 'saved', 'saved_state', 'linked'}:
            return None
        for key in ('local', 'effective', 'saved'):
            mac = result[key]
            if mac is not None and (not isinstance(mac, str) or
                                    not re.fullmatch(r'[0-9A-F][02468ACE](?::[0-9A-F]{2}){5}', mac) or
                                    mac == ':'.join(['00'] * 6)):
                return None
        if (result['saved_state'] not in ('absent', 'valid', 'unavailable') or
                (result['saved_state'] == 'valid') != (result['saved'] is not None) or
                type(result['linked']) is not bool or (result['linked'] and not result['effective'])):
            return None
        return result

    def panel_recovery_inventory(self, *, reviewed_target):
        """Read the panel's boot scan through the existing UART owner."""
        self._require()
        target = self._selector.capture()
        if reviewed_target != self._widget_target_document(target):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if target.device_name.lower() not in ('ascent_vrx_max_hf', 'ascent_vrx_max_wf'):
            return None
        with self.enrolled(target, key_type=None) as enrollment:
            reply = self._transport._run_reviewed_widget_command(enrollment, _PANEL_RECOVERY_READ, 5)
            enrollment.check()
        output = reply.get('stdout')
        if reply.get('rc') != 0 or not isinstance(output, str) or len(output) > 128:
            return None
        try:
            result = json.loads(output)
        except ValueError:
            return None
        if (not isinstance(result, dict) or set(result) != {'mode', 'stock'} or
                result['mode'] not in ('default', 'tracker') or result['stock'] not in (None, '1.18.4', '1.18.5')):
            return None
        return result

    def restore_factory_panel(self, *, reviewed_target, boot_id):
        return self._factory_session(reviewed_target, boot_id, probe_only=False)

    def probe_factory_panel(self, *, reviewed_target, boot_id):
        return self._factory_session(reviewed_target, boot_id, probe_only=True)

    def _factory_session(self, reviewed_target, boot_id, *, probe_only):
        self._require()
        target = self._selector.capture()
        if (reviewed_target != self._widget_target_document(target) or not target.serial_number or
                target.device_name.lower() not in ('ascent_vrx_max_hf', 'ascent_vrx_max_wf')):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        command = _factory_transition_command(boot_id, probe_only=probe_only)
        with self.enrolled(target, key_type=None) as enrollment:
            enrollment.check()
            reply = self._transport._run_reviewed_widget_command(enrollment, command, 25)
            enrollment.check()
        output = reply.get('stdout') or ''
        if probe_only:
            # RELEASE_UNKNOWN covers termios, cleanup and display handback.
            # An answer without a verified release must never authorize transfer.
            if reply.get('rc') == 0 and re.fullmatch(r'VERSION [45]\nRELEASE_UNKNOWN\n?', output):
                raise AccessDenied('PANEL_UART_RELEASE_UNVERIFIED')
            version = re.fullmatch(r'VERSION ([45])\nRELEASED\n?', output)
            if reply.get('rc') == 0 and version:
                return {'ok': True, 'factory_version': '1.18.' + version[1]}
            raise AccessDenied('PANEL_FACTORY_UNVERIFIED')
        matched = re.fullmatch(r'REQUESTED ([45])\nVERSION \1\nRELEASED\n?', output)
        if reply.get('rc') == 0 and matched:
            return {'ok': True, 'factory_version': '1.18.' + matched[1]}
        if output == 'NO_MATCH\nRELEASED\n':
            raise AccessDenied('PANEL_FACTORY_NOT_FOUND')
        raise AccessDenied('PANEL_FACTORY_UNVERIFIED')

    def push_panel(self, *, reviewed_target, boot_id, mode, patch, image, reserve, selection_epoch=None):
        """Stage through selected USB enrollment, then launch once, independent of SSH lifetime."""
        from tempfile import TemporaryFile
        self._require()
        target = self._selector.capture()
        if (reviewed_target != self._widget_target_document(target) or not target.serial_number
                or not target.hardware or target.firmware != 'Ascent_VRX_Max_19_2_17'
                or target.device_name.lower() not in ('ascent_vrx_max_hf', 'ascent_vrx_max_wf')):
            raise AccessDenied('PANEL_TARGET_UNVERIFIED')
        digest = hashlib.sha256(image).hexdigest()
        app_digest = None
        if mode in ('C01', 'C02'):
            if type(selection_epoch) is not int or target.binding.selection_epoch != selection_epoch:
                raise AccessDenied('RECEIVER_BINDING_CHANGED')
            app_digest = bytes(image[-32:])
            if len(image) < 80 or hashlib.sha256(image[:-32]).digest() != app_digest:
                raise AccessDenied('PANEL_TRANSFER_INVALID')
        job = _panel_transfer_job(boot_id, mode, patch, digest, app_digest=app_digest).encode()
        tx = secrets.token_hex(16)
        path = '/tmp/ac-nightwitch-' + tx
        with self.enrolled(target, key_type=None) as enrollment:
            def run(command, source=None):
                enrollment.check()
                reply = self._transport._run_reviewed_widget_command(enrollment, command, 12, source_data=source)
                enrollment.check()
                if reply.get('rc') != 0:
                    raise AccessDenied('PANEL_TRANSFER_UNVERIFIED')
                return reply['stdout'].strip()
            run(f'set -eu; umask 077; command -v nohup; mkdir {path}; cd {path}; cat > job.sh', job)
            reserved = False
            try:
                command = (f'set -eu; umask 077; cd {path}; set -C; cat > esp_fw_1_19_0.bin; '
                           'sha256sum esp_fw_1_19_0.bin')
                enrollment.check()
                with self._transport._authenticated_args(
                        target, enrollment.host_public_key, enrollment.credential, enrollment.check,
                        stdin=True, channel_timeout=45) as (args, env), TemporaryFile() as source:
                    source.write(image)
                    source.seek(0)
                    code, output = self._transport._capture([*args, command], env, source=source, timeout=40)
                enrollment.check()
                if code or output.strip() != (digest + '  esp_fw_1_19_0.bin').encode():
                    raise AccessDenied('PANEL_UPLOAD_UNVERIFIED')
                reserve(tx)
                reserved = True
                run(f'set -eu; cd {path}; test "$(sha256sum job.sh | cut -d\' \' -f1)" = {hashlib.sha256(job).hexdigest()}; '
                    'nohup sh ./job.sh </dev/null >job.log 2>&1 &')
            finally:
                if not reserved:
                    run(f'cd {path} && rm -f esp_fw_1_19_0.bin job.sh && rmdir {path}')
        return tx

    def panel_transfer_status(self, *, reviewed_target, transaction, patch):
        self._require()
        if not re.fullmatch('[a-f0-9]{32}', transaction) or patch not in ('4', '5'):
            raise AccessDenied('PANEL_TRANSFER_INVALID')
        target = self._selector.capture()
        if reviewed_target != self._widget_target_document(target):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        with self.enrolled(target, key_type=None) as enrollment:
            reply = self._transport._run_reviewed_widget_command(enrollment,
                f"""set -eu
cd /tmp/ac-nightwitch-{transaction}
if ! test -f result; then echo pending; exit 0; fi
test ! -L result && test "$(wc -c < result)" -le 80 || exit 2
cat result
if test -f updater.log && test ! -L updater.log && grep -qx 'RC 255' result &&
   test ! -e esp_fw_1_19_0.bin && test ! -L esp_fw_1_19_0.bin &&
   test ! -e /tmp/esp/lock && test ! -L /tmp/esp/lock &&
   ! pidof esp_upgrade >/dev/null 2>&1; then
    sha256sum updater.log
fi""", 8)
            enrollment.check()
        if reply.get('rc') != 0:
            raise AccessDenied('PANEL_TRANSFER_UNVERIFIED')
        # The pinned updater rejected the wildcard in 0.51.36 before opening the image.
        # Only the exact complete log and released attempt identify that failure.
        if reply['stdout'] == (f'VERSION {patch}\nRELEASED\nATTEMPTED\nRC 255\n'
                '9faba035c891ddad1c137c0123e010dfb1ca301028c8ea447bbc5bd7be09f0cd  updater.log\n'):
            return 'filename_rejected'
        report = reply['stdout'].strip()
        if report == 'pending':
            return 'pending'
        if report == f'VERSION {patch}\nACCEPTED\nVERIFIED\nRELEASED\nATTEMPTED\nRC 0':
            return 'verified'
        if re.fullmatch(r'(?:VERSION [45]\n)?(?:RELEASED\n)?REFUSED\nRC [1-9][0-9]*', report):
            return 'refused'
        return 'unverified'

    def panel_updater_inventory(self, *, reviewed_target):
        self._require()
        target = self._selector.capture()
        if reviewed_target != self._widget_target_document(target):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if target.device_name.lower() not in ('ascent_vrx_max_hf', 'ascent_vrx_max_wf'):
            return None
        with self.enrolled(target, key_type=None) as enrollment:
            reply = self._transport._run_reviewed_widget_command(enrollment, _PANEL_UPDATER_INVENTORY, 5)
            enrollment.check()
        if reply.get('rc') != 0:
            return None
        value = str(reply.get('stdout')).rstrip('\r\n')
        if value in ('independent', 'busy', 'staged', 'tracker', 'tracker_legacy'):
            return {'state': value}
        if re.fullmatch(r'present [0-9a-f]{64}', value):
            return {'state': 'present', 'wrapper_sha256': value.split()[1]}
        return None

    def prepare_widget_dependencies(self, generation, identity):
        from .receiver_profiles import widget_dependency_plan
        from .service_dependencies import MAX_UART2, fresh_install, mirror_payload, storage_checks

        self._require()
        target = self._selector.capture()
        if (not target.serial_number or target.binding.selection_epoch != generation
                or target.serial_number != identity.get('device_id')
                or target.hardware != identity.get('hardware')
                or target.device_name != identity.get('device_name')
                or target.firmware != identity.get('firmware')):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        plan = widget_dependency_plan(target.device_name, target.hardware, target.firmware)
        if not plan:
            return {'status': 'unqualified'}
        if plan['definition_id'] == 'vrx.classic':
            with self.enrolled(target, key_type=None) as enrollment:
                handoff = self._read_netrunner_classic_handoff(enrollment)
                return {**plan, 'status': 'observed', 'storage': storage_checks(handoff)}
        if plan['pack'] != 'max-uart2-v1':
            return {**plan, 'status': 'no_reviewed_pack'}
        with self.enrolled(target, key_type=None) as enrollment:
            enrollment.check()
            reply, session = self._read_widget_session(enrollment, target, MAX_UART2, 20)
            enrollment.check()
            boot = session['boot_id']
            if boot and reply.get('rc') == 0 and reply.get('stdout', '').startswith('PACK_INPUT_REQUIRED '):
                expected = plan.get('vendor_init_sha256')
                if not expected or reply['stdout'].strip() != 'PACK_INPUT_REQUIRED ' + expected:
                    return {**plan, 'status': 'unqualified_startup'}
                try:
                    data = mirror_payload()
                except (OSError, ValueError):
                    return {**plan, 'status': 'input_required'}
                enrollment.check()
                reply, session = self._read_widget_session(
                    enrollment, target, fresh_install(boot, expected), 30, source_data=data)
                enrollment.check()
                if session.get('boot_id') != boot:
                    return {**plan, 'status': 'unconfirmed'}
            outcomes = {'PACK_VERIFIED': 'verified', 'PACK_ADOPTED': 'adopted',
                        'PACK_RESTART_REQUIRED': 'restart_required'}
            status = 'unconfirmed'
            if session['boot_id'] and reply.get('rc') == 0:
                status = outcomes.get(reply.get('stdout', '').strip(), status)
            return {**plan, 'status': status}

    def apply_picker_layout(self, *, reviewed_target, expected_boot_id, geometry):
        """Send Picker geometry only; an acknowledgement is not visual readback."""
        from .mapster_status import _bridge_request

        if (not isinstance(expected_boot_id, str)
                or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', expected_boot_id)
                or not isinstance(geometry, dict) or set(geometry) != {'x', 'y', 'w', 'h'}
                or any(type(geometry[k]) is not int for k in geometry)
                or not 160 <= geometry['w'] <= 1920 or not 90 <= geometry['h'] <= 400):
            raise AccessDenied('LAYOUT_REQUEST_INVALID')
        binding = self.capture_mapster_view()
        if binding[1] != reviewed_target:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        target = self._selector.capture()
        if binding != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        family = self._layout_family(target)
        if family == 'classic':
            # Use the boot-bound native owner proof, outside the second enrollment lease.
            inventory = self.picker_classic_runtime(reviewed_target=binding, expected_boot_id=expected_boot_id)
            if not inventory or inventory.get('state') != 'Loaded' or inventory.get('version') != '1.2.0':
                raise AccessDenied('PICKER_RUNTIME_UNAVAILABLE')
        with self.enrolled(target, key_type=None) as enrollment:
            def boot_check():
                reply, session = self._read_widget_session(enrollment, target, ':', 5)
                if reply.get('rc') != 0 or session.get('boot_id') != expected_boot_id:
                    raise AccessDenied('WIDGET_BOOT_CHANGED')
            boot_check()
            if family == 'max':
                inventory = self._picker_max_inventory(enrollment)
                if not isinstance(inventory, dict) or inventory.get('state') != 'Loaded':
                    raise AccessDenied('PICKER_RUNTIME_UNAVAILABLE')
            caps = _bridge_request(target, enrollment.check, {'cmd': 'get_capabilities'}, timeout=4)
            if caps.get('version') != '0.2.0' or caps.get('supports_custom_widgets') is not True:
                raise AccessDenied('LAYOUT_RUNTIME_UNQUALIFIED')
            targets = caps.get('widget_geometry_targets')
            if (caps.get('supports_widget_position') is not True
                    or caps.get('supports_widget_resize') is not True
                    or not isinstance(targets, list) or 'picker' not in targets):
                raise AccessDenied('PICKER_GEOMETRY_UNAVAILABLE')
            boot_check()
            replies = {}
            try:
                reply = _bridge_request(target, enrollment.check,
                    {'cmd': 'set_widget_geometry', 'widget_id': 'picker',
                     'x': geometry['x'], 'y': geometry['y'],
                     'width': geometry['w'], 'height': geometry['h']}, timeout=4)
                if reply.get('widget_id') != 'picker':
                    raise AccessDenied('LAYOUT_ACK_INVALID')
                replies['geometry'] = reply
                enrollment.check()
                boot_check()
            except (AccessDenied, OSError, TimeoutError, TimeoutExpired) as exc:
                return {'acknowledged': replies, 'failed_action': 'geometry' if not replies else 'session',
                        'error': str(exc) if isinstance(exc, AccessDenied) else 'LAYOUT_TRANSPORT_FAILED',
                        'effects': 'unknown'}
        return {'acknowledged': replies}

    def picker_max_inventory(self, *, reviewed_target):
        self._require()
        target = self._selector.capture()
        if reviewed_target != self._widget_target_document(target):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if reported_receiver_family(target.device_name, ignore_case=True) != 'max':
            return None
        with self.enrolled(target, key_type=None) as enrollment:
            return self._picker_max_inventory(enrollment)

    def _picker_max_inventory(self, enrollment):
        reply = self._transport._run_reviewed_widget_command(enrollment, _PICKER_MAX_INVENTORY, 8)
        enrollment.check()
        output = reply.get('stdout')
        if reply.get('rc') != 0 or not isinstance(output, str) or len(output) > 4096:
            return None
        lines = output.splitlines()
        if (len(lines) != len(_PICKER_MAX_FILES) + 5 or lines[-1] != 'PICKER_INVENTORY_COMPLETE'
                or lines[-4] not in ('running yes', 'running no')
                or lines[-3] not in ('mapped no', 'mapped yes', 'mapped overlay', 'mapped uart')
                or lines[-2] not in ('startup yes', 'startup no')):
            return None
        files = {}
        for expected, receipt in zip(_PICKER_MAX_FILES, lines):
            name, _, value = receipt.partition(' ')
            if name != expected or not re.fullmatch('absent|[0-9a-f]{64}', value):
                return None
            files[name] = value
        from .picker_unload import releases
        paired = next((r for r in releases().values() if lines[-5] == 'release ' + r.digest), None)
        if not paired and lines[-5] != 'release absent':
            return {'state': 'Unknown'}
        # A deployed receiver is identified against its OWN release's payload digests
        # (the receipt names the release), so a signed payload update reads as Loaded
        # rather than Unknown. With no receipt, the bundled baseline is expected.
        if not paired and files != _PICKER_MAX_FILES and lines[-2] == 'startup yes':
            matches = [r for r in releases().values() if files == dict(r.files)]
            if len(matches) == 1 and lines[-4] == 'running yes':
                # A verified upload may have stopped before writing its receipt.
                # Never offer this as a running release until the receipt is committed.
                return {'state': 'Interrupted', 'receipt_version': matches[0].version,
                        'pending_install': True}
        expected_files = dict(paired.files) if paired else _PICKER_MAX_FILES
        if files != expected_files:
            absent = (all(value == 'absent' for value in files.values())
                      and lines[-4:-1] == ['running no', 'mapped no', 'startup no'])
            if absent and paired:
                # Recover only the exact interrupted release, even after a new import.
                if paired != PICKER_RELEASE:
                    return {'state': 'Interrupted', 'receipt_version': paired.version}
                return {'state': 'Interrupted'}
            return {'state': 'Absent' if absent else 'Unknown'}
        # Stock processes can keep the Picker libraries mapped after its runtime exits.
        installed = {'version': (paired.component_version if paired else PICKER_RELEASE.component_version),
                     'libraries_mapped': lines[-3] != 'mapped no'}
        if lines[-3] in ('mapped overlay', 'mapped uart'):
            installed['mapped_component'] = lines[-3].split()[1]
        if paired:
            if lines[-2] != 'startup yes':
                return {'state': 'Unknown'}
            installed.update(version=paired.version, component_version=paired.component_version)
        if lines[-4] != 'running yes':
            return {**installed, 'state': 'Runtime unavailable'}

        current = self._transport._run_reviewed_widget_command(enrollment, _PICKER_RUNTIME_STATUS, 5)
        enrollment.check()

        raw = current.get('stdout')
        state = 'Runtime unavailable'
        if current.get('rc') == 0 and isinstance(raw, str) and 0 < len(raw) <= 4096:
            words = raw.rstrip('\n').split()
            pairs = [word.split('=', 1) for word in words[1:]]
            if (raw.endswith('\n') and len(raw.splitlines()) == 1 and words[:1] == ['STATUS']
                    and all(len(pair) == 2 for pair in pairs)
                    and len({pair[0] for pair in pairs}) == len(pairs)):
                fields = dict(pairs)
                expected = {'result': 'status', 'lifecycle': '1', 'loaded': '1', 'faulted': '0'}
                if all(fields.get(name) == value for name, value in expected.items()):
                    state = 'Loaded'
        return {**installed, 'state': state}

    def apply_picker_max_action(self, *, reviewed_target, library, action, expected_boot_id, release_id):
        from .picker_unload import (max_bundle_name, provider_names, releases, version_key, picker_max_load_assets,
                                    picker_max_program, verify_picker_pair)
        from .reviewed_receiver_program import read_receiver_provider, run_receiver_program
        from .widget_catalog_io import open_folder
        from .widget_sdk import MAX_ARCHIVE_BYTES

        self._require()
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if (not target.serial_number or
                reported_receiver_family(target.device_name, ignore_case=True) != 'max'):
            raise AccessDenied('PICKER_RECEIVER_UNSUPPORTED')

        if not isinstance(expected_boot_id, str) or not re.fullmatch(
                r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', expected_boot_id):
            raise AccessDenied('WIDGET_BOOT_CHANGED')
        known = releases()
        legacy = PICKER_RELEASE.component_version
        requested = release_id.removeprefix('picker-max-') if isinstance(release_id, str) else ''
        if (action not in ('install', 'unload', 'update', 'recover', 'rollback')
                or release_id != 'picker-max-' + requested
                or (requested not in known and not (requested == legacy and action == 'unload'))):
            raise AccessDenied('PICKER_ACTION_INVALID')
        selected = known.get(requested, PICKER_RELEASE)
        loading = action in ('install', 'update', 'rollback')
        bundle = None
        try:
            with open_folder(library) as folder:
                archive = read_receiver_provider(folder, provider_names(selected.version))
                bundle_name = max_bundle_name(selected.version)
                try:
                    bundle = folder.read(bundle_name, folder.stat(bundle_name), MAX_ARCHIVE_BYTES)
                except OSError:
                    raise AccessDenied('PICKER_PAYLOAD_REQUIRED') from None
                verify_picker_pair(folder, archive, bundle)
                if len(known) > 1 and hashlib.sha256(archive).hexdigest() != selected.provider_sha256:
                    raise AccessDenied('PICKER_REVIEWED_PACKAGE_REQUIRED')
        except OSError:
            raise AccessDenied('PICKER_REVIEWED_PACKAGE_REQUIRED') from None

        program = picker_max_program(archive, loading=loading)
        assets = picker_max_load_assets(bundle) if loading else {}

        from .picker_unload import RELEASE_LOCK, acquire_lock, lock_commands, provider_claim, reconcile_claim
        token = secrets.token_hex(16)
        reuse_claim = False
        guard = release = owner = None
        absence_confirmed = worker_released = False
        boot_guard = f'test "$(cat /proc/sys/kernel/random/boot_id)" = {expected_boot_id} || exit 9\n'
        with self.enrolled(target, key_type=None) as enrollment:
            def run(command, timeout):
                enrollment.check()
                reply = self._transport._run_reviewed_widget_command(enrollment, command, timeout)
                enrollment.check()
                return reply

            def unlock():
                nonlocal guard, release, owner
                if release is None:
                    return
                reply = run(release, 12)
                if reply.get('rc') != 0 or reply.get('stdout', '').strip() != 'PICKER_RELEASED':
                    raise AccessDenied('PICKER_LOCK_RELEASE_UNCONFIRMED')
                guard = release = owner = None

            def execute(command, timeout):
                nonlocal guard, release, owner, absence_confirmed, worker_released, reuse_claim
                if worker_released:
                    raise AccessDenied('PICKER_LOCK_UNCONFIRMED')
                # The provider command and timeout have already passed the
                # fingerprint gate. AC owns lock lifetime across worker exits.
                if command == provider_claim(loading) and timeout == 12:
                    marker = 'PICKER_INSTALL_LOCKED' if loading else 'PICKER_UNLOAD_LOCKED'
                    if guard is not None:
                        if not reuse_claim:
                            raise AccessDenied('PICKER_LOCK_UNCONFIRMED')
                        reuse_claim = False
                        checked = run(guard + 'echo ' + marker, 12)
                        if checked.get('rc') != 0 or checked.get('stdout', '').strip() != marker:
                            raise AccessDenied('PICKER_LOCK_UNCONFIRMED')
                        return {'exit': 0, 'stdout': marker}
                    reply = run(boot_guard + acquire_lock(token, loading), 12)
                    # SSH can disconnect before or after exclusive creation.
                    # Only reconcile this token before the worker receives its
                    # first grant. Never replay a payload or lifecycle command.
                    if reply.get('rc') == 255 and reply.get('stdout') == '':
                        reply = run(boot_guard + reconcile_claim(token, loading), 12)
                    if reply.get('rc') == 9:
                        raise AccessDenied('WIDGET_BOOT_CHANGED')
                    if reply.get('rc') == 6:
                        raise AccessDenied('LEGACY_MAX_LAYOUT_UNVERIFIED')
                    if reply.get('rc') == 8:
                        raise AccessDenied('PICKER_RECEIVER_LOCK_HELD')
                    if reply.get('rc') != 0:
                        raise AccessDenied('PICKER_LOCK_UNCONFIRMED')
                    owner = reply.get('stdout', '').strip()
                    guard, release = lock_commands(owner, token)
                    if owner.split('_')[1] != expected_boot_id:
                        raise AccessDenied('WIDGET_BOOT_CHANGED')
                    if action == 'unload':
                        before = self._picker_max_inventory(enrollment) or {}
                        if (before.get('state') not in ('Loaded', 'Runtime unavailable')
                                or before.get('libraries_mapped') is not False
                                or release_id != 'picker-max-' + before.get('version', '')):
                            raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED')
                    return {'exit': 0, 'stdout': marker}
                if command == RELEASE_LOCK:
                    # AC holds the same lease through verification and receipt readback.
                    if guard is None:
                        raise AccessDenied('PICKER_LOCK_UNCONFIRMED')
                    worker_released = True
                    return {'exit': 0, 'stdout': ''}
                if '.install-lock' in command and ('mkdir ' in command or 'rmdir ' in command):
                    raise AccessDenied('PICKER_LOCK_UNCONFIRMED')
                if loading and guard and not absence_confirmed:
                    observed = run(_PICKER_MAX_INVENTORY, 8)
                    expected = [*(f'{name} absent' for name in _PICKER_MAX_FILES),
                                'release absent', 'running no', 'mapped no', 'startup no', 'PICKER_INVENTORY_COMPLETE']
                    output = observed.get('stdout')
                    absence_confirmed = (observed.get('rc') == 0 and isinstance(output, str)
                                         and len(output) <= 4096 and output.splitlines() == expected)
                    if not absence_confirmed:
                        # The worker will reject the process probe and release its own lock.
                        return {'exit': 1, 'stdout': ''}
                return run((guard or '') + command, timeout)

            def upload(filename):
                if worker_released or not guard or not absence_confirmed or filename not in assets:
                    raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED')
                enrollment.check()
                options = {} if selected == PICKER_RELEASE else {'release_version': selected.version}
                result = self._transport._upload_reviewed_picker_asset(
                    enrollment, filename, assets[filename], owner=owner, token=token, **options)
                enrollment.check()
                return result

            def apply_worker(provider, adapter, install):
                nonlocal loading, absence_confirmed, worker_released, reuse_claim
                loading = install
                absence_confirmed = worker_released = False
                reuse_claim = guard is not None
                options = {'payload': bundle, 'upload': upload} if install else {}
                outcome = run_receiver_program(provider, adapter, execute, **options)
                if (reuse_claim or not worker_released or outcome.get('ok') is not True or
                        outcome.get('effects') != ('LOADED' if install else 'REMOVED')):
                    raise AccessDenied(error)

            def replace_payload(previous):
                # Hold one lease across removal, verified absence and upload. Both
                # packages must be recoverable before stopping the current worker.
                try:
                    with open_folder(library) as folder:
                        old = read_receiver_provider(folder, provider_names(previous.version))
                        name = max_bundle_name(previous.version)
                        retained = folder.read(name, folder.stat(name), MAX_ARCHIVE_BYTES)
                        verify_picker_pair(folder, old, retained)
                        if (hashlib.sha256(old).hexdigest() != previous.provider_sha256
                                or hashlib.sha256(retained).hexdigest() != previous.bundle_sha256
                                or not picker_max_load_assets(retained)):
                            raise AccessDenied(error)
                except OSError:
                    raise AccessDenied('PICKER_REVIEWED_PACKAGE_REQUIRED') from None
                apply_worker(old, picker_max_program(old, loading=False), False)
                stopped = self._picker_max_inventory(enrollment) or {}
                if (stopped.get('state') != 'Interrupted' or stopped.get('pending_install')
                        or stopped.get('receipt_version', PICKER_RELEASE.version) != previous.version):
                    raise AccessDenied(error)
                result = run(guard + previous.remove(PICKER_MAX_ROOT), 20)
                if result.get('rc') != 0 or result.get('stdout', '').strip() != 'RELEASE_REMOVED':
                    raise AccessDenied(error)
                apply_worker(archive, program, True)
                return self._picker_max_inventory(enrollment) or {}

            removing = action in ('unload', 'recover')
            error = 'PICKER_REMOVAL_UNCONFIRMED' if removing else 'PICKER_LOAD_UNCONFIRMED'
            try:
                if action in ('update', 'recover', 'rollback'):
                    execute(provider_claim(loading), 12)
                else:
                    apply_worker(archive, program, loading)
                observed = self._picker_max_inventory(enrollment) or {}
                if action == 'recover' and observed.get('pending_install'):
                    removing = False
                    error = 'PICKER_LOAD_UNCONFIRMED'
                if removing:
                    expected_state = 'Absent' if requested == legacy else 'Interrupted'
                    if (observed.get('state') != expected_state
                            or (expected_state == 'Interrupted' and
                                observed.get('receipt_version', PICKER_RELEASE.version) != requested)):
                        raise AccessDenied(error)
                    command = selected.remove(PICKER_MAX_ROOT)
                    marker_expected = 'RELEASE_REMOVED'
                else:
                    installed = observed.get('version')
                    prior = known.get(installed)
                    if action in ('update', 'rollback'):
                        if (observed.get('state') != 'Loaded' or (installed != legacy and prior is None)
                                or (action == 'update' and version_key(installed) >= version_key(requested))
                                or (action == 'rollback' and (not prior or version_key(installed) <= version_key(requested)))):
                            raise AccessDenied(error)
                        if (prior or PICKER_RELEASE).files != selected.files:
                            if not prior or observed.get('libraries_mapped') is not False:
                                raise AccessDenied(error)
                            observed = replace_payload(prior)
                            prior = None
                    if not prior:
                        if selected.files == PICKER_RELEASE.files:
                            if observed.get('state') != 'Loaded' or observed.get('version') != legacy:
                                raise AccessDenied(error)
                        elif (not observed.get('pending_install')
                              or observed.get('receipt_version') != selected.version):
                            raise AccessDenied(error)
                    elif action == 'install':
                        raise AccessDenied(error)
                    command = ('set -e\ntest ! -L /etc/init.d/S99zascentpicker\n'
                               'test -x /etc/init.d/S99zascentpicker\n'
                               f'cmp -s /etc/init.d/S99zascentpicker {PICKER_MAX_ROOT}/picker-start.sh\n'
                               + selected.commit(PICKER_MAX_ROOT, previous=prior.digest if prior else 'absent'))
                    marker_expected = 'RELEASE_COMMITTED'
                result = run(guard + command, 20)
                if result.get('rc') != 0 or result.get('stdout', '').strip() != marker_expected:
                    raise AccessDenied(error)
                final = self._picker_max_inventory(enrollment) or {}
                expected = {'state': 'Absent'} if removing else {'version': selected.version, 'state': 'Loaded'}
                if any(final.get(k) != v for k, v in expected.items()):
                    raise AccessDenied(error)
                reply = run(guard + 'echo PICKER_VERIFIED', 8)
                if reply.get('rc') != 0 or reply.get('stdout', '').strip() != 'PICKER_VERIFIED':
                    raise AccessDenied(error)
            finally:
                unlock()

    def picker_view_binding(self):
        self._require()
        target = self._selector.capture()
        if not target.serial_number or reported_receiver_family(target.device_name, ignore_case=True) not in ('classic', 'max'):
            raise AccessDenied('PICKER_PROFILE_UNSUPPORTED')
        return target.binding, self._widget_target_document(target)

    def _classic_picker_step(self, reviewed_target, boot_id, kit, action):
        self._require()
        target = self._selector.capture()
        if (target.binding, self._widget_target_document(target)) != reviewed_target:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        from .receiver_profiles import widget_dependency_plan
        plan = widget_dependency_plan(target.device_name, target.hardware, target.firmware)
        if (not plan or plan['definition_id'] != 'vrx.classic' or not target.serial_number):
            raise AccessDenied('PICKER_PROFILE_UNSUPPORTED')
        with self.enrolled(target, key_type=None) as enrollment:
            enrollment.check()
            try:
                reply = self._transport._classic_picker_step(enrollment, kit, action, boot_id)
            except AccessDenied as error:
                # Sanitized: the step name and the receiver error code only. No
                # serial, key, address, receipt bytes or command output.
                import sys
                print(f'[picker-step] action={action} transport_error={error}', file=sys.stderr, flush=True)
                raise
            enrollment.check()
        if reply.get('rc') == 70:
            raise AccessDenied('WIDGET_BOOT_CHANGED')
        if reply.get('rc') == 3 and action == 'status':
            return None
        if reply.get('rc') != 0:
            import sys
            print(f'[picker-step] action={action} rc={reply.get("rc")}', file=sys.stderr, flush=True)
            raise AccessDenied('PICKER_CLASSIC_STEP_UNCONFIRMED')
        return reply['stdout'].rstrip('\n')

    def picker_classic_inventory(self, *, reviewed_target, boot_id, library):
        from .picker_unload import read_classic_picker_kit

        try:
            kit = read_classic_picker_kit(library)
        except (FileNotFoundError, NotADirectoryError):
            from .picker_unload import read_prior_classic_status_kit
            try:
                prior = read_prior_classic_status_kit(library)
            except (FileNotFoundError, NotADirectoryError):
                prior = None
            report = self._classic_picker_observe(reviewed_target, boot_id, library, prior)
            for field in ('load_available', 'update_available', 'unload_available'):
                report.pop(field, None)
            report['lifecycle_reason'] = 'classic_picker_package_missing'
            return report
        return self._classic_picker_observe(reviewed_target, boot_id, library, kit)

    def _classic_picker_observe(self, reviewed_target, boot_id, library, kit):
        from .picker_unload import read_classic_picker_startup

        state = self._classic_picker_step(reviewed_target, boot_id, kit, 'status') if kit else None
        if state is None:
            reason = 'classic_picker_package_missing'
            if kit:
                try:
                    read_classic_picker_startup(library)
                except (FileNotFoundError, NotADirectoryError):
                    reason = 'classic_picker_startup_package_missing'
                else:
                    reason = 'classic_picker_startup_unverified'
            try:
                runtime = self.picker_classic_runtime(reviewed_target=reviewed_target, expected_boot_id=boot_id)
            except AccessDenied as error:
                if str(error) != 'PICKER_RUNTIME_UNAVAILABLE':
                    raise
                runtime = None
            return {**(runtime or {'state': 'Unknown'}), 'lifecycle_reason': reason}
        if state == 'STARTUP_INTERRUPTED':
            return {'state': 'Interrupted', 'startup_interrupted': True}
        if state == 'PICKER_CLASSIC_STOCK_ABSENT':
            try:
                read_classic_picker_startup(library)
            except (FileNotFoundError, NotADirectoryError):
                # No reviewed startup package: the independent host cannot be built.
                return {'state': 'Absent', 'load_available': False,
                        'lifecycle_reason': 'classic_picker_factory_setup_required'}
            # A factory receiver is loadable: Load provisions this widget's own host
            # (native-widgets-v1 + widget_state) from the reviewed startup package,
            # independently of Mapster or any other widget, then stages Picker.
            return {'state': 'Absent', 'load_available': True, 'factory_setup_required': True}
        # Only the worker-verified Industrial supervisor owns a different boot path.
        layout = {'shared_layout_verified': True}
        if state.startswith('PICKER_LEGACY_BOOT\n'):
            state = state.partition('\n')[2]
            layout['legacy_supervisor'] = True
        if state == 'PICKER_CLASSIC_ABSENT':
            return {'state': 'Absent', 'load_available': True, **layout}
        if state not in ('PICKER_CLASSIC_ENABLED', 'PICKER_CLASSIC_PARTIAL', 'PICKER_CLASSIC_PAIRED',
                         'PICKER_CLASSIC_PRIOR', 'PICKER_CLASSIC_CONNECTED', 'PICKER_CLASSIC_PREDECESSOR',
                         'PICKER_CLASSIC_DISPLAY', 'PICKER_CLASSIC_RACK',
                         'PICKER_CLASSIC_SPARSE', 'PICKER_CLASSIC_VISIBILITY', 'PICKER_CLASSIC_PROGRESS'):
            raise AccessDenied('PICKER_CLASSIC_STEP_UNCONFIRMED')
        report = {'state': 'Runtime unavailable', **layout, 'unload_available': True}
        if state == 'PICKER_CLASSIC_PARTIAL':
            return {**report, 'load_available': True}
        try:
            runtime = self.picker_classic_runtime(reviewed_target=reviewed_target, expected_boot_id=boot_id)
        except AccessDenied as error:
            if str(error) != 'PICKER_RUNTIME_UNAVAILABLE':
                raise
            runtime = None
        if runtime and runtime.get('version') == '1.2.0':
            report.update(runtime)
            if state == 'PICKER_CLASSIC_PRIOR':
                report.update(version='1.2.10', component_version='1.2.0', update_available=True)
            elif state == 'PICKER_CLASSIC_CONNECTED':
                report.update(version='1.2.11', component_version='1.2.0', update_available=True)
            elif state == 'PICKER_CLASSIC_PREDECESSOR':
                report.update(version='1.2.12', component_version='1.2.0', update_available=True)
            elif state == 'PICKER_CLASSIC_DISPLAY':
                report.update(version='1.2.13', component_version='1.2.0', update_available=True)
            elif state == 'PICKER_CLASSIC_RACK':
                report.update(version='1.2.14', component_version='1.2.0', update_available=True)
            elif state == 'PICKER_CLASSIC_SPARSE':
                report.update(version='1.2.15', component_version='1.2.0', update_available=True)
            elif state == 'PICKER_CLASSIC_VISIBILITY':
                report.update(version='1.2.17', component_version='1.2.0', update_available=True)
            elif state == 'PICKER_CLASSIC_PROGRESS':
                report.update(version='1.2.18', component_version='1.2.0', update_available=True)
            elif state == 'PICKER_CLASSIC_PAIRED':
                from .picker_unload import CLASSIC_VERSION
                report.update(version=CLASSIC_VERSION, component_version='1.2.0')
            else:
                report['update_available'] = True
        elif runtime is None:
            if state == 'PICKER_CLASSIC_PAIRED':
                from .picker_unload import CLASSIC_VERSION
                report.update(version=CLASSIC_VERSION)
            report['load_available'] = True
        return report

    def _classic_widget_host_step(self, reviewed_target, boot_id, startup, *, transition=None):
        self._require()
        target = self._selector.capture()
        if (target.binding, self._widget_target_document(target)) != reviewed_target:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        from .receiver_profiles import widget_dependency_plan
        plan = widget_dependency_plan(target.device_name, target.hardware, target.firmware)
        if (not plan or plan['definition_id'] != 'vrx.classic' or not target.serial_number):
            raise AccessDenied('PICKER_PROFILE_UNSUPPORTED')
        with self.enrolled(target, key_type=None) as enrollment:
            enrollment.check()
            options = {'transition': transition} if transition else {}
            reply = self._transport._provision_classic_widget_host(enrollment, startup, boot_id, **options)
            enrollment.check()
        if reply.get('rc') == 70:
            raise AccessDenied('WIDGET_BOOT_CHANGED')
        if reply.get('rc') != 0:
            raise AccessDenied('WIDGET_HOST_SETUP_UNCONFIRMED')
        return reply['stdout'].rstrip('\n')

    def _classic_host_version(self, reviewed_target, boot_id):
        self._require()
        target = self._selector.capture()
        if (target.binding, self._widget_target_document(target)) != reviewed_target:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        from .receiver_profiles import widget_dependency_plan
        plan = widget_dependency_plan(target.device_name, target.hardware, target.firmware)
        if (not plan or plan['definition_id'] != 'vrx.classic' or not target.serial_number):
            raise AccessDenied('PICKER_PROFILE_UNSUPPORTED')
        with self.enrolled(target, key_type=None) as enrollment:
            enrollment.check()
            version = self._transport._classic_startup_version(enrollment, boot_id)
            enrollment.check()
        return version

    def apply_picker_classic_action(self, *, reviewed_target, library, boot_id, action):
        from .picker_unload import (read_classic_picker_kit, read_classic_picker_startup,
                                    read_classic_picker_transitions, classic_startup_steps)

        if action not in ('install', 'unload', 'update', 'recover'):
            raise AccessDenied('WIDGET_REQUEST_INVALID')
        try:
            kit = read_classic_picker_kit(library)
        except OSError:
            raise AccessDenied('PICKER_REVIEWED_PACKAGE_REQUIRED') from None
        from .picker_unload import CLASSIC_VERSION
        loading = action != 'unload'
        inventory = self.picker_classic_inventory(reviewed_target=reviewed_target, boot_id=boot_id, library=library)
        # Factory receiver + Load: provision this widget's OWN independent host first
        # (never on unload), then re-inventory. The host is built from the reviewed
        # startup package and depends on no other widget. A host setup that does not
        # yield a loadable layout fails closed below (shared_layout_verified), so a
        # staging receipt is never mistaken for success.
        def migrate():
            # Route a clean or interrupted host 1.2.10 -> 1.2.11 -> 1.2.12, each
            # worker on its own pinned kit, verifying the full state and re-checking
            # the boot between steps. A direct 1.2.10 -> 1.2.12 jump never happens.
            pieces = read_classic_picker_transitions(library)
            version = self._classic_host_version(reviewed_target, boot_id)
            if version is None:
                raise AccessDenied('WIDGET_HOST_SETUP_UNCONFIRMED')
            steps = [] if version in ('1.2.12', '1.2.13') else classic_startup_steps(version, 'upgrade', pieces)
            steps.append(pieces['osd'])
            for step in steps:
                result = self._classic_widget_host_step(reviewed_target, boot_id, step, transition='upgrade')
                if result != 'CLASSIC_WIDGET_STARTUP_VERIFIED':
                    raise AccessDenied('WIDGET_HOST_SETUP_UNCONFIRMED')

        if action == 'recover':
            if inventory.get('startup_interrupted') is not True:
                raise AccessDenied('PICKER_CLASSIC_LAYOUT_UNVERIFIED')
            migrate()
            return
        factory = action == 'install' and inventory.get('factory_setup_required') is True
        if factory:
            try:
                startup = read_classic_picker_startup(library)
            except (FileNotFoundError, NotADirectoryError):
                raise AccessDenied('PICKER_CLASSIC_STARTUP_PACKAGE_REQUIRED') from None
            if self._classic_widget_host_step(reviewed_target, boot_id, startup) != 'CLASSIC_WIDGET_HOST_READY':
                raise AccessDenied('WIDGET_HOST_SETUP_UNCONFIRMED')
            inventory = self.picker_classic_inventory(reviewed_target=reviewed_target, boot_id=boot_id, library=library)
        offer = {'install': 'load_available', 'update': 'update_available', 'unload': 'unload_available'}[action]
        if not inventory or inventory.get(offer) is not True or not inventory.get('shared_layout_verified'):
            raise AccessDenied('PICKER_CLASSIC_LAYOUT_UNVERIFIED')
        if loading and not inventory.get('legacy_supervisor'):
            migrate()
        result = self._classic_picker_step(reviewed_target, boot_id, kit, 'load' if loading else 'unload')
        if result != ('PICKER_CLASSIC_LOAD_STAGED' if loading else 'PICKER_CLASSIC_UNLOADED'):
            raise AccessDenied('PICKER_CLASSIC_STEP_UNCONFIRMED')
        deadline = time.monotonic() + (10 if loading else 0)
        while True:
            observed = self.picker_classic_inventory(reviewed_target=reviewed_target, boot_id=boot_id, library=library)
            if observed and observed.get('shared_layout_verified') is True:
                if loading and (observed.get('state'), observed.get('version')) == ('Loaded', CLASSIC_VERSION):
                    return
                if not loading and observed.get('state') == 'Absent':
                    return
            if time.monotonic() >= deadline:
                raise AccessDenied('PICKER_LOAD_UNCONFIRMED' if loading else 'PICKER_REMOVAL_UNCONFIRMED')
            time.sleep(0.5)

    def picker_classic_runtime(self, *, reviewed_target, expected_boot_id=None):
        binding = self.picker_view_binding()
        identity = binding[1]
        if reviewed_target != binding and reviewed_target != identity:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if (identity['device_name'], identity['hardware']) != ('Ascent_VRX', 'FPV-Ascent-Gnd-485-V1.1-1.0'):
            return None
        result = self.picker_view_runtime(reviewed_target=binding, classic_owner=True)
        if expected_boot_id and result.get('receiver_session', {}).get('boot_id') != expected_boot_id:
            raise AccessDenied('WIDGET_BOOT_CHANGED')
        raw = result['runtime_text']
        words = raw.rstrip('\n').split()
        pairs = [word.split('=', 1) for word in words[1:]]
        if (not raw.endswith('\n') or len(raw.splitlines()) != 1 or words[:1] != ['STATUS']
                or any(len(pair) != 2 for pair in pairs) or len({pair[0] for pair in pairs}) != len(pairs)):
            return None
        fields = dict(pairs)
        if (fields.get('result') != 'status' or fields.get('enabled') not in ('0', '1')
                or fields.get('busy') not in ('0', '1') or fields.get('faulted') != '0'
                or ('lifecycle' in fields and (fields['lifecycle'], fields.get('loaded')) != ('1', '1'))):
            return None
        report = {'state': 'Loaded'}
        if result.get('owner_digest') in (_PICKER_CLASSIC_OWNER_SHA256, _PICKER_OSD_OWNER_SHA256):
            report['version'] = '1.2.0'
        return report

    def _read_widget_session(self, enrollment, target, command, timeout, *, source_data=None, limit=None):
        from .receiver_ssh import widget_session_command
        reply = self._transport._run_reviewed_widget_command(
            enrollment, widget_session_command(command),
            timeout, **({'source_data': source_data} if source_data is not None else {}),
            **({'limit': limit} if limit is not None else {}))
        output = reply.get('stdout')
        boot = re.search(r'(?m)^BOOT_ID ([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\n\Z',
                         output) if isinstance(output, str) else None
        if isinstance(output, str) and (boot or output.endswith('\nBOOT_ID unavailable\n')):
            reply = {**reply, 'stdout': output[:boot.start()] if boot else output.removesuffix('BOOT_ID unavailable\n')}
        session = {'receiver_id': target.binding.receiver_identity,
                   'boot_id': boot[1] if boot else None,
                   'observed_at_unix_ms': int(time.time() * 1000)}
        return reply, session

    @staticmethod
    def _widget_profile(target, session):
        if (session.get('boot_id') and session.get('receiver_id')
                and session['receiver_id'] == target.binding.receiver_identity):
            profile = resolve_receiver_profile(target.device_name, target.firmware)
            return receiver_profile_fields(profile, target.firmware)
        return {}

    def picker_view_runtime(self, *, reviewed_target, classic_owner=False):
        self._require()
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        command = _PICKER_RUNTIME_STATUS
        if target.device_name == 'Ascent_VRX':
            command = _PICKER_CLASSIC_IPC_CHECK + command
        if classic_owner:
            command = f'(\n{command}\n) && (\n{_PICKER_CLASSIC_OWNER_STATUS}\n)'
        with self.enrolled(target, key_type=None) as enrollment:
            enrollment.check()
            reply, session = self._read_widget_session(enrollment, target, command, 5)
            enrollment.check()
        output = reply.get('stdout')
        if reply.get('rc') != 0 or not isinstance(output, str) or not 0 < len(output) <= 4096:
            raise AccessDenied('PICKER_RUNTIME_UNAVAILABLE')
        result = {'runtime_text': output, 'receiver_session': session, **self._widget_profile(target, session)}
        if classic_owner:
            owner = re.search(r'(?m)^PICKER_CLASSIC_OWNER ([0-9a-f]{64})\n\Z', output)
            if owner:
                result.update(runtime_text=output[:owner.start()], owner_digest=owner[1])
        return result


    def picker_view_select(self, *, reviewed_target, check_view, change):
        """Send one exact switch request to the receiver-owned Picker engine."""
        self._require()
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if not isinstance(change, dict) or set(change) != {'target', 'target_powered'}:
            raise AccessDenied('PICKER_SELECT_INVALID')
        bbid = change['target']
        if (change['target_powered'] is not True or not isinstance(bbid, str)
                or not re.fullmatch(r'(?:[0-9A-F]{2}:){3}[0-9A-F]{2}', bbid)
                or bytes.fromhex(bbid.replace(':', '')) in (bytes(4), bytes([255]) * 4)):
            raise AccessDenied('PICKER_SELECT_INVALID')
        check_view()
        fleet = self.picker_view_fleet(reviewed_target=reviewed_target)
        if bbid not in fleet['candidates']:
            raise AccessDenied('PICKER_FLEET_CHANGED')
        line = shlex.quote('SELECT BBID ' + bbid)
        script = "exec 3<>/dev/tcp/127.0.0.1/50126 || exit 7; printf '%s\\n' " + line + " >&3; cat <&3"
        # The first-generation 19.2.17 image changed the GUI. Validate the
        # executable for this receiver before asking its reviewed IPC client.
        gui = '4da6a97374139187246fd7b0869720ccafb5c8cf531951d72a5c1c03b5022b06'
        if (target.device_name == 'Ascent_VRX'
                and target.hardware == 'FPV-Ascent-Gnd-485-V1.1-1.0'
                and target.firmware in ('19.2.17', 'Ascent_G_Gnd_19_2_17')):
            gui = 'b05695c528c7e582eeb51324c63b01c6ff2767c377cc66bf78dad0353b92d935'
        command = (
            "if [ -x /usrdata/ascent/native-widgets-v1/ascent_picker_ipc_client ]; then "
            "test \"$(sha256sum /tmp/fpvdata/bin/GlassesUI | cut -d ' ' -f 1)\" = "
            f"{gui} || exit 8; "
            "(cd /usrdata/ascent/native-widgets-v1 && sha256sum -c payload.sha256 >/dev/null 2>&1) || exit 8; "
            "printf '%s\\n' " + line + " | /usrdata/ascent/native-widgets-v1/ascent_picker_ipc_client; "
            "else for tool in timeout bash; do command -v \"$tool\" >/dev/null 2>&1 || "
            "{ printf 'PICKER_IPC_UNAVAILABLE missing=%s\\n' \"$tool\"; exit 0; }; done; "
            "timeout 45 bash -c " + shlex.quote(script) + "; fi"
        )
        if target.device_name == 'Ascent_VRX':
            command = _PICKER_CLASSIC_IPC_CHECK + command
        with self.enrolled(target, key_type=None) as enrollment:
            check_view()
            enrollment.check()
            try:
                reply = self._transport._run_reviewed_widget_command(enrollment, command, 50)
                enrollment.check()
                check_view()
            except (AccessDenied, CredentialError, OSError):
                return {'ok': False, 'error': 'PICKER_OUTCOME_UNKNOWN'}
        output = reply.get('stdout')
        if reply.get('rc') != 0 or not isinstance(output, str) or not 0 < len(output) <= 4096:
            return {'ok': False, 'error': 'PICKER_OUTCOME_UNKNOWN'}
        return {'ok': True, 'runtime_text': output}

    def _read_picker_config(self, enrollment, *, guard=_OWNED_CONFIG_ROOT):
        enrollment.check()
        command = _CONFIG_READ_COMMAND.replace(_OWNED_CONFIG_ROOT, guard)
        reply = self._transport._run_reviewed_widget_command(enrollment, command, 8)
        enrollment.check()
        if reply.get('rc') != 0:
            raise AccessDenied('PICKER_CONFIG_UNAVAILABLE')
        text = reply.get('stdout')
        picker_configuration_candidates(text)
        return text

    def _write_picker_config(self, enrollment, text, expected, *, classic=False):
        command = picker_config_command(text, expected, classic=classic)
        enrollment.check()
        reply = self._transport._run_reviewed_widget_command(enrollment, command, 15)
        enrollment.check()
        receipt = reply.get('stdout', '').strip()
        if reply.get('rc') == 8 and receipt == 'PICKER_CONFIG_CONFLICT':
            raise AccessDenied('PICKER_CONFIG_CONFLICT')
        if reply.get('rc') == 8:
            raise AccessDenied('PICKER_RECEIVER_LOCK_HELD')
        if reply.get('rc') != 0 or receipt != 'PICKER_CONFIG_OK':
            raise AccessDenied('PICKER_CONFIG_UNCONFIRMED')
        return {'ok': True, 'sha256': hashlib.sha256(text.encode('ascii')).hexdigest()}

    def picker_view_config(self, *, reviewed_target, change=None):
        self._require()
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        guard = _picker_config_guard(target)
        classic = target.device_name == 'Ascent_VRX'
        if change is not None:
            if (not isinstance(change, dict) or set(change) - {'visible'} != {'configuration', 'expected_digest'}
                    or ('visible' in change and type(change['visible']) is not bool)):
                raise AccessDenied('PICKER_CONFIG_INVALID')
            text, expected = change['configuration'], change['expected_digest']
            if expected is not None and (
                    not isinstance(expected, str) or not re.fullmatch(r'[a-f0-9]{64}', expected)):
                raise AccessDenied('PICKER_CONFIG_DIGEST_INVALID')
            configured = picker_configuration_candidates(text)
            if 'visible' in change and text.splitlines()[8] != f"display_hidden {int(not change['visible'])}":
                raise AccessDenied('PICKER_CONFIG_CONFLICT')
            selected = self.picker_view_fleet(reviewed_target=reviewed_target)
            if configured - set(selected['candidates']):
                raise AccessDenied('PICKER_FLEET_CHANGED')
            if classic and 'rc_enabled 1' in text.splitlines():
                observed = self.picker_view_runtime(reviewed_target=reviewed_target, classic_owner=True)
                fields = observed.get('runtime_text', '').split()
                if (observed.get('owner_digest') not in (_PICKER_CLASSIC_OWNER_SHA256, _PICKER_OSD_OWNER_SHA256)
                        or not fields or fields[0] != 'STATUS' or 'result=status' not in fields
                        or 'faulted=0' not in fields or 'busy=0' not in fields
                        or 'rc_fresh=1' not in fields or not {'rc_proto=1', 'rc_proto=2'}.intersection(fields)):
                    raise AccessDenied('PICKER_RC_INPUT_UNVERIFIED')
        with self.enrolled(target, key_type=None) as enrollment:
            if change is None:
                enrollment.check()
                command = _CONFIG_DIGEST_COMMAND.replace(_OWNED_CONFIG_ROOT, guard)
                reply = self._transport._run_reviewed_widget_command(enrollment, command, 15)
                enrollment.check()
                receipt = reply.get('stdout', '').strip()
                if reply.get('rc') != 0 or not re.fullmatch(r'absent|[a-f0-9]{64}', receipt):
                    raise AccessDenied('PICKER_CONFIG_UNAVAILABLE')
                return {'digest': None if receipt == 'absent' else receipt}
            if expected is not None:
                current = self._read_picker_config(enrollment, guard=guard)
                if hashlib.sha256(current.encode('ascii')).hexdigest() != expected:
                    raise AccessDenied('PICKER_CONFIG_CONFLICT')
                # Rack-only edits preserve the receiver's last Show or Hide.
                newline = '\r\n' if current.partition('\n')[0].endswith('\r') else '\n'
                lines = text.splitlines()
                if 'visible' not in change:
                    lines[8] = current.splitlines()[8]
                text = newline.join(lines) + newline
            return self._write_picker_config(enrollment, text, expected, classic=classic)


    def picker_max_visibility(self, *, reviewed_target, visible=None):
        """Read or change only display visibility on an owned MAX install."""
        bound = self.picker_view_binding()
        if bound[1] != reviewed_target:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if reported_receiver_family(bound[1]['device_name'], ignore_case=True) != 'max':
            raise AccessDenied('PICKER_PROFILE_UNSUPPORTED')
        if visible is not None and type(visible) is not bool:
            raise AccessDenied('PICKER_CONFIG_INVALID')
        target = self._selector.capture()
        if bound != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        with self.enrolled(target, key_type=None) as enrollment:
            original = self._read_picker_config(enrollment)
            lines = original.splitlines(keepends=True)
            current = lines[8] == 'display_hidden 0\n'
            if visible is None or visible == current:
                return {'visible': current}
            lines[8] = f'display_hidden {int(not visible)}\n'
            expected = hashlib.sha256(original.encode('ascii')).hexdigest()
            self._write_picker_config(enrollment, ''.join(lines), expected)
            return {'visible': visible}

    def picker_view_fleet(self, *, reviewed_target):
        self._require()
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        with self.enrolled(target, key_type=None) as enrollment:
            reply = self._transport._run_reviewed_widget_command(
                enrollment, 'head -c 1048577 /factory/user_cfg.json', 10)
            enrollment.check()
        raw = reply.get('stdout')
        if reply.get('rc') != 0 or not isinstance(raw, str) or len(raw.encode('utf-8')) > 1048576:
            raise AccessDenied('PICKER_FLEET_UNAVAILABLE')
        try:
            document = json.loads(raw)
        except ValueError:
            raise AccessDenied('PICKER_FLEET_UNAVAILABLE') from None
        if not isinstance(document, dict):
            raise AccessDenied('PICKER_FLEET_UNAVAILABLE')
        candidates = {}
        slots = []
        for key, value in document.items():
            match = re.fullmatch(r'bb_mac_addr(?:_([0-9]+))?', key)
            if match is not None:
                # String comparison of canonical digit strings avoids unbounded
                # integer conversion on untrusted candidate indices.
                index = (match[1] or '').lstrip('0')
                slots.append((match[1] is not None, len(index), index, value))
        for _, _, _, value in sorted(slots, key=lambda slot: slot[:3]):
            if (not isinstance(value, list) or len(value) != 4 or
                    any(not isinstance(byte, str) or not re.fullmatch(r'0[xX][0-9a-fA-F]{1,2}', byte)
                        for byte in value)):
                continue
            identity = bytes(int(byte, 16) for byte in value)
            if identity not in (bytes(4), bytes([255]) * 4):
                candidates[identity.hex(':').upper()] = None
            if len(candidates) > 256:
                raise AccessDenied('PICKER_FLEET_UNAVAILABLE')
        return {'ok': True, 'candidates': list(candidates)}

    def netrunner_view_binding(self, release_pins, *, provider_digest=None):
        self._require()
        target = self._selector.capture()
        if reported_receiver_family(target.device_name) == 'classic':
            if not target.serial_number:
                raise AccessDenied('RECEIVER_IDENTITY_REQUIRED')
            if provider_digest is not None and netrunner_card.supported(target):
                with self.enrolled(target, key_type=None) as enrollment:
                    handoff = self._read_netrunner_classic_handoff(enrollment)
                state, pair = netrunner_card.observation(handoff, netrunner_card.releases())
                if pair:
                    preview = netrunner_card.upgrade_view(pair)
                    if state != 'installed' or (pair.provider_sha256 != provider_digest and
                            (not preview or preview.provider_sha256 != provider_digest)):
                        raise AccessDenied('NETRUNNER_PROVIDER_MISMATCH')
                if target.binding != self._selector.capture().binding:
                    raise AccessDenied('RECEIVER_BINDING_CHANGED')
        else:
            profile, supported = self._netrunner_releases(target, release_pins)
            if provider_digest is not None:
                from .tracker_bench import netrunner_pairs
                _, pairs = netrunner_pairs(profile, supported)
                if pairs:
                    with self.enrolled(target, key_type=None) as enrollment:
                        current = self._netrunner_receipt(enrollment, pairs, None)
                    if current and current.provider_sha256 != provider_digest:
                        raise AccessDenied('NETRUNNER_PROVIDER_MISMATCH')
                    if target.binding != self._selector.capture().binding:
                        raise AccessDenied('RECEIVER_BINDING_CHANGED')
        return target.binding, self._widget_target_document(target)

    _NETRUNNER_READ_WIFI = r"""echo __WIFI__
iw dev wlan0 info 2>/dev/null || /sbin/iw dev wlan0 info 2>/dev/null
echo __WIFI_LINK__
iw dev wlan0 link 2>/dev/null || /sbin/iw dev wlan0 link 2>/dev/null
echo __WIFI_STATIONS__
if stations=$(iw dev wlan0 station dump 2>/dev/null || /sbin/iw dev wlan0 station dump 2>/dev/null); then
    printf '%s\n' "$stations" | awk '$1=="Station" && $3=="(on" && $4=="wlan0)" {count++} END {printf "%d\n", count}'
fi
echo __WIFI_AP_OWNER__
root=/tmp/ascent-netrunner-ap-v1
if [ -d "$root" ] && [ ! -L "$root" ]; then
    if [ -f "$root/started" ] && [ ! -L "$root/started" ] && grep -qx NETRUNNER_AP_STARTED "$root/started"; then
        echo started
        for daemon in hostapd dhcp; do
            file=$root/$daemon.pid
            [ -f "$file" ] && [ ! -L "$file" ] || break
            read -r pid < "$file" || break
            case "$pid" in ''|*[!0-9]*) break;; esac
            [ "$pid" -gt 1 ] && tr '\000' '\n' < "/proc/$pid/cmdline" | grep -Fxq "$root/$daemon.conf" || break
            echo "$daemon"
        done
    fi
fi
echo __WIFI_AP_STATUS__
if [ -d "$root/control" ] && [ ! -L "$root/control" ]; then
    hostapd_cli -p "$root/control" -i wlan0 status 2>/dev/null || true
fi
echo __WIFI_END__
"""

    @staticmethod
    def _netrunner_wifi_observation(reply):
        output = reply.get('stdout')
        if (reply.get('rc') != 0 or not isinstance(output, str) or len(output) > 4096
                or not output.startswith('__WIFI__\n') or not output.endswith('__WIFI_END__\n')):
            return None, {}
        info, link_marker, link = output.removeprefix('__WIFI__\n').partition('__WIFI_LINK__\n')
        link, stations_marker, stations = link.partition('__WIFI_STATIONS__\n')
        if not link_marker or not stations_marker:
            return None, {}
        stations, _, ownership = stations.removesuffix('__WIFI_END__\n').partition('__WIFI_AP_OWNER__\n')
        ownership, _, ap_status = ownership.partition('__WIFI_AP_STATUS__\n')
        owner_lines = ownership.splitlines()
        ownership_observed = {'ap_cleanup_pending': True} if owner_lines[:1] == ['started'] else {}
        modes = re.findall(r'^\s*type (AP|managed)\s*$', info, re.MULTILINE)
        if len(modes) != 1:
            # Some MAX firmware has no `iw`. A fresh hostapd control response
            # plus both independently checked owned daemons can establish this
            # application's AP. A missing or malformed response stays unknown.
            states = re.findall(r'^state=([A-Z_]+)$', ap_status, re.MULTILINE)
            freqs = re.findall(r'^freq=([0-9]{4,5})$', ap_status, re.MULTILINE)
            if (not modes and owner_lines == ['started', 'hostapd', 'dhcp']
                    and states == ['ENABLED'] and len(freqs) == 1):
                frequency = int(freqs[0])
                channel = (frequency - 2407) // 5
                if 1 <= channel <= 13 and frequency == 2407 + channel * 5:
                    observed = {**ownership_observed, 'ap_owned': True, 'channel': channel}
                    ssids = re.findall(r'^ssid\[0\]=([^\r\n]+)$', ap_status, re.MULTILINE)
                    if len(ssids) == 1 and ssids[0].isprintable() and len(ssids[0].encode('utf-8')) <= 32:
                        observed['ssid'] = ssids[0]
                    return 'AP', observed
            return None, ownership_observed
        mode = 'AP' if modes[0] == 'AP' else 'CLIENT'
        observed = dict(ownership_observed)
        if mode == 'AP' and owner_lines == ['started', 'hostapd', 'dhcp']:
            observed['ap_owned'] = True
        channel = re.findall(r'^[ \t]+channel ([0-9]{1,3}) \([0-9]{4,5} MHz\), width: ([0-9]{1,3}) MHz',
                             info, re.MULTILINE)
        if len(channel) == 1:
            number, width = map(int, channel[0])
            if 1 <= number <= 233 and width in (5, 10, 20, 40, 80, 160, 320):
                observed.update(channel=number, width_mhz=width)
        if mode == 'CLIENT':
            lines = link.strip().splitlines()
            if lines == ['Not connected.']:
                return mode, {**ownership_observed, 'associated': False}
            if lines and re.fullmatch(r'Connected to (?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2} \(on wlan0\)', lines[0]):
                observed['associated'] = True
            else:
                return mode, ownership_observed
        source = info if mode == 'AP' else link
        ssids = re.findall(r'^[ \t]+(?:ssid |SSID: )([^\r\n]+)$', source, re.MULTILINE)
        if len(ssids) == 1 and ssids[0].isprintable() and len(ssids[0].encode('utf-8')) <= 32:
            observed['ssid'] = ssids[0]
        clients = stations.strip()
        if mode == 'AP' and re.fullmatch(r'[0-9]{1,4}', clients):
            observed['associated_clients'] = int(clients)
        return mode, observed

    # The persistent Max startup script uses a separate hostapd control socket.
    # Only network status reads use this probe. No station IDs or network names
    # are needed to report the state of the receiver's own wlan0 interface.
    _NETRUNNER_READ_PERSISTENT_AP = r"""echo __PERSISTENT_AP__
if [ -S /tmp/var/run/hostapd/wlan0 ] && status=$(hostapd_cli -p /tmp/var/run/hostapd -i wlan0 status 2>/dev/null); then
    printf '%s\n' "$status" | awk '/^(state|interface|ifname|bss\[[0-9]+\])=/ {print}'
fi
"""

    @classmethod
    def _netrunner_view_wifi_observation(cls, reply):
        output = reply.get('stdout')
        if not isinstance(output, str) or not output.startswith('__PERSISTENT_AP__\n'):
            return (*cls._netrunner_wifi_observation(reply), False)
        status, marker, radio = output.removeprefix('__PERSISTENT_AP__\n').partition('__WIFI__\n')
        mode, observed = cls._netrunner_wifi_observation({**reply, 'stdout': marker + radio})
        # A malformed radio document or conflicting interface report invalidates
        # the extra observation even if the control socket replied.
        info, link_marker, rest = radio.partition('__WIFI_LINK__\n')
        link, station_marker, stations = rest.partition('__WIFI_STATIONS__\n')
        lines = status.splitlines()
        iw_types = re.findall(r'^\s*type (\S+)\s*$', info, re.MULTILINE)
        ap_or_no_info = not info.strip() or (mode == 'AP' and iw_types == ['AP'])
        persistent = (reply.get('rc') == 0 and len(output) <= 4096 and marker and link_marker
                      and station_marker and stations.endswith('__WIFI_END__\n')
                      and ap_or_no_info and not link.lstrip().startswith('Connected to ')
                      and lines.count('state=ENABLED') == 1
                      and all(row in ('state=ENABLED', 'bss[0]=wlan0', 'interface=wlan0',
                                      'ifname=wlan0') for row in lines))
        return mode, observed, bool(persistent)

    @staticmethod
    def _netrunner_classic_handoff(reply):
        output = reply.get('stdout')
        if reply.get('rc') != 0 or not isinstance(output, str) or len(output) > 4096:
            raise AccessDenied('NETRUNNER_NETWORK_UNAVAILABLE')
        prefix = '\n__CLASSIC_SD__\n'
        if not output.startswith(prefix):
            raise AccessDenied('NETRUNNER_NETWORK_UNAVAILABLE')
        sd_report = output.removeprefix(prefix)
        handoff = {'sd': None}
        sd_report, _, stream = sd_report.partition('__CLASSIC_STREAM__\n')
        stream, _, assets = stream.partition('__CLASSIC_WIFI_ASSETS__\n')
        assets, _, owner = assets.partition('__CARD_OWNER__\n')
        owner, _, radio = owner.partition('__CARD_RADIO__\n')
        if radio in ('idle\n', 'busy\n', 'unknown\n', 'usb_held\n'):
            handoff['card_radio'] = radio.strip()
        if re.fullmatch(r'(?:empty|unknown|(?:pending|installed) [a-f0-9]{64})\n', owner):
            handoff['card_owner'] = owner.strip()
        if assets == 'ABSENT\nEND\n':
            handoff['wifi_assets'] = 'absent'
        elif assets.endswith('END\n'):
            expected = netrunner_card.FILES
            seen = re.findall(r'^([0-9a-f]{64}) (8188fu\.ko|hostapd|hostapd_cli|busybox)$', assets, re.MULTILINE)
            exact = (len(assets.splitlines()) == 5 and len(seen) == len(expected)
                     and {name: digest for digest, name in seen} == expected)
            handoff['wifi_assets'] = 'verified' if exact else 'unverified'
        profiles = {
            'f0eacb71e4d954c939ecacd16a77bacad68658f11f93fcde4e7efbfccae3cf54': 'spectator60',
            'c4594e260576b684aeef65ade0fcd86e1a91858645293ad5c3ce8aef3817b044': 'spectator60',
            '1abc70673b05110c79833d85e9e066193f4c10f962c18e26805f1fe88699ae19': 'stock',
            '28d82894a1e11f3ae59b69b1ee6d53e975bce725e0283c25e55269c620a7b99d': 'stock',
        }
        if profile := re.fullmatch(r'([0-9a-f]{64})\nEND\n', stream):
            if profile[1] in profiles:
                handoff['running_profile'] = profiles[profile[1]]
        if sd_report == 'END\n':
            handoff['sd'] = {'mounted': False}
        elif match := re.fullmatch(r'(vfat|exfat):(rw|ro)\nEND\n((?:FREE_KIB [^\n]*\n)*)', sd_report):
            handoff['sd'] = {'mounted': True, 'filesystem': match[1], 'writable': match[2] == 'rw'}
            if capacity := re.fullmatch(r'FREE_KIB ([0-9]{1,13})\n', match[3]):
                handoff['sd']['free_kib'] = int(capacity[1])
        if not handoff['sd'] or handoff['sd'].get('mounted') is not True:
            handoff.pop('wifi_assets', None)
        return handoff

    def _read_netrunner_classic_handoff(self, enrollment, *, boot=None):
        probe = _NETRUNNER_CLASSIC_HANDOFF + netrunner_card.PROBE
        if boot is not None:
            from .receiver_ssh import netrunner_boot_guard
            probe = netrunner_boot_guard(boot) + probe
        reply = self._transport._run_reviewed_widget_command(enrollment, probe, 10)
        enrollment.check()
        if boot is not None:
            from .receiver_ssh import check_netrunner_boot_reply
            check_netrunner_boot_reply(reply.get('stdout'))
        return self._netrunner_classic_handoff(reply)

    def netrunner_view_network(self, reviewed_target, release_pins):
        self._require()
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        classic = reported_receiver_family(target.device_name) == 'classic' and bool(target.serial_number)
        release_profile, releases = ('classic', {}) if classic else self._netrunner_releases(target, release_pins)
        handoff = None
        with self.enrolled(target, key_type=None) as enrollment:
            if classic:
                handoff = self._read_netrunner_classic_handoff(enrollment)
                if handoff.get('wifi_assets') != 'verified':
                    raise AccessDenied('NETRUNNER_INSTALLED_RELEASE_UNKNOWN')
            else:
                inventory = self._transport.inspect_netrunner_tools(enrollment)
                if not any(pin['files'] == inventory for pin in releases.values()):
                    raise AccessDenied('NETRUNNER_INSTALLED_RELEASE_UNKNOWN')
            enrollment.check()
            interfaces = self._transport.read_network_inventory(enrollment)
            enrollment.check()
            command = self._NETRUNNER_READ_WIFI
            if release_profile == 'max':
                command = self._NETRUNNER_READ_PERSISTENT_AP + command
            wifi, session = self._read_widget_session(enrollment, target, command, 6)
            enrollment.check()
            profile = self._widget_profile(target, session)
            mode, observed, persistent_ap = self._netrunner_view_wifi_observation(wifi)
            persistent_ap = persistent_ap and bool(session.get('boot_id'))
            if not classic and mode is None and not observed.get('ap_cleanup_pending'):
                digest = inventory.get('wpa_cli')
                if isinstance(digest, str) and re.fullmatch('[a-f0-9]{64}', digest):
                    # Some builds expose the pinned supplicant even when iw is unavailable.
                    # Keep errexit local so a missing supplicant still yields the boot marker.
                    command = (
                        '( set -e; tool=/usrdata/ascent/netrunner/wpa_cli; '
                        'test ! -L "$tool"; test -x "$tool"; '
                        f'test "$(sha256sum "$tool" | cut -d " " -f 1)" = {digest}; '
                        '"$tool" -p /tmp/ascent_wpa_ctrl -i wlan0 status )'
                    )
                    status, fallback_session = self._read_widget_session(enrollment, target, command, 6)
                    enrollment.check()
                    if (fallback_session['boot_id'] != session['boot_id']
                            or fallback_session['receiver_id'] != session['receiver_id']):
                        # The combined observation cannot establish one receiver boot.
                        profile = {}
                        persistent_ap = False
                    output = status.get('stdout')
                    if status.get('rc') == 0 and isinstance(output, str) and len(output) <= 4096:
                        states = re.findall(r'^wpa_state=(DISCONNECTED|INACTIVE|COMPLETED)$',
                                            output, re.MULTILINE)
                        if len(states) == 1:
                            if (session['boot_id'] and fallback_session['boot_id']
                                    and session['boot_id'] != fallback_session['boot_id']):
                                raise AccessDenied('NETRUNNER_RECEIVER_BOOT_CHANGED')
                            session = fallback_session
                            mode, observed = 'CLIENT', {'associated': states[0] == 'COMPLETED'}
        if not isinstance(interfaces, str) or not 0 < len(interfaces) <= 8192:
            raise AccessDenied('NETRUNNER_NETWORK_UNAVAILABLE')
        return {'interfaces_text': interfaces, 'device_name': target.device_name,
                'serial_number': target.serial_number,
                'receiver_session': session, **profile,
                'observed_wifi_mode': mode, 'observed_wifi': observed,
                **({'observed_access_point': {'state': 'enabled', 'interface': 'wlan0'}}
                   if release_profile == 'max' and persistent_ap and mode != 'CLIENT' else {}),
                **({'classic_phone_handoff': handoff} if handoff is not None else {})}

    def netrunner_view_startup_policy(self, *, reviewed_target, check_view, release_pins):
        self._require()
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        profile, releases = self._netrunner_releases(target, release_pins)
        command = r"""set -eu
script=/etc/init.d/S99znetrunner
root=/usrdata/ascent/netrunner
config=$root/boot.conf
if [ -L "$root" ] || [ -L "$script" ] || [ -L "$config" ]; then
    echo UNVERIFIED
    exit 0
fi
if [ ! -e "$script" ] && [ ! -e "$config" ]; then
    echo ABSENT
    exit 0
fi
if [ ! -e "$script" ] || [ ! -e "$config" ]; then
    echo INCOMPLETE
    exit 0
fi
if [ ! -f "$script" ] || [ ! -x "$script" ] || [ ! -f "$config" ] ||
   [ "$(wc -c < "$config")" -gt 4096 ]; then
    echo UNVERIFIED
    exit 0
fi
sum=$(sha256sum "$script")
printf 'SCRIPT %s\n' "${sum%% *}"
awk '/^MODE=/{count++; mode=$0} END {
    if (count==1 && mode ~ /^MODE=(AP|CLIENT|OFF)$/) print mode
    else print "MODE=UNKNOWN"
}' "$config"
"""
        with self.enrolled(target, key_type=None) as enrollment:
            check_view()
            enrollment.check()
            observed = self._transport.inspect_netrunner_tools(enrollment)
            installed = next((pin for pin in releases.values() if observed == pin['files']), None)
            if installed is None:
                raise AccessDenied('NETRUNNER_INSTALLED_RELEASE_UNKNOWN')
            check_view()
            enrollment.check()
            reply = self._transport._run_reviewed_widget_command(enrollment, command, 10)
            enrollment.check()
            check_view()
        output = reply.get('stdout')
        if reply.get('rc') != 0 or not isinstance(output, str) or len(output) > 128:
            raise AccessDenied('NETRUNNER_STARTUP_UNAVAILABLE')
        state = {'ABSENT\n': 'absent', 'INCOMPLETE\n': 'incomplete',
                 'UNVERIFIED\n': 'unverified'}.get(output)
        if state:
            report = {'state': state, 'mode': None}
            channel_digest = installed['files'].get('ascent_wifi_channels')
            if state == 'absent' and profile == 'max' and channel_digest and installed.get('startup_sha256'):
                report['startup_channel_digest'] = channel_digest
            return report
        match = re.fullmatch(r'SCRIPT ([0-9a-f]{64})\nMODE=(AP|CLIENT|OFF|UNKNOWN)\n', output)
        if match is None:
            raise AccessDenied('NETRUNNER_STARTUP_UNAVAILABLE')
        digest, mode = match.groups()
        if digest != installed.get('startup_sha256') or mode == 'UNKNOWN':
            return {'state': 'unverified', 'mode': None}
        return {'state': 'saved', 'mode': mode}

    def netrunner_view_install_startup_policy(self, *, reviewed_target, check_view, release_pins, payload):
        self._require()
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if not isinstance(payload, bytes) or not 0 < len(payload) <= 8192:
            raise AccessDenied('NETRUNNER_STARTUP_UNVERIFIED')
        digest = hashlib.sha256(payload).hexdigest()
        profile, releases = self._netrunner_releases(target, release_pins)
        if profile != 'max':
            raise AccessDenied('NETRUNNER_STARTUP_UNVERIFIED')
        with self.enrolled(target, key_type=None) as enrollment:
            check_view()
            enrollment.check()
            observed = self._transport.inspect_netrunner_tools(enrollment)
            if not any(pin['files'] == observed and pin.get('startup_sha256') == digest
                       for pin in releases.values()):
                raise AccessDenied('NETRUNNER_STARTUP_UNVERIFIED')
            check_view()
            enrollment.check()
            reply = self._transport._run_reviewed_widget_command(
                enrollment, f'wanted={digest}\n' + self._NETRUNNER_INSTALL_STARTUP,
                20, source_data=payload)
            enrollment.check()
            check_view()
        if reply.get('rc') == 11:
            raise AccessDenied('NETRUNNER_STARTUP_ALREADY_PRESENT')
        if reply.get('rc') != 0 or reply.get('stdout') != 'NETRUNNER_STARTUP_INSTALLED\n':
            raise AccessDenied('NETRUNNER_STARTUP_INSTALL_UNCONFIRMED')
        return {'state': 'saved', 'mode': 'OFF'}

    _NETRUNNER_INSTALL_STARTUP = r"""set -eu
root=/usrdata/ascent/netrunner
script=/etc/init.d/S99znetrunner
config=$root/boot.conf
[ -d "$root" ] && [ ! -L "$root" ] || exit 11
[ ! -e "$script" ] && [ ! -L "$script" ] && [ ! -e "$config" ] && [ ! -L "$config" ] || exit 11
umask 077
script_stage=
config_stage=
committed=no
cleanup() {
    if [ "$committed" = no ]; then
        if [ -n "$script_stage" ] && [ "$script_stage" -ef "$script" ]; then rm -f "$script"; fi
        if [ -n "$config_stage" ] && [ "$config_stage" -ef "$config" ]; then rm -f "$config"; fi
    fi
    if [ -n "$script_stage" ]; then rm -f "$script_stage"; fi
    if [ -n "$config_stage" ]; then rm -f "$config_stage"; fi
}
trap cleanup EXIT
trap 'exit 13' HUP INT TERM
script_stage=$(mktemp /etc/init.d/.netrunner-startup.XXXXXX)
config_stage=$(mktemp "$root/.boot.conf.XXXXXX")
head -c 8193 > "$script_stage"
sum=$(sha256sum "$script_stage")
[ "${sum%% *}" = "$wanted" ]
sh -n "$script_stage"
chmod 755 "$script_stage"
printf '%s\n' MODE=OFF > "$config_stage"
ln -T "$config_stage" "$config"
ln -T "$script_stage" "$script"
sum=$(sha256sum "$script")
[ "${sum%% *}" = "$wanted" ] && grep -qx MODE=OFF "$config"
sync
committed=yes
echo NETRUNNER_STARTUP_INSTALLED
"""

    # Matches Industrial MAX radio bring-up without power-cycling a running radio.
    _NETRUNNER_PREPARE_RADIO = r"""
gpio=/sys/class/gpio/gpio22
[ -d "$gpio" ] || echo 22 > /sys/class/gpio/export
if [ "$(cat "$gpio/value" 2>/dev/null || true)" != 1 ] ||
   [ "$(cat "$gpio/direction" 2>/dev/null || true)" != out ]; then
    echo high > "$gpio/direction"
    sleep 1
fi
if ! lsmod | grep -q '^aic8800_fdrv '; then
    if ! lsmod | grep -q '^aic_load_fw '; then
        insmod /ar8030soc/wireless/aic_load_fw.ko
        sleep 1
    fi
    insmod /ar8030soc/wireless/aic8800_fdrv.ko aicwf_dbg_level=0x1
fi
i=0
while [ ! -d /sys/class/net/wlan0 ] && [ "$i" -lt 10 ]; do
    sleep 1
    i=$((i+1))
done
test -d /sys/class/net/wlan0
"""

    _NETRUNNER_PREPARE_CLIENT = r"""
cli() { "$tools/wpa_cli" -p /tmp/ascent_wpa_ctrl -i wlan0 "$@"; }
if [ "$(cli ping 2>/dev/null || true)" != PONG ]; then
    if pidof wpa_supplicant >/dev/null || pidof hostapd >/dev/null; then
        exit 17
    fi
    test ! -e /tmp/ascent_wpa_ctrl && test ! -L /tmp/ascent_wpa_ctrl
    mkdir -m 700 "$preview"
    config="$preview/wpa.conf"
    printf '%s\n' 'ctrl_interface=/tmp/ascent_wpa_ctrl' 'update_config=0' > "$config"
    ip link set dev wlan0 up
    "$tools/wpa_supplicant" -B -P "$preview/pid" -i wlan0 -D nl80211 -c "$config"
    i=0
    until [ "$(cli ping 2>/dev/null || true)" = PONG ]; do
        i=$((i+1))
        test "$i" -le 5
        sleep 1
    done
fi
"""
    _NETRUNNER_RELEASE_SCAN_CLIENT = r"""
# Only a scan-only supplicant that this setup created may be released.
if pidof wpa_supplicant >/dev/null; then
    test -d "$preview" && test ! -L "$preview" || exit 17
    test -f "$preview/pid" && test ! -L "$preview/pid" || exit 17
    pid=$(cat "$preview/pid")
    case "$pid" in ''|*[!0-9]*) exit 17;; esac
    test "$pid" -gt 1 || exit 17
    test "$(readlink "/proc/$pid/exe")" = "$tools/wpa_supplicant" || exit 17
    tr '\000' '\n' < "/proc/$pid/cmdline" | grep -Fx "$preview/wpa.conf" >/dev/null || exit 17
    cli() { "$tools/wpa_cli" -p /tmp/ascent_wpa_ctrl -i wlan0 "$@"; }
    state=$(cli status | sed -n 's/^wpa_state=//p')
    case "$state" in DISCONNECTED|INACTIVE|SCANNING) ;; *) exit 17;; esac
    networks=$(cli list_networks)
    test "$networks" = 'network id / ssid / bssid / flags' || exit 17
    test "$(cli terminate)" = OK || exit 17
    i=0
    while [ -d "/proc/$pid" ] && [ "$i" -lt 5 ]; do
        sleep 1
        i=$((i+1))
    done
    test ! -d "/proc/$pid" || exit 17
    rm -f "$preview/wpa.conf" "$preview/pid"
    rmdir "$preview"
fi
"""
    _NETRUNNER_24GHZ = ','.join(str(2407 + 5 * channel) for channel in range(1, 14))

    def netrunner_view_prepare_wifi(self, *, reviewed_target, check_view, release_pins, change):
        if not isinstance(change, dict) or set(change) != {'mode'} or change['mode'] not in ('CLIENT', 'AP'):
            raise AccessDenied('NETRUNNER_PREPARE_INVALID')
        self._require()
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        profile, releases = self._netrunner_releases(target, release_pins)
        if profile != 'max':
            raise AccessDenied('NETRUNNER_PREPARE_UNAVAILABLE')
        mode = change['mode']
        try:
            peer = IPv4Address(target.source_ip)
        except ValueError:
            raise AccessDenied('NETRUNNER_PREPARE_USB_REQUIRED') from None
        with self.enrolled(target, key_type=None) as enrollment:
            check_view()
            tools = self._transport.inspect_netrunner_tools(enrollment)
            if not any(pin['files'] == tools for pin in releases.values()):
                raise AccessDenied('NETRUNNER_TOOLS_UNVERIFIED')
            enrollment.check()
            management = self._transport._run_reviewed_widget_command(
                enrollment, f'ip -o route get {peer}', 5)
            route = management.get('stdout')
            if (management.get('rc') != 0 or not isinstance(route, str) or len(route) > 1024
                    or len(route.splitlines()) != 1 or not re.search(r'\bdev usb0(?:\s|$)', route)):
                raise AccessDenied('NETRUNNER_PREPARE_USB_REQUIRED')
            wifi_reply = self._transport._run_reviewed_widget_command(enrollment, self._NETRUNNER_READ_WIFI, 6)
            wifi_mode, observed = self._netrunner_wifi_observation(wifi_reply)
            wifi_output = wifi_reply.get('stdout')
            if (wifi_reply.get('rc') != 0 or not isinstance(wifi_output, str) or len(wifi_output) > 4096
                    or not wifi_output.startswith('__WIFI__\n') or not wifi_output.endswith('__WIFI_END__\n')):
                raise AccessDenied('NETRUNNER_PREPARE_UNAVAILABLE')
            if (observed.get('ap_cleanup_pending') or (wifi_mode == 'AP' and mode == 'CLIENT')
                    or observed.get('associated') is True and mode == 'AP'):
                raise AccessDenied('NETRUNNER_PREPARE_WIFI_IN_USE')
            command = 'set -eu; umask 077;\n' + self._NETRUNNER_PREPARE_RADIO
            command += '\ntools=/usrdata/ascent/netrunner\npreview=/tmp/ascent-netrunner-scan-client-v1\n'
            for filename in ('wpa_supplicant', 'wpa_cli'):
                digest = tools.get(filename)
                if not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest):
                    raise AccessDenied('NETRUNNER_TOOLS_UNVERIFIED')
                command += (f'test ! -L "$tools/{filename}"; test -x "$tools/{filename}"; '
                            f'test "$(sha256sum "$tools/{filename}" | cut -d " " -f 1)" = {digest}\n')
            command += self._NETRUNNER_PREPARE_CLIENT if mode == 'CLIENT' else self._NETRUNNER_RELEASE_SCAN_CLIENT
            check_view()
            enrollment.check()
            reply = self._transport._run_reviewed_widget_command(
                enrollment, command + '\necho NETRUNNER_WIFI_PREPARED', 24)
            enrollment.check()
            check_view()
        output = reply.get('stdout')
        if reply.get('rc') == 17:
            raise AccessDenied('NETRUNNER_PREPARE_WIFI_IN_USE')
        if (reply.get('rc') != 0 or not isinstance(output, str) or len(output) > 4096
                or not output.splitlines() or output.splitlines()[-1] != 'NETRUNNER_WIFI_PREPARED'):
            raise AccessDenied('NETRUNNER_PREPARE_UNAVAILABLE')
        return {'ok': True, 'mode': mode}

    def netrunner_view_scan(self, *, reviewed_target, check_view, release_pins):
        reply = self._netrunner_client_operation(
            reviewed_target=reviewed_target, check_view=check_view, release_pins=release_pins,
            client_required='NETRUNNER_SCAN_REQUIRES_CLIENT',
            operation=(
                f'reply=$("$tool" -p /tmp/ascent_wpa_ctrl -i wlan0 scan freq={self._NETRUNNER_24GHZ}); '
                'test "$reply" = OK; sleep 4; "$tool" -p /tmp/ascent_wpa_ctrl -i wlan0 scan_results'
            ),
        )
        output = reply.get('stdout')
        if (reply.get('rc') != 0 or not isinstance(output, str) or len(output.encode('utf-8')) > 16384
                or not output.lower().startswith('bssid / frequency / signal level / flags / ssid')):
            raise AccessDenied('NETRUNNER_SCAN_UNAVAILABLE')
        header, *lines = output.splitlines()
        allowed = set(self._NETRUNNER_24GHZ.split(','))
        rows = [line for line in lines if len(fields := line.split('\t', 2)) >= 2 and fields[1] in allowed]
        return {'scan_text': '\n'.join((header, *rows)) + '\n'}

    def netrunner_view_disconnect_client(self, *, reviewed_target, check_view, release_pins):
        reply = self._netrunner_client_operation(
            reviewed_target=reviewed_target, check_view=check_view, release_pins=release_pins,
            client_required='NETRUNNER_DISCONNECT_REQUIRES_CLIENT',
            operation=self._NETRUNNER_CLEAR_CLIENT_ADDRESS + (
                'reply=$("$tool" -p /tmp/ascent_wpa_ctrl -i wlan0 disconnect); '
                'test "$reply" = OK; status=$("$tool" -p /tmp/ascent_wpa_ctrl -i wlan0 status); '
                'printf "%s\\n" "$status"; '
                'if printf "%s\\n" "$status" | grep -qx wpa_state=DISCONNECTED; then '
                'if clear_client_address; '
                'then echo NETRUNNER_OWNED_ADDRESS_CLEARED; fi; fi'
            ),
        )
        output = reply.get('stdout')
        if reply.get('rc') != 0 or not isinstance(output, str) or len(output) > 4096:
            raise AccessDenied('NETRUNNER_DISCONNECT_UNCONFIRMED')
        if re.findall(r'^wpa_state=([A-Z_]+)$', output, re.MULTILINE) != ['DISCONNECTED']:
            raise AccessDenied('NETRUNNER_DISCONNECT_UNCONFIRMED')
        return {'ok': True, 'state': 'DISCONNECTED',
                'address_cleanup_confirmed': 'NETRUNNER_OWNED_ADDRESS_CLEARED' in output.splitlines()}

    def netrunner_view_reconnect_client(self, *, reviewed_target, check_view, release_pins):
        reply = self._netrunner_client_operation(
            reviewed_target=reviewed_target, check_view=check_view, release_pins=release_pins,
            client_required='NETRUNNER_RECONNECT_REQUIRES_CLIENT',
            operation=(
                'reply=$("$tool" -p /tmp/ascent_wpa_ctrl -i wlan0 reconnect); test "$reply" = OK; '
                'for attempt in 1 2 3 4 5; do '
                'status=$("$tool" -p /tmp/ascent_wpa_ctrl -i wlan0 status); '
                'if printf "%s\\n" "$status" | grep -qx wpa_state=COMPLETED; then '
                'printf "%s\\n" "$status"; exit 0; fi; sleep 1; done; exit 7'
            ),
        )
        output = reply.get('stdout')
        if reply.get('rc') != 0 or not isinstance(output, str) or len(output) > 4096:
            raise AccessDenied('NETRUNNER_RECONNECT_UNCONFIRMED')
        if re.findall(r'^wpa_state=([A-Z_]+)$', output, re.MULTILINE) != ['COMPLETED']:
            raise AccessDenied('NETRUNNER_RECONNECT_UNCONFIRMED')
        return self._netrunner_connected_client(
            reviewed_target=reviewed_target, check_view=check_view, release_pins=release_pins)

    def netrunner_view_join_client(self, *, reviewed_target, check_view, release_pins, change):
        if not isinstance(change, dict) or set(change) != {'ssid_hex', 'psk', 'hidden'}:
            raise AccessDenied('NETRUNNER_JOIN_INVALID')
        ssid, psk, hidden = (change[name] for name in ('ssid_hex', 'psk', 'hidden'))
        if (not isinstance(ssid, str) or not re.fullmatch(r'(?:[a-f0-9]{2}){1,32}', ssid)
                or psk is not None and (not isinstance(psk, str) or not re.fullmatch('[a-f0-9]{64}', psk))
                or type(hidden) is not bool):
            raise AccessDenied('NETRUNNER_JOIN_INVALID')
        try:
            label = bytes.fromhex(ssid).decode('utf-8')
        except UnicodeError:
            raise AccessDenied('NETRUNNER_JOIN_INVALID') from None
        if not label.isprintable() or label != label.strip():
            raise AccessDenied('NETRUNNER_JOIN_INVALID')
        source = f"{ssid}\n{psk or '-'}\n{int(hidden)}\n".encode('ascii')
        frequencies = self._NETRUNNER_24GHZ.replace(',', ' ')
        reply = self._netrunner_client_operation(
            reviewed_target=reviewed_target, check_view=check_view, release_pins=release_pins,
            client_required='NETRUNNER_JOIN_REQUIRES_CLIENT', source=source, timeout=25,
            operation=r"""
read -r ssid
read -r psk
read -r hidden
cli() { "$tool" -p /tmp/ascent_wpa_ctrl -i wlan0 "$@"; }
status=$(cli status)
printf '%s\n' "$status" | grep -Eq '^wpa_state=(DISCONNECTED|INACTIVE)$' || exit 11
id=$(cli add_network)
case "$id" in ''|*[!0-9]*) exit 12;; esac
cleanup() { cli remove_network "$id" >/dev/null 2>&1 || true; }
trap cleanup EXIT
trap 'exit 13' HUP INT TERM
test "$(cli set_network "$id" ssid "$ssid")" = OK
test "$(cli set_network "$id" scan_ssid "$hidden")" = OK
test "$(cli set_network "$id" freq_list 'AS_FREQ_LIST')" = OK
if [ "$psk" = - ]; then
    test "$(cli set_network "$id" key_mgmt NONE)" = OK
else
    test "$(cli set_network "$id" key_mgmt WPA-PSK)" = OK
    test "$(cli set_network "$id" psk "$psk")" = OK
fi
unset psk
test "$(cli enable_network "$id")" = OK
for attempt in 1 2 3 4 5 6 7 8; do
    status=$(cli status)
    if printf '%s\n' "$status" | grep -qx wpa_state=COMPLETED &&
       printf '%s\n' "$status" | grep -qx "id=$id"; then
        trap - EXIT
        echo NETRUNNER_JOIN_VERIFIED
        exit 0
    fi
    sleep 1
done
exit 14
""".replace("AS_FREQ_LIST", frequencies),
        )
        if reply.get('rc') == 11:
            raise AccessDenied('NETRUNNER_JOIN_REQUIRES_IDLE_CLIENT')
        if reply.get('rc') != 0 or reply.get('stdout') != 'NETRUNNER_JOIN_VERIFIED\n':
            raise AccessDenied('NETRUNNER_JOIN_UNCONFIRMED')
        return self._netrunner_connected_client(
            reviewed_target=reviewed_target, check_view=check_view, release_pins=release_pins)

    def _netrunner_connected_client(self, *, reviewed_target, check_view, release_pins):
        options = dict(reviewed_target=reviewed_target, check_view=check_view, release_pins=release_pins)
        try:
            lease = self.netrunner_view_request_client_lease(**options)
            self._apply_netrunner_client_lease(**options, lease=lease)
        except AccessDenied as error:
            if str(error) not in ('NETRUNNER_LEASE_UNAVAILABLE', 'NETRUNNER_LEASE_MANAGEMENT_OVERLAP',
                                  'NETRUNNER_LEASE_APPLY_UNCONFIRMED'):
                raise
            return {'ok': True, 'state': 'CONNECTED', 'address': None}
        return {'ok': True, 'state': 'CONNECTED', 'address': lease['address']}

    def netrunner_view_request_client_lease(self, *, reviewed_target, check_view, release_pins):
        # A dedicated hook receives the lease without changing interfaces, routes or DNS.
        reply = self._netrunner_client_operation(
            reviewed_target=reviewed_target, check_view=check_view, release_pins=release_pins,
            client_required='NETRUNNER_LEASE_REQUIRES_CLIENT', timeout=25,
            operation=r"""
status=$("$tool" -p /tmp/ascent_wpa_ctrl -i wlan0 status)
printf '%s\n' "$status" | grep -qx wpa_state=COMPLETED || exit 11
umask 077
work=$(mktemp -d /tmp/ascent-netrunner-lease.XXXXXX)
trap 'rm -f "$work/hook" "$work/lease"; rmdir "$work"' EXIT
trap 'exit 13' HUP INT TERM
ASCENT_NETRUNNER_LEASE="$work/lease"
export ASCENT_NETRUNNER_LEASE
cat > "$work/hook" <<'HOOK'
#!/bin/sh
if [ "$1" = bound ] && [ "${interface:-}" = wlan0 ]; then
    printf '%s %s %s\n' "${ip:-}" "${subnet:-}" "${lease:-}" > "$ASCENT_NETRUNNER_LEASE"
fi
HOOK
chmod 700 "$work/hook"
udhcpc -i wlan0 -n -q -t 4 -T 2 -s "$work/hook" >/dev/null 2>&1
test -f "$work/lease"
head -c 128 "$work/lease"
printf '%s\n' "$status" | sed -n 's/^bssid=//p'
""",
        )
        output = reply.get('stdout')
        if reply.get('rc') != 0 or not isinstance(output, str):
            raise AccessDenied('NETRUNNER_LEASE_UNAVAILABLE')
        receipt = re.fullmatch(
            r'([0-9.]{7,15}) ([0-9.]{7,15}) ([0-9]{1,10})\n((?:[a-f0-9]{2}:){5}[a-f0-9]{2})\n',
            output, re.IGNORECASE)
        if receipt is None:
            raise AccessDenied('NETRUNNER_LEASE_UNAVAILABLE')
        try:
            lease = IPv4Interface('/'.join(receipt.groups()[:2]))
            management = [IPv4Address(reviewed_target[1][key]) for key in ('host', 'source_ip')]
        except ValueError:
            raise AccessDenied('NETRUNNER_LEASE_UNAVAILABLE') from None
        if (lease.ip.is_unspecified or lease.ip.is_loopback or lease.ip.is_multicast
                or lease.ip.is_link_local or int(lease.ip) >= 0xf0000000
                or lease.ip in (lease.network.network_address, lease.network.broadcast_address)):
            raise AccessDenied('NETRUNNER_LEASE_UNAVAILABLE')
        if any(address in lease.network for address in management):
            raise AccessDenied('NETRUNNER_LEASE_MANAGEMENT_OVERLAP')
        lifetime = min(int(receipt[3]), 86400) - 30
        if lifetime <= 0:
            raise AccessDenied('NETRUNNER_LEASE_UNAVAILABLE')
        return {'address': str(lease), 'lifetime': lifetime, 'bssid': receipt[4]}

    def _apply_netrunner_client_lease(self, *, reviewed_target, check_view, release_pins, lease):
        address, lifetime, bssid = (lease[key] for key in ('address', 'lifetime', 'bssid'))
        command = (
            'status=$("$tool" -p /tmp/ascent_wpa_ctrl -i wlan0 status); '
            'printf "%s\\n" "$status" | grep -qx wpa_state=COMPLETED; '
            f'printf "%s\\n" "$status" | grep -iFxq bssid={bssid}; '
            'current=$(ip -o -4 addr show dev wlan0 scope global); test -z "$current"; '
            f'ip -4 addr add {address} dev wlan0 label wlan0:ascent valid_lft {lifetime} preferred_lft {lifetime}; '
            f'ip -o -4 addr show dev wlan0 label wlan0:ascent | awk -v expected={address} '
            """'$3=="inet" && $4==expected {found=1} END {exit !found}'; """
            'echo NETRUNNER_LEASE_APPLIED'
        )
        reply = self._netrunner_client_operation(
            reviewed_target=reviewed_target, check_view=check_view, release_pins=release_pins,
            client_required='NETRUNNER_LEASE_APPLY_UNCONFIRMED', operation=command,
        )
        if reply.get('rc') != 0 or reply.get('stdout') != 'NETRUNNER_LEASE_APPLIED\n':
            raise AccessDenied('NETRUNNER_LEASE_APPLY_UNCONFIRMED')


    def _netrunner_client_operation(self, *, reviewed_target, check_view, release_pins,
                                    client_required, operation, source=None, timeout=15):
        self._require()
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        _, profiles = self._netrunner_releases(target, release_pins)
        check_view()
        network = self.netrunner_view_network(reviewed_target, release_pins)
        if network['observed_wifi_mode'] != 'CLIENT':
            raise AccessDenied(client_required)
        with self.enrolled(target, key_type=None) as enrollment:
            observed = self._transport.inspect_netrunner_tools(enrollment)
            digest = observed.get('wpa_cli')
            if (not isinstance(digest, str) or not re.fullmatch(r'[a-f0-9]{64}', digest)
                    or not any(observed == pin['files'] for pin in profiles.values())):
                raise AccessDenied('NETRUNNER_TOOLS_UNVERIFIED')
            command = (
                'set -e; tool=/usrdata/ascent/netrunner/wpa_cli; '
                'test ! -L "$tool"; test -x "$tool"; '
                'sum=$(sha256sum "$tool"); test "${sum%% *}" = ' + digest + '; '
                + operation
            )
            check_view()
            enrollment.check()
            options = {} if source is None else {'source_data': source}
            reply = self._transport._run_reviewed_widget_command(enrollment, command, timeout, **options)
            enrollment.check()
            check_view()
        return reply

    def netrunner_view_ap_channels(self, *, reviewed_target, check_view, release_pins):
        self._require()
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        profile, releases = self._netrunner_releases(target, release_pins)
        if profile != 'max':
            raise AccessDenied('NETRUNNER_AP_CHANNELS_UNAVAILABLE')
        with self.enrolled(target, key_type=None) as enrollment:
            check_view()
            observed = self._transport.inspect_netrunner_tools(enrollment)
            digest = observed.get('ascent_wifi_channels')
            if (not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest)
                    or not any(observed == pin['files'] for pin in releases.values())):
                raise AccessDenied('NETRUNNER_TOOLS_UNVERIFIED')
            command = (
                'set -e; probe=/usrdata/ascent/netrunner/ascent_wifi_channels; '
                'test ! -L "$probe"; test -x "$probe"; sum=$(sha256sum "$probe"); '
                f'test "${{sum%% *}}" = {digest}; "$probe"'
            )
            check_view()
            enrollment.check()
            reply = self._transport._run_reviewed_widget_command(enrollment, command, 12)
            enrollment.check()
            check_view()
        output = reply.get('stdout')
        if reply.get('rc') != 0 or not isinstance(output, str) or len(output) > 4096:
            raise AccessDenied('NETRUNNER_AP_CHANNELS_UNAVAILABLE')
        try:
            report = json.loads(output)
            if (not isinstance(report, dict) or report.get('source') != 'nl80211_get_wiphy'
                    or report.get('interface') != 'wlan0' or not isinstance(report.get('channels'), list)):
                raise ValueError
            allowed = set(range(1, 14)) | set(range(36, 145, 4)) | {149, 153, 157, 161, 165}
            if any(type(channel) is not int or channel not in allowed for channel in report['channels']):
                raise ValueError
        except (ValueError, RecursionError):
            raise AccessDenied('NETRUNNER_AP_CHANNELS_UNAVAILABLE') from None
        return {'channels': sorted({channel for channel in report['channels'] if channel <= 13})}

    def _prepare_netrunner_access_point(self, *, reviewed_target, check_view, release_pins, change):
        if not isinstance(change, dict) or set(change) != {'ssid_hex', 'psk', 'channel'}:
            raise AccessDenied('NETRUNNER_AP_INVALID')
        ssid, psk, channel = (change[name] for name in ('ssid_hex', 'psk', 'channel'))
        if (not isinstance(ssid, str) or not re.fullmatch(r'(?:[a-f0-9]{2}){1,32}', ssid)
                or not isinstance(psk, str) or not re.fullmatch('[a-f0-9]{64}', psk)
                or type(channel) is not int):
            raise AccessDenied('NETRUNNER_AP_INVALID')
        try:
            label = bytes.fromhex(ssid).decode('utf-8')
        except UnicodeError:
            raise AccessDenied('NETRUNNER_AP_INVALID') from None
        if not label.isprintable() or label != label.strip():
            raise AccessDenied('NETRUNNER_AP_INVALID')

        # This is the Industrial default AP subnet. USB management must remain reachable.
        ap_network = IPv4Network('192.168.0.0/24')
        receiver = reviewed_target[1]
        try:
            management = [IPv4Address(receiver[key]) for key in ('host', 'source_ip')]
        except ValueError:
            raise AccessDenied('NETRUNNER_AP_MANAGEMENT_UNCONFIRMED') from None
        if any(address in ap_network for address in management):
            raise AccessDenied('NETRUNNER_AP_MANAGEMENT_OVERLAP')
        channels = self.netrunner_view_ap_channels(
            reviewed_target=reviewed_target, check_view=check_view, release_pins=release_pins)
        if channel not in channels['channels']:
            raise AccessDenied('NETRUNNER_AP_CHANNEL_UNAVAILABLE')
        return {
            'ssid': label,
            'channel': channel,
            'hostapd': (
                'interface=wlan0\ndriver=nl80211\nctrl_interface=/tmp/ascent-netrunner-ap-v1/control\n'
                f'ssid2={ssid}\nhw_mode={"g" if channel <= 13 else "a"}\nchannel={channel}\n'
                'auth_algs=1\nwpa=2\nwpa_key_mgmt=WPA-PSK\nrsn_pairwise=CCMP\n'
                f'wpa_psk={psk}\n'
            ).encode('ascii'),
            'address': '192.168.0.1/24',
        }

    def netrunner_view_start_ap(self, *, reviewed_target, check_view, release_pins, change):
        settings = self._prepare_netrunner_access_point(
            reviewed_target=reviewed_target, check_view=check_view, release_pins=release_pins, change=change)
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        with self.enrolled(target, key_type=None) as enrollment:
            check_view()
            enrollment.check()
            result = self._transport._run_reviewed_widget_command(
                enrollment, 'ip -o -4 addr show scope global', 5)
            addresses = result.get('stdout')
            if result.get('rc') != 0 or not isinstance(addresses, str) or not 0 < len(addresses) <= 8192:
                raise AccessDenied('NETRUNNER_AP_MANAGEMENT_UNCONFIRMED')
            ap_network = IPv4Interface(settings['address']).network
            for line in addresses.splitlines():
                fields = line.split()
                try:
                    if len(fields) < 4 or fields[2] != 'inet':
                        raise ValueError
                    network = IPv4Interface(fields[3]).network
                except ValueError:
                    raise AccessDenied('NETRUNNER_AP_MANAGEMENT_UNCONFIRMED') from None
                if fields[1] == 'wlan0' or network.overlaps(ap_network):
                    raise AccessDenied('NETRUNNER_AP_NETWORK_IN_USE')
            check_view()
            enrollment.check()
            result = self._transport._run_reviewed_widget_command(
                enrollment, self._NETRUNNER_START_AP, 25, source_data=settings['hostapd'])
            enrollment.check()
            check_view()
        if result.get('rc') == 11:
            raise AccessDenied('NETRUNNER_AP_RADIO_IN_USE')
        output = result.get('stdout')
        if result.get('rc') != 0 and isinstance(output, str):
            failed = re.fullmatch(r'NETRUNNER_AP_FAILED:(CONFIG|LINK|ADDRESS|HOSTAPD|AP_READY|DHCP|VERIFY|VERIFY_HOSTAPD_(?:MISSING|INVALID|EXITED|MISMATCH)|VERIFY_DHCP_(?:MISSING|INVALID|EXITED|MISMATCH))\n', output)
            if failed:
                raise AccessDenied('NETRUNNER_AP_START_' + failed[1])
        if result.get('rc') != 0 or result.get('stdout') != 'NETRUNNER_AP_STARTED\n':
            raise AccessDenied('NETRUNNER_AP_START_UNCONFIRMED')
        return {'ok': True, 'state': 'AP'}

    def netrunner_view_update_ap(self, *, reviewed_target, check_view, release_pins, change):
        settings = self._prepare_netrunner_access_point(
            reviewed_target=reviewed_target, check_view=check_view, release_pins=release_pins, change=change)
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        channel = settings['channel']
        frequency = (2407 if channel <= 13 else 5000) + channel * 5
        ssid_digest = hashlib.sha256((settings['ssid'] + '\n').encode('utf-8')).hexdigest()
        command = f'expected_frequency={frequency}\nexpected_ssid={ssid_digest}\n' + self._NETRUNNER_UPDATE_AP
        with self.enrolled(target, key_type=None) as enrollment:
            check_view()
            enrollment.check()
            result = self._transport._run_reviewed_widget_command(
                enrollment, command, 30, source_data=settings['hostapd'])
            enrollment.check()
            check_view()
        if result.get('rc') == 11:
            raise AccessDenied('NETRUNNER_AP_OWNERSHIP_UNVERIFIED')
        if result.get('rc') != 0 or result.get('stdout') != 'NETRUNNER_AP_UPDATED\n':
            raise AccessDenied('NETRUNNER_AP_UPDATE_UNCONFIRMED')
        return {'ok': True, 'state': 'AP'}

    _NETRUNNER_UPDATE_AP = r"""set -eu
root=/tmp/ascent-netrunner-ap-v1
[ -d "$root" ] && [ ! -L "$root" ] || exit 11
[ -f "$root/started" ] && [ ! -L "$root/started" ] || exit 11
grep -qx NETRUNNER_AP_STARTED "$root/started" || exit 11
owned_daemon() {
    file="$root/$1.pid"
    [ -f "$file" ] && [ ! -L "$file" ] || return 1
    read -r pid < "$file" || return 1
    case "$pid" in ''|*[!0-9]*) return 1;; esac
    [ "$pid" -gt 1 ] && tr '\000' '\n' < "/proc/$pid/cmdline" | grep -Fxq "$root/$1.conf"
}
owned_daemon hostapd && owned_daemon dhcp || exit 11
cli() { hostapd_cli -p "$root/control" -i wlan0 "$@"; }
config="$root/hostapd.conf"
[ -f "$config" ] && [ ! -L "$config" ] || exit 11
umask 077
stage=$(mktemp -d "$root/update.XXXXXX")
changed=no
cleanup() {
    if [ "$changed" = yes ]; then
        if ! mv -f "$stage/old.conf" "$config"; then return; fi
        cli reload >/dev/null 2>&1 || true
    fi
    rm -f "$stage/new.conf" "$stage/old.conf"
    rmdir "$stage"
}
trap cleanup EXIT
trap 'exit 13' HUP INT TERM
head -c 1025 > "$stage/new.conf"
[ "$(wc -c < "$stage/new.conf")" -le 1024 ]
cp -p "$config" "$stage/old.conf"
cmp -s "$stage/old.conf" "$config"
owned_daemon hostapd && owned_daemon dhcp || exit 11
changed=yes
mv -f "$stage/new.conf" "$config"
[ "$(cli reload)" = OK ]
for attempt in 1 2 3 4 5 6 7 8; do
    status=$(cli status)
    if printf '%s\n' "$status" | grep -qx state=ENABLED &&
       printf '%s\n' "$status" | grep -Fxq "freq=$expected_frequency"; then
        ssid_sum=$(printf '%s\n' "$status" | sed -n 's/^ssid\[0\]=//p' | sha256sum)
        if [ "${ssid_sum%% *}" = "$expected_ssid" ] && owned_daemon dhcp; then
            changed=no
            echo NETRUNNER_AP_UPDATED
            exit 0
        fi
    fi
    sleep 1
done
exit 12
"""

    def netrunner_view_stop_ap(self, *, reviewed_target, check_view, release_pins):
        self._require()
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        profile, releases = self._netrunner_releases(target, release_pins)
        if profile != 'max':
            raise AccessDenied('NETRUNNER_PROFILE_UNSUPPORTED')
        with self.enrolled(target, key_type=None) as enrollment:
            check_view()
            enrollment.check()
            observed = self._transport.inspect_netrunner_tools(enrollment)
            if not any(observed == pin['files'] for pin in releases.values()):
                raise AccessDenied('NETRUNNER_TOOLS_UNVERIFIED')
            check_view()
            self._stop_enrolled_netrunner_ap(enrollment)
            check_view()
        return {'ok': True, 'state': 'STOPPED'}

    _NETRUNNER_START_AP = r"""set -eu
root=/tmp/ascent-netrunner-ap-v1
command -v pidof >/dev/null
if pidof wpa_supplicant hostapd udhcpd >/dev/null; then exit 11; fi
current=$(ip -o -4 addr show dev wlan0)
[ -z "$current" ] || exit 11
umask 077
mkdir "$root" || exit 11
assigned=no
stage=CONFIG
is_owned() {
    [ -f "$1" ] || return 1
    read -r pid < "$1" || return 1
    case "$pid" in ''|*[!0-9]*) return 1;; esac
    [ "$pid" -gt 1 ] && tr '\000' '\n' < "/proc/$pid/cmdline" | grep -Fxq "$2"
}
adopt_owned_pid() {
    name=$1; file=$2; config=$3; found=
    [ ! -e "$file" ] || return 1
    for candidate in $(pidof "$name" 2>/dev/null || :); do
        case "$candidate" in ''|*[!0-9]*) continue;; esac
        [ "$candidate" -gt 1 ] || continue
        if tr '\000' '\n' < "/proc/$candidate/cmdline" 2>/dev/null | grep -Fxq "$config"; then
            [ -z "$found" ] || return 1
            found=$candidate
        fi
    done
    [ -n "$found" ] || return 1
    (set -C; printf '%s\n' "$found" > "$file") 2>/dev/null
}
wait_owned() {
    name=$1; file=$2; config=$3
    for attempt in 1 2 3 4 5 6 7 8 9 10; do
        is_owned "$file" "$config" && return 0
        if [ ! -e "$file" ]; then adopt_owned_pid "$name" "$file" "$config" || :; fi
        is_owned "$file" "$config" && return 0
        sleep 0.2
    done
    return 1
}
owner_reason() {
    [ -f "$1" ] || { echo MISSING; return; }
    read -r checked_pid < "$1" || { echo INVALID; return; }
    case "$checked_pid" in ''|*[!0-9]*) echo INVALID; return;; esac
    [ "$checked_pid" -gt 1 ] || { echo INVALID; return; }
    [ -r "/proc/$checked_pid/cmdline" ] || { echo EXITED; return; }
    echo MISMATCH
}
cleanup() {
    if is_owned "$root/dhcp.pid" "$root/dhcp.conf"; then kill "$pid" || true; fi
    if is_owned "$root/hostapd.pid" "$root/hostapd.conf"; then kill "$pid" || true; fi
    if [ "$assigned" = yes ]; then ip -4 addr del 192.168.0.1/24 dev wlan0 || true; fi
    rm -f "$root/hostapd.pid" "$root/hostapd.conf" "$root/dhcp.pid" "$root/dhcp.conf" "$root/leases" "$root/started"
    rmdir "$root/control" "$root" 2>/dev/null || true
    printf 'NETRUNNER_AP_FAILED:%s\n' "$stage"
}
trap cleanup EXIT
trap 'exit 13' HUP INT TERM
head -c 1025 > "$root/hostapd.conf"
[ "$(wc -c < "$root/hostapd.conf")" -le 1024 ]
cat > "$root/dhcp.conf" <<'DHCP'
interface wlan0
start 192.168.0.20
end 192.168.0.254
option subnet 255.255.255.0
pidfile /tmp/ascent-netrunner-ap-v1/dhcp.pid
lease_file /tmp/ascent-netrunner-ap-v1/leases
DHCP
touch "$root/leases"
stage=LINK
ip link set dev wlan0 up
stage=ADDRESS
ip -4 addr add 192.168.0.1/24 dev wlan0
assigned=yes
stage=HOSTAPD
hostapd -B -P "$root/hostapd.pid" "$root/hostapd.conf" >/dev/null 2>&1
stage=AP_READY
ready=no
for attempt in 1 2 3 4 5 6 7 8; do
    if hostapd_cli -p "$root/control" -i wlan0 status 2>/dev/null | grep -qx state=ENABLED; then
        ready=yes
        break
    fi
    sleep 1
done
[ "$ready" = yes ]
stage=VERIFY_HOSTAPD_MISSING
if ! wait_owned hostapd "$root/hostapd.pid" "$root/hostapd.conf"; then
    stage="VERIFY_HOSTAPD_$(owner_reason "$root/hostapd.pid")"; exit 12
fi
stage=DHCP
udhcpd "$root/dhcp.conf" >/dev/null 2>&1
stage=VERIFY_DHCP_MISSING
if ! wait_owned udhcpd "$root/dhcp.pid" "$root/dhcp.conf"; then
    stage="VERIFY_DHCP_$(owner_reason "$root/dhcp.pid")"; exit 12
fi
echo NETRUNNER_AP_STARTED > "$root/started"
trap - EXIT
echo NETRUNNER_AP_STARTED
"""

    def netrunner_view_save_startup_policy(self, *, reviewed_target, check_view, release_pins, change):
        if not isinstance(change, dict) or set(change) != {'mode', 'ssid_hex', 'psk', 'hidden', 'channel'}:
            raise AccessDenied('NETRUNNER_STARTUP_INVALID')
        mode = change['mode']
        if mode not in ('AP', 'CLIENT', 'OFF'):
            raise AccessDenied('NETRUNNER_STARTUP_INVALID')
        lines = [f'MODE={mode}']
        if mode == 'OFF':
            if any(change[name] is not None for name in ('ssid_hex', 'psk', 'channel')) or change['hidden'] is not False:
                raise AccessDenied('NETRUNNER_STARTUP_INVALID')
        else:
            ssid_hex, psk, hidden = (change[name] for name in ('ssid_hex', 'psk', 'hidden'))
            if (not isinstance(ssid_hex, str) or not re.fullmatch(r'(?:[a-f0-9]{2}){1,32}', ssid_hex)
                    or psk is not None and (not isinstance(psk, str) or not re.fullmatch('[a-f0-9]{64}', psk))
                    or type(hidden) is not bool):
                raise AccessDenied('NETRUNNER_STARTUP_INVALID')
            try:
                ssid = bytes.fromhex(ssid_hex).decode('utf-8')
            except UnicodeError:
                raise AccessDenied('NETRUNNER_STARTUP_INVALID') from None
            if not ssid.isprintable() or ssid != ssid.strip() or "'" in ssid:
                raise AccessDenied('NETRUNNER_STARTUP_INVALID')
            lines.append(f"SSID='{ssid}'")
            if psk is not None:
                lines.append(f'PSK={psk}')
            lines.append(f'HIDDEN={int(hidden)}')
            if mode == 'AP':
                channel = change['channel']
                if psk is None or type(channel) is not int:
                    raise AccessDenied('NETRUNNER_STARTUP_INVALID')
                try:
                    management = [IPv4Address(reviewed_target[1][key]) for key in ('host', 'source_ip')]
                except ValueError:
                    raise AccessDenied('NETRUNNER_AP_MANAGEMENT_UNCONFIRMED') from None
                if any(address in IPv4Network('192.168.0.0/24') for address in management):
                    raise AccessDenied('NETRUNNER_AP_MANAGEMENT_OVERLAP')
                channels = self.netrunner_view_ap_channels(
                    reviewed_target=reviewed_target, check_view=check_view, release_pins=release_pins)
                if channel not in channels['channels']:
                    raise AccessDenied('NETRUNNER_AP_CHANNEL_UNAVAILABLE')
                lines.append(f'CHANNEL={channel}')
            elif change['channel'] is None:
                lines.append('ADDRESSING=DHCP')
            else:
                raise AccessDenied('NETRUNNER_STARTUP_INVALID')

        self._require()
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        profile, releases = self._netrunner_releases(target, release_pins)
        if profile != 'max':
            raise AccessDenied('NETRUNNER_STARTUP_UNVERIFIED')
        payload = ('\n'.join(lines) + '\n').encode('utf-8')
        wanted = hashlib.sha256(payload).hexdigest()
        with self.enrolled(target, key_type=None) as enrollment:
            check_view()
            enrollment.check()
            observed = self._transport.inspect_netrunner_tools(enrollment)
            release = next((pin for pin in releases.values() if pin['files'] == observed), {})
            approved = release.get('startup_sha256')
            if not isinstance(approved, str) or not re.fullmatch('[a-f0-9]{64}', approved):
                raise AccessDenied('NETRUNNER_STARTUP_UNVERIFIED')
            command = f"approved={approved}\nwanted={wanted}\n" + self._NETRUNNER_SAVE_STARTUP
            check_view()
            enrollment.check()
            reply = self._transport._run_reviewed_widget_command(
                enrollment, command, 15, source_data=payload)
            enrollment.check()
            check_view()
        if reply.get('rc') == 11:
            raise AccessDenied('NETRUNNER_STARTUP_UNVERIFIED')
        if reply.get('rc') == 12:
            raise AccessDenied('NETRUNNER_STARTUP_CHANGED')
        if reply.get('rc') != 0 or reply.get('stdout') != 'NETRUNNER_STARTUP_SAVED\n':
            raise AccessDenied('NETRUNNER_STARTUP_SAVE_UNCONFIRMED')
        return {'state': 'saved', 'mode': mode}

    _NETRUNNER_SAVE_STARTUP = r"""set -eu
root=/usrdata/ascent/netrunner
script=/etc/init.d/S99znetrunner
config=$root/boot.conf
[ -d "$root" ] && [ ! -L "$root" ] && [ -f "$script" ] && [ ! -L "$script" ] && [ -x "$script" ] || exit 11
sum=$(sha256sum "$script")
case " $approved " in *" ${sum%% *} "*) ;; *) exit 11;; esac
script_hash=${sum%% *}
config_hash() {
    [ -f "$config" ] && [ ! -L "$config" ] || return 1
    sum=$(sha256sum "$config") || return 1
    echo "${sum%% *}"
}
before=$(config_hash) || exit 11
umask 077
stage=$(mktemp "$root/.boot.conf.XXXXXX")
trap 'rm -f "$stage"' EXIT
trap 'exit 13' HUP INT TERM
head -c 1025 > "$stage"
sum=$(sha256sum "$stage")
[ "${sum%% *}" = "$wanted" ]
sh -n "$stage"
sum=$(sha256sum "$script")
[ "${sum%% *}" = "$script_hash" ] || exit 12
[ "$(config_hash)" = "$before" ] || exit 12
mv -f "$stage" "$config"
[ "$(config_hash)" = "$wanted" ]
sync
echo NETRUNNER_STARTUP_SAVED
"""

    def netrunner_view_rtsp_settings(self, reviewed_target, release_pins, check_view):
        config, digest = self._read_netrunner_rtsp(reviewed_target, release_pins, check_view)
        return {**self._netrunner_rtsp_settings(config, digest),
                'baseline_available': self._rtsp_baseline_db is not None
                and self._netrunner_rtsp_baseline(reviewed_target, allow_missing=True) is not None}

    def _netrunner_rtsp_baseline(self, reviewed_target, *, original=None, allow_missing=False):
        receiver = reviewed_target[1]
        identity = (receiver.get('device_id'), receiver.get('firmware'), _NETRUNNER_RTSP_ENCODER_SHA256)
        if self._rtsp_baseline_db is None or not all(isinstance(item, str) and item for item in identity):
            raise AccessDenied('NETRUNNER_RTSP_BASELINE_UNAVAILABLE')
        key = hashlib.sha256(json.dumps(identity).encode('utf-8')).hexdigest()
        try:
            with closing(sqlite3.connect(self._rtsp_baseline_db)) as db, db:
                db.execute('CREATE TABLE IF NOT EXISTS encoder_baselines (id TEXT PRIMARY KEY, fields TEXT NOT NULL)')
                if original is not None:
                    fields = {name: original[name] for name in _NETRUNNER_RTSP_FIELDS if name in original}
                    doc = json.dumps(fields, allow_nan=False)
                    db.execute('INSERT OR IGNORE INTO encoder_baselines VALUES (?, ?)', (key, doc))
                row = db.execute('SELECT fields FROM encoder_baselines WHERE id = ?', (key,)).fetchone()
            if row is None and allow_missing:
                return None
            baseline = json.loads(row[0]) if row else None
            if not isinstance(baseline, dict) or set(baseline) - _NETRUNNER_RTSP_FIELDS.keys():
                raise ValueError('Missing or invalid RTSP baseline')
        except (OSError, sqlite3.Error, ValueError, RecursionError):
            raise AccessDenied('NETRUNNER_RTSP_BASELINE_UNAVAILABLE') from None
        return baseline

    def _read_netrunner_rtsp(self, reviewed_target, release_pins, check_view):
        self._require()
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        _, releases = self._netrunner_releases(target, release_pins)
        # Match the Industrial profile by the actual encoder binary.
        command = (
            "set -e; app=/ar8030soc/ar_ldy_gnd; config=/factory/config.json; "
            "test -f \"$app\"; test -f \"$config\"; test ! -L \"$config\"; "
            "encoder=$(sha256sum \"$app\"); "
            f'test "${{encoder%% *}}" = {_NETRUNNER_RTSP_ENCODER_SHA256} || exit 8; '
            "test \"$(wc -c < \"$config\")\" -le 65536; "
            "before=$(sha256sum \"$config\"); "
            "printf '%s\\n' \"${before%% *}\"; "
            "head -c 65537 \"$config\" | base64 | tr -d '\\n'; echo; "
            "after=$(sha256sum \"$config\"); printf '%s\\n' \"${after%% *}\""
        )
        with self.enrolled(target, key_type=None) as enrollment:
            check_view()
            enrollment.check()
            installed = self._transport.inspect_netrunner_tools(enrollment)
            if not any(pin['files'] == installed for pin in releases.values()):
                raise AccessDenied('NETRUNNER_INSTALLED_RELEASE_UNKNOWN')
            check_view()
            enrollment.check()
            reply = self._transport._run_reviewed_widget_command(enrollment, command, 20)
            enrollment.check()
            check_view()
        if reply.get('rc') == 8:
            raise AccessDenied('NETRUNNER_RTSP_PROFILE_UNSUPPORTED')
        output = reply.get('stdout')
        if reply.get('rc') != 0 or not isinstance(output, str) or len(output) > 87520:
            raise AccessDenied('NETRUNNER_RTSP_SETTINGS_UNAVAILABLE')
        lines = output.splitlines()
        if len(lines) != 3 or lines[0] != lines[2]:
            raise AccessDenied('NETRUNNER_RTSP_SETTINGS_UNAVAILABLE')

        def unique_fields(pairs):
            fields = dict(pairs)
            if len(fields) != len(pairs):
                raise ValueError('Duplicate encoder field')
            return fields

        try:
            raw = b64decode(lines[1], validate=True)
            if len(raw) > 65536 or hashlib.sha256(raw).hexdigest() != lines[0]:
                raise ValueError('Encoder settings digest mismatch')
            config = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_fields)
            if not isinstance(config, dict):
                raise ValueError('Invalid encoder settings')
        except (ValueError, RecursionError):
            raise AccessDenied('NETRUNNER_RTSP_SETTINGS_UNAVAILABLE') from None
        return config, lines[0]

    @staticmethod
    def _netrunner_rtsp_settings(config, digest):
        fields = {}
        for name, (lower, upper, default) in _NETRUNNER_RTSP_FIELDS.items():
            value = config.get(name)
            valid = type(value) is int and lower <= value <= upper
            fields[name] = {'present': name in config, 'valid': valid,
                            'startup_value': value if valid else default}
        return {'fields': fields, 'digest': digest, 'runtime_state': 'unknown'}

    def netrunner_view_save_rtsp(self, *, reviewed_target, release_pins, check_view, change):
        digest = change.get('digest')
        values = {name: change.get(name) for name in _NETRUNNER_RTSP_FIELDS}
        if (set(change) != {'digest', *_NETRUNNER_RTSP_FIELDS}
                or not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest)
                or any(type(values[name]) is not int or not lower <= values[name] <= upper
                       for name, (lower, upper, _) in _NETRUNNER_RTSP_FIELDS.items())):
            raise AccessDenied('NETRUNNER_RTSP_SETTINGS_INVALID')
        config, current = self._read_netrunner_rtsp(
            reviewed_target=reviewed_target, release_pins=release_pins, check_view=check_view)
        if current != digest:
            raise AccessDenied('NETRUNNER_RTSP_SETTINGS_CHANGED')
        if self._rtsp_baseline_db is not None:
            self._netrunner_rtsp_baseline(reviewed_target, original=config)
        updated = {**config, **values}
        return self._commit_netrunner_rtsp(
            reviewed_target=reviewed_target, release_pins=release_pins, check_view=check_view, digest=digest,
            config=config, updated=updated)

    def netrunner_view_restore_rtsp(self, *, reviewed_target, release_pins, check_view, digest):
        if not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest):
            raise AccessDenied('NETRUNNER_RTSP_SETTINGS_INVALID')
        config, current = self._read_netrunner_rtsp(
            reviewed_target=reviewed_target, release_pins=release_pins, check_view=check_view)
        if current != digest:
            raise AccessDenied('NETRUNNER_RTSP_SETTINGS_CHANGED')
        baseline = self._netrunner_rtsp_baseline(reviewed_target)
        updated = {name: value for name, value in config.items() if name not in _NETRUNNER_RTSP_FIELDS}
        updated.update(baseline)
        return self._commit_netrunner_rtsp(
            reviewed_target=reviewed_target, release_pins=release_pins, check_view=check_view, digest=digest,
            config=config, updated=updated)

    def _commit_netrunner_rtsp(self, *, reviewed_target, release_pins, check_view, digest, config, updated):
        # JSON equality preserves the distinction between true and 1.
        if json.dumps(config, sort_keys=True) == json.dumps(updated, sort_keys=True):
            return {**self._netrunner_rtsp_settings(config, digest), 'changed': False,
                    'baseline_available': self._rtsp_baseline_db is not None}
        try:
            payload = (json.dumps(updated, allow_nan=False, indent=2) + '\n').encode('ascii')
        except (ValueError, RecursionError):
            raise AccessDenied('NETRUNNER_RTSP_SETTINGS_INVALID') from None
        if len(payload) > 65536:
            raise AccessDenied('NETRUNNER_RTSP_SETTINGS_INVALID')
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        _, releases = self._netrunner_releases(target, release_pins)
        with self.enrolled(target, key_type=None) as enrollment:
            check_view()
            installed = self._transport.inspect_netrunner_tools(enrollment)
            if not any(pin['files'] == installed for pin in releases.values()):
                raise AccessDenied('NETRUNNER_INSTALLED_RELEASE_UNKNOWN')
            check_view()
            enrollment.check()
            reply = self._transport.save_netrunner_rtsp_settings(
                enrollment, _NETRUNNER_RTSP_ENCODER_SHA256, digest, payload)
            enrollment.check()
            check_view()
        if reply.get('rc') == 8:
            raise AccessDenied('NETRUNNER_RTSP_PROFILE_UNSUPPORTED')
        if reply.get('rc') == 9:
            raise AccessDenied('NETRUNNER_RTSP_SETTINGS_CHANGED')
        if reply.get('rc') == 10:
            raise AccessDenied('DEVICE_BUSY')
        wanted = hashlib.sha256(payload).hexdigest()
        if reply.get('rc') != 0 or reply.get('stdout', '').strip() != 'RTSP_ENCODER_SAVED:' + wanted:
            raise AccessDenied('NETRUNNER_RTSP_SAVE_UNCONFIRMED')
        saved_config, saved_digest = self._read_netrunner_rtsp(
            reviewed_target=reviewed_target, release_pins=release_pins, check_view=check_view)
        if saved_digest != wanted:
            raise AccessDenied('NETRUNNER_RTSP_SAVE_UNCONFIRMED')
        return {**self._netrunner_rtsp_settings(saved_config, saved_digest), 'changed': True,
                'baseline_available': self._rtsp_baseline_db is not None}

    @staticmethod
    def _netrunner_releases(target, release_pins):
        if not target.serial_number:
            raise AccessDenied('RECEIVER_IDENTITY_REQUIRED')

        family = reported_receiver_family(target.device_name)
        if family == 'pro':
            if (target.hardware, target.firmware) != ('Ascent-VRX-Pro-V3.0-1.0', 'Ascent_VRX_Pro_18_21_10'):
                raise AccessDenied('NETRUNNER_PROFILE_UNSUPPORTED')
            profile = 'pro-18.21.10'
        elif family == 'max':
            profile = 'max'
        else:
            raise AccessDenied('NETRUNNER_PROFILE_UNSUPPORTED')

        supported = {name: pin for name, pin in release_pins.items()
                     if pin.get('widget_id') == 'netrunner' and pin.get('profile', 'max') == profile}
        return profile, supported

    @staticmethod
    def _widget_target_document(target):
        return {'device_id': target.binding.receiver_identity, 'device_name': target.device_name,
                'serial_number': target.serial_number, 'hardware': target.hardware,
                'firmware': target.firmware, 'host': target.host, 'source_ip': target.source_ip}

    def legacy_max_inventory(self, *, reviewed_target, boot_id):
        """Inspect a suspected shared installation through the existing enrollment."""
        from .legacy_max import INSPECT, report
        self._require()
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        profile = resolve_receiver_profile(target.device_name, target.firmware)
        if (not target.serial_number or profile.get('status') != 'matched'
                or profile.get('definition_id') not in ('vrx.max.wf', 'vrx.max.hf')):
            raise AccessDenied('LEGACY_PROFILE_UNSUPPORTED')
        if not boot_id:
            raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
        with self.enrolled(target, key_type=None) as enrollment:
            enrollment.check()
            reply, session = self._read_widget_session(enrollment, target, INSPECT, 6)
            enrollment.check()
        if session.get('boot_id') != boot_id:
            raise AccessDenied('WIDGET_BOOT_CHANGED')
        if target.binding != self._selector.capture().binding:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        return report(reply)

    def receiver_storage(self, *, reviewed_target, boot_id):
        """Observe Max WF and HF capacity using the manager's exact receiver session."""
        self._require()
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        profile = resolve_receiver_profile(target.device_name, target.firmware)
        if not target.serial_number or profile.get('definition_id') not in ('vrx.max.wf', 'vrx.max.hf'):
            return None
        if not boot_id:
            raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
        with self.enrolled(target, key_type=None) as enrollment:
            enrollment.check()
            reply, session = self._read_widget_session(enrollment, target, _MAX_STORAGE_READ, 5)
            enrollment.check()
        if session.get('boot_id') != boot_id:
            raise AccessDenied('WIDGET_BOOT_CHANGED')
        if target.binding != self._selector.capture().binding:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        return _max_storage_report(reply)

    def vision_widget_operation(self, *, reviewed_target, boot_id, widget_id,
                                action='status', release_id=None, library=None, selection=None):
        """A bound, explicit operation on a previously provisioned visual host."""
        from . import vision_service
        self._require()
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        return vision_service.manage(self, target, reviewed_target, boot_id, widget_id,
                                     action, release_id, library, selection)

    def tracker_inventory(self, *, reviewed_target, boot_id):
        """Bind a release observation to the selected generation and receiver boot."""
        from .tracker_inventory import READ_STATUS, classify

        self._require()
        target = self._selector.capture()
        receiver = self._widget_target_document(target)
        if reviewed_target != (target.binding, receiver):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if not target.serial_number or resolve_receiver_profile(target.device_name, target.firmware).get('family') != 'max':
            raise AccessDenied('TRACKER_PROFILE_UNSUPPORTED')
        with self.enrolled(target, key_type=None) as enrollment:
            enrollment.check()
            reply, session = self._read_widget_session(enrollment, target, READ_STATUS, 10)
            enrollment.check()
        if not boot_id or session['boot_id'] != boot_id:
            raise AccessDenied('WIDGET_BOOT_CHANGED')
        if target.binding != self._selector.capture().binding:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        return classify(reply)

    def mapster_inventory(self, *, reviewed_target, boot_id):
        """Bind a release observation to the selected generation and receiver boot."""
        from .mapster_inventory import READ_STATUS, classify, supported_versions

        self._require()
        target = self._selector.capture()
        receiver = self._widget_target_document(target)
        if reviewed_target != (target.binding, receiver):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if not target.serial_number or not supported_versions(receiver):
            raise AccessDenied('MAPSTER_PROFILE_UNSUPPORTED')
        with self.enrolled(target, key_type=None) as enrollment:
            enrollment.check()
            reply, session = self._read_widget_session(enrollment, target, READ_STATUS, 10)
            enrollment.check()
        if not boot_id or session['boot_id'] != boot_id:
            raise AccessDenied('WIDGET_BOOT_CHANGED')
        if target.binding != self._selector.capture().binding:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        return classify(receiver, reply)

    def mapster_classic_inventory(self, *, reviewed_target, boot_id, library, action='status', stock=False,
                                  industrial_release=None):
        from .mapster_status import (
            CLASSIC_LOAD_ARCHIVE, CLASSIC_RESTORE_ARCHIVE, CLASSIC_STATUS_ARCHIVE, CLASSIC_UNLOAD_ARCHIVE,
            CLASSIC_STOCK_ABSENCE_COMMAND, classic_boot_guard, run_mapster_classic_stock_action,
            run_mapster_classic_industrial_reload, run_mapster_classic_industrial_unload, run_mapster_classic_inventory,
        )
        from .tracker_bench import support_source, verified_support_files
        from .mapster_status import (
            CLASSIC_PACKAGE, INDUSTRIAL_PACKAGE, INDUSTRIAL_START, INDUSTRIAL_RELEASE, SHARED_RELEASE,
            industrial_ready, industrial_paired, industrial_upgrade_ready, run_industrial_start,
        )

        guard = classic_boot_guard(boot_id)
        if reviewed_target != self.capture_mapster_view():
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        from .receiver_profiles import widget_dependency_plan
        plan = widget_dependency_plan(target.device_name, target.hardware, target.firmware)
        if not plan or plan['definition_id'] != 'vrx.classic':
            raise AccessDenied('MAPSTER_PROFILE_UNSUPPORTED')
        shared_release = industrial_release == SHARED_RELEASE
        industrial_start = industrial_release == INDUSTRIAL_START
        if action not in ('status', 'install', 'unload') and not (
                ((industrial_start or shared_release) and action == 'update')
                or (shared_release and action == 'recover')):
            raise AccessDenied('MAPSTER_ACTION_INVALID')
        if (industrial_release not in (None, INDUSTRIAL_START, INDUSTRIAL_RELEASE, SHARED_RELEASE)
                or industrial_release and (stock != shared_release or action == 'status')
                or industrial_start and action not in ('install', 'update')):
            raise AccessDenied('MAPSTER_ACTION_INVALID')
        try:
            from pathlib import Path
            source = support_source(library, INDUSTRIAL_PACKAGE)
            # A retained 1.2.6 can identify and unload its own shared installation.
            # Only the new package supplies the verified startup migration worker.
            prior_package = 'ascent-mapster-1.2.6.zip'
            prior_only = False
            if not (Path(library) / source).exists() and not (Path(library) / source).is_symlink():
                prior_only = ((action == 'status' or (shared_release and action == 'unload'))
                              and (Path(library) / prior_package).is_file())
            if prior_only:
                package = source = prior_package
            elif industrial_release or (Path(library) / source).exists() or (Path(library) / source).is_symlink():
                package = INDUSTRIAL_PACKAGE
            else:
                package = source = CLASSIC_PACKAGE
            archives = verified_support_files(library, source)
        except (OSError, ValueError):
            raise AccessDenied('MAPSTER_REVIEWED_PACKAGE_REQUIRED') from None
        with self.enrolled(target, key_type=None) as enrollment:
            def check():
                enrollment.check()
                if target.binding != self._selector.capture().binding:
                    raise AccessDenied('RECEIVER_BINDING_CHANGED')

            def execute(command, timeout):
                check()
                reply = self._transport._run_reviewed_widget_command(enrollment, guard + command, timeout)
                if reply.get("rc") == 87:
                    raise AccessDenied("WIDGET_BOOT_CHANGED")
                check()
                return reply

            from . import mapster_shared as shared
            from .mapster_status import shared_engine_transfer

            def shared_step(command, data=None):
                check()
                kwargs = {} if data is None else {'source_data': data}
                reply = self._transport._run_reviewed_widget_command(enrollment, command, 45, **kwargs)
                check()
                if reply.get('rc') == 87:
                    raise AccessDenied('WIDGET_BOOT_CHANGED')
                return reply

            def update_startup():
                from .picker_unload import CLASSIC_STARTUP_KIT, CLASSIC_STARTUP_WORKER
                startup = archives[CLASSIC_STARTUP_KIT], archives[CLASSIC_STARTUP_WORKER]
                check()
                changed = self._transport._provision_classic_widget_host(
                    enrollment, startup, boot_id, transition='upgrade')
                check()
                if changed.get('rc') == 70:
                    raise AccessDenied('WIDGET_BOOT_CHANGED')
                if changed.get('rc') != 0 or changed.get('stdout') != 'CLASSIC_WIDGET_STARTUP_VERIFIED\n':
                    raise AccessDenied('MAPSTER_CLASSIC_STARTUP_UNCONFIRMED')

            def shared_action(*, provision=False):
                if not stock:
                    raise AccessDenied('MAPSTER_CLASSIC_OWNERSHIP_UNVERIFIED')
                loading = action == 'install'
                command = shared.action_command(boot_id, action)
                data = shared_engine_transfer(archives) if loading else None
                if loading and not shared.verified_engine_transfer(command, data):
                    raise AccessDenied('MAPSTER_CLASSIC_STOCK_TRANSFER_UNVERIFIED')
                if provision:
                    from .picker_unload import CLASSIC_STARTUP_KIT, CLASSIC_STARTUP_WORKER
                    startup = (archives[CLASSIC_STARTUP_KIT], archives[CLASSIC_STARTUP_WORKER])
                    check()
                    reply = self._transport._provision_classic_widget_host(enrollment, startup, boot_id)
                    check()
                    if reply.get('rc') == 70:
                        raise AccessDenied('WIDGET_BOOT_CHANGED')
                    if reply.get('rc') != 0 or reply.get('stdout') != 'CLASSIC_WIDGET_HOST_READY\n':
                        raise AccessDenied('WIDGET_HOST_SETUP_UNCONFIRMED')
                if loading:
                    if not provision and shared_release:
                        update_startup()
                    attached = shared_step(shared.boot_command(boot_id))
                    if attached.get('rc') != 0 or attached.get('stdout') != 'SHARED_WIDGET_BOOT_ATTACHED\n':
                        raise AccessDenied('MAPSTER_CLASSIC_STARTUP_UNCONFIRMED')
                result = shared_step(command, data)
                expected = 'MAPSTER_SHARED_RUNNING\n' if loading else 'MAPSTER_SHARED_ABSENT\n'
                if result.get('rc') != 0 or result.get('stdout') != expected:
                    raise AccessDenied('MAPSTER_CLASSIC_ACTION_UNCONFIRMED')
                return dict(ok=True, state='stock_loaded' if loading else 'stock_unloaded',
                            runtime_active=loading, reboot_required=False)

            snapshot = shared_step(shared.inventory_command(boot_id))
            if (package == INDUSTRIAL_PACKAGE and snapshot.get('rc') == 5
                    and action in ('status', 'recover')):
                partial = shared_step(shared.interrupted_command(boot_id))
                if partial.get('rc') == 0 and partial.get('stdout') == 'STARTUP_INTERRUPTED\n':
                    if action == 'recover':
                        update_startup()
                        return dict(ok=True, state='startup_restored', reboot_required=True)
                    return dict(ok=True, state='startup_interrupted')
            if action == 'recover':
                raise AccessDenied('MAPSTER_CLASSIC_OWNERSHIP_UNVERIFIED')
            if snapshot.get('rc') != 3:
                if industrial_start:
                    raise AccessDenied('MAPSTER_CLASSIC_OWNERSHIP_UNVERIFIED')
                states = {'MAPSTER_SHARED_ABSENT\n': 'stock_unloaded',
                          'MAPSTER_SHARED_RUNNING\n': 'stock_loaded',
                          'MAPSTER_SHARED_PARTIAL\n': 'stock_staged'}
                state = states.get(snapshot.get('stdout'))
                if snapshot.get('rc') != 0 or state is None:
                    raise AccessDenied('MAPSTER_CLASSIC_OWNERSHIP_UNVERIFIED')
                if package == INDUSTRIAL_PACKAGE or prior_only or action != 'status':
                    pair = shared.shared_pair()
                    proof = shared_step(guard + pair.probe())
                    prior = shared.shared_pair(prior=True)
                    predecessors = (prior, shared.shared_pair(version='1.2.7'), shared.shared_pair(version='1.2.8'),
                                    shared.shared_pair(version=shared.SHARED_PREDECESSOR))
                    for candidate in predecessors:
                        if proof.get('stdout') == f'release {candidate.digest}\n':
                            pair = candidate
                    paired = proof.get('stdout') == f'release {pair.digest}\n'
                    upgradable = pair in predecessors
                    if proof.get('rc') != 0 or not (paired or proof.get('stdout') == 'release absent\n'):
                        raise AccessDenied('MAPSTER_PAIR_MISMATCH')
                    if prior_only and (not paired or pair != prior):
                        raise AccessDenied('MAPSTER_REVIEWED_PACKAGE_REQUIRED')
                    if paired and action == 'status':
                        proof = shared_step(guard + pair.verify(shared.ROOT))
                        if proof.get('rc') != 0 or proof.get('stdout') != 'RELEASE_VERIFIED\n':
                            raise AccessDenied('MAPSTER_PAIR_MISMATCH')
                    if shared_release and action == 'update':
                        if not paired or not upgradable or state != 'stock_loaded':
                            raise AccessDenied('MAPSTER_PAIR_MISMATCH')
                        verify = shared_step(guard + pair.verify(shared.ROOT))
                        if verify.get('rc') != 0 or verify.get('stdout') != 'RELEASE_VERIFIED\n':
                            raise AccessDenied('MAPSTER_PAIR_MISMATCH')
                        update_startup()
                        current = shared.shared_pair()
                        saved = shared_step(guard + current.commit(shared.ROOT, pair.digest))
                        if saved.get('rc') != 0 or saved.get('stdout') != 'RELEASE_COMMITTED\n':
                            raise AccessDenied('MAPSTER_PAIR_MISMATCH')
                        fresh = shared_step(guard + current.verify(shared.ROOT))
                        if fresh.get('rc') != 0 or fresh.get('stdout') != 'RELEASE_VERIFIED\n':
                            raise AccessDenied('MAPSTER_PAIR_MISMATCH')
                        return dict(ok=True, state=state, installed_version=current.version,
                                    runtime_active=True, reboot_required=True)
                    if action != 'status' and paired != (shared_release and action == 'unload'):
                        raise AccessDenied('MAPSTER_PAIR_MISMATCH')
                if action == 'status':
                    return dict(ok=True, state=state, stock_kit_verified=True,
                                shared_release=prior_only or (package == INDUSTRIAL_PACKAGE
                                                              and (paired or state == 'stock_unloaded')),
                                startup_update_supported=package == INDUSTRIAL_PACKAGE,
                                shared_version=pair.version if (prior_only or package == INDUSTRIAL_PACKAGE)
                                and paired else None,
                                runtime_active=state == 'stock_loaded')
                if shared_release:
                    if action == 'unload':
                        verified = shared_step(guard + pair.verify(shared.ROOT))
                        if verified.get('rc') != 0 or verified.get('stdout') != 'RELEASE_VERIFIED\n':
                            raise AccessDenied('MAPSTER_PAIR_MISMATCH')
                    elif state != 'stock_unloaded':
                        raise AccessDenied('MAPSTER_CLASSIC_OWNERSHIP_UNVERIFIED')
                result = shared_action()
                if shared_release:
                    cmd = pair.remove(shared.ROOT) if action == 'unload' else pair.commit(shared.ROOT, create_only=True)
                    done = shared_step(guard + cmd)
                    if done.get('rc') != 0:
                        raise AccessDenied('MAPSTER_PAIR_MISMATCH')
                return result

            status = archives[CLASSIC_STATUS_ARCHIVE]
            if industrial_start and action == 'update':
                report = run_mapster_classic_inventory(status, execute)
                if (report.get('ok') is not True or report.get('state') != 'legacy_running'
                        or industrial_paired(execute, loaded=False)):
                    raise AccessDenied('MAPSTER_CLASSIC_OWNERSHIP_UNVERIFIED')
                data = shared.upgrade_payload(library, archives)
                return shared.upgrade(boot_id, data, shared_step)
            if industrial_start:
                def migration_stage(transfer, command, timeout):
                    check()
                    reply = self._transport._migrate_classic_mapster(
                        enrollment, transfer, command, timeout, boot_id=boot_id)
                    check()
                    return reply
                return run_industrial_start(archives, execute, migration_stage)
            if action == 'status':
                report = run_mapster_classic_inventory(status, execute)
                if report.get('ok') is True and report.get('state') in ('loaded', 'unloaded'):
                    paired = industrial_paired(execute, loaded=report['state'] == 'loaded')
                    if paired:
                        return {**report, 'industrial_paired': True,
                                'installed_version': '1.2.6' if report['state'] == 'loaded' else None,
                                'missing_pair': package != INDUSTRIAL_PACKAGE}
                if (package == INDUSTRIAL_PACKAGE and report.get('ok') is True
                        and report.get('state') == 'legacy_running'):
                    try:
                        shared.upgrade_payload(library, archives)
                    except (OSError, ValueError, AccessDenied):
                        return report
                    return {**report, 'industrial_upgrade_ready': (
                        not industrial_paired(execute, loaded=False) and industrial_upgrade_ready(execute))}
                if (package == INDUSTRIAL_PACKAGE and report.get('ok') is True
                        and report.get('state') in ('legacy_stopped', 'migrated_stopped')):
                    industrial_paired(execute, loaded=False)
                    return {**report, 'industrial_ready': industrial_ready(execute)}
                if report.get('ok') is True and report.get('state') in ('stock_loaded', 'stock_unloaded', 'stock_staged'):
                    return {**report, 'stock_kit_verified': True}
                if report.get('error') == 'MAPSTER_CLASSIC_INVENTORY_UNVERIFIED':
                    absent = execute(CLASSIC_STOCK_ABSENCE_COMMAND, 10)
                    if absent.get('rc') == 0 and absent.get('stdout') == 'MAPSTER_CLASSIC_RUNTIME_ABSENT\n':
                        return {'ok': True, 'state': 'stock_absent', 'stock_kit_verified': True,
                                'shared_release': package == INDUSTRIAL_PACKAGE}
                return report
            if shared_release:
                # No shared host exists. Never fall through to a legacy reload
                # or overwrite a retained receipt for a different installation.
                if action != 'install':
                    raise AccessDenied('MAPSTER_CLASSIC_OWNERSHIP_UNVERIFIED')
                absent = execute(CLASSIC_STOCK_ABSENCE_COMMAND, 10)
                if absent.get('rc') != 0 or absent.get('stdout') != 'MAPSTER_CLASSIC_RUNTIME_ABSENT\n':
                    raise AccessDenied('MAPSTER_CLASSIC_OWNERSHIP_UNVERIFIED')
                pair = shared.shared_pair()
                proof = shared_step(guard + pair.probe())
                if proof.get('rc') != 0 or proof.get('stdout') != 'release absent\n':
                    raise AccessDenied('MAPSTER_PAIR_MISMATCH')
                result = shared_action(provision=True)
                receipt = shared_step(guard + pair.commit(shared.ROOT, create_only=True))
                if receipt.get('rc') != 0 or receipt.get('stdout') != 'RELEASE_COMMITTED\n':
                    raise AccessDenied('MAPSTER_PAIR_MISMATCH')
                return result
            if stock:
                def stock_stage(program, transfer, command, timeout):
                    check()
                    reply = self._transport._stage_stock_classic_mapster(
                        enrollment, program, transfer, command, timeout, boot_id=boot_id)
                    check()
                    return reply

                return run_mapster_classic_stock_action(status, archives, execute, stock_stage, action=action,
                                                        fresh_install=lambda: shared_action(provision=True))
            if industrial_paired(execute, loaded=action == 'unload') != (industrial_release == INDUSTRIAL_RELEASE):
                raise AccessDenied('MAPSTER_PAIR_MISMATCH')
            load, restore = archives[CLASSIC_LOAD_ARCHIVE], archives[CLASSIC_RESTORE_ARCHIVE]
            if action == 'unload':
                return run_mapster_classic_industrial_unload(status, archives[CLASSIC_UNLOAD_ARCHIVE],
                                                             load, restore, execute)

            def stage(transfer, command, timeout):
                check()
                reply = self._transport._restore_reviewed_classic_mapster(
                    enrollment, transfer, command, timeout, boot_id=boot_id)
                check()
                return reply

            return run_mapster_classic_industrial_reload(status, load, restore, execute, stage)

    def mapster_max_operation(self, *, reviewed_target, boot_id, library, action=None, release_id=None):
        """Observe or change only the approved engine on the selected shared platform."""
        from .mapster_lifecycle import max_inventory, run_max_lifecycle
        from .mapster_status import mapster_pair

        self._require()
        target = self._selector.capture()
        receiver = self._widget_target_document(target)
        if not target.serial_number or reviewed_target != (target.binding, receiver):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if action not in (None, 'install', 'unload', 'update', 'rollback'):
            raise AccessDenied('MAPSTER_ACTION_UNSUPPORTED')
        with self.enrolled(target, key_type=None) as enrollment:
            def check():
                enrollment.check()
                if target.binding != self._selector.capture().binding:
                    raise AccessDenied('RECEIVER_BINDING_CHANGED')

            def execute(command, timeout, *, source_data=None):
                check()
                options = {} if source_data is None else {'source_data': source_data}
                result = self._transport._run_reviewed_widget_command(enrollment, command, timeout, **options)
                check()
                return result

            if action is None:
                return max_inventory(receiver, execute, boot_id=boot_id)
            try:
                if action == 'rollback':
                    if not isinstance(release_id, str) or not release_id.startswith('mapster-max-'):
                        raise AccessDenied('MAPSTER_STATE_CHANGED')
                    desktop, package = mapster_pair(library, rollback_to=release_id.removeprefix('mapster-max-'))
                else:
                    desktop, package = mapster_pair(library)
            except (OSError, ValueError) as exc:
                raise AccessDenied('MAPSTER_REVIEWED_PACKAGE_REQUIRED') from exc
            if release_id is None:
                raise AccessDenied('MAPSTER_STATE_CHANGED')
            return run_max_lifecycle(receiver, 'load' if action == 'install' else action,
                                     desktop, package, execute, boot_id=boot_id, release_id=release_id)

    def local_widget_profile(self, selection, prior, check):
        """Read public model facts only. The binding and boot stay in host memory."""
        self._require()
        target = self._selector.capture()
        binding = target.binding
        if (binding.selection_epoch != selection or
                (prior is not None and (prior[0] is not self or prior[1] != binding))):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        check()
        actual, session = self.widget_manager_session(reviewed_target=self._widget_target_document(target))
        scope = (self, binding, session['boot_id'])
        check()
        self._require()
        if (binding != actual or self._selector.capture() != target or
                (prior is not None and scope != prior)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        fields = self._widget_profile(target, session)
        profile = fields.get('receiver_profile', {})
        if profile.get('status') not in ('matched', 'unqualified_firmware'):
            raise AccessDenied('RECEIVER_PROFILE_UNAVAILABLE')
        result = {key: profile[key] for key in ('status', 'family', 'variant', 'definition_revision')}
        facts = fields.get('receiver_hardware', {}).get('facts', [])
        public = {'soc', 'soc_family', 'baseband', 'baseband_family', 'baseband_module',
                  'baseband_stack', 'uart', 'wifi_chipset', 'wifi_module', 'wifi_module_family'}
        result['facts'] = [{key: fact[key] for key in ('kind', 'value', 'role') if key in fact}
                           for fact in facts if fact['kind'] in public]
        return scope, result

    def widget_manager_session(self, *, reviewed_target=None):
        """Read the selected receiver's boot identity through its existing enrollment."""
        self._require()
        target = self._selector.capture()
        if reviewed_target is not None and reviewed_target != self._widget_target_document(target):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        with self.enrolled(target, key_type=None) as enrollment:
            reply, session = self._read_widget_session(enrollment, target, ':', 5)
            enrollment.check()
        if reply.get('rc') != 0 or not session['boot_id']:
            raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
        return target.binding, session

    @staticmethod
    def _netrunner_recovery_offer(supported, pending, observed):
        """An interrupted receiver transaction cannot authorize a new release."""
        from .widget_sdk import PackageInvalid, recover_dependencies

        tx, _, _, before, wanted = pending[:5]
        approved = [key for key, pin in supported.items() if pin['files'] == wanted]
        if (len(approved) != 1 or before == wanted or set(observed) != set(wanted) or
                (before and not any(pin['files'] == before for pin in supported.values()))):
            return None
        try:
            recover_dependencies({'netrunner': before} if before else {}, before, before,
                                 'netrunner', wanted, {k: v for k, v in observed.items() if v is not None})
        except PackageInvalid:
            return None
        release = approved[0]
        return {'id': release + '@' + tx, 'version': supported[release]['version'], 'action': 'recover'}

    _NETRUNNER_COMPONENT_ROOT = '/usrdata/ascent/netrunner'

    def _netrunner_receipt(self, enrollment, pairs, boot_id, *, removed=False):
        """Never infer a paired release from a local file or a version string."""
        if not pairs:
            return None
        reply = self._netrunner_unload_step(enrollment, next(iter(pairs.values())).probe(), 8, boot_id)
        if reply.get('rc') == 0 and reply.get('stdout') == 'release absent\n':
            return None
        pair = next((p for p in pairs.values() if reply.get('stdout') == f'release {p.digest}\n'), None)
        if reply.get('rc') != 0 or pair is None:
            raise AccessDenied('NETRUNNER_RECEIPT_UNVERIFIED')
        if not removed:
            reply = self._netrunner_unload_step(enrollment, pair.verify(self._NETRUNNER_COMPONENT_ROOT), 10, boot_id)
            if reply.get('rc') != 0 or reply.get('stdout') != 'RELEASE_VERIFIED\n':
                raise AccessDenied('NETRUNNER_RECEIPT_UNVERIFIED')
        return pair

    def _write_netrunner_receipt(self, enrollment, pairs, previous, wanted, boot_id):
        """Compare, commit and independently verify under the same selected boot."""
        if not boot_id:
            raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
        from .receiver_ssh import netrunner_writer_guard
        root = self._NETRUNNER_COMPONENT_ROOT
        if wanted:
            body = wanted.commit(root, previous.digest if previous else 'absent')
            expected = 'RELEASE_COMMITTED'
        else:
            body = previous.remove(root)
            expected = 'RELEASE_REMOVED'
        # The remover may have deleted an empty tools directory. Its absence
        # and that of all managed files must still be proved before clearing.
        command = f"""set -eu
root={root}
{netrunner_writer_guard(root)}
test ! -L "$root"
if test -e "$root"; then
    test "$(readlink -f "$root")" = "$root"
    test ! -e "$root/.install-lock"
    test ! -L "$root/.install-lock"
fi
(
{body}
)
"""
        reply = self._netrunner_unload_step(enrollment, command, 15, boot_id)
        if (reply.get('rc') != 0 or reply.get('stdout') != expected + '\n'
                or self._netrunner_receipt(enrollment, pairs, boot_id) != wanted):
            raise AccessDenied('NETRUNNER_RECEIPT_UNCONFIRMED')

    def _netrunner_status_receipt(self, enrollment, pairs):
        """Probe and verify the matching release in one read-only status request."""
        # Only host-approved digests select a verifier. Each verifier re-reads
        # the receipt before hashing the payload, even after a successful probe.
        probe = next(iter(pairs.values())).probe()
        command = ['set -eu', 'observed=$(', probe, ')', 'echo "$observed"',
                   'case "$observed" in', '"release absent") ;;']
        for pair in pairs.values():
            command.extend([f'"release {pair.digest}")', pair.verify(self._NETRUNNER_COMPONENT_ROOT), ';;'])
        command.extend(['*) exit 1 ;;', 'esac'])
        reply = self._netrunner_unload_step(enrollment, '\n'.join(command), 10, None)
        if reply.get('rc') == 0:
            if reply.get('stdout') == 'release absent\n':
                return None
            for pair in pairs.values():
                if reply.get('stdout') == f'release {pair.digest}\nRELEASE_VERIFIED\n':
                    return pair
        raise AccessDenied('NETRUNNER_RECEIPT_UNVERIFIED')

    def netrunner_widget_status(self, *, library, release_pins):
        from .tracker_bench import imported_netrunner_pair, netrunner_pairs

        target = self._selector.capture()
        report = self._netrunner_component_status(library=library, release_pins=release_pins)
        if (target.binding != self._selector.capture().binding
                or report['receiver'] != self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if 'classic_handoff_verified' in report or report.get('recovery_required') or 'files_present' not in report:
            return report
        profile, supported = self._netrunner_releases(target, release_pins)
        release, pairs = netrunner_pairs(profile, supported)
        if not pairs:
            return report
        installed = report['installed_version']
        try:
            with self.enrolled(target, key_type=None) as enrollment:
                if report['files_present']:
                    current = self._netrunner_status_receipt(enrollment, pairs)
                else:
                    current = self._netrunner_receipt(enrollment, pairs, None, removed=True)
            if current and not report['files_present']:
                return dict(report, recovery_required=True, available_releases=[
                    dict(id=release + '@clear', version=current.version, action='recover')])
            if current and installed != current.component_version:
                raise AccessDenied('NETRUNNER_RECEIPT_UNVERIFIED')
        except AccessDenied as exc:
            if str(exc) != 'NETRUNNER_RECEIPT_UNVERIFIED':
                raise
            return dict(report, installed_version=None, recovery_required=True, available_releases=[])
        try:
            wanted = imported_netrunner_pair(library, release_pins, pairs)
        except (OSError, ValueError):
            wanted = None
            report['package_error'] = 'NETRUNNER_RELEASE_UNVERIFIED'
            report['available_releases'] = [item for item in report['available_releases']
                                            if item['action'] == 'unload']
        if installed:
            report['importable_upgrades'] = [pair.version for pair in pairs.values()
                                             if pair.component_version == installed and
                                             (not current or self._netrunner_newer(pair, current))]
        # A payload transition needs both imports for recovery. Apply checks
        # again because the library can change between listing and selection.
        source_present = True if wanted and wanted == current else None

        def can_switch(candidate):
            nonlocal source_present
            if not current or candidate.files == current.files:
                return True
            if source_present is None:
                source = {name: pair for name, pair in pairs.items() if pair == current}
                try:
                    source_present = imported_netrunner_pair(library, release_pins, source) == current
                except (OSError, ValueError):
                    source_present = False
                if not source_present:
                    report['package_error'] = 'NETRUNNER_RELEASE_UNVERIFIED'
            return source_present

        offers = report['available_releases']
        if current:
            report.update(installed_version=current.version, component_version=installed)
            installed_component = self._netrunner_component_for_pair(current, supported)
            offers[:] = [dict(id=installed_component, version=current.version, action='unload')]
            prior = {name: pair for name, pair in pairs.items()
                     if self._netrunner_newer(current, pair)}
            if prior:
                try:
                    retained = imported_netrunner_pair(library, release_pins, prior)
                except (OSError, ValueError):
                    retained = None
                    report['package_error'] = 'NETRUNNER_RELEASE_UNVERIFIED'
                if retained and can_switch(retained):
                    offers.append(dict(id=release + '@' + retained.version, version=retained.version,
                                       action='rollback'))
        if wanted and (not current or self._netrunner_newer(wanted, current)):
            eligible = (not report['files_present'] or installed is not None)
            if eligible and can_switch(wanted):
                offers[:] = [entry for entry in offers if entry['action'] in ('unload', 'rollback')]
                offers.append(dict(id=release + '@' + wanted.version, version=wanted.version,
                                   action='update' if installed else 'install'))
        return report

    @staticmethod
    def _netrunner_component_for_pair(pair, supported):
        matches = [key for key, pin in supported.items()
                   if pin['version'] == pair.component_version and pin['files'] == pair.files]
        if len(matches) != 1:
            raise AccessDenied('NETRUNNER_RELEASE_NOT_APPROVED')
        return matches[0]

    @staticmethod
    def _netrunner_newer(wanted, current):
        return tuple(map(int, wanted.version.split('.'))) > tuple(map(int, current.version.split('.')))

    def _netrunner_component_status(self, *, library, release_pins):
        from .widget_sdk import PackageInvalid, read_release_payload
        from .tracker_bench import netrunner_unified_release

        self._require()
        target = self._selector.capture()
        if reported_receiver_family(target.device_name) == 'classic' and target.serial_number:
            with self.enrolled(target, key_type=None) as enrollment:
                handoff = self._read_netrunner_classic_handoff(enrollment)
            from .service_dependencies import storage_checks
            report = {'receiver': self._widget_target_document(target), 'installed_version': None,
                      'widget_storage': storage_checks(handoff),
                      'classic_handoff_verified': handoff.get('wifi_assets') == 'verified',
                      'available_releases': [], 'release_archives': []}
            if netrunner_card.supported(target):
                return netrunner_card.offers(report, handoff, library, release_pins)
            return report
        _, supported = self._netrunner_releases(target, release_pins)
        root = Path(library)
        with self.enrolled(target, key_type=None) as enrollment:
            try:
                observed, pending = self._transport.inspect_netrunner_installation(enrollment)
            except AccessDenied as error:
                if str(error) not in ('NETRUNNER_INVENTORY_UNVERIFIED', 'NETRUNNER_RECOVERY_INVALID'):
                    raise
                enrollment.check()
                # A broken NetRunner inventory must not suppress sibling observations.
                return {'receiver': self._widget_target_document(target), 'installed_version': None,
                        'files_present': None, 'recovery_required': True,
                        'release_archives': [], 'available_releases': []}
            enrollment.check()
        if pending:
            offer = self._netrunner_recovery_offer(supported, pending, observed)
            return {'receiver': self._widget_target_document(target), 'installed_version': None,
                    'files_present': True, 'recovery_required': True, 'release_archives': [],
                    'available_releases': [offer] if offer else []}
        installed = next((pin['version'] for pin in supported.values() if pin['files'] == observed), None)
        present = any(digest is not None for digest in observed.values())
        available = []
        archives = []
        for release_id, pin in supported.items():
            try:
                read_release_payload(root / (release_id + '.zip'),
                                     archive_digest=pin['sha256'], file_digests=pin['files'])
                archive_state = 'verified'
            except FileNotFoundError:
                try:
                    archive_state = ('verified' if netrunner_unified_release(root, release_id, release_pins)
                                     is not None else 'missing')
                except (OSError, PackageInvalid):
                    archive_state = 'invalid'
            except (OSError, PackageInvalid):
                archive_state = 'invalid'
            archives.append({'id': release_id, 'version': pin['version'], 'state': archive_state})
            if pin['version'] == installed:
                available.append({'id': release_id, 'version': installed, 'action': 'unload'})
                continue
            if archive_state != 'verified':
                continue
            if not present:
                action = 'install'
            elif installed:
                requested = tuple(map(int, pin['version'].split('.')))
                previous = tuple(map(int, installed.split('.')))
                action = 'update' if requested > previous else 'rollback'
            else:
                continue
            available.append({'id': release_id, 'version': pin['version'], 'action': action})
        return {'receiver': self._widget_target_document(target), 'installed_version': installed,
                'files_present': present, 'available_releases': available, 'release_archives': archives}

    def apply_netrunner_widget_action(self, *, reviewed_target, library, release_id, release_pins, action,
                                      expected_boot_id=None, expected_binding=None):
        self._require()
        if expected_boot_id is not None and (not isinstance(expected_boot_id, str) or
                not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', expected_boot_id)):
            raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
        target = self._selector.capture()
        if ((expected_binding is not None and target.binding != expected_binding)
                or reviewed_target != self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if reported_receiver_family(target.device_name) == 'classic':
            return netrunner_card.apply(self, target, expected_binding, library, release_pins,
                                        release_id, action, expected_boot_id)
        from .tracker_bench import imported_netrunner_pair, netrunner_pairs
        profile, supported = self._netrunner_releases(target, release_pins)
        component, pairs = netrunner_pairs(profile, supported)
        if pairs and action == 'recover' and release_id == component + '@clear':
            with self.enrolled(target, key_type=None) as enrollment:
                current = self._netrunner_receipt(enrollment, pairs, expected_boot_id, removed=True)
                if not current:
                    raise AccessDenied('NETRUNNER_RECOVERY_CONFLICT')
                self._write_netrunner_receipt(enrollment, pairs, current, None, expected_boot_id)
                return secrets.token_hex(8)

        current = wanted = None
        if pairs and action != 'recover':
            if not expected_boot_id:
                raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
            if action in ('install', 'update', 'rollback') and isinstance(release_id, str) and '@' in release_id:
                candidates = pairs
                if action == 'rollback':
                    candidates = {name: pair for name, pair in pairs.items()
                                  if release_id == component + '@' + pair.version}
                try:
                    wanted = imported_netrunner_pair(library, release_pins, candidates)
                except (OSError, ValueError) as exc:
                    raise AccessDenied('NETRUNNER_RELEASE_UNVERIFIED') from exc
                if not wanted or release_id != component + '@' + wanted.version:
                    raise AccessDenied('NETRUNNER_RELEASE_NOT_APPROVED')
                release_id = self._netrunner_component_for_pair(wanted, supported)
        if action in ('install', 'update', 'rollback'):
            from .tracker_bench import prepare_netrunner_unified_release
            from .widget_sdk import read_release_payload
            pin = supported.get(release_id) if isinstance(release_id, str) else None
            if pin is None:
                raise AccessDenied('NETRUNNER_RELEASE_NOT_APPROVED')
            archive = Path(library) / (release_id + '.zip')
            try:
                read_release_payload(archive, archive_digest=pin['sha256'], file_digests=pin['files'])
            except FileNotFoundError:
                prepare_netrunner_unified_release(library, release_id, release_pins)
        if pairs and action != 'recover':
            with self.enrolled(target, key_type=None) as enrollment:
                current = self._netrunner_receipt(enrollment, pairs, expected_boot_id)
                if wanted and action == 'rollback':
                    if not current or not self._netrunner_newer(current, wanted):
                        raise AccessDenied('NETRUNNER_RELEASE_DIRECTION_INVALID')
                elif current and action != 'unload' and (
                        not wanted or action != 'update' or not self._netrunner_newer(wanted, current)):
                    raise AccessDenied('NETRUNNER_RELEASE_DIRECTION_INVALID')
                if wanted and action in ('update', 'rollback'):
                    observed = self._transport.inspect_netrunner_tools(enrollment)
                    enrollment.check()
                    if observed == wanted.files:
                        # Identical payload: change only the release record. No
                        # service restart, startup edit or Wi-Fi interruption.
                        self._write_netrunner_receipt(enrollment, pairs, current, wanted, expected_boot_id)
                        return secrets.token_hex(8)
                    if current:
                        if observed != current.files:
                            raise AccessDenied('NETRUNNER_RECEIPT_UNVERIFIED')
                        # Require the actual source ZIP as a rollback destination
                        # before switching the receiver to another tool set.
                        retained = {k: p for k, p in pairs.items() if p == current}
                        try:
                            if imported_netrunner_pair(library, release_pins, retained) != current:
                                raise AccessDenied('NETRUNNER_RELEASE_UNVERIFIED')
                        except (OSError, ValueError):
                            raise AccessDenied('NETRUNNER_RELEASE_UNVERIFIED') from None
                        verified = read_release_payload(archive, archive_digest=pin['sha256'],
                                                        file_digests=pin['files'])
                        transaction = self._install_netrunner_tools(
                            enrollment, verified, pin['files'], observed, expected_boot_id=expected_boot_id,
                            transition=(current, wanted))
                        self._verify_netrunner_boot(enrollment, target, expected_boot_id)
                        if self._netrunner_receipt(enrollment, pairs, expected_boot_id) != wanted:
                            raise AccessDenied('NETRUNNER_RECEIPT_UNCONFIRMED')
                        return transaction
        if action == 'recover':
            if not expected_boot_id:
                raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
            _, supported = self._netrunner_releases(target, release_pins)
            with self.enrolled(target, key_type=None) as enrollment:
                observed, pending = self._transport.inspect_netrunner_installation(enrollment)
                enrollment.check()
                offer = pending and self._netrunner_recovery_offer(supported, pending, observed)
                if not offer or offer['id'] != release_id:
                    raise AccessDenied('NETRUNNER_RECOVERY_CONFLICT')
                options = {}
                if len(pending) == 7:
                    registered = {p.digest: p for p in pairs.values()}
                    if not all(pin in registered for pin in pending[5:]):
                        raise AccessDenied('NETRUNNER_RECOVERY_CONFLICT')
                    options['transition'] = tuple(registered[pin] for pin in pending[5:])
                self._transport.recover_netrunner_stage(enrollment, pending=pending,
                    observed=observed, expected_boot_id=expected_boot_id, **options)
                enrollment.check()
                active = self._transport.inspect_netrunner_tools(enrollment)
                enrollment.check()
                self._verify_netrunner_boot(enrollment, target, expected_boot_id)
                if active != pending[4]:
                    raise AccessDenied('NETRUNNER_ACTIVATION_UNCONFIRMED')
                return pending[0]
        resume_payload = None
        if action in ('install', 'unload') and expected_boot_id:
            profile, supported = self._netrunner_releases(target, release_pins)
            pin = supported.get(release_id) if isinstance(release_id, str) else None
            if profile == 'max' and pin and pin.get('startup_sha256'):
                with self.enrolled(target, key_type=None) as enrollment:
                    policy = self._transport.netrunner_ap_state(enrollment,
                        startup_digest=pin['startup_sha256'], expected_boot_id=expected_boot_id)
                if policy != 'NONE':
                    if (policy, action) not in (('SAVED', 'install'), ('ACTIVE', 'unload')):
                        raise AccessDenied('NETRUNNER_STARTUP_UNVERIFIED')
                    from .tracker_bench import netrunner_startup_payload, netrunner_unified_release
                    from .widget_sdk import read_release_payload
                    try:
                        resume_payload = netrunner_startup_payload(library, pin)
                        if action == 'unload':
                            archive = Path(library) / (release_id + '.zip')
                            try:
                                read_release_payload(archive, archive_digest=pin['sha256'], file_digests=pin['files'])
                            except FileNotFoundError:
                                if netrunner_unified_release(Path(library), release_id, release_pins) is None:
                                    raise AccessDenied('WIDGET_DOWNLOAD_REQUIRED')
                    except (ValueError, OSError, subprocess.SubprocessError):
                        raise AccessDenied('NETRUNNER_STARTUP_UNVERIFIED') from None
        if action == 'unload':
            _, supported = self._netrunner_releases(target, release_pins)
            pin = supported.get(release_id) if isinstance(release_id, str) else None
            if pin is None:
                raise AccessDenied('NETRUNNER_RELEASE_NOT_APPROVED')
            transaction = secrets.token_hex(8)
            with self.enrolled(target, key_type=None) as enrollment:
                observed = self._transport.inspect_netrunner_tools(enrollment)
                enrollment.check()
                if observed != pin['files']:
                    raise AccessDenied('NETRUNNER_INSTALLED_RELEASE_UNKNOWN')
                guard = {'expected_boot_id': expected_boot_id} if expected_boot_id is not None else {}
                self._settle_netrunner_ap_before_unload(enrollment, **guard)
                self._clear_netrunner_client_address_before_unload(enrollment, **guard)
                self._transport.remove_netrunner(
                    enrollment, transaction=transaction, expected_files=observed,
                    approved_backups=[entry['files'] for entry in supported.values()],
                    startup_hashes=[entry['startup_sha256'] for entry in supported.values() if 'startup_sha256' in entry],
                    **guard, **({'resume_ap': True} if resume_payload else {}))
                enrollment.check()
                remaining = self._transport.inspect_netrunner_tools(enrollment)
                enrollment.check()
                self._verify_netrunner_boot(enrollment, target, expected_boot_id)
                if remaining != dict.fromkeys(pin['files']):
                    raise AccessDenied('NETRUNNER_REMOVAL_UNCONFIRMED')
                if current:
                    self._write_netrunner_receipt(enrollment, pairs, current, None, expected_boot_id)
            return transaction
        transaction = self.apply_selected_netrunner_download(expected_binding=target.binding, key_type=None,
            library=library, release_id=release_id, release_pins=release_pins, action=action,
            expected_boot_id=expected_boot_id)

        if resume_payload:
            with self.enrolled(target, key_type=None) as enrollment:
                self._transport.resume_netrunner_ap(enrollment, payload=resume_payload, pin=pin,
                    expected_boot_id=expected_boot_id)
                self._verify_netrunner_boot(enrollment, target, expected_boot_id)
        if wanted:
            with self.enrolled(target, key_type=None) as enrollment:
                self._write_netrunner_receipt(enrollment, pairs, current, wanted, expected_boot_id)
        return transaction

    def _verify_netrunner_boot(self, enrollment, target, expected_boot_id):
        if expected_boot_id is None:
            return
        reply, session = self._read_widget_session(enrollment, target, ':', 5)
        enrollment.check()
        if reply.get('rc') != 0 or not session.get('boot_id'):
            raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
        if session['boot_id'] != expected_boot_id:
            raise AccessDenied('WIDGET_BOOT_CHANGED')

    def _netrunner_unload_step(self, enrollment, command, timeout, expected_boot_id):
        from .receiver_ssh import check_netrunner_boot_reply, netrunner_boot_guard
        enrollment.check()
        result = self._transport._run_reviewed_widget_command(
            enrollment, netrunner_boot_guard(expected_boot_id) + command, timeout)
        enrollment.check()
        check_netrunner_boot_reply(result.get('stdout'))
        return result

    def _settle_netrunner_ap_before_unload(self, enrollment, *, expected_boot_id=None):
        command = (
            'root=/tmp/ascent-netrunner-ap-v1; '
            'if [ -e "$root" ] || [ -L "$root" ]; then echo NETRUNNER_AP_PRESENT; '
            'else echo NETRUNNER_AP_ABSENT; fi'
        )
        result = self._netrunner_unload_step(enrollment, command, 5, expected_boot_id)
        if result.get('rc') != 0:
            raise AccessDenied('NETRUNNER_AP_OWNERSHIP_UNVERIFIED')
        state = result.get('stdout')
        if state == 'NETRUNNER_AP_PRESENT\n':
            self._stop_enrolled_netrunner_ap(enrollment, expected_boot_id=expected_boot_id)
        elif state != 'NETRUNNER_AP_ABSENT\n':
            raise AccessDenied('NETRUNNER_AP_OWNERSHIP_UNVERIFIED')

    _NETRUNNER_CLEAR_CLIENT_ADDRESS = r"""clear_client_address() {
    owned=$(ip -o -4 addr show label wlan0:ascent) || return 1
    [ -n "$owned" ] || return 0
    current=$(ip -o -4 addr show dev wlan0) || return 1
    # Linux can remove sibling addresses when deleting a primary address.
    [ "$owned" = "$current" ] || return 1
    ip -4 addr flush dev wlan0 label wlan0:ascent || return 1
    remaining=$(ip -o -4 addr show label wlan0:ascent) || return 1
    [ -z "$remaining" ]
}
"""

    def _clear_netrunner_client_address_before_unload(self, enrollment, *, expected_boot_id=None):
        command = self._NETRUNNER_CLEAR_CLIENT_ADDRESS + (
            'clear_client_address && echo NETRUNNER_OWNED_ADDRESS_CLEARED')
        result = self._netrunner_unload_step(enrollment, command, 6, expected_boot_id)
        if result.get('rc') != 0 or result.get('stdout') != 'NETRUNNER_OWNED_ADDRESS_CLEARED\n':
            raise AccessDenied('NETRUNNER_ADDRESS_CLEANUP_UNCONFIRMED')

    def _stop_enrolled_netrunner_ap(self, enrollment, *, expected_boot_id=None):
        result = self._netrunner_unload_step(enrollment, self._NETRUNNER_STOP_AP, 15, expected_boot_id)
        if result.get('rc') == 11:
            raise AccessDenied('NETRUNNER_AP_OWNERSHIP_UNVERIFIED')
        if result.get('rc') != 0 or result.get('stdout') != 'NETRUNNER_AP_STOPPED\n':
            raise AccessDenied('NETRUNNER_AP_STOP_UNCONFIRMED')

    _NETRUNNER_STOP_AP = r"""set -eu
root=/tmp/ascent-netrunner-ap-v1
[ -d "$root" ] && [ ! -L "$root" ] || exit 11
[ -f "$root/started" ] && [ ! -L "$root/started" ] || exit 11
grep -qx NETRUNNER_AP_STARTED "$root/started" || exit 11
owned_pid() {
    file="$root/$1.pid"
    if [ ! -e "$file" ] && [ ! -L "$file" ]; then return 0; fi
    [ -f "$file" ] && [ ! -L "$file" ] || return 1
    read -r pid < "$file" || return 1
    case "$pid" in ''|*[!0-9]*) return 1;; esac
    [ "$pid" -gt 1 ] || return 1
    if [ ! -d "/proc/$pid" ]; then return 0; fi
    tr '\000' '\n' < "/proc/$pid/cmdline" | grep -Fxq "$root/$1.conf" || return 1
    printf '%s\n' "$pid"
}
ap=$(owned_pid hostapd) || exit 11
dhcp=$(owned_pid dhcp) || exit 11
[ -z "$ap" ] || [ "$ap" != "$dhcp" ] || exit 11
ours=$(ip -o -4 addr show dev wlan0)
if [ -n "$ours" ]; then
    printf '%s\n' "$ours" | awk '$3=="inet" && $4=="192.168.0.1/24" {count++} END {exit !(NR==1 && count==1)}' || exit 11
fi
stop_daemon() {
    current=$(owned_pid "$1") || return 1
    if [ -z "$current" ]; then return 0; fi
    [ "$current" = "$2" ] && kill "$current"
}
stop_daemon dhcp "$dhcp" || exit 12
stop_daemon hostapd "$ap" || exit 12
for attempt in 1 2 3 4 5; do
    ap=$(owned_pid hostapd) || exit 12
    dhcp=$(owned_pid dhcp) || exit 12
    if [ -z "$ap$dhcp" ]; then break; fi
    sleep 1
done
[ -z "$ap$dhcp" ] || exit 12
if [ -n "$ours" ]; then
    [ "$(ip -o -4 addr show dev wlan0)" = "$ours" ] || exit 12
    ip -4 addr del 192.168.0.1/24 dev wlan0
fi
remaining=$(ip -o -4 addr show dev wlan0)
[ -z "$remaining" ]
rm -f "$root/hostapd.pid" "$root/hostapd.conf" "$root/dhcp.pid" "$root/dhcp.conf" "$root/leases"
if [ -d "$root/control" ]; then rmdir "$root/control"; fi
rm -f "$root/started"
rmdir "$root"
echo NETRUNNER_AP_STOPPED
"""

    def apply_selected_netrunner_download(self, *, expected_binding, key_type, library,
                                         release_id, release_pins, action, expected_boot_id=None):
        """Resolve a local widget download using the current enrolled receiver."""
        self._require()
        target = self._selector.capture()
        if target.binding != expected_binding:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        profile, supported = self._netrunner_releases(target, release_pins)
        if release_id is None:
            release_id = {'max': 'netrunner-max-2.10.1', 'pro-18.21.10': 'netrunner-pro-2.10.1'}[profile]
        if (not isinstance(release_id, str) or not re.fullmatch(r'[a-z0-9][a-z0-9.-]{0,63}', release_id)
                or release_id not in supported):
            raise AccessDenied('NETRUNNER_RELEASE_NOT_APPROVED')
        pin = supported[release_id]
        archive = Path(library) / (release_id + '.zip')
        if not archive.exists() and not archive.is_symlink():
            raise AccessDenied('WIDGET_DOWNLOAD_REQUIRED')
        versions = {entry['version']: entry['files'] for entry in supported.values()}
        return self.apply_netrunner_download(target, key_type=key_type, archive=archive,
            archive_digest=pin['sha256'], version=pin['version'], approved_versions=versions, action=action,
            expected_boot_id=expected_boot_id)

    def apply_netrunner_download(self, target, *, key_type, archive, archive_digest,
                                 version, approved_versions, action, expected_boot_id=None):
        """Stage and apply a receiver-profile release selected by the application."""
        from .widget_sdk import stage_release_payload

        pins = approved_versions.get(version)
        if pins is None:
            raise AccessDenied('NETRUNNER_RELEASE_NOT_APPROVED')
        with stage_release_payload(archive, archive_digest=archive_digest, file_digests=pins) as staged:
            verified_files = {name: (staged / name).read_bytes() for name in pins}
            return self.manage_netrunner_release(target, key_type=key_type, verified_files=verified_files,
                version=version, approved_versions=approved_versions, action=action,
                expected_boot_id=expected_boot_id)

    def manage_netrunner_release(self, target, *, key_type, verified_files,
                                 version, approved_versions, action, expected_boot_id=None):
        """Use an application-owned release and the receiver's observed installed version."""
        if expected_boot_id is not None and (not isinstance(expected_boot_id, str) or
                not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', expected_boot_id)):
            raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
        if action not in ('install', 'update', 'rollback'):
            raise AccessDenied('NETRUNNER_ACTION_INVALID')
        names = ('ascent_wifi_channels', 'wpa_cli', 'wpa_supplicant')
        if (set(verified_files) != set(names) or any(
                not isinstance(blob, bytes) or not 0 < len(blob) <= 4 * 1024 * 1024
                for blob in verified_files.values())):
            raise AccessDenied('NETRUNNER_TOOL_INVENTORY_INVALID')
        digests = {name: hashlib.sha256(verified_files[name]).hexdigest() for name in names}
        if approved_versions.get(version) != digests:
            raise AccessDenied('NETRUNNER_RELEASE_NOT_APPROVED')
        with self.enrolled(target, key_type=key_type) as enrollment:
            observed = self._transport.inspect_netrunner_tools(enrollment)
            enrollment.check()
            if not isinstance(observed, dict) or set(observed) != set(names):
                raise AccessDenied('NETRUNNER_INVENTORY_UNVERIFIED')
            if action == 'install':
                if any(digest is not None for digest in observed.values()):
                    raise AccessDenied('NETRUNNER_ALREADY_PRESENT')
                expected = None
            else:
                matches = [number for number, files in approved_versions.items() if files == observed]
                if len(matches) != 1:
                    raise AccessDenied('NETRUNNER_INSTALLED_RELEASE_UNKNOWN')
                previous = tuple(map(int, matches[0].split('.')))
                requested = tuple(map(int, version.split('.')))
                if requested == previous or (requested > previous) != (action == 'update'):
                    raise AccessDenied('NETRUNNER_RELEASE_DIRECTION_INVALID')
                expected = observed
            transaction = self._install_netrunner_tools(enrollment, verified_files, digests, expected,
                                                       expected_boot_id=expected_boot_id)
            self._verify_netrunner_boot(enrollment, target, expected_boot_id)
            return transaction

    def _install_netrunner_tools(self, enrollment, verified_files, digests, expected_current,
                                 *, expected_boot_id=None, transition=None):
        """Transfer and activate an application-verified package within one enrollment."""
        from .widget_sdk import plan_dependencies

        # Only the three private NetRunner paths are in this adapter. The
        # caller matched the entire previous set against an approved release.
        before = expected_current or {}
        owners = {'netrunner': before} if before else {}
        plan = plan_dependencies(owners, before, before, 'netrunner', digests)
        changes = [item for item in plan['changes'] if item['action'] in ('install', 'update')]
        if not changes:
            raise AccessDenied('NETRUNNER_RELEASE_DIRECTION_INVALID')
        transaction = secrets.token_hex(8)
        guard = {'expected_boot_id': expected_boot_id} if expected_boot_id is not None else {}
        self._transport.prepare_netrunner_stage(enrollment, **guard)
        for item in changes:
            name = item['component']
            self._transport.stage_netrunner_tool(enrollment, filename=name,
                transaction=transaction, payload=verified_files[name], expected_digest=item['after'], **guard)
        reused = {name for name, digest in before.items() if digest == digests[name]}
        self._transport.verify_netrunner_stage(enrollment, transaction=transaction, expected_files=digests,
                                              **({'reused': reused} if reused else {}))
        activation = {'transaction': transaction, 'expected_files': digests, 'expected_current': expected_current,
                      **guard}
        if transition:
            activation['transition'] = transition
        self._transport.activate_netrunner_stage(enrollment, **activation)
        enrollment.check()
        observed = self._transport.inspect_netrunner_tools(enrollment)
        enrollment.check()
        if observed != digests:
            raise AccessDenied('NETRUNNER_ACTIVATION_UNCONFIRMED')
        return transaction

    def verify(self, observation_id, confirmed_fingerprint, *, confirmed, key_type='ed25519', fresh_install=False):
        self._require()
        if confirmed is not True: raise AccessDenied('RECEIVER_TRUST_CONFIRMATION_REQUIRED')
        if not isinstance(observation_id, str) or not 1 <= len(observation_id) <= 128:
            raise AccessDenied('RECEIVER_OBSERVATION_INVALID')
        if not isinstance(confirmed_fingerprint, str) or len(confirmed_fingerprint) > 128:
            raise AccessDenied('RECEIVER_FINGERPRINT_CONFIRMATION_CHANGED')
        if key_type not in ('ed25519', 'ecdsa'):
            raise AccessDenied('CLIENT_KEY_TYPE_UNSUPPORTED')
        with self._lock: observation = self._observations.pop(observation_id, None)
        if observation is None or time.monotonic() >= observation.expires:
            raise AccessDenied('RECEIVER_OBSERVATION_EXPIRED')
        if observation.fingerprint != confirmed_fingerprint:
            raise AccessDenied('RECEIVER_FINGERPRINT_CONFIRMATION_CHANGED')
        return self._verify_observed(observation, key_type, fresh_install=fresh_install)

    def _verify_observed(self, observation, key_type, *, recovered_client=None, fresh_install=False):
        target = observation.target
        self._selector.check(target)
        if observation.recovery and self._enrollments.lookup(target.binding.receiver_identity) != observation.prior_record:
            raise AccessDenied('RECEIVER_ENROLLMENT_CHANGED')
        expected = recovered_client
        if not observation.recovery and observation.prior_record is not None and not fresh_install:
            expected = observation.prior_record.client_fingerprint
        # fresh_install leaves expected=None so the CURRENT managed key is loaded
        # (store.load()), never a retained superseded key via load_for_enrollment.
        credential = self._load_compatible_credential(target, key_type, fingerprint=expected)
        client_fingerprint = host_key_fingerprint(credential.public_key)
        identity = self._unit_identity(target) if observation.recovery else self._record_identity(target)
        existing = self._enrollments.lookup(identity)
        if recovered_client is not None and (not observation.recovery or existing is not None):
            raise AccessDenied('RECEIVER_ENROLLMENT_CHANGED')
        if recovered_client is not None and client_fingerprint != recovered_client:
            raise AccessDenied('ENROLLMENT_CREDENTIAL_CHANGED')
        # A fresh install (first access just reinstalled, and the live auth below is
        # about to prove, the CURRENT key on THIS device) legitimately supersedes a
        # stale record whose client credential was rotated. A changed HOST key -- a
        # different physical device / reflash -- still refuses here regardless. The
        # client-fingerprint mismatch is allowed only for fresh_install and is
        # reconciled by replace_after_proof below, AFTER the live auth proof.
        if existing and host_key_fingerprint(existing.host_public_key) != observation.fingerprint:
            raise AccessDenied('ENROLLMENT_CREDENTIAL_CHANGED')
        if existing and not fresh_install and existing.client_fingerprint != client_fingerprint:
            raise AccessDenied('ENROLLMENT_CREDENTIAL_CHANGED')
        def check():
            self._require(); self._selector.check_selection(target)
        proof = None
        try:
            boot = self._recovery_boot_id(target, observation.public_key, credential, check) if observation.recovery else None
            if observation.recovery: self._selector.check(target)
            proof = self._transport.authenticate(target, observation.public_key, credential, check)
            self._selector.check(target)
            check()
            self._transport.consume(proof, target, observation.fingerprint, client_fingerprint)
            check()
            if observation.recovery and self._enrollments.lookup(target.binding.receiver_identity) != observation.prior_record:
                raise AccessDenied('RECEIVER_ENROLLMENT_CHANGED')
            if observation.recovery:
                if self._recovery_boot_id(target, observation.public_key, credential, check) != boot:
                    raise AccessDenied('RECOVERY_BOOT_CHANGED')
                self._selector.check(target)
                if self._enrollments.lookup(target.binding.receiver_identity) != observation.prior_record:
                    raise AccessDenied('RECEIVER_ENROLLMENT_CHANGED')
            record = ReceiverEnrollment(identity, observation.public_key, client_fingerprint)
            if fresh_install:
                # First access just proved the CURRENT key on THIS device; supersede
                # any stale record for it. replace_after_proof refuses a host-key change.
                self._enrollments.replace_after_proof(record)
            else:
                self._enrollments.save_new(record)
            try:
                self._selector.check(target)
                check()
            except AccessDenied:
                # This is a local immutable write for the original identity,
                # not an atomic receiver operation that can be rolled back.
                raise AccessDenied('TRUST_RECORD_SAVED_CONTEXT_CHANGED') from None
            return {'ssh_authenticated':True, 'operation':'readiness-noop', 'trust_record_saved':True,
                    'receiver_name':target.device_name, 'firmware':target.firmware,
                    'receiver_mutation_available':False, 'initial_access_available':False}
        finally:
            if proof is not None: self._transport.discard(proof)
