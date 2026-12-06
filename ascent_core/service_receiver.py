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
from typing import Callable
import secrets
import shlex
import sqlite3
from subprocess import TimeoutExpired
from threading import RLock
import time
from .picker_unload import PICKER_MAX_FILES as _PICKER_MAX_FILES
from .service_access import AccessDenied
from .service_credentials import CredentialError
from .service_enrollment import ReceiverEnrollment
from .service_records import host_key_fingerprint
from .service_key_policy import CLIENT_KEY_TYPES, compatible_key_types, require_compatible_key_type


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
        if grep -Fq -e /usrdata/ascent/widgets/picker/libascent_uart_mirror_tap.so \
                    -e /usrdata/ascent/widgets/picker/libascent_frame_overlay.so "/proc/$pid/maps"; then mapped=yes
        else test "$?" -eq 1
        fi
    done
    printf 'running %s\nmapped %s\nstartup %s\nPICKER_INVENTORY_COMPLETE\n' "$running" "$mapped" "$startup"
"""

_PICKER_RUNTIME_STATUS = 'if [ -x /usrdata/ascent/native-widgets-v1/ascent_picker_ipc_client ]; then (cd /usrdata/ascent/native-widgets-v1 && sha256sum -c payload.sha256 >/dev/null 2>&1) || exit 8; printf \'%s\\n\' STATUS | /usrdata/ascent/native-widgets-v1/ascent_picker_ipc_client; else for tool in timeout bash; do command -v "$tool" >/dev/null 2>&1 || { printf \'PICKER_IPC_UNAVAILABLE missing=%s\\n\' "$tool"; exit 0; }; done; timeout 3 bash -c \'exec 3<>/dev/tcp/127.0.0.1/50126 || exit 7; printf \'"\'"\'%s\\n\'"\'"\' STATUS >&3; cat <&3\'; fi'

_PICKER_CLASSIC_IPC_CHECK = r"""
client=/usrdata/ascent/native-widgets-v1/ascent_picker_ipc_client
if [ -e "$client" ] || [ -L "$client" ]; then
    [ -f "$client" ] && [ ! -L "$client" ] || exit 8
    digest=$(sha256sum "$client") || exit 8
    [ "${digest%% *}" = 88972c8684f66cd860fc30bd0f271686e44e1e8b0597df8615cae6eea1c99302 ] || exit 8
