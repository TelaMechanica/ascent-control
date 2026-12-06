"""Owned receiver-local Ownship configuration: validation and bounded CAS.

No target selection, SSH, access authorization, process start, or UI lives here.
The receiver service must hold its selected enrolled receiver and boot binding.
"""
from base64 import b64decode, b64encode
from hashlib import sha256
import re
import shlex

ROOT = '/usrdata/ascent/ownship'
PARENTS = ('/usrdata', '/usrdata/ascent')
DAEMON_SHA256 = '7fe3ef77e51a8801389f10f6be890ef4b2065b2d2cbc149978d73bd391d86f9b'
_SAFE = re.compile(r'[A-Za-z0-9_. -]{1,48}\Z', re.ASCII)
_HEX = re.compile(r'[a-f0-9]{64}\Z', re.ASCII)
_TX = re.compile(r'[a-f0-9]{16}\Z', re.ASCII)
_STATES = {'starting', 'config-unavailable', 'disabled', 'waiting-selection', 'selection-unqualified',
           'waiting-telemetry', 'tap-unavailable', 'active', 'network-unavailable', 'partial-network', 'stale', 'clock-unset'}


def config_bytes(serial, *, enabled, callsign, stale_seconds, ring):
    """Encode only the fixed receiver daemon schema; receiver serial is host-selected."""
    if (not isinstance(serial, str) or not _SAFE.fullmatch(serial)
            or type(enabled) is not bool or not isinstance(callsign, str)
            or (callsign and not _SAFE.fullmatch(callsign))
            or type(stale_seconds) is not int or not 1 <= stale_seconds <= 86400
            or ring not in ('tx', 'rx')):
        raise ValueError('OWNSHIP_CONFIG_INVALID')
    return (f'version=1\nenabled={int(enabled)}\nserial={serial}\ncallsign={callsign}\n'
            f'stale_seconds={stale_seconds}\nring={ring}\n').encode('ascii')


def parse_config(data, *, serial):
    if not isinstance(data, bytes) or not 0 < len(data) <= 512:
        raise ValueError('OWNSHIP_CONFIG_INVALID')
    try:
        rows = data.decode('ascii').splitlines()
        pairs = [row.split('=', 1) for row in rows]
        if any(len(row) != 2 for row in pairs) or len({row[0] for row in pairs}) != len(pairs):
            raise ValueError
        fields = dict(pairs)
        if set(fields) != {'version', 'enabled', 'serial', 'callsign', 'stale_seconds', 'ring'}:
            raise ValueError
        if fields['version'] != '1' or fields['enabled'] not in ('0', '1') or fields['serial'] != serial:
            raise ValueError
        stale = int(fields['stale_seconds'])
        if str(stale) != fields['stale_seconds']:
            raise ValueError
        encoded = config_bytes(serial, enabled=fields['enabled'] == '1', callsign=fields['callsign'],
                               stale_seconds=stale, ring=fields['ring'])
        if encoded != data:
            raise ValueError
    except (UnicodeError, ValueError, TypeError):
        raise ValueError('OWNSHIP_CONFIG_INVALID') from None
    return {'enabled': fields['enabled'] == '1', 'callsign': fields['callsign'],
            'stale_seconds': stale, 'ring': fields['ring'], 'revision': sha256(data).hexdigest()}


def status_command():
    """Bounded fixed-path observation; no device changes or user-supplied paths."""
    # Keep early exits inside this subshell so the receiver session can still
    # read the boot identity after an absent installation or configuration.
    return f'''(
set -eu
R={ROOT}
if [ ! -e "$R" ] && [ ! -L "$R" ]; then echo OWNSHIP_ABSENT; exit 0; fi
for P in {PARENTS[0]} {PARENTS[1]} "$R"; do [ -d "$P" ] && [ ! -L "$P" ] || exit 1; done
[ -f "$R/ascent_ownship" ] && [ ! -L "$R/ascent_ownship" ] || exit 1
[ "$(sha256sum "$R/ascent_ownship" | cut -d ' ' -f1)" = {DAEMON_SHA256} ] || exit 1
if [ ! -e "$R/config" ] && [ ! -L "$R/config" ]; then echo OWNSHIP_CONFIG_ABSENT; exit 0; fi
[ -f "$R/config" ] && [ ! -L "$R/config" ] && [ "$(wc -c < "$R/config")" -le 512 ] || exit 1
printf 'OWNSHIP_CONFIG '; base64 < "$R/config" | tr -d '\\n'; echo
running=0
for pid in $(pidof ascent_ownship 2>/dev/null || :); do
  case "$pid" in ''|*[!0-9]*) exit 1;; esac
  [ "$(readlink "/proc/$pid/exe")" = "$R/ascent_ownship" ] && running=1
done
printf 'OWNSHIP_RUNNING %s\\n' "$running"
if [ "$running" = 1 ] && [ -f /tmp/ascent_ownship_status ] && [ ! -L /tmp/ascent_ownship_status ] &&
   [ "$(wc -c < /tmp/ascent_ownship_status)" -le 256 ]; then
  # MAX firmware has BusyBox date -r but no stat applet. If the reference
  # timestamp cannot be read, retain config/runtime information and omit the
  # observation rather than presenting an unverified or stale status.
  if now=$(date +%s 2>/dev/null) && modified=$(date -r /tmp/ascent_ownship_status +%s 2>/dev/null); then
    case "$now:$modified" in
      :*|*:|*[!0-9:]*) ;;
      *) if [ "$now" -ge "$modified" ] && [ $((now-modified)) -le 3 ]; then
           printf 'OWNSHIP_STATUS '; base64 < /tmp/ascent_ownship_status | tr -d '\\n'; echo
         fi;;
    esac
  fi
fi
echo OWNSHIP_STATUS_END
)
'''