fi
"""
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

_NETRUNNER_RTSP_ENCODER_SHA256 = '313102f1bfdf3be77a90e2b6bb17eacd94431aeb40ccf54cdcf8c349038e0bef'
_NETRUNNER_CLASSIC_HANDOFF = r"""printf '\n__CLASSIC_SD__\n';
awk '$1=="/dev/mmcblk2p1" && $2=="/usrdata/record" {
    if ($3!="vfat" && $3!="exfat") print "unsupported"
    else if ($4 ~ /(^|,)rw(,|$)/) print $3 ":rw"
    else if ($4 ~ /(^|,)ro(,|$)/) print $3 ":ro"
    else print "unknown"
}' /proc/mounts && echo END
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
[ "${sum%% *}" = """ + _PICKER_CLASSIC_OWNER_SHA256 + r""" ] || exit 1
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
    # Industrial retained CRLF files. Hash the original bytes for concurrency checks.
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
    cells = iter(lines[9:])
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
    if expected_digest is not None and (
        not isinstance(expected_digest, str) or not re.fullmatch(r'[a-f0-9]{64}', expected_digest)
    ):
        raise AccessDenied('PICKER_CONFIG_DIGEST_INVALID')
    expected = expected_digest or 'absent'
    digest = hashlib.sha256(text.encode('ascii')).hexdigest()
    guard = _CLASSIC_CONFIG_GUARD if classic else _OWNED_CONFIG_ROOT
    prepare = ''
    if classic:
        prepare = guard + '\numask 077\nmkdir -p "$root"\n' + _CLASSIC_CONFIG_PATH
    return f"""
set -e
root=/usrdata/ascent/widgets/picker
{prepare}
test "$(readlink -f "$root")" = "$root"
lock="$root/.install-lock"
mkdir "$lock" || exit 9
trap 'rm -f "$lock/config.new"; rmdir "$lock"' EXIT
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
    printf '%s' {shlex.quote(text)} > "$lock/config.new"
    mv -f "$lock/config.new" "$file"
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
    def __init__(self, *, selector, credentials, enrollments, transport, enabled, rtsp_baseline_db=None):
        self._selector = selector
        self._credentials = credentials
        self._enrollments = enrollments
        self._transport = transport
        self._enabled = enabled
        self._rtsp_baseline_db = rtsp_baseline_db
        self._observations = {}
        self._lock = RLock()

    def _require(self):
        if self._enabled() is not True: raise AccessDenied('SERVICE_MODE_PROVIDER_UNAVAILABLE')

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
            enrollment, 'cat /proc/sys/kernel/random/boot_id', 5, diagnose_auth=True)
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

    def _load_compatible_credential(self, target, key_type):
        require_compatible_key_type(key_type, target.device_name, target.firmware)
        credential = self._credentials(key_type).load()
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
                credential = self._load_compatible_credential(target, kind)
            except CredentialError as error:
                if str(error) != 'CREDENTIAL_NOT_PRESENT':
                    raise
                continue
            except AccessDenied as error:
                if key_type is not None or str(error) != 'CLIENT_KEY_ALGORITHM_MISMATCH':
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

    def read_network_inventory(self, target, *, key_type):
        """Read NetRunner's interface inputs through the selected trust binding."""
        with self.enrolled(target, key_type=key_type) as enrollment:
            return self._transport.read_network_inventory(enrollment)

    def capture_mapster_view(self):
        self._require()
        target = self._selector.capture()
        classic = (target.device_name, target.hardware) == ('Ascent_VRX', 'FPV-Ascent-Gnd-485-V1.1-1.0')
        if not target.serial_number or not (classic or target.device_name.lower() in (
                'ascent_vrx_max_hf', 'ascent_vrx_max_wf', 'ascent_vrx_max')):
            raise AccessDenied('MAPSTER_PROFILE_UNSUPPORTED')
        return target.binding, self._widget_target_document(target)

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
            return sync_max_clock(execute, check)

    def tracker_home(self, request, *, selection_check, retained_stores=()):
        from .tracker_home_worker import elevation
        self._require()
        if not isinstance(request, dict) or not (
            request == {'action': 'read'} or
            (request.get('action') == 'set' and set(request) == {'action', 'revision', 'home_msl_m'}
             and isinstance(request['revision'], str) and re.fullmatch('[a-f0-9]{64}', request['revision'])
             and elevation(request['home_msl_m']))):
            raise AccessDenied('TRACKER_HOME_INVALID')
        target = self._selector.capture()
        if not target.serial_number or target.device_name.lower() not in ('ascent_vrx_max', 'ascent_vrx_max_wf', 'ascent_vrx_max_hf'):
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
            worker = Path(__file__).with_name('tracker_home_worker.py').read_bytes()
            enrollment.check()
            reply = self._transport._run_reviewed_widget_command(enrollment, run, 50, source_data=worker)
            enrollment.check()
            selection_check()
            if reply.get('rc') == 0 and reply.get('stdout', '').strip() == 'TRACKER_ABSENT':
                raise AccessDenied('TRACKER_HOME_NOT_INSTALLED')
            if reply.get('rc') != 0:
                raise AccessDenied('TRACKER_HOME_STATE_UNVERIFIED')
            try:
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

    def capture_ownship_view(self):
        """Capture a qualified receiver for the independent Ownship service."""
        self._require()
        target = self._selector.capture()
        name = target.device_name.lower()
        max_target = name in ('ascent_vrx_max', 'ascent_vrx_max_hf', 'ascent_vrx_max_wf')
        pro_target = (name == 'ascent_vrx_pro' and target.firmware == 'Ascent_VRX_Pro_18_21_10'
                      and target.hardware == 'Ascent-VRX-Pro-V3.0-6.0')
        if not target.serial_number or not (max_target or pro_target):
            raise AccessDenied('OWNSHIP_PROFILE_UNSUPPORTED')
        return target.binding, self._widget_target_document(target)

    def ownship_configuration(self, *, reviewed_target, check_view, configuration=None):
        """Read or CAS-write only this selected receiver's independent Ownship config."""
        from . import ownship_control as ownship

        if reviewed_target != self.capture_ownship_view():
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
                reply, session = self._read_widget_session(enrollment, target, ownship.status_command(), 10)
                check()
                if reply.get('rc') != 0 or not session.get('boot_id'):
                    raise AccessDenied('OWNSHIP_STATUS_UNAVAILABLE')
                try:
                    report = ownship.parse_status(reply.get('stdout'), serial=target.serial_number)
                except ValueError:
                    raise AccessDenied('OWNSHIP_STATUS_UNAVAILABLE') from None
                return {'ok': True, 'receiver_session': session, **report}
            fields = {'enabled', 'callsign', 'stale_seconds', 'ring', 'revision', 'expected_boot_id'}
            if not isinstance(configuration, dict) or set(configuration) != fields:
                raise AccessDenied('OWNSHIP_CONFIG_INVALID')
            try:
                data = ownship.config_bytes(target.serial_number, **{k: configuration[k] for k in
                    ('enabled', 'callsign', 'stale_seconds', 'ring')})
                command = ownship.apply_command(data, configuration['revision'], secrets.token_hex(8),
                                                ownship.DAEMON_SHA256, serial=target.serial_number)
            except (ValueError, TypeError):
                raise AccessDenied('OWNSHIP_CONFIG_INVALID') from None
            before, session = self._read_widget_session(enrollment, target, ':', 5)
            check()
            if before.get('rc') != 0 or not session.get('boot_id') or session['boot_id'] != configuration['expected_boot_id']:
                raise AccessDenied('WIDGET_BOOT_CHANGED')
            reply = self._transport._run_reviewed_widget_command(enrollment, command, 15)
            check()
            expected = 'OWNSHIP_CONFIG_WRITTEN ' + hashlib.sha256(data).hexdigest() + '\n'
            if reply.get('rc') != 0 or reply.get('stdout') != expected:
                raise AccessDenied('OWNSHIP_CONFIG_UNCONFIRMED')
            after, current = self._read_widget_session(enrollment, target, ':', 5)
            check()
            if after.get('rc') != 0 or current.get('boot_id') != session['boot_id']:
                raise AccessDenied('OWNSHIP_CONFIG_UNCONFIRMED')
            return {'ok': True, 'saved': True, 'revision': hashlib.sha256(data).hexdigest(),
                    'receiver_session': current, 'note': 'Saved on the receiver; runtime observation is separate.'}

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

        if not isinstance(filename, str) or Path(filename).name != filename:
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

    def mapster_max_widget(self, *, reviewed_target, library, action, payload_library=None):
        from .mapster_status import (
            ACTIVATE_COMMAND,
            build_mapster_max_transfer, mapster_max_provider, mapster_max_receiver_package,
            read_mapster_renderer, run_mapster_max_inventory, run_mapster_max_unload,
        )

        self._require()
        target = self._selector.capture()
        if reviewed_target != self._widget_target_document(target):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if (not target.serial_number or
                target.device_name.lower() not in ('ascent_vrx_max', 'ascent_vrx_max_hf', 'ascent_vrx_max_wf')):
            raise AccessDenied('MAPSTER_PROFILE_UNSUPPORTED')
        if action not in ('status', 'unload', 'install'):
            raise AccessDenied('MAPSTER_ACTION_INVALID')
        try:
            archive = mapster_max_provider(library)
        except (OSError, ValueError):
            raise AccessDenied('MAPSTER_PROVIDER_REQUIRED') from None
        if action == 'install':
            if payload_library is None:
                raise AccessDenied('MAPSTER_INSTALL_PACKAGES_REQUIRED')
            try:
                payload = mapster_max_receiver_package(payload_library)
            except (OSError, ValueError):
                raise AccessDenied('MAPSTER_INSTALL_PACKAGES_REQUIRED') from None
            transfer = build_mapster_max_transfer(archive, payload)

        with self.enrolled(target, key_type=None) as enrollment:
            def execute(command, timeout):
                enrollment.check()
                reply = self._transport._run_reviewed_widget_command(enrollment, command, timeout)
                enrollment.check()
                return reply

            if action == 'unload':
                return run_mapster_max_unload(archive, execute)
            status = run_mapster_max_inventory(archive, execute)
            if action == 'status':
                return status
            if status.get('ok') is not True or status.get('files_present') is not False:
                raise AccessDenied('MAPSTER_OWNERSHIP_UNVERIFIED')
            self._transport._install_reviewed_mapster_files(enrollment, transfer)
            reply = execute(ACTIVATE_COMMAND, 60)
            if reply.get('rc') != 0 or reply.get('stdout') != 'MAPSTER_RUNTIME_RUNNING\n':
                raise AccessDenied('MAPSTER_ACTIVATION_UNCONFIRMED')
            read_mapster_renderer(target, enrollment.check)
            enrollment.check()
            observed = run_mapster_max_inventory(archive, execute)
            if observed.get('ok') is not True or observed.get('installed_version') != '1.2.2':
                raise AccessDenied('MAPSTER_ACTIVATION_UNCONFIRMED')

    def mapster_classic_inventory(self, *, reviewed_target, library, action='status', stock=False):
        from .mapster_status import (
            CLASSIC_LOAD_ARCHIVE, CLASSIC_RESTORE_ARCHIVE, CLASSIC_STATUS_ARCHIVE, CLASSIC_UNLOAD_ARCHIVE,
            CLASSIC_STOCK_ABSENCE_COMMAND, mapster_classic_stock_kit_available, CLASSIC_STOCK_PAYLOAD, _CLASSIC_STOCK_WORKERS, run_mapster_classic_stock_action,
            run_mapster_classic_industrial_reload, run_mapster_classic_industrial_unload, run_mapster_classic_inventory,
        )
        from .widget_catalog_io import open_folder
        from .widget_sdk import MAX_ARCHIVE_BYTES

        if reviewed_target != self.capture_mapster_view():
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if (target.device_name, target.hardware) != ('Ascent_VRX', 'FPV-Ascent-Gnd-485-V1.1-1.0'):
            raise AccessDenied('MAPSTER_PROFILE_UNSUPPORTED')
        if action not in ('status', 'install', 'unload'):
            raise AccessDenied('MAPSTER_ACTION_INVALID')
        names = [CLASSIC_STATUS_ARCHIVE]
        if stock and action != 'status':
            names.extend((*_CLASSIC_STOCK_WORKERS, CLASSIC_STOCK_PAYLOAD))
        elif action != 'status':
            names.extend((CLASSIC_LOAD_ARCHIVE, CLASSIC_RESTORE_ARCHIVE))
        if not stock and action == 'unload':
            names.append(CLASSIC_UNLOAD_ARCHIVE)
        try:
            with open_folder(library) as folder:
                archives = {name: folder.read(name, folder.stat(name), MAX_ARCHIVE_BYTES) for name in names}
        except OSError:
            raise AccessDenied('MAPSTER_CLASSIC_PROVIDER_REQUIRED') from None
        with self.enrolled(target, key_type=None) as enrollment:
            def execute(command, timeout):
                enrollment.check()
                reply = self._transport._run_reviewed_widget_command(enrollment, command, timeout)
                enrollment.check()
                return reply

            status = archives[CLASSIC_STATUS_ARCHIVE]
            if action == 'status':
                report = run_mapster_classic_inventory(status, execute)
                if not mapster_classic_stock_kit_available(library):
                    return report
                if report.get('ok') is True and report.get('state') in ('stock_loaded', 'stock_unloaded', 'stock_staged'):
                    return {**report, 'stock_kit_verified': True}
                if report.get('error') == 'MAPSTER_CLASSIC_INVENTORY_UNVERIFIED':
                    absent = execute(CLASSIC_STOCK_ABSENCE_COMMAND, 10)
                    if absent.get('rc') == 0 and absent.get('stdout') == 'MAPSTER_CLASSIC_RUNTIME_ABSENT\n':
                        return {'ok': True, 'state': 'stock_absent', 'stock_kit_verified': True}
                return report
            if stock:
                def stock_stage(program, transfer, command, timeout):
                    enrollment.check()
                    reply = self._transport._stage_stock_classic_mapster(enrollment, program, transfer, command, timeout)
                    enrollment.check()
                    return reply

                return run_mapster_classic_stock_action(status, archives, execute, stock_stage, action=action)
            load, restore = archives[CLASSIC_LOAD_ARCHIVE], archives[CLASSIC_RESTORE_ARCHIVE]
            if action == 'unload':
                return run_mapster_classic_industrial_unload(status, archives[CLASSIC_UNLOAD_ARCHIVE],
                                                             load, restore, execute)

            def stage(transfer, command, timeout):
                enrollment.check()
                reply = self._transport._restore_reviewed_classic_mapster(enrollment, transfer, command, timeout)
                enrollment.check()
                return reply

            return run_mapster_classic_industrial_reload(status, load, restore, execute, stage)

    def mapster_ownship_install(self, *, reviewed_target, check_view, library):
        from .ownship_package import build_transfer, read_archive
        from .widget_sdk import PackageInvalid

        self._require()
        check_view()
        if reviewed_target != self.capture_mapster_view():
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if not self.mapster_max_runtime_verified(reviewed_target=reviewed_target):
            raise AccessDenied('MAPSTER_RUNTIME_UNAVAILABLE')
        try:
            transfer = build_transfer(read_archive(library))
        except (OSError, PackageInvalid, ValueError):
            raise AccessDenied('MAPSTER_OWNSHIP_PACKAGE_UNAVAILABLE') from None
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        with self.enrolled(target, key_type=None) as enrollment:
            check_view()
            enrollment.check()
            self._transport._install_reviewed_ownship_files(enrollment, transfer)
            enrollment.check()
            check_view()
        # A fresh install starts disabled. Preserve any existing user config.
        observed = self.ownship_configuration(reviewed_target=reviewed_target, check_view=check_view)
        if observed.get('installed') and observed.get('configuration') is None:
            self.ownship_configuration(reviewed_target=reviewed_target, check_view=check_view,
                configuration={'enabled': False, 'callsign': '', 'stale_seconds': 30, 'ring': 'tx',
                               'revision': 'absent', 'expected_boot_id': observed['receiver_session']['boot_id']})
        self.mapster_ownship_start(reviewed_target=reviewed_target, check_view=check_view)
        return {'ok': True, 'state': 'installed', 'note': 'Installed; transmission readiness is reported separately.'}

    def mapster_ownship_start(self, *, reviewed_target, check_view):
        from .ownship_package import HOOK_SHA256
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        command = (
            'set -e; hook=/etc/init.d/S99zmapster-ownship; '
            'test -f "$hook"; test ! -L "$hook"; '
            f'test "$(sha256sum "$hook" | cut -d " " -f1)" = {HOOK_SHA256}; '
            'sh "$hook"; echo MAPSTER_OWNSHIP_START_REQUESTED'
        )
        with self.enrolled(target, key_type=None) as enrollment:
            check_view()
            enrollment.check()
            result = self._transport._run_reviewed_widget_command(enrollment, command, 10)
            enrollment.check()
            check_view()
        if result.get('rc') != 0 or result.get('stdout') != 'MAPSTER_OWNSHIP_START_REQUESTED\n':
            raise AccessDenied('MAPSTER_OWNSHIP_START_UNCONFIRMED')

    def mapster_max_runtime_verified(self, *, reviewed_target):
        from .mapster_status import RUNTIME_STATUS_COMMAND, read_mapster_renderer

        if reviewed_target != self.capture_mapster_view():
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if target.device_name.lower() not in ('ascent_vrx_max', 'ascent_vrx_max_hf', 'ascent_vrx_max_wf'):
            return False
        with self.enrolled(target, key_type=None) as enrollment:
            reply = self._transport._run_reviewed_widget_command(enrollment, RUNTIME_STATUS_COMMAND, 10)
            enrollment.check()
            if reply.get('rc') != 0 or reply.get('stdout') != 'MAPSTER_RUNTIME_RUNNING\n':
                return False
            read_mapster_renderer(target, enrollment.check)
            enrollment.check()
            return True

    def mapster_view_session(self, *, reviewed_target):
        self._require()
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        with self.enrolled(target, key_type=None) as enrollment:
            enrollment.check()
            result = self._transport._run_reviewed_widget_command(
                enrollment, 'cat /proc/sys/kernel/random/boot_id', 5)
            enrollment.check()
        value = result.get('stdout')
        boot = re.fullmatch(r'([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\n',
                            value) if result.get('rc') == 0 and isinstance(value, str) else None
        return {'receiver_id': target.binding.receiver_identity, 'boot_id': boot[1] if boot else None,
                'observed_at_unix_ms': int(time.time() * 1000)}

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
        with self.enrolled(target, key_type=None) as enrollment:
            report = read_mapster_renderer(target, enrollment.check)
            if target.device_name == 'Ascent_VRX':
                overlay = self._transport._run_reviewed_widget_command(enrollment, CLASSIC_OVERLAY_STATUS_COMMAND, 10)
                enrollment.check()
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
                'overlay_attached': report.get('overlay_attached') is True,
                'engine_publishing': report['renderer'] == 'ACTIVE', 'renderer': report['renderer'],
                'map': report.get('active_map_name') or None, 'zoom_min': report.get('min_zoom'),
                'zoom_max': report.get('max_zoom'), 'map_file_missing': report.get('map_file_missing') is True}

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
        if target.device_name.lower() not in ('ascent_vrx_max', 'ascent_vrx_max_hf', 'ascent_vrx_max_wf'):
            raise AccessDenied('LAYOUT_PROFILE_UNSUPPORTED')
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

    def apply_picker_layout(self, *, reviewed_target, expected_boot_id, geometry):
        """Send Picker geometry only; an acknowledgement is not visual readback."""
        from .mapster_status import _bridge_request

        if (not isinstance(expected_boot_id, str)
                or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', expected_boot_id)
                or not isinstance(geometry, dict) or set(geometry) != {'x', 'y', 'w', 'h'}
                or any(type(geometry[k]) is not int for k in geometry)
                or not 160 <= geometry['w'] <= 1920 or not 90 <= geometry['h'] <= 1080):
            raise AccessDenied('LAYOUT_REQUEST_INVALID')
        binding = self.capture_mapster_view()
        if binding[1] != reviewed_target:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        target = self._selector.capture()
        if binding != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if target.device_name.lower() not in ('ascent_vrx_max', 'ascent_vrx_max_hf', 'ascent_vrx_max_wf'):
            raise AccessDenied('LAYOUT_PROFILE_UNSUPPORTED')
        with self.enrolled(target, key_type=None) as enrollment:
            def boot_check():
                reply, session = self._read_widget_session(enrollment, target, ':', 5)
                if reply.get('rc') != 0 or session.get('boot_id') != expected_boot_id:
                    raise AccessDenied('WIDGET_BOOT_CHANGED')
            boot_check()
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
        if target.device_name.lower() not in ('ascent_vrx_max', 'ascent_vrx_max_hf', 'ascent_vrx_max_wf'):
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
        if (len(lines) != len(_PICKER_MAX_FILES) + 4 or lines[-1] != 'PICKER_INVENTORY_COMPLETE'
                or any(line not in (field + ' yes', field + ' no')
                       for field, line in zip(('running', 'mapped', 'startup'), lines[-4:-1]))):
            return None
        files = {}
        for expected, receipt in zip(_PICKER_MAX_FILES, lines):
            name, _, value = receipt.partition(' ')
            if name != expected or not re.fullmatch('absent|[0-9a-f]{64}', value):
                return None
            files[name] = value
        if files != _PICKER_MAX_FILES:
            absent = (all(value == 'absent' for value in files.values())
                      and lines[-4:-1] == ['running no', 'mapped no', 'startup no'])
            return {'state': 'Absent' if absent else 'Unknown'}
        # The currently reviewed MAX removal worker deletes config/layout and
        # removes the tap startup hook. It cannot implement a non-destructive
        # widget unload and must not be offered as one, even if unmapped.
        lifecycle = {'unload_available': False, 'unload_reason': 'picker_unload_not_safe'}
        if lines[-4] != 'running yes':
            return {'version': '1.2.1', 'state': 'Runtime unavailable', **lifecycle}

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
        return {'version': '1.2.1', 'state': state, **lifecycle}

    def apply_picker_max_action(self, *, reviewed_target, library, action):
        from .picker_unload import picker_max_bundle, picker_max_load_assets, picker_max_program, picker_max_provider
        from .reviewed_receiver_program import run_receiver_program

        self._require()
        target = self._selector.capture()
        if reviewed_target != self._widget_target_document(target):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if (not target.serial_number or
                target.device_name.lower() not in ('ascent_vrx_max', 'ascent_vrx_max_hf', 'ascent_vrx_max_wf')):
            raise AccessDenied('PICKER_RECEIVER_UNSUPPORTED')

        if action not in ('install', 'unload'):
            raise AccessDenied('PICKER_ACTION_INVALID')
        if action == 'unload':
            # Existing provider's "unload" deletes configuration and layout
            # and detaches the telemetry hook. Do not silently erase user data
            # or another widget's provider through a lifecycle stop action.
            raise AccessDenied('PICKER_UNLOAD_NOT_SAFE')
        loading = action == 'install'
        bundle = None
        try:
            archive = picker_max_provider(library)
            if loading:
                try:
                    bundle = picker_max_bundle(library)
                except (OSError, ValueError):
                    raise AccessDenied('PICKER_PAYLOAD_REQUIRED') from None
        except (OSError, ValueError):
            raise AccessDenied('PICKER_REVIEWED_PACKAGE_REQUIRED') from None

        program = picker_max_program(archive, loading=loading)
        assets = picker_max_load_assets(bundle) if loading else {}

        locked = False
        absence_confirmed = False
        with self.enrolled(target, key_type=None) as enrollment:
            def run(command, timeout):
                enrollment.check()
                reply = self._transport._run_reviewed_widget_command(enrollment, command, timeout)
                enrollment.check()
                return reply

            def execute(command, timeout):
                nonlocal locked, absence_confirmed
                if loading and locked and not absence_confirmed:
                    observed = run(_PICKER_MAX_INVENTORY, 8)
                    expected = [*(f'{name} absent' for name in _PICKER_MAX_FILES),
                                'running no', 'mapped no', 'startup no', 'PICKER_INVENTORY_COMPLETE']
                    output = observed.get('stdout')
                    absence_confirmed = (observed.get('rc') == 0 and isinstance(output, str)
                                         and len(output) <= 4096 and output.splitlines() == expected)
                    if not absence_confirmed:
                        # The worker will reject the process probe and release its own lock.
                        locked = False
                        return {'exit': 1, 'stdout': ''}
                reply = run(command, timeout)
                if (loading and not locked and command.endswith('echo PICKER_INSTALL_LOCKED')
                        and reply.get('rc') == 0 and reply.get('stdout', '').strip() == 'PICKER_INSTALL_LOCKED'):
                    locked = True
                return reply

            def upload(filename):
                if not absence_confirmed or filename not in assets:
                    raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED')
                enrollment.check()
                result = self._transport._upload_reviewed_picker_asset(enrollment, filename, assets[filename])
                enrollment.check()
                return result

            if loading:
                outcome = run_receiver_program(archive, program, execute, payload=bundle, upload=upload)
            else:
                outcome = run_receiver_program(archive, program, execute)
            enrollment.check()
            error = 'PICKER_LOAD_UNCONFIRMED' if loading else 'PICKER_REMOVAL_UNCONFIRMED'
            if outcome.get('ok') is not True or outcome.get('effects') != ('LOADED' if loading else 'REMOVED'):
                raise AccessDenied(error)
            observed = self._picker_max_inventory(enrollment)
            expected = {'version': '1.2.1', 'state': 'Loaded'} if loading else {'state': 'Absent'}
            if not isinstance(observed, dict) or any(observed.get(key) != value for key, value in expected.items()):
                raise AccessDenied(error)

    def picker_view_binding(self):
        self._require()
        target = self._selector.capture()
        if (not target.serial_number or target.device_name.lower()
                not in ('ascent_vrx', 'ascent_vrx_max_hf', 'ascent_vrx_max_wf', 'ascent_vrx_max')):
            raise AccessDenied('PICKER_PROFILE_UNSUPPORTED')
        return target.binding, self._widget_target_document(target)

    def _classic_picker_step(self, reviewed_target, boot_id, kit, action):
        self._require()
        target = self._selector.capture()
        if self._widget_target_document(target) != reviewed_target:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if ((target.device_name, target.hardware) != ('Ascent_VRX', 'FPV-Ascent-Gnd-485-V1.1-1.0')
                or not target.serial_number):
            raise AccessDenied('PICKER_PROFILE_UNSUPPORTED')
        with self.enrolled(target, key_type=None) as enrollment:
            enrollment.check()
            reply = self._transport._classic_picker_step(enrollment, kit, action, boot_id)
            enrollment.check()
        if reply.get('rc') == 70:
            raise AccessDenied('WIDGET_BOOT_CHANGED')
        if reply.get('rc') == 3 and action == 'status':
            return None
        if reply.get('rc') != 0:
            raise AccessDenied('PICKER_CLASSIC_STEP_UNCONFIRMED')
        return reply['stdout'].rstrip('\n')

    def picker_classic_inventory(self, *, reviewed_target, boot_id, library):
        from .picker_unload import read_classic_picker_kit, read_classic_picker_startup

        try:
            kit = read_classic_picker_kit(library)
        except (FileNotFoundError, NotADirectoryError):
            kit = None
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
                runtime = self.picker_classic_runtime(reviewed_target=reviewed_target)
            except AccessDenied as error:
                if str(error) != 'PICKER_RUNTIME_UNAVAILABLE':
                    raise
                runtime = None
            return {**(runtime or {'state': 'Unknown'}), 'lifecycle_reason': reason}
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
        if state == 'PICKER_CLASSIC_ABSENT':
            return {'state': 'Absent', 'load_available': True, 'shared_layout_verified': True}
        if state not in ('PICKER_CLASSIC_ENABLED', 'PICKER_CLASSIC_PARTIAL'):
            raise AccessDenied('PICKER_CLASSIC_STEP_UNCONFIRMED')
        report = {'state': 'Runtime unavailable', 'shared_layout_verified': True, 'unload_available': True}
        if state == 'PICKER_CLASSIC_PARTIAL':
            return {**report, 'load_available': True}
        try:
            runtime = self.picker_classic_runtime(reviewed_target=reviewed_target)
        except AccessDenied as error:
            if str(error) != 'PICKER_RUNTIME_UNAVAILABLE':
                raise
            runtime = None
        if runtime and runtime.get('version') == '1.2.0':
            report.update(runtime)
        elif runtime is None:
            report['load_available'] = True
        return report

    def _classic_widget_host_step(self, reviewed_target, boot_id, startup):
        self._require()
        target = self._selector.capture()
        if self._widget_target_document(target) != reviewed_target:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if ((target.device_name, target.hardware) != ('Ascent_VRX', 'FPV-Ascent-Gnd-485-V1.1-1.0')
                or not target.serial_number):
            raise AccessDenied('PICKER_PROFILE_UNSUPPORTED')
        with self.enrolled(target, key_type=None) as enrollment:
            enrollment.check()
            reply = self._transport._provision_classic_widget_host(enrollment, startup, boot_id)
            enrollment.check()
        if reply.get('rc') == 70:
            raise AccessDenied('WIDGET_BOOT_CHANGED')
        if reply.get('rc') != 0:
            raise AccessDenied('WIDGET_HOST_SETUP_UNCONFIRMED')
        return reply['stdout'].rstrip('\n')

    def apply_picker_classic_action(self, *, reviewed_target, library, boot_id, action):
        from .picker_unload import read_classic_picker_kit, read_classic_picker_startup

        if action not in ('install', 'unload'):
            raise AccessDenied('WIDGET_REQUEST_INVALID')
        try:
            kit = read_classic_picker_kit(library)
        except OSError:
            raise AccessDenied('PICKER_REVIEWED_PACKAGE_REQUIRED') from None
        loading = action == 'install'
        inventory = self.picker_classic_inventory(reviewed_target=reviewed_target, boot_id=boot_id, library=library)
        # Factory receiver + Load: provision this widget's OWN independent host first
        # (never on unload), then re-inventory. The host is built from the reviewed
        # startup package and depends on no other widget. A host setup that does not
        # yield a loadable layout fails closed below (shared_layout_verified), so a
        # staging receipt is never mistaken for success.
        if loading and inventory.get('factory_setup_required') is True:
            try:
                startup = read_classic_picker_startup(library)
            except (FileNotFoundError, NotADirectoryError):
                raise AccessDenied('PICKER_CLASSIC_STARTUP_PACKAGE_REQUIRED') from None
            if self._classic_widget_host_step(reviewed_target, boot_id, startup) != 'CLASSIC_WIDGET_HOST_READY':
                raise AccessDenied('WIDGET_HOST_SETUP_UNCONFIRMED')
            inventory = self.picker_classic_inventory(reviewed_target=reviewed_target, boot_id=boot_id, library=library)
        offer = 'load_available' if loading else 'unload_available'
        if not inventory or inventory.get(offer) is not True or not inventory.get('shared_layout_verified'):
            raise AccessDenied('PICKER_CLASSIC_LAYOUT_UNVERIFIED')
        result = self._classic_picker_step(reviewed_target, boot_id, kit, 'load' if loading else 'unload')
        if result != ('PICKER_CLASSIC_LOAD_STAGED' if loading else 'PICKER_CLASSIC_UNLOADED'):
            raise AccessDenied('PICKER_CLASSIC_STEP_UNCONFIRMED')
        deadline = time.monotonic() + (10 if loading else 0)
        while True:
            observed = self.picker_classic_inventory(reviewed_target=reviewed_target, boot_id=boot_id, library=library)
            if observed and observed.get('shared_layout_verified') is True:
                if loading and (observed.get('state'), observed.get('version')) == ('Loaded', '1.2.0'):
                    return
                if not loading and observed.get('state') == 'Absent':
                    return
            if time.monotonic() >= deadline:
                raise AccessDenied('PICKER_LOAD_UNCONFIRMED' if loading else 'PICKER_REMOVAL_UNCONFIRMED')
            time.sleep(0.5)

    def picker_classic_runtime(self, *, reviewed_target):
        binding = self.picker_view_binding()
        identity = binding[1]
        if reviewed_target != identity:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if (identity['device_name'], identity['hardware']) != ('Ascent_VRX', 'FPV-Ascent-Gnd-485-V1.1-1.0'):
            return None
        result = self.picker_view_runtime(reviewed_target=binding, classic_owner=True)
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
        if result.get('owner_digest') == _PICKER_CLASSIC_OWNER_SHA256:
            report['version'] = '1.2.0'
        return report

    def _read_widget_session(self, enrollment, target, command, timeout):
        reply = self._transport._run_reviewed_widget_command(
            enrollment, command + '\nwidget_status_rc=$?; printf "BOOT_ID "; cat /proc/sys/kernel/random/boot_id 2>/dev/null || echo unavailable; exit "$widget_status_rc"',
            timeout)
        output = reply.get('stdout')
        boot = re.search(r'(?m)^BOOT_ID ([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\n\Z',
                         output) if isinstance(output, str) else None
        if isinstance(output, str) and (boot or output.endswith('\nBOOT_ID unavailable\n')):
            reply = {**reply, 'stdout': output[:boot.start()] if boot else output.removesuffix('BOOT_ID unavailable\n')}
        session = {'receiver_id': target.binding.receiver_identity,
                   'boot_id': boot[1] if boot else None,
                   'observed_at_unix_ms': int(time.time() * 1000)}
        return reply, session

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
        result = {'runtime_text': output, 'receiver_session': session}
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
                or bbid in (":".join(['00'] * 4), ":".join(['FF'] * 4))):
            raise AccessDenied('PICKER_SELECT_INVALID')
        check_view()
        fleet = self.picker_view_fleet(reviewed_target=reviewed_target)
        if bbid not in fleet['candidates']:
            raise AccessDenied('PICKER_FLEET_CHANGED')
        line = shlex.quote('SELECT BBID ' + bbid)
        script = "exec 3<>/dev/tcp/127.0.0.1/50126 || exit 7; printf '%s\\n' " + line + " >&3; cat <&3"
        command = (
            "if [ -x /usrdata/ascent/native-widgets-v1/ascent_picker_ipc_client ]; then "
            "test \"$(sha256sum /tmp/fpvdata/bin/GlassesUI | cut -d ' ' -f 1)\" = "
            "4da6a97374139187246fd7b0869720ccafb5c8cf531951d72a5c1c03b5022b06 || exit 8; "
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
            if not isinstance(change, dict) or set(change) != {'configuration', 'expected_digest'}:
                raise AccessDenied('PICKER_CONFIG_INVALID')
            text, expected = change['configuration'], change['expected_digest']
            if expected is not None and (
                    not isinstance(expected, str) or not re.fullmatch(r'[a-f0-9]{64}', expected)):
                raise AccessDenied('PICKER_CONFIG_DIGEST_INVALID')
            configured = picker_configuration_candidates(text)
            selected = self.picker_view_fleet(reviewed_target=reviewed_target)
            if configured - set(selected['candidates']):
                raise AccessDenied('PICKER_FLEET_CHANGED')
            if classic and 'rc_enabled 1' in text.splitlines():
                observed = self.picker_view_runtime(reviewed_target=reviewed_target, classic_owner=True)
                fields = observed.get('runtime_text', '').split()
                if (observed.get('owner_digest') != _PICKER_CLASSIC_OWNER_SHA256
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
                # Receiver visibility is owned by the manager. A saved config
                # Apply must never override an operator's prior Show or Hide.
                newline = '\r\n' if current.partition('\n')[0].endswith('\r') else '\n'
                lines = text.splitlines()
                lines[8] = current.splitlines()[8]
                text = newline.join(lines) + newline
            return self._write_picker_config(enrollment, text, expected, classic=classic)

    def picker_max_visibility(self, *, reviewed_target, visible=None):
        """Read or change only display visibility on an owned MAX install."""
        bound = self.picker_view_binding()
        if bound[1] != reviewed_target:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if bound[1]['device_name'].lower() not in ('ascent_vrx_max', 'ascent_vrx_max_hf', 'ascent_vrx_max_wf'):
            raise AccessDenied('PICKER_PROFILE_UNSUPPORTED')
        if visible is not None and type(visible) is not bool:
            raise AccessDenied('PICKER_CONFIG_INVALID')
        target = self._selector.capture()
        if bound != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        with self.enrolled(target, key_type=None) as enrollment:
            original = self._read_picker_config(enrollment)
            lines = original.splitlines(keepends=True)
            current = lines[8].rstrip('\r\n') == 'display_hidden 0'
            if visible is None or visible == current:
                return {'visible': current}
            lines[8] = lines[8].replace(str(int(not current)), str(int(not visible)))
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

    def netrunner_view_binding(self, release_pins):
        self._require()
        target = self._selector.capture()
        if target.device_name == 'Ascent_VRX':
            if not target.serial_number:
                raise AccessDenied('RECEIVER_IDENTITY_REQUIRED')
        else:
            self._netrunner_releases(target, release_pins)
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
        if assets == 'ABSENT\nEND\n':
            handoff['wifi_assets'] = 'absent'
        elif assets.endswith('END\n'):
            expected = {
                '8188fu.ko': 'bba7c6739bb4839821c336255714439849b453d0b94197f4b32847422ce85ee1',
                'hostapd': 'c6b43d30f51ebcdd98bdd57491520925deb0df08c3b538c7953fdcd039eeffa7',
                'hostapd_cli': '4623a4c9e37d48119feefd0ae9d228ac0fbe2b401045f7ff8d4243f8b9089a70',
                'busybox': '3f278e53cfd24c4ea0a2bdd148a53bd974e1cb6e79904562d5a7d1b451c465bc',
            }
            seen = re.findall(r'^([0-9a-f]{64}) (8188fu\.ko|hostapd|hostapd_cli|busybox)$', assets, re.MULTILINE)
            exact = (len(assets.splitlines()) == 5 and len(seen) == len(expected)
                     and {name: digest for digest, name in seen} == expected)
            handoff['wifi_assets'] = 'verified' if exact else 'unverified'
        profiles = {
            'c4594e260576b684aeef65ade0fcd86e1a91858645293ad5c3ce8aef3817b044': 'spectator60',
            '1abc70673b05110c79833d85e9e066193f4c10f962c18e26805f1fe88699ae19': 'stock',
        }
        if profile := re.fullmatch(r'([0-9a-f]{64})\nEND\n', stream):
            if profile[1] in profiles:
                handoff['running_profile'] = profiles[profile[1]]
        if sd_report == 'END\n':
            handoff['sd'] = {'mounted': False}
        elif match := re.fullmatch(r'(vfat|exfat):(rw|ro)\nEND\n', sd_report):
            handoff['sd'] = {'mounted': True, 'filesystem': match[1], 'writable': match[2] == 'rw'}
        if not handoff['sd'] or handoff['sd'].get('mounted') is not True:
            handoff.pop('wifi_assets', None)
        return handoff

    def _read_netrunner_classic_handoff(self, enrollment):
        reply = self._transport._run_reviewed_widget_command(enrollment, _NETRUNNER_CLASSIC_HANDOFF, 10)
        enrollment.check()
        return self._netrunner_classic_handoff(reply)

    def netrunner_view_network(self, reviewed_target, release_pins):
        self._require()
        target = self._selector.capture()
        if reviewed_target != (target.binding, self._widget_target_document(target)):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        classic = target.device_name == 'Ascent_VRX' and bool(target.serial_number)
        releases = {} if classic else self._netrunner_releases(target, release_pins)[1]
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
            wifi, session = self._read_widget_session(enrollment, target, self._NETRUNNER_READ_WIFI, 6)
            enrollment.check()
            mode, observed = self._netrunner_wifi_observation(wifi)
            if not classic and mode is None and not observed.get('ap_cleanup_pending'):
                digest = inventory.get('wpa_cli')
                if isinstance(digest, str) and re.fullmatch('[a-f0-9]{64}', digest):
                    # Some builds expose the pinned supplicant even when iw is unavailable.
                    command = (
                        'set -e; tool=/usrdata/ascent/netrunner/wpa_cli; '
                        'test ! -L "$tool"; test -x "$tool"; '
                        f'test "$(sha256sum "$tool" | cut -d " " -f 1)" = {digest}; '
                        '"$tool" -p /tmp/ascent_wpa_ctrl -i wlan0 status'
                    )
                    status, fallback_session = self._read_widget_session(enrollment, target, command, 6)
                    enrollment.check()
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
                'receiver_session': session,
                'observed_wifi_mode': mode, 'observed_wifi': observed,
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
    config=$(mktemp /tmp/ascent-netrunner-client.XXXXXX)
    trap 'rm -f "$config"' EXIT
    printf '%s\n' 'ctrl_interface=/tmp/ascent_wpa_ctrl' 'update_config=0' > "$config"
    ip link set dev wlan0 up
    "$tools/wpa_supplicant" -B -i wlan0 -D nl80211 -c "$config"
    i=0
    until [ "$(cli ping 2>/dev/null || true)" = PONG ]; do
        i=$((i+1))
        test "$i" -le 5
        sleep 1
    done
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
            if mode == 'CLIENT':
                command += '\ntools=/usrdata/ascent/netrunner\n'
                for filename in ('wpa_supplicant', 'wpa_cli'):
                    digest = tools.get(filename)
                    if not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest):
                        raise AccessDenied('NETRUNNER_TOOLS_UNVERIFIED')
                    command += (f'test ! -L "$tools/{filename}"; test -x "$tools/{filename}"; '
                                f'test "$(sha256sum "$tools/{filename}" | cut -d " " -f 1)" = {digest}\n')
                command += self._NETRUNNER_PREPARE_CLIENT
            check_view()
            enrollment.check()
            reply = self._transport._run_reviewed_widget_command(
                enrollment, command + '\necho NETRUNNER_WIFI_PREPARED', 24)
            enrollment.check()
            check_view()
        output = reply.get('stdout')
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

        if target.device_name == 'Ascent_VRX_pro':
            if (target.hardware, target.firmware) != ('Ascent-VRX-Pro-V3.0-1.0', 'Ascent_VRX_Pro_18_21_10'):
                raise AccessDenied('NETRUNNER_PROFILE_UNSUPPORTED')
            profile = 'pro-18.21.10'
        elif target.device_name in ('Ascent_VRX_max_HF', 'Ascent_VRX_max_WF', 'Ascent_VRX_Max'):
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

    def widget_manager_target(self):
        """Capture the receiver independently of any widget's installed state."""
        self._require()
        target = self._selector.capture()
        return target.binding, self._widget_target_document(target)

    def netrunner_widget_status(self, *, library, release_pins):
        from .widget_sdk import PackageInvalid, read_release_payload
        from .tracker_bench import netrunner_unified_release

        self._require()
        target = self._selector.capture()
        if target.device_name == 'Ascent_VRX' and target.serial_number:
            with self.enrolled(target, key_type=None) as enrollment:
                handoff = self._read_netrunner_classic_handoff(enrollment)
            return {'receiver': self._widget_target_document(target), 'installed_version': None,
                    'classic_handoff_verified': handoff.get('wifi_assets') == 'verified',
                    'classic_handoff_storage': handoff['sd'],
                    'classic_handoff_assets': handoff.get('wifi_assets'),
                    'available_releases': [], 'release_archives': []}
        _, supported = self._netrunner_releases(target, release_pins)
        root = Path(library)
        with self.enrolled(target, key_type=None) as enrollment:
            observed = self._transport.inspect_netrunner_tools(enrollment)
            enrollment.check()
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
                                      expected_boot_id=None):
        self._require()
        if expected_boot_id is not None and (not isinstance(expected_boot_id, str) or
                not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', expected_boot_id)):
            raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
        target = self._selector.capture()
        if reviewed_target != self._widget_target_document(target):
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if action == 'unload':
            # The existing removal transaction deletes boot.conf and wpa.conf.
            # Refuse before touching the receiver until settings can be preserved.
            raise AccessDenied('NETRUNNER_UNLOAD_NOT_SAFE')
        if action in ('install', 'update', 'rollback'):
            from .tracker_bench import prepare_netrunner_unified_release
            from .widget_sdk import read_release_payload
            _, supported = self._netrunner_releases(target, release_pins)
            pin = supported.get(release_id) if isinstance(release_id, str) else None
            if pin is None:
                raise AccessDenied('NETRUNNER_RELEASE_NOT_APPROVED')
            archive = Path(library) / (release_id + '.zip')
            try:
                read_release_payload(archive, archive_digest=pin['sha256'], file_digests=pin['files'])
            except FileNotFoundError:
                prepare_netrunner_unified_release(library, release_id, release_pins)
        return self.apply_selected_netrunner_download(expected_binding=target.binding, key_type=None,
            library=library, release_id=release_id, release_pins=release_pins, action=action,
            expected_boot_id=expected_boot_id)

    def _settle_netrunner_ap_before_unload(self, enrollment):
        command = (
            'root=/tmp/ascent-netrunner-ap-v1; '
            'if [ -e "$root" ] || [ -L "$root" ]; then echo NETRUNNER_AP_PRESENT; '
            'else echo NETRUNNER_AP_ABSENT; fi'
        )
        result = self._transport._run_reviewed_widget_command(enrollment, command, 5)
        enrollment.check()
        if result.get('rc') != 0:
            raise AccessDenied('NETRUNNER_AP_OWNERSHIP_UNVERIFIED')
        state = result.get('stdout')
        if state == 'NETRUNNER_AP_PRESENT\n':
            self._stop_enrolled_netrunner_ap(enrollment)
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

    def _clear_netrunner_client_address_before_unload(self, enrollment):
        command = self._NETRUNNER_CLEAR_CLIENT_ADDRESS + (
            'clear_client_address && echo NETRUNNER_OWNED_ADDRESS_CLEARED')
        result = self._transport._run_reviewed_widget_command(enrollment, command, 6)
        enrollment.check()
        if result.get('rc') != 0 or result.get('stdout') != 'NETRUNNER_OWNED_ADDRESS_CLEARED\n':
            raise AccessDenied('NETRUNNER_ADDRESS_CLEANUP_UNCONFIRMED')

    def _stop_enrolled_netrunner_ap(self, enrollment):
        enrollment.check()
        result = self._transport._run_reviewed_widget_command(enrollment, self._NETRUNNER_STOP_AP, 15)
        enrollment.check()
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
            if expected_boot_id is not None:
                reply, session = self._read_widget_session(enrollment, target, ':', 5)
                if reply.get('rc') != 0 or not session.get('boot_id'):
                    raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
                if session['boot_id'] != expected_boot_id:
                    raise AccessDenied('WIDGET_BOOT_CHANGED')
            return transaction

    def _install_netrunner_tools(self, enrollment, verified_files, digests, expected_current,
                                 *, expected_boot_id=None):
        """Transfer and activate an application-verified package within one enrollment."""
        transaction = secrets.token_hex(8)
        self._transport.prepare_netrunner_stage(enrollment)
        for name in digests:
            self._transport.stage_netrunner_tool(enrollment, filename=name,
                transaction=transaction, payload=verified_files[name], expected_digest=digests[name])
        self._transport.verify_netrunner_stage(enrollment, transaction=transaction, expected_files=digests)
        activation = {'transaction': transaction, 'expected_files': digests, 'expected_current': expected_current}
        if expected_boot_id is not None:
            activation['expected_boot_id'] = expected_boot_id
        self._transport.activate_netrunner_stage(enrollment, **activation)
        enrollment.check()
        observed = self._transport.inspect_netrunner_tools(enrollment)
        enrollment.check()
        if observed != digests:
            raise AccessDenied('NETRUNNER_ACTIVATION_UNCONFIRMED')
        return transaction

    def verify(self, observation_id, confirmed_fingerprint, *, confirmed, key_type='ed25519'):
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
        target = observation.target
        self._selector.check(target)
        if observation.recovery and self._enrollments.lookup(target.binding.receiver_identity) != observation.prior_record:
            raise AccessDenied('RECEIVER_ENROLLMENT_CHANGED')
        credential = self._load_compatible_credential(target, key_type)
        client_fingerprint = host_key_fingerprint(credential.public_key)
        identity = self._unit_identity(target) if observation.recovery else self._record_identity(target)
        existing = self._enrollments.lookup(identity)
        if existing and (existing.client_fingerprint != client_fingerprint or
                         host_key_fingerprint(existing.host_public_key) != observation.fingerprint):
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