def parse_status(text, *, serial):
    if text == 'OWNSHIP_ABSENT\n':
        return {'installed': False, 'running': False, 'configuration': None}
    if text == 'OWNSHIP_CONFIG_ABSENT\n':
        return {'installed': True, 'running': False, 'configuration': None}
    if not isinstance(text, str) or len(text) > 4096 or not text.endswith('OWNSHIP_STATUS_END\n'):
        raise ValueError('OWNSHIP_STATUS_INVALID')
    lines = text.splitlines()
    if len(lines) not in (3, 4) or not lines[0].startswith('OWNSHIP_CONFIG ') or lines[1] not in ('OWNSHIP_RUNNING 0', 'OWNSHIP_RUNNING 1'):
        raise ValueError('OWNSHIP_STATUS_INVALID')
    try:
        config = parse_config(b64decode(lines[0][15:], validate=True), serial=serial)
        report = None
        if len(lines) == 4:
            if lines[1] != 'OWNSHIP_RUNNING 1' or not lines[2].startswith('OWNSHIP_STATUS '):
                raise ValueError
            raw = b64decode(lines[2][15:], validate=True).decode('ascii')
            pairs = [line.split('=', 1) for line in raw.splitlines()]
            if any(len(p) != 2 for p in pairs) or len({p[0] for p in pairs}) != len(pairs):
                raise ValueError
            values = dict(pairs)
            if set(values) != {'version','state','eligible','sent','failed'} or values['version'] != '1' or values['state'] not in _STATES:
                raise ValueError
            counts = {k: int(values[k]) for k in ('eligible','sent','failed')}
            if any(str(v) != values[k] or not 0 <= v <= 128 for k,v in counts.items()) or counts['sent'] + counts['failed'] > counts['eligible']:
                raise ValueError
            report = {'state': values['state'], **counts}
    except (ValueError, TypeError, UnicodeError):
        raise ValueError('OWNSHIP_STATUS_INVALID') from None
    return {'installed': True, 'running': lines[1].endswith('1'), 'configuration': config, 'observation': report}


def apply_command(data, expected_revision, transaction, daemon_digest, *, serial):
    """Fixed-path config CAS, refusing foreign/missing binaries and raced changes."""
    if (not isinstance(data, bytes) or not 0 < len(data) <= 512
            or expected_revision != 'absent' and not (isinstance(expected_revision, str) and _HEX.fullmatch(expected_revision))
            or not isinstance(transaction, str) or not _TX.fullmatch(transaction)
            or not isinstance(daemon_digest, str) or not _HEX.fullmatch(daemon_digest)):
        raise ValueError('OWNSHIP_CONFIG_INVALID')
    parse_config(data, serial=serial)
    encoded = b64encode(data).decode('ascii')
    digest = sha256(data).hexdigest()
    paths = ' '.join(shlex.quote(p) for p in (*PARENTS, ROOT))
    root = shlex.quote(ROOT)
    return f'''set -eu
umask 077
R={root}
C="$R/config"
T="$R/.config-{transaction}"
L="$R/.config-lock"
fail() {{ echo "OWNSHIP_CONFIG_REFUSED $1"; exit 1; }}
for P in {paths}; do [ -d "$P" ] && [ ! -L "$P" ] || fail PATH; done
[ -f "$R/ascent_ownship" ] && [ ! -L "$R/ascent_ownship" ] || fail PROVIDER
[ "$(sha256sum "$R/ascent_ownship" | cut -d ' ' -f1)" = {daemon_digest} ] || fail PROVIDER
mkdir "$L" || fail BUSY
trap 'rmdir "$L" 2>/dev/null || :' EXIT
current() {{ if [ -L "$C" ]; then echo invalid; elif [ -f "$C" ]; then sha256sum "$C" | cut -d ' ' -f1; elif [ ! -e "$C" ]; then echo absent; else echo invalid; fi; }}
[ "$(current)" = {expected_revision} ] || fail CHANGED
[ ! -e "$T" ] && [ ! -L "$T" ] || fail STAGING
printf '%s' '{encoded}' | base64 -d >"$T"
[ "$(sha256sum "$T" | cut -d ' ' -f1)" = {digest} ] || fail STAGING
[ "$(current)" = {expected_revision} ] || fail CHANGED
mv "$T" "$C"
[ "$(current)" = {digest} ] || fail READBACK
echo 'OWNSHIP_CONFIG_WRITTEN {digest}'
'''
