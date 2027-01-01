"""Trusted read-only SSH engine over a selected, source-bound channel.

Host key observation, readiness and fixed network inventory are host-owned.
The operation caller supplies an enrolled receiver, not remote command text.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryFile
from threading import Event, RLock, Thread
import time
from .service_access import AccessDenied
from .service_records import SUPPORTED_HOST_KEYS, host_key_fingerprint
from .windows_key_material import private_key_directory, materialized_credential
from .windows_tools import _windows_run


_NETRUNNER_TOOLS = ('ascent_wifi_channels', 'wpa_cli', 'wpa_supplicant')
_NETRUNNER_ROOT = '/usrdata/ascent/netrunner'
_NETRUNNER_STARTUP = '/etc/init.d/S99znetrunner'
_NETRUNNER_AP_CONFIG_FILES = ('/tmp/ascent_hostapd.conf', '/tmp/ascent_udhcpd.conf')
_NETRUNNER_TEMP_FILES = (*_NETRUNNER_AP_CONFIG_FILES, '/tmp/ascent_wpa.log')
_NETRUNNER_CONTROL_DIR = '/tmp/ascent_wpa_ctrl'



# The 1.2.12 shell keeps its original script open after an atomic upgrade.
# It continues supervising Mapster but cannot launch the new Picker hashes.
# Only a verified Load may cover that single boot. Nothing is installed by
# this helper and the normal 1.2.13 supervisor takes over on the next boot.
_PICKER_HANDOVER = r"""
set -eu
umask 077
trap '' HUP
root=/usrdata/ascent/native-widgets-v1
marker=/usrdata/ascent/widget_state/picker.enabled
lock=/tmp/ascent-native-supervisor
claim=/tmp/ascent-picker-current-boot
regular() { [ -f "$1" ] && [ ! -L "$1" ]; }
owner() {
    [ "$(readlink -f "$lock")" = "$lock" ] && regular "$lock/pid" &&
    [ "$(cat "$lock/pid")" = "$parent" ] &&
    [ "$(tr '\000' ' ' < "/proc/$parent/cmdline")" = "/bin/sh $root/native-start.sh supervise " ] &&
    regular "$root/.enabled" && regular "$marker"
}
regular "$lock/pid" || exit 0
parent=$(cat "$lock/pid")
case "$parent" in ''|*[!0-9]*|0|1) exit 1;; esac
owner || exit 1
legacy=no
for fd in /proc/"$parent"/fd/*; do
    case "$(readlink "$fd")" in
        */native-start.sh" (deleted)")
            sum=$(sha256sum "$fd") || exit 1
            [ "${sum%% *}" = df26872db8fec9520523a45f4394be6fef504140c3499b9e27e8237f40ce3507 ] || exit 1
            legacy=yes ;;
    esac
done
[ "$legacy" = yes ] || exit 0
mkdir "$claim" || exit 1
rt=''
overlay=''
owned() {
    [ -n "$1" ] && [ -r "/proc/$1/status" ] &&
    awk -v p="$$" '/^PPid:/ {child=($2==p)} /^State:/ {live=($2!="Z")} END {exit !(child && live)}' "/proc/$1/status"
}
finish() {
    trap - EXIT INT TERM
    for pid in "$overlay" "$rt"; do
        if owned "$pid"; then
            kill -TERM "$pid" || :
            sleep 1
            if owned "$pid"; then kill -KILL "$pid" || :; fi
        fi
        if [ -n "$pid" ]; then wait "$pid" || :; fi
    done
    rmdir "$claim"
}
trap finish EXIT
trap 'exit 1' INT TERM
for path in /proc/[0-9]*/exe; do
    case "$(readlink "$path")" in
        "$root/ascent_picker_rt"*|"$root/ascent_picker_overlay"*) exit 1 ;;
    esac
done
@VERIFY@
owner || exit 1
"$root/ascent_picker_rt" & rt=$!
"$root/ascent_picker_overlay" & overlay=$!
while owner && owned "$rt" && owned "$overlay"; do sleep 1; done
"""


def _picker_handover_command(pair, root, boot_guard):
    from shlex import quote
    checks = boot_guard + '\n' + pair.verify(root)
    script = _PICKER_HANDOVER.replace('@VERIFY@', checks)
    return '/bin/sh -c ' + quote(script) + ' </dev/null >/dev/null 2>&1 &\n'


_CLASSIC_PICKER_RESUME = r"""
root=/usrdata/ascent/native-widgets-v1
if [ -f "$root/.enabled" ] && [ ! -L "$root/.enabled" ] &&
   [ -f "$root/native-start.sh" ] && [ ! -L "$root/native-start.sh" ]; then
    manager=$(sha256sum "$root/native-start.sh") || exit 3
    manifest=$(sha256sum "$root/payload.sha256") || exit 3
    if { [ "${manager%% *}" = 13c85c672112fbf1e1e2daa794c6cf1a35fb90b6d7ad9310f454ebcf6d65b74d ] && [ "${manifest%% *}" = 71baf3022c331b48b9c3cb79cd408b8c0f40d576ade8f97a03f435c3e40a6df8 ]; } ||
       { [ "${manager%% *}" = df26872db8fec9520523a45f4394be6fef504140c3499b9e27e8237f40ce3507 ] &&
       { [ "${manifest%% *}" = 7e8a64af122a603e03a784a9c3865ef8c61fbd65145f8af304b47077b9aedc41 ] ||
         [ "${manifest%% *}" = e3cf653ec7b2e79124b072eee8d1c40e37580f9bc06038f3d04256b6d24e5347 ] ||
         [ "${manifest%% *}" = 84c66b1f4619e5714a41d0c2f651b8eebd1cc3c69179e8ab58658c3626ba19e3 ]; }; }; then
        /bin/sh "$root/native-start.sh" start >/dev/null || exit 5
    fi
fi
"""

# Confirm the two stock launcher files and the absence of known active widget
# state independently. An unfamiliar or partially removed layout stays unknown.
_CLASSIC_PICKER_STOCK_STATUS = r"""
parent=/usrdata/ascent
if [ -e "$parent" ] || [ -L "$parent" ]; then
    [ -d "$parent" ] && [ "$(readlink -f "$parent")" = "$parent" ] && [ -x "$parent" ] || exit 3
fi
for path in "$parent/native-widgets-v1" "$parent/.picker-classic-staged" "$parent/.classic-startup-input" "$parent/.classic-startup-lock" /tmp/ascent-native-supervisor; do
    [ ! -e "$path" ] && [ ! -L "$path" ] || exit 3
done
state=$parent/widget_state
if [ -e "$state" ] || [ -L "$state" ]; then
    [ -d "$state" ] && [ "$(readlink -f "$state")" = "$state" ] && [ -x "$state" ] || exit 3
    [ ! -e "$state/picker.enabled" ] && [ ! -L "$state/picker.enabled" ] || exit 3
fi
command -v pidof >/dev/null || exit 3
for name in ascent_picker_rt ascent_picker_overlay; do
    if pidof "$name" >/dev/null; then exit 3; else [ "$?" -eq 1 ] || exit 3; fi
done
(cd /usrdata/fpv && sha256sum -c - >/dev/null 2>&1 <<'PICKER_STOCK'
d6cba209b085430e7af8493ba19cbd09b6d15c23ae8169acde4a68afaf549de5  gui_run.sh
4702a8049dfe33956610913d96b6f55386216333a419a991c58ceae3a2c818d7  fpv_gnd_run.sh
PICKER_STOCK
) || exit 3
echo PICKER_CLASSIC_STOCK_ABSENT
"""



# The approved startup hook sources boot.conf. Reattach only the exact AP
# grammar written by the Max host. Never send settings to the desktop.
_MAX_AP_CHECK = r"""
valid_ap() {
    [ -f "$config" ] && [ ! -L "$config" ] && [ "$(wc -c < "$config")" -le 512 ] || return 1
    LC_ALL=C awk '
        NR==1 && $0=="MODE=AP" {next}
        NR==2 && /^SSID=\047[^\047[:cntrl:]]+\047$/ && length($0)<=39 {next}
        NR==3 && /^PSK=[a-fA-F0-9]+$/ && length($0)==68 {next}
        NR==4 && /^HIDDEN=[01]$/ {next}
        NR==5 && /^CHANNEL=([1-9]|1[0-3])$/ {next}
        {bad=1}
        END {exit (bad || NR!=5)}
    ' "$config" || return 1
    [ "$(tr -d '\000' < "$config" | wc -c)" = "$(wc -c < "$config")" ]
}
ap_address() {
    addresses=$(ip -o -4 addr show dev wlan0) || return 1
    printf '%s\n' "$addresses" | awk '$3=="inet" && $4=="192.168.0.1/24" {count++} END {exit !(NR==1 && count==1)}'
}
ap_ready() {
    ap_address && pidof udhcpd >/dev/null && pidof hostapd >/dev/null &&
    hostapd_cli -p /tmp/var/run/hostapd -i wlan0 status 2>/dev/null | grep -qx 'state=ENABLED'
}
"""


def netrunner_writer_guard(root):
    """Serialize receipt and component changes even if the component directory moves."""
    parent = root.rsplit('/', 1)[0]
    return f'test "$(readlink -f {parent})" = {parent}; exec 9<{parent}; flock -n 9'


def widget_session_command(command):
    """Use identical framing for receiver session replies and upload admission."""
    return (command + '\nwidget_status_rc=$?; printf "BOOT_ID "; cat /proc/sys/kernel/random/boot_id '
            '2>/dev/null || echo unavailable; exit "$widget_status_rc"')


def netrunner_boot_guard(expected_boot_id):
    """Check the boot inside each SSH command before its first side effect."""
    if expected_boot_id is None:
        return ''
    if not isinstance(expected_boot_id, str) or not re.fullmatch(
            r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', expected_boot_id):
        raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
    return ('boot=$(cat /proc/sys/kernel/random/boot_id) || { echo WIDGET_BOOT_UNVERIFIED; exit 73; }; '
            f'test "$boot" = {expected_boot_id} || {{ echo WIDGET_BOOT_CHANGED; exit 73; }}; ')


def check_netrunner_boot_reply(output):
    if isinstance(output, bytes):
        output = output.decode('ascii', errors='replace')
    if isinstance(output, str) and output.strip() in ('WIDGET_BOOT_UNVERIFIED', 'WIDGET_BOOT_CHANGED'):
        raise AccessDenied(output.strip())


def _netrunner_stage_path(filename, transaction):
    if filename not in _NETRUNNER_TOOLS:
        raise AccessDenied('NETRUNNER_TOOL_NOT_ALLOWED')
    if not isinstance(transaction, str) or not re.fullmatch('[0-9a-f]{16}', transaction):
        raise AccessDenied('NETRUNNER_STAGE_ID_INVALID')
    return f'{_NETRUNNER_ROOT}/.{filename}.new-{transaction}'


def _option_path(path):
    text = path.as_posix()
    if any(c in text for c in ('\r', '\n', '\0', '%', '"', '\\')):
        raise AccessDenied('SSH_PATH_UNSUPPORTED')
    return '"' + text + '"'


@dataclass(repr=False)
class _WidgetDelivery:
    """One reviewed command. Never reconnect after the first delivery attempt."""
    payload: bytes
    check: object
    started: bool = False

    def launcher(self):
        # No command bytes in the reconnectable request. Preserve final newlines
        # and refuse an incomplete stream before executing any part of the job.
        return ('set -eu\n'
                'printf "AC_WIDGET_READY_V1\\n"\n'
                'job=$(cat; printf .)\n'
                'job=${job%.}\n'
                'actual=$(printf %s "$job" | sha256sum)\n'
                f'test "${{actual%% *}}" = {hashlib.sha256(self.payload).hexdigest()} || exit 79\n'
                'exec sh -c "$job"')


class _WidgetUpload(_WidgetDelivery):
    """Avoid receiver command length limits. Do not replay a staged write."""
    def __init__(self, script, data, check):
        super().__init__(script + data, check)
        self.boundary = len(script)
        self.job_hash = hashlib.sha256(script).hexdigest()
        self.input_hash = hashlib.sha256(data).hexdigest()

    def launcher(self):
        return f"""set -eu
umask 077
dir=$(mktemp -d /tmp/ac-widget-input.XXXXXX)
cleanup() {{
    rm -f "$dir/job" "$dir/data" "$dir/input"
    rmdir "$dir"
}}
trap cleanup EXIT
trap 'exit 73' HUP INT TERM
printf 'AC_WIDGET_READY_V1\\n'
cat > "$dir/input"
dd if="$dir/input" of="$dir/job" bs={self.boundary} count=1 2>/dev/null
dd if="$dir/input" of="$dir/data" bs={self.boundary} skip=1 2>/dev/null
job=$(sha256sum "$dir/job")
data=$(sha256sum "$dir/data")
test "${{job%% *}}" = {self.job_hash} || exit 79
test "${{data%% *}}" = {self.input_hash} || exit 79
sh "$dir/job" < "$dir/data"
"""


def _capture_keyscan(args, env, *, source=subprocess.DEVNULL, timeout=5, limit=16384):
    data = bytearray(); oversized = Event()
    delivery = source if isinstance(source, _WidgetDelivery) else None
    errors = []
    with subprocess.Popen(args, stdin=subprocess.PIPE if delivery else source, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=env, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
        def drain(pipe, keep):
            try:
                if keep and delivery:
                    with process.stdin as writer:
                        line = pipe.readline(64)
                        if line != b'AC_WIDGET_READY_V1\n':
                            if line:
                                errors.append(AccessDenied('WIDGET_PROGRAM_RESPONSE_UNVERIFIED'))
                            return
                        try:
                            delivery.check()
                        except Exception as exc:
                            errors.append(exc)
                            return
                        delivery.started = True
                        writer.write(delivery.payload)
                while True:
                    chunk = pipe.read(4096)
                    if not chunk: break
                    if keep:
                        if len(data) + len(chunk) > limit:
                            oversized.set()
                            process.kill()
                            break
                        data.extend(chunk)
            except OSError:
                if keep and delivery:
                    errors.append(AccessDenied('WIDGET_PROGRAM_RESPONSE_UNVERIFIED'))
        threads = [Thread(target=drain, args=(process.stdout, True), daemon=True),
                   Thread(target=drain, args=(process.stderr, False), daemon=True)]
        for thread in threads: thread.start()
        try: result = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill(); process.wait()
            raise AccessDenied('SSH_OBSERVATION_TIMEOUT') from None
        finally:
            for thread in threads: thread.join(timeout=1)
        if oversized.is_set(): raise AccessDenied('SSH_OBSERVATION_TOO_LARGE')
        if delivery and any(thread.is_alive() for thread in threads):
            raise AccessDenied('WIDGET_PROGRAM_RESPONSE_UNVERIFIED')
        if errors:
            raise errors[0]
        return result, bytes(data)


@dataclass(frozen=True, repr=False)
class AuthenticationProof:
    binding: object
    host_fingerprint: str
    client_fingerprint: str
    completed: float
    issuer: object


def _netrunner_stamp(before, wanted):
    names = _NETRUNNER_TOOLS
    if set(wanted) != set(names) or (before and set(before) != set(names)):
        raise AccessDenied('NETRUNNER_RECOVERY_INVALID')
    if not all(isinstance(h, str) and re.fullmatch('[a-f0-9]{64}', h)
               for h in (*before.values(), *wanted.values())):
        raise AccessDenied('NETRUNNER_RECOVERY_INVALID')
    return ' '.join([*(before.get(n, '-') for n in names), *(wanted[n] for n in names)])


def _verified_tool(path, digest):
    return (f'test -f {path}; test ! -L {path}; '
            f"""test "$(sha256sum {path} | cut -d ' ' -f1)" = {digest}""")


def _netrunner_transition(transition, before, wanted, *, recovery=False):
    """Bind a paired upgrade to both receipts and both sets of verified tools."""
    if transition is None:
        return '', [], []
    from .widget_release import PairedRelease
    old, new = transition
    if (not all(isinstance(p, PairedRelease) and p.widget == 'netrunner' for p in transition)
            or old.family != new.family or not before or before == wanted
            or old.files != before or new.files != wanted):
        raise AccessDenied('NETRUNNER_RECOVERY_CONFLICT')
    root = _NETRUNNER_ROOT
    publish = new.commit(root, old.digest)
    if recovery:
        # A disconnect may follow the receipt rename but precede journal cleanup.
        check = old._read() + f'test "$previous" = {old.digest} || test "$previous" = {new.digest}'
        publish = (new._read() + f'if test "$previous" = {new.digest}; then\n' +
                   new.verify(root) + 'else\n' + publish + 'fi\n')
    else:
        check = old.verify(root)
    return (' ' + old.digest + ' ' + new.digest,
            [f'(\n{check}\n) >/dev/null'], [f'(\n{publish}\n) >/dev/null'])


def _pending_netrunner(line):
    fields = line.split()
    match = re.fullmatch(r'pending-([a-f0-9]{16})-([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})-([1-9][0-9]{0,8})',
                         fields[0] if fields else '')
    if not match or len(fields) not in (7, 9):
        raise AccessDenied('NETRUNNER_RECOVERY_INVALID')
    before = {} if fields[1:4] == ['-'] * 3 else dict(zip(_NETRUNNER_TOOLS, fields[1:4]))
    wanted = dict(zip(_NETRUNNER_TOOLS, fields[4:]))
    if (_netrunner_stamp(before, wanted) != ' '.join(fields[1:7])
            or any(not re.fullmatch('[a-f0-9]{64}', h) for h in fields[7:])):
        raise AccessDenied('NETRUNNER_RECOVERY_INVALID')
    return (*match.groups(), before, wanted, *fields[7:])


def _allows_classic_rsa_host(target):
    return (getattr(target, 'device_name', None) == 'Ascent_VRX'
            and (getattr(target, 'hardware', None) or '').startswith('FPV-Ascent-Gnd-485-')
            and (getattr(target, 'firmware', None) or '').startswith('Ascent_G_Gnd_'))


class ReadinessSsh:
    def __init__(self, *, channel, username='root', key_directory=private_key_directory,
                 materializer=materialized_credential, run=_windows_run, capture=_capture_keyscan):
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]{0,63}', username): raise ValueError('Invalid host-owned login')
        self._channel = channel
        self._username = username
        self._key_directory = key_directory
        self._materializer = materializer
        self._run = run
        self._capture = capture
        self._proofs = {}
        self._lock = RLock()

    def observe(self, target, check):
        # Prefer ECDSA for compatibility with existing receiver daemons; observe
        # one type per channel because ssh-keyscan opens separate TCP sessions.
        algorithms = ('ecdsa', 'ed25519', 'rsa') if _allows_classic_rsa_host(target) else ('ecdsa', 'ed25519')
        for algorithm in algorithms:
            check()
            with self._key_directory() as (root, env, tools):
                with self._channel.open(target, check) as (host, port):
                    args = [str(tools/'OpenSSH/ssh-keyscan.exe'), '-T', '2', '-p', str(port), '-t', algorithm, host]
                    code, output = self._capture(args, env)
            check()
            if code != 0: continue
            try:
                lines = output.decode('ascii').splitlines()
            except UnicodeError: raise AccessDenied('SSH_HOST_IDENTITY_INVALID') from None
            for line in lines:
                parts = line.split()
                if len(parts) == 3 and parts[1] in SUPPORTED_HOST_KEYS:
                    if parts[1] == 'ssh-rsa' and (algorithm != 'rsa' or not _allows_classic_rsa_host(target)):
                        continue
                    public_key = ' '.join(parts[1:])
                    host_key_fingerprint(public_key)
                    return public_key
        raise AccessDenied('SSH_HOST_IDENTITY_UNOBSERVED')

    @contextmanager
    def _authenticated_args(self, target, host_public_key, credential, check, *, stdin=False,
                            channel_timeout=None, connect_timeout=2):
        check()
        host_key_fingerprint(host_public_key)
        if host_public_key.split()[0] == 'ssh-rsa' and not _allows_classic_rsa_host(target):
            raise AccessDenied('HOST_KEY_UNSUPPORTED')
        alias = 'ascent-receiver-' + hashlib.sha256(target.binding.receiver_identity.encode()).hexdigest()
        with self._materializer(credential) as (identity, env, tools):
            root = identity.parent
            config, known, empty = root/'config', root/'known', root/'empty'
            config.write_text(''); empty.write_text('')
            known.write_text(alias + ' ' + ' '.join(host_public_key.split()[:2]) + '\n')
            # `connect_timeout` bounds the SSH banner exchange. The default 2s is fine
            # for a fast receiver, but a loaded/slower dropbear (the Classic Gnd485) can
            # take longer to send its banner through the loopback relay, which surfaces
            # as "Connection timed out during banner exchange" and a false VERIFY failure.
            # Callers needing tolerance pass a larger value (and a channel lifetime to
            # match); existing callers keep the original 2s behaviour unchanged.
            _ct = max(2, int(connect_timeout))
            options = {
                'BatchMode':'yes', 'IdentitiesOnly':'yes', 'IdentityAgent':'none', 'CertificateFile':'none',
                'StrictHostKeyChecking':'yes', 'UserKnownHostsFile':_option_path(known),
                'GlobalKnownHostsFile':_option_path(empty), 'HostKeyAlias':alias,
                'HostKeyAlgorithms':host_public_key.split()[0], 'UpdateHostKeys':'no', 'VerifyHostKeyDNS':'no',
                'KnownHostsCommand':'none', 'PreferredAuthentications':'publickey', 'PasswordAuthentication':'no',
                'KbdInteractiveAuthentication':'no', 'GSSAPIAuthentication':'no', 'AddKeysToAgent':'no',
                'ForwardAgent':'no', 'ForwardX11':'no', 'ClearAllForwardings':'yes', 'ControlMaster':'no',
                'ControlPath':'none', 'ProxyCommand':'none', 'ProxyJump':'none', 'PermitLocalCommand':'no',
                'CanonicalizeHostname':'no', 'ConnectTimeout':str(_ct), 'ConnectionAttempts':'1',
                'ServerAliveInterval':('1' if _ct <= 2 else str(_ct)),
                'ServerAliveCountMax':('1' if _ct <= 2 else '2'),
            }
            check()
            channel = (self._channel.open(target, check) if channel_timeout is None
                       else self._channel.open(target, check, lifetime=channel_timeout))
            with channel as (host, port):
                args = [str(tools/'OpenSSH/ssh.exe'), '-F', str(config), '-T']
                if not stdin:
                    args.append('-n')
                for name, value in options.items(): args += ['-o', name+'='+value]
                args += ['-i', str(identity), '-p', str(port), '-l', self._username, host]
                yield args, env
            check()

    def read_network_inventory(self, enrollment):
        command = (
            "echo __LINK__; (ip -o link show 2>/dev/null || "
            "/sbin/ip -o link show 2>/dev/null || ifconfig -a 2>/dev/null || "
            "/bin/busybox ifconfig -a 2>/dev/null); "
            "echo __ADDR__; (ip -o -4 addr show 2>/dev/null || "
            "/sbin/ip -o -4 addr show 2>/dev/null || ifconfig 2>/dev/null || "
            "/bin/busybox ifconfig 2>/dev/null); "
            "echo __LEASE__; (ls /var/lib/dhcp*/*.leases /tmp/*.leases "
            "/var/lib/misc/*.leases 2>/dev/null; pidof udhcpc dhcpcd 2>/dev/null); "
            "echo __NETWORK_INVENTORY_END__"
        )
        with self._authenticated_args(enrollment.target, enrollment.host_public_key,
                                      enrollment.credential, enrollment.check) as (args, env):
            code, output = self._capture([*args, command], env)
        if code != 0:
            raise AccessDenied('NETWORK_INVENTORY_NOT_VERIFIED')
        try:
            lines = output.decode('utf-8').splitlines()
        except UnicodeError:
            raise AccessDenied('NETWORK_INVENTORY_INVALID') from None
        markers = [line for line in lines if line in
                   ('__LINK__', '__ADDR__', '__LEASE__', '__NETWORK_INVENTORY_END__')]
        if markers != ['__LINK__', '__ADDR__', '__LEASE__', '__NETWORK_INVENTORY_END__'] or lines[-1] != markers[-1]:
            raise AccessDenied('NETWORK_INVENTORY_INCOMPLETE')
        return '\n'.join(lines[:-1]) + '\n'

    def inspect_netrunner_tools(self, enrollment):
        inventory, pending = self.inspect_netrunner_installation(enrollment)
        if pending:
            raise AccessDenied('NETRUNNER_RECOVERY_REQUIRED')
        return inventory

    def inspect_netrunner_installation(self, enrollment):
        """Read the tool digests and any interrupted activation without changing files."""
        root = _NETRUNNER_ROOT
        commands = ['set -e', f'test ! -L {root}']
        for name in _NETRUNNER_TOOLS:
            path = f'{root}/{name}'
            commands.append(f'test ! -L {path}; if [ -f {path} ]; then '
                            f'printf "%s " {name}; sha256sum {path} | cut -d \' \' -f1; '
                            f'elif [ ! -e {path} ]; then echo {name} absent; else exit 7; fi')
        lock = f'{root}/.install-lock'
        commands.append(
            f'if [ -e {lock} ] || [ -L {lock} ]; then test -d {lock}; test ! -L {lock}; '
            f'set -- {lock}/pending-*; test "$#" = 1; test -f "$1"; test ! -L "$1"; '
            'test "$(wc -c < "$1")" -le 520; echo "${1##*/} $(cat "$1")"; fi')
        commands.append('echo NETRUNNER_INVENTORY_COMPLETE')
        with self._authenticated_args(enrollment.target, enrollment.host_public_key,
                                      enrollment.credential, enrollment.check) as (args, env):
            code, output = self._capture([*args, '; '.join(commands)], env)
        if code != 0:
            raise AccessDenied('NETRUNNER_INVENTORY_UNVERIFIED')
        try:
            lines = output.decode('ascii').splitlines()
        except UnicodeError:
            raise AccessDenied('NETRUNNER_INVENTORY_UNVERIFIED') from None
        pending = _pending_netrunner(lines.pop(-2)) if len(lines) == len(_NETRUNNER_TOOLS) + 2 else None
        if len(lines) != len(_NETRUNNER_TOOLS) + 1 or lines[-1] != 'NETRUNNER_INVENTORY_COMPLETE':
            raise AccessDenied('NETRUNNER_INVENTORY_UNVERIFIED')
        inventory = {}
        for name, line in zip(_NETRUNNER_TOOLS, lines):
            observed, _, digest = line.partition(' ')
            if observed != name or not re.fullmatch('absent|[0-9a-f]{64}', digest):
                raise AccessDenied('NETRUNNER_INVENTORY_UNVERIFIED')
            inventory[name] = None if digest == 'absent' else digest
        return inventory, pending

    def recover_netrunner_stage(self, enrollment, *, pending, observed, expected_boot_id, transition=None):
        """Finish only verified remaining swaps, exclusively claiming the old journal."""
        from .widget_sdk import recover_dependencies, PackageInvalid

        if not expected_boot_id:
            raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
        guard = netrunner_boot_guard(expected_boot_id)
        tx, old_boot, pid, before, wanted = pending[:5]
        suffix, identity, publish = _netrunner_transition(transition, before, wanted, recovery=True)
        if tuple(suffix.split()) != tuple(pending[5:]):
            raise AccessDenied('NETRUNNER_RECOVERY_CONFLICT')
        if (not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', old_boot)
                or not re.fullmatch('[1-9][0-9]{0,8}', pid)):
            raise AccessDenied('NETRUNNER_RECOVERY_INVALID')
        prior = {'netrunner': before} if before else {}
        try:
            result = recover_dependencies(prior, before, before, 'netrunner', wanted,
                                          {n: h for n, h in observed.items() if h is not None})
        except PackageInvalid as error:
            raise AccessDenied('NETRUNNER_RECOVERY_CONFLICT') from error
        remaining = {step['component'] for step in result['changes']}
        root = _NETRUNNER_ROOT
        lock = f'{root}/.install-lock'
        backup = f'{root}/.previous-{tx}'
        journal = f'{lock}/pending-{tx}-{old_boot}-{pid}'
        stamp = _netrunner_stamp(before, wanted) + suffix
        checks = [f'test ! -L {root}', f'test "$(readlink -f {root})" = {root}',
                  f'test -d {lock}', f'test ! -L {lock}', f'test -d {backup}', f'test ! -L {backup}',
                  f'test -f {journal}', f'test ! -L {journal}', f'test "$(cat {journal})" = "{stamp}"']
        if old_boot == expected_boot_id:
            checks.append(f'test ! -d /proc/{pid}')
        moves, final = [], []
        for name in _NETRUNNER_TOOLS:
            live = f'{root}/{name}'
            stage = _netrunner_stage_path(name, tx)
            if before:
                checks.append(_verified_tool(f'{backup}/{name}', before[name]))
            if observed[name] is None:
                checks.extend((f'test ! -L {live}', f'test ! -e {live}'))
            else:
                checks.append(_verified_tool(live, observed[name]))
            if name in remaining:
                checks.append(_verified_tool(stage, wanted[name]))
                moves.append(f'chmod 755 {stage}; mv -f {stage} {live}')
            else:
                checks.extend((f'test ! -L {stage}', f'test ! -e {stage}'))
            final.append(_verified_tool(live, wanted[name]))
        # A competing recovery can win the rename, but cannot share the result.
        # Every subsequent interruption leaves the same immutable plan to resume.
        command = guard + '; '.join([
            'set -e', netrunner_writer_guard(root), *checks, *identity, f'claim={lock}/pending-{tx}-{expected_boot_id}-$$',
            'test ! -e "$claim"', 'test ! -L "$claim"', f'mv {journal} "$claim"',
            *moves, *final, 'sync', *publish, 'rm "$claim"', f'rmdir {lock}', 'echo NETRUNNER_RECOVERED',
        ])
        with self._authenticated_args(enrollment.target, enrollment.host_public_key,
                                      enrollment.credential, enrollment.check) as (args, env):
            code, output = self._capture([*args, command], env)
        check_netrunner_boot_reply(output)
        if code != 0 or output.strip() != b'NETRUNNER_RECOVERED':
            raise AccessDenied('NETRUNNER_RECOVERY_CONFLICT')

    def prepare_netrunner_stage(self, enrollment, *, expected_boot_id=None):
        root = _NETRUNNER_ROOT
        command = (f'set -e; umask 077; test ! -L /usrdata/ascent; test ! -L {root}; '
                   f'mkdir -p {root}; test "$(readlink -f {root})" = {root}; '
                   'echo NETRUNNER_STAGING_READY')
        command = netrunner_boot_guard(expected_boot_id) + command
        with self._authenticated_args(enrollment.target, enrollment.host_public_key,
                                      enrollment.credential, enrollment.check) as (args, env):
            code, output = self._capture([*args, command], env)
        check_netrunner_boot_reply(output)
        if code != 0 or output.strip() != b'NETRUNNER_STAGING_READY':
            raise AccessDenied('NETRUNNER_STAGING_NOT_READY')

    def stage_netrunner_tool(self, enrollment, *, filename, transaction, payload, expected_digest, expected_boot_id=None):
        """Stage one verified asset without replacing the installed NetRunner tools."""
        staged = _netrunner_stage_path(filename, transaction)
        if (not isinstance(payload, bytes) or not 0 < len(payload) <= 4 * 1024 * 1024
                or hashlib.sha256(payload).hexdigest() != expected_digest):
            raise AccessDenied('NETRUNNER_TOOL_DIGEST_MISMATCH')
        root = _NETRUNNER_ROOT
        command = (
            'set -e; set -C; umask 077; '
            f'test -d {root}; test ! -L {root}; test "$(readlink -f {root})" = {root}; '
            f'test ! -e {staged}; test ! -L {staged}; cat > {staged}; '
            f'test "$(sha256sum {staged} | cut -d \' \' -f1)" = {expected_digest}; '
            'echo NETRUNNER_STAGE_VERIFIED'
        )
        command = netrunner_boot_guard(expected_boot_id) + command
        with self._authenticated_args(enrollment.target, enrollment.host_public_key,
                                      enrollment.credential, enrollment.check, stdin=True) as (args, env):
            with TemporaryFile() as source:
                source.write(payload)
                source.seek(0)
                code, output = self._capture([*args, command], env, source=source)
        check_netrunner_boot_reply(output)
        if code != 0 or output.strip() != b'NETRUNNER_STAGE_VERIFIED':
            raise AccessDenied('NETRUNNER_TOOL_STAGE_UNCONFIRMED')

    def verify_netrunner_stage(self, enrollment, *, transaction, expected_files, reused=frozenset()):
        """Verify the candidate set, including unchanged tools at their live paths."""
        if set(expected_files) != set(_NETRUNNER_TOOLS):
            raise AccessDenied('NETRUNNER_TOOL_INVENTORY_INVALID')
        checks = []
        for name in _NETRUNNER_TOOLS:
            digest = expected_files[name]
            if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
                raise AccessDenied('NETRUNNER_TOOL_DIGEST_MISMATCH')
            path = _netrunner_stage_path(name, transaction)
            if name in reused:
                path = f'{_NETRUNNER_ROOT}/{name}'
            checks.append(f'test -f {path}; test ! -L {path}; '
                          f'test "$(sha256sum {path} | cut -d \' \' -f1)" = {digest}')
        root = _NETRUNNER_ROOT
        command = (f'set -e; test ! -L {root}; test "$(readlink -f {root})" = {root}; '
                   + '; '.join(checks) + '; echo NETRUNNER_BUNDLE_VERIFIED')
        with self._authenticated_args(enrollment.target, enrollment.host_public_key,
                                      enrollment.credential, enrollment.check) as (args, env):
            code, output = self._capture([*args, command], env)
        if code != 0 or output.strip() != b'NETRUNNER_BUNDLE_VERIFIED':
            raise AccessDenied('NETRUNNER_BUNDLE_UNCONFIRMED')

    def activate_netrunner_stage(self, enrollment, *, transaction, expected_files, expected_current,
                                expected_boot_id=None, transition=None):
        """Activate a verified bundle with a compare-and-swap check on live files."""
        if expected_boot_id is not None and (not isinstance(expected_boot_id, str) or
                not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', expected_boot_id)):
            raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
        names = _NETRUNNER_TOOLS
        if set(expected_files) != set(names) or (expected_current is not None and set(expected_current) != set(names)):
            raise AccessDenied('NETRUNNER_TOOL_INVENTORY_INVALID')
        for digest in (*expected_files.values(), *(expected_current or {}).values()):
            if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
                raise AccessDenied('NETRUNNER_TOOL_DIGEST_MISMATCH')
        root = _NETRUNNER_ROOT
        backup = f'{root}/.previous-{transaction}'
        staged = {name: _netrunner_stage_path(name, transaction) for name in names}
        tests = []
        restore = []
        copy = []
        moves = []
        for name, path in staged.items():
            live = f'{root}/{name}'
            previous = f'{backup}/{name}'
            digest = expected_files[name]
            if expected_current and expected_current[name] == digest:
                # Never rewrite a reused executable, including during rollback.
                # Keep a complete backup for the existing recovery verifier.
                tests.extend((f'test -f {live}', f'test ! -L {live}',
                              f"""test "$(sha256sum {live} | cut -d ' ' -f1)" = {digest}"""))
                copy.append(f'cp -p {live} {previous}')
                restore.append(f'rm -f {previous}')
                continue
            tests.extend((f'test -f {path}', f'test ! -L {path}', f'test ! -L {live}',
                          f'test "$(sha256sum {path} | cut -d \' \' -f1)" = {digest}'))
            if expected_current:
                tests.extend((f'test -f {live}',
                              f'test "$(sha256sum {live} | cut -d \' \' -f1)" = {expected_current[name]}'))
                copy.append(f'cp -p {live} {previous}')
                restore.append(f'mv -f {previous} {live}')
            else:
                tests.append(f'test ! -e {live}')
                restore.append(f'rm -f {live}')
            # A failed move leaves a staged file behind. Remove only the
            # verified path from this transaction while holding the lock.
            restore.append(f'rm -f {path}')
            moves.append(f'chmod 755 {path}; mv -f {path} {live}')
        lock = f'{root}/.install-lock'
        suffix, identity, publish = _netrunner_transition(transition, expected_current, expected_files)
        stamp = _netrunner_stamp(expected_current or {}, expected_files) + suffix
        unlock = f'rm -f "$journal"; rmdir {lock}'
        boot_check = ([f'test "$(cat /proc/sys/kernel/random/boot_id)" = {expected_boot_id}']
                      if expected_boot_id is not None else [])
        command = '; '.join([
            'set -e', 'umask 077', f'test ! -L {root}', f'test "$(readlink -f {root})" = {root}',
            *boot_check, netrunner_writer_guard(root), *identity, f'mkdir {lock}', f"trap 'rmdir {lock}' 0", *tests, f'mkdir {backup}', *copy,
            f'journal={lock}/pending-{transaction}-$(cat /proc/sys/kernel/random/boot_id)-$$',
            f'echo "{stamp}" > "$journal"', 'sync',
            "trap '" + '; '.join(['set +e', *restore, f'rmdir {backup}', unlock]) + "' 0",
            "trap 'exit 73' HUP INT TERM", *moves,
            *(_verified_tool(f'{root}/{n}', expected_files[n]) for n in names), 'sync',
            # Verified files are durable. Preserve the journal if publication fails.
            *(["trap - 0", *publish] if publish else []),
            f"trap '{unlock}' 0", 'echo NETRUNNER_BUNDLE_ACTIVATED',
        ])
        with self._authenticated_args(enrollment.target, enrollment.host_public_key,
                                      enrollment.credential, enrollment.check) as (args, env):
            code, output = self._capture([*args, command], env)
        if code != 0 or output.strip() != b'NETRUNNER_BUNDLE_ACTIVATED':
            raise AccessDenied('NETRUNNER_ACTIVATION_UNCONFIRMED')

    def netrunner_ap_state(self, enrollment, *, startup_digest, expected_boot_id):
        """Only a previously running, verified AP is eligible for automatic resume."""
        if not re.fullmatch('[0-9a-f]{64}', startup_digest):
            raise AccessDenied('NETRUNNER_STARTUP_UNVERIFIED')
        command = netrunner_boot_guard(expected_boot_id) + _MAX_AP_CHECK + rf"""
set -e
root={_NETRUNNER_ROOT}
script={_NETRUNNER_STARTUP}
config=$root/boot.conf
marker=$root/.resume-ap
test ! -L "$root" && test ! -L "$marker" && test ! -L "$script" || exit 7
if [ -e "$marker" ]; then
    [ ! -e "$script" ] && [ -f "$marker" ] && valid_ap || exit 7
    [ "$(wc -c < "$marker")" -le 256 ] && [ "$(sha256sum "$config")" = "$(cat "$marker")" ] || exit 7
    echo SAVED
elif [ -f "$script" ] && [ -f "$config" ] && grep -qx MODE=AP "$config"; then
    valid_ap
    test "$(sha256sum "$script" | cut -d ' ' -f1)" = {startup_digest}
    ap_ready
    echo ACTIVE
else
    echo NONE
fi
"""
        result = self._run_reviewed_widget_command(enrollment, command, 8)
        enrollment.check()
        check_netrunner_boot_reply(result.get('stdout', ''))
        if result.get('rc') != 0 or result.get('stdout') not in ('ACTIVE\n', 'SAVED\n', 'NONE\n'):
            raise AccessDenied('NETRUNNER_STARTUP_UNVERIFIED')
        return result['stdout'].strip()

    def resume_netrunner_ap(self, enrollment, *, payload, pin, expected_boot_id):
        if hashlib.sha256(payload).hexdigest() != pin['startup_sha256']:
            raise AccessDenied('NETRUNNER_STARTUP_UNVERIFIED')
        if self.inspect_netrunner_tools(enrollment) != pin['files']:
            raise AccessDenied('NETRUNNER_INSTALLED_RELEASE_UNKNOWN')
        command = netrunner_boot_guard(expected_boot_id) + _MAX_AP_CHECK + rf"""
set -eu
umask 077
root={_NETRUNNER_ROOT}
script={_NETRUNNER_STARTUP}
config=$root/boot.conf
marker=$root/.resume-ap
[ "$(readlink -f "$root")" = "$root" ]
{netrunner_writer_guard(_NETRUNNER_ROOT)}
mkdir "$root/.install-lock"
stage=
trap 'if [ -n "$stage" ]; then rm -f "$stage"; fi; rmdir "$root/.install-lock"' EXIT
[ -f "$marker" ] && [ ! -L "$marker" ] || exit 7
[ ! -e "$script" ] && [ ! -L "$script" ] || exit 7
valid_ap
[ "$(sha256sum "$config")" = "$(cat "$marker")" ]
if pidof hostapd udhcpd wpa_supplicant >/dev/null; then exit 7; fi
addresses=$(ip -o -4 addr show dev wlan0)
[ -z "$addresses" ]
stage=$(mktemp "$script.XXXXXX")
head -c 8193 > "$stage"
test "$(sha256sum "$stage" | cut -d ' ' -f1)" = {pin['startup_sha256']}
sh -n "$stage"
chmod 755 "$stage"
ln -T "$stage" "$script"
rm "$marker"
sync
"$script" start 9<&- </dev/null >/dev/null 2>&1
for attempt in 1 2 3 4 5 6 7 8 9 10; do
    if ap_ready; then echo NETRUNNER_AP_RESTORED; exit 0; fi
    sleep 1
done
exit 7
"""
        result = self._run_reviewed_widget_command(enrollment, command, 20, source_data=payload)
        enrollment.check()
        check_netrunner_boot_reply(result.get('stdout', ''))
        if result.get('rc') != 0 or result.get('stdout') != 'NETRUNNER_AP_RESTORED\n':
            raise AccessDenied('NETRUNNER_STARTUP_INSTALL_UNCONFIRMED')

    def remove_netrunner(self, enrollment, *, transaction, expected_files, approved_backups=(), startup_hashes=(),
                         expected_boot_id=None, resume_ap=False):
        """Remove verified NetRunner files once its network processes are idle."""
        if set(expected_files) != set(_NETRUNNER_TOOLS):
            raise AccessDenied('NETRUNNER_TOOL_INVENTORY_INVALID')
        _netrunner_stage_path(_NETRUNNER_TOOLS[0], transaction)
        root = _NETRUNNER_ROOT
        lock = f'{root}/.install-lock'
        retired = f'{root}.unload-{transaction}'
        startup_dir = _NETRUNNER_STARTUP.rsplit('/', 1)[0]
        retired_startup = f'{startup_dir}/.netrunner-unload-{transaction}'
        tests = []
        for name in _NETRUNNER_TOOLS:
            digest = expected_files[name]
            if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
                raise AccessDenied('NETRUNNER_TOOL_DIGEST_MISMATCH')
            path = f'{root}/{name}'
            tests.extend((f'test -f {path}', f'test ! -L {path}',
                          f"""test "$(sha256sum {path} | cut -d ' ' -f1)" = {digest}"""))
        names = '|'.join(_NETRUNNER_TOOLS)
        signatures = set()
        for inventory in approved_backups:
            if set(inventory) != set(_NETRUNNER_TOOLS) or any(
                not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest)
                for digest in inventory.values()
            ):
                raise AccessDenied('NETRUNNER_TOOL_INVENTORY_INVALID')
            signatures.add(':'.join(inventory[name] for name in _NETRUNNER_TOOLS))
        backup_cases = '|'.join(sorted(signatures)) or 'no-approved-backup'
        tool_names = ' '.join(_NETRUNNER_TOOLS)
        if any(not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest) for digest in startup_hashes):
            raise AccessDenied('NETRUNNER_TOOL_INVENTORY_INVALID')
        startup_cases = '|'.join(sorted(set(startup_hashes))) or 'no-approved-startup'
        transient_files = ' '.join(_NETRUNNER_TEMP_FILES)
        config_args = ' '.join(f'-e {path}' for path in (*_NETRUNNER_AP_CONFIG_FILES, f'{root}/wpa.conf'))
        control = _NETRUNNER_CONTROL_DIR
        socket = f'{control}/wlan0'
        command = rf"""set -e
        umask 077
        resume_ap={int(resume_ap)}
        {_MAX_AP_CHECK if resume_ap else ''}
        test ! -L {root}
        test "$(readlink -f {root})" = {root}
        {netrunner_writer_guard(root)}
        if ! mkdir {lock} 2>/dev/null; then
            if [ -d {lock} ] && [ ! -L {lock} ]; then
                echo NETRUNNER_RECEIVER_LOCK_HELD
                exit 0
            fi
            exit 7
        fi
        trap 'rmdir {lock}' 0
        test ! -e {retired}
        test ! -L {retired}
        test ! -e {retired_startup}
        test ! -L {retired_startup}
        approved_startup_file() {{
            [ -f "$1" ] && [ ! -L "$1" ] || return 1
            digest=$(sha256sum "$1") || return 1
            case "${{digest%% *}}" in {startup_cases}) return 0;; *) return 1;; esac
        }}
        verify_startup() {{
            if [ ! -e {_NETRUNNER_STARTUP} ] && [ ! -L {_NETRUNNER_STARTUP} ]; then return 0; fi
            approved_startup_file {_NETRUNNER_STARTUP}
        }}
        verify_startup_backups() {{
            directory={root}/startup-backups
            [ ! -L "$directory" ] || return 1
            if [ ! -e "$directory" ]; then return 0; fi
            [ -d "$directory" ] || return 1
            for backup in "$directory"/* "$directory"/.[!.]* "$directory"/..?*; do
                if [ ! -e "$backup" ] && [ ! -L "$backup" ]; then continue; fi
                printf '%s\n' "${{backup##*/}}" | grep -Eq '^startup\.before-[0-9]+\.[0-9]+\.[0-9]+\.backup$' || return 1
                approved_startup_file "$backup" || return 1
            done
        }}
        if ! verify_startup; then
            echo NETRUNNER_OWNERSHIP_UNVERIFIED
            exit 0
        fi
        process_identity() {{
            pid=$1
            start=$(awk '{{sub(/^.*\) /,""); print $20}}' "/proc/$pid/stat") || return 2
            case "$start" in ''|*[!0-9]*) return 2;; esac
            exe=$(readlink "/proc/$pid/exe") || return 2
            argv=$(tr '\000' '\n' < "/proc/$pid/cmdline") || return 2
            case "$exe" in {root}/wpa_supplicant|'{root}/wpa_supplicant (deleted)') return 0;; esac
            if printf '%s\n' "$argv" | grep -Fxq {config_args}; then return 0; fi
            return 1
        }}
        network_inventory() {{
            owned=
            command -v pidof >/dev/null || return 2
            if [ -f {root}/wpa.conf ]; then
                # Historic client launches did not record a DHCP owner.
                if dhcp_pids=$(pidof udhcpc); then
                    [ -n "$dhcp_pids" ] || return 2
                    for dhcp in $dhcp_pids; do
                        case "$dhcp" in *[!0-9]*) return 2;; esac
                        [ "$dhcp" -gt 1 ] || return 2
                        args=$(tr '\000' '\n' < "/proc/$dhcp/cmdline") ||
                            {{ [ ! -d "/proc/$dhcp" ] && continue; return 2; }}
                        if printf '%s\n' "$args" | awk '$0=="-iwlan0" || (prev=="-i" && $0=="wlan0") {{active=1}} {{prev=$0}} END {{exit !active}}'; then
                            return 3
                        fi
                    done
                elif [ "$?" -ne 1 ]; then return 2
                fi
            fi
            pids=$(pidof wpa_supplicant hostapd udhcpd) || {{ [ "$?" -eq 1 ] && return 0; return 2; }}
            [ -n "$pids" ] || return 2
            for current_pid in $pids; do
                case "$current_pid" in *[!0-9]*) return 2;; esac
                [ "$current_pid" -gt 1 ] || return 2
                if process_identity "$current_pid"; then
                    owned="$owned $current_pid:$start"
                elif [ "$?" -eq 2 ] && [ -d "/proc/$current_pid" ]; then return 2
                fi
            done
            return 0
        }}
        if network_inventory; then
            :
        elif [ "$?" -eq 3 ]; then
            echo NETRUNNER_LEGACY_DHCP_ACTIVE
            exit 0
        else
            echo NETRUNNER_NETWORK_STATE_UNVERIFIED
            exit 0
        fi
        {'; '.join(tests)}
        verified_backup() {{
            [ -z "$(ls -A "$1")" ] && return 0
            signature=
            for tool in {tool_names}; do
                file="$1/$tool"
                if [ ! -f "$file" ] || [ -L "$file" ]; then return 1; fi
                digest=$(sha256sum "$file") || return 1
                signature="${{signature:+$signature:}}${{digest%% *}}"
            done
            for file in "$1"/* "$1"/.[!.]* "$1"/..?*; do
                if [ ! -e "$file" ] && [ ! -L "$file" ]; then continue; fi
                case "${{file##*/}}" in {names}) ;; *) return 1;; esac
            done
            case "$signature" in {backup_cases}) return 0;; *) return 1;; esac
        }}
        for entry in {root}/* {root}/.[!.]* {root}/..?*; do
            if [ ! -e "$entry" ] && [ ! -L "$entry" ]; then continue; fi
            name=${{entry##*/}}
            case "$name" in
                {names}|.install-lock) ;;
                boot.conf|wpa.conf)
                    if [ ! -f "$entry" ] || [ -L "$entry" ]; then
                        echo NETRUNNER_OWNERSHIP_UNVERIFIED
                        exit 0
                    fi;;
                startup-backups)
                    if ! verify_startup_backups; then
                        echo NETRUNNER_OWNERSHIP_UNVERIFIED
                        exit 0
                    fi;;
                .previous-*)
                    if [ ! -d "$entry" ] || [ -L "$entry" ] ||
                       ! printf '%s\n' "$name" | grep -Eq '^\.previous-[0-9a-f]{{16}}$' ||
                       ! verified_backup "$entry"; then
                        echo NETRUNNER_OWNERSHIP_UNVERIFIED
                        exit 0
                    fi;;
                *) echo NETRUNNER_OWNERSHIP_UNVERIFIED; exit 0;;
            esac
        done
        verify_transient() {{
            for file in {transient_files}; do
                [ ! -L "$file" ] && {{ [ ! -e "$file" ] || [ -f "$file" ]; }} || return 1
            done
            [ ! -L {control} ] || return 1
            if [ ! -e {control} ]; then return 0; fi
            [ -d {control} ] && [ ! -L {socket} ] || return 1
            if [ -e {socket} ] && [ ! -S {socket} ]; then return 1; fi
            for entry in {control}/* {control}/.[!.]* {control}/..?*; do
                if [ ! -e "$entry" ] && [ ! -L "$entry" ]; then continue; fi
                [ "$entry" = {socket} ] || return 1
            done
        }}
        if ! verify_transient; then
            echo NETRUNNER_OWNERSHIP_UNVERIFIED
            exit 0
        fi
        # Settings belong to the operator. Never stage, print or delete them.
        settings_stamp() {{
            for name in boot.conf wpa.conf; do
                file={root}/$name
                test ! -L "$file" || return 1
                if [ -e "$file" ]; then
                    test -f "$file" || return 1
                    sha256sum "$file" || return 1
                fi
            done
        }}
        saved=$(settings_stamp)
        if [ "$resume_ap" = 1 ]; then
            config={root}/boot.conf
            valid_ap
            ap_ready
            test -n "$owned"
            test -f {_NETRUNNER_STARTUP}
            test "$(hostapd_cli -p /tmp/var/run/hostapd -i wlan0 status | grep -c '^num_sta\[0\]=0$')" = 1
            for daemon in hostapd udhcpd; do
                daemon_pid=$(pidof "$daemon")
                case " $owned " in *" $daemon_pid:"*) ;; *) exit 7;; esac
            done
        fi
        mkdir {retired}
        phase=STOP
        restore() {{
            failure=$?
            set +e
            for file in {retired}/*; do
                live="{root}/${{file##*/}}"
                if [ -f "$file" ] && [ ! -e "$live" ] && [ ! -L "$live" ]; then mv "$file" "$live"; fi
            done
            if [ -f {retired_startup} ] && [ ! -e {_NETRUNNER_STARTUP} ] && [ ! -L {_NETRUNNER_STARTUP} ] &&
               ({' && '.join(tests)}); then
                if [ -f {retired}/.resume-ap ] && [ {retired}/.resume-ap -ef {root}/.resume-ap ]; then
                    rm -f {root}/.resume-ap || phase=RESTORE
                fi
                if mv {retired_startup} {_NETRUNNER_STARTUP} && [ "$resume_ap" = 1 ] &&
                   approved_startup_file {_NETRUNNER_STARTUP} && valid_ap &&
                   current_settings=$(settings_stamp) && [ "$saved" = "$current_settings" ]; then
                    for attempt in 1 2 3; do
                        if ap_ready; then break; fi
                        if ! pidof hostapd udhcpd wpa_supplicant >/dev/null; then
                            addresses=$(ip -o -4 addr show dev wlan0) || break
                            if [ -z "$addresses" ] || ap_address; then
                                {_NETRUNNER_STARTUP} start 9<&- </dev/null >/dev/null 2>&1
                            fi
                            break
                        fi
                        sleep 1
                    done
                    for attempt in 1 2 3 4 5; do
                        if ap_ready; then break; fi
                        sleep 1
                    done
                    if ! ap_ready; then phase=RESTORE; fi
                fi
            fi
            rm -f {retired}/.resume-ap
            if [ "$resume_ap" = 1 ]; then echo "NETRUNNER_UNLOAD_FAILED_$phase"; fi
            rmdir {retired}
            rmdir {lock}
            exit "$failure"
        }}
        trap restore 0
        trap 'exit 73' HUP INT TERM
        network_inventory
        verify_startup
        if [ -f {_NETRUNNER_STARTUP} ]; then mv {_NETRUNNER_STARTUP} {retired_startup}; fi
        for process in $owned; do
            pid_to_stop=${{process%%:*}}
            if process_identity "$pid_to_stop"; then
                if [ "$start" = "${{process#*:}}" ]; then kill "$pid_to_stop"; fi
            elif [ "$?" -eq 2 ] && [ -d "/proc/$pid_to_stop" ]; then exit 1
            fi
        done
        # A terminating process can still be listed after its /proc executable
        # disappears. Retry observation only. Never signal a replacement PID.
        phase=WAIT
        settled=no
        for attempt in 1 2 3 4 5; do
            if network_inventory && [ -z "$owned" ]; then settled=yes; break; fi
            sleep 1
        done
        test "$settled" = yes
        if [ "$resume_ap" = 1 ]; then
            phase=ADDRESS
            addresses=$(ip -o -4 addr show dev wlan0)
            if [ -n "$addresses" ]; then
                ap_address
                ip -4 addr del 192.168.0.1/24 dev wlan0
            fi
            remaining=$(ip -o -4 addr show dev wlan0)
            test -z "$remaining"
        fi
        phase=FILES
        for name in {tool_names}; do mv "{root}/$name" {retired}/; done
        # The daemon scan can lose a /proc entry after the first idle check.
        # Retry only the observation, never the signals, moves or address change.
        phase=RECHECK
        for attempt in 1 2 3; do
            if network_inventory; then
                test -z "$owned"
                break
            else
                scan_rc=$?
                test "$scan_rc" = 2 && test "$attempt" != 3 || exit 1
                sleep 1
            fi
        done
        phase=BACKUPS
        for previous in {root}/.previous-*; do
            if [ -d "$previous" ]; then
                verified_backup "$previous"
                for name in {tool_names}; do rm -f "$previous/$name"; done
                rmdir "$previous"
            fi
        done
        verify_startup_backups
        if [ -d {root}/startup-backups ]; then
            for backup in {root}/startup-backups/startup.before-*.backup; do
                if [ -f "$backup" ]; then rm -f "$backup"; fi
            done
            rmdir {root}/startup-backups
        fi
        phase=TRANSIENT
        verify_transient
        phase=SETTINGS
        current_settings=$(settings_stamp)
        test "$saved" = "$current_settings"
        phase=TRANSIENT
        rm -f {transient_files}
        if [ -d {control} ]; then rm -f {socket}; rmdir {control}; fi
        for file in {transient_files} {control}; do test ! -e "$file"; test ! -L "$file"; done
        # Keep all rollback inputs until the restart marker is published.
        if [ "$resume_ap" = 1 ]; then
            phase=MARKER
            sha256sum "$config" > {retired}/.resume-ap
            ln -T {retired}/.resume-ap {root}/.resume-ap
        fi
        phase=CLEANUP
        rm -f {' '.join(f'{retired}/{name}' for name in _NETRUNNER_TOOLS)}
        rm -f {retired_startup} {retired}/.resume-ap
        rmdir {retired}
        rmdir {lock}
        trap - 0
        if [ -z "$saved" ]; then
            rmdir {root}
            test ! -e {root}
        else
            current_settings=$(settings_stamp)
            test "$saved" = "$current_settings"
            for file in {root}/* {root}/.[!.]* {root}/..?*; do
                if [ ! -e "$file" ] && [ ! -L "$file" ]; then continue; fi
                case "${{file##*/}}" in boot.conf|wpa.conf) ;; .resume-ap) test "$resume_ap" = 1;; *) exit 7;; esac
            done
        fi
        test ! -L {root}
        test ! -e {_NETRUNNER_STARTUP}
        test ! -L {_NETRUNNER_STARTUP}
        sync
        echo NETRUNNER_TOOLS_REMOVED
        """
        # The Max SSH server rejects long exec requests. Buffer and authenticate
        # this fixed program in full before allowing even its first side effect.
        program = (netrunner_boot_guard(expected_boot_id) + command).rstrip().encode('utf-8')
        digest = hashlib.sha256(program).hexdigest()
        launcher = ('set -e; program=$(cat); '
                    f'test "${{#program}}" -eq {len(program)}; '
                    'sum=$(printf "%s" "$program" | sha256sum); '
                    f'test "${{sum%% *}}" = {digest}; '
                    'exec sh -c "$program"')
        with TemporaryFile() as source, self._authenticated_args(
                enrollment.target, enrollment.host_public_key, enrollment.credential,
                enrollment.check, stdin=True, channel_timeout=30) as (args, env):
            source.write(program)
            source.seek(0)
            try:
                code, output = self._capture([*args, launcher], env, source=source, timeout=25)
            except AccessDenied as error:
                if str(error) == 'SSH_OBSERVATION_TIMEOUT':
                    raise AccessDenied('NETRUNNER_REMOVAL_TIMEOUT') from None
                raise
        check_netrunner_boot_reply(output)
        receipt = output.strip()
        if code == 0 and receipt in (b'NETRUNNER_OWNERSHIP_UNVERIFIED', b'NETRUNNER_NETWORK_STATE_UNVERIFIED',
                                     b'NETRUNNER_LEGACY_DHCP_ACTIVE', b'NETRUNNER_RECEIVER_LOCK_HELD'):
            raise AccessDenied(receipt.decode('ascii'))
        if re.fullmatch(rb'NETRUNNER_UNLOAD_FAILED_(STOP|WAIT|ADDRESS|FILES|RECHECK|BACKUPS|TRANSIENT|SETTINGS|MARKER|CLEANUP|RESTORE)', receipt):
            raise AccessDenied(receipt.decode('ascii'))
        if code != 0 or receipt != b'NETRUNNER_TOOLS_REMOVED':
            raise AccessDenied('NETRUNNER_REMOVAL_UNCONFIRMED')

    def save_netrunner_rtsp_settings(self, enrollment, encoder_digest, expected_digest, payload):
        if (not all(isinstance(item, str) and re.fullmatch('[a-f0-9]{64}', item)
                    for item in (encoder_digest, expected_digest))
                or not isinstance(payload, bytes) or not 0 < len(payload) <= 65536):
            raise AccessDenied('NETRUNNER_RTSP_SETTINGS_INVALID')
        wanted = hashlib.sha256(payload).hexdigest()
        command = f"""set -eu
config=/factory/config.json
lock=/tmp/ascent_rtsp_encoder.lock
umask 077
mkdir "$lock" || exit 10
tmp=
cleanup() {{
    if [ -n "$tmp" ]; then rm -f "$tmp"; fi
    rmdir "$lock"
}}
trap cleanup EXIT
trap 'exit 73' HUP INT TERM
test -f "$config" && test ! -L "$config" || exit 7
encoder=$(sha256sum /ar8030soc/ar_ldy_gnd)
test "${{encoder%% *}}" = {encoder_digest} || exit 8
before=$(sha256sum "$config")
test "${{before%% *}}" = {expected_digest} || exit 9
tmp=$(mktemp /factory/.ascent_rtsp_encoder.XXXXXX)
cp -p "$config" "$tmp"
head -c 65537 > "$tmp"
written=$(sha256sum "$tmp")
test "${{written%% *}}" = {wanted}
test -f "$config" && test ! -L "$config" || exit 7
before=$(sha256sum "$config")
test "${{before%% *}}" = {expected_digest} || exit 9
mv -f "$tmp" "$config"
sync
printf '%s\\n' RTSP_ENCODER_SAVED:{wanted}
"""
        with TemporaryFile() as source:
            source.write(payload)
            source.seek(0)
            with self._authenticated_args(
                enrollment.target, enrollment.host_public_key, enrollment.credential,
                enrollment.check, stdin=True, channel_timeout=25
            ) as (args, env):
                code, reply = self._capture([*args, command], env, source=source, timeout=20)
        return {'rc': code, 'stdout': reply.decode('utf-8', errors='replace')}

    def _upload_reviewed_picker_asset(self, enrollment, filename, payload, *, owner, token, release_version=None):
        from .picker_unload import PICKER_MAX_FILES

        name = filename.removeprefix('picker-') if isinstance(filename, str) else ''
        if release_version is None:
            digest = PICKER_MAX_FILES.get(name)
        else:
            from .picker_unload import releases
            selected = releases().get(release_version)
            digest = selected.files.get(name) if selected and name in PICKER_MAX_FILES else None
        if (digest is None or filename != 'picker-' + name or not isinstance(payload, bytes)
                or not 0 < len(payload) <= 1024 * 1024
                or hashlib.sha256(payload).hexdigest() != digest):
            raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED')
        from .picker_unload import lock_commands
        guard, _ = lock_commands(owner, token)
        path = f'/tmp/{filename}'
        # Never expose a partial upload at the worker's shared staging path.
        # A resumed SSH stream must prove ownership again after receiving bytes.
        command = guard + f"""set -eu
umask 077
stage=$(mktemp {path}.XXXXXX)
trap 'rm -f "$stage"' EXIT
cat > "$stage"
test "$(sha256sum "$stage" | cut -d ' ' -f1)" = {digest}
{guard}
test ! -L {path}
if [ ! -e {path} ]; then ln -T "$stage" {path}; fi
test -f {path} && test ! -L {path} || exit 7
test "$(sha256sum {path} | cut -d ' ' -f1)" = {digest}
echo PICKER_TRANSFER_VERIFIED
"""
        with self._authenticated_args(
            enrollment.target, enrollment.host_public_key, enrollment.credential,
            enrollment.check, stdin=True, channel_timeout=30,
        ) as (args, env), TemporaryFile() as source:
            source.write(payload)
            source.seek(0)
            code, reply = self._capture([*args, command], env, source=source, timeout=25)
        if code == 8:
            raise AccessDenied('PICKER_RECEIVER_LOCK_HELD')
        if code != 0 or reply.strip() != b'PICKER_TRANSFER_VERIFIED':
            raise AccessDenied('PICKER_TRANSFER_UNCONFIRMED')
        return {'remote_path': path}

    def _restore_reviewed_classic_mapster(self, enrollment, transfer, command, timeout, *, boot_id):
        from .mapster_status import CLASSIC_RESTORE_TRANSFER_DIGEST, _CLASSIC_LOAD_PROGRAM, _CLASSIC_RESTORE_FILES

        return self._stage_reviewed_classic_mapster(
            enrollment, transfer, command, timeout, boot_id, _CLASSIC_LOAD_PROGRAM,
            CLASSIC_RESTORE_TRANSFER_DIGEST, '.mapster-classic-load', _CLASSIC_RESTORE_FILES)

    def _migrate_classic_mapster(self, enrollment, transfer, command, timeout, *, boot_id):
        from .mapster_status import _MIGRATE_PROGRAM, _MIGRATION_FILES, _MIGRATION_TRANSFER
        return self._stage_reviewed_classic_mapster(
            enrollment, transfer, command, timeout, boot_id, _MIGRATE_PROGRAM,
            _MIGRATION_TRANSFER, '.mapster-classic-migration', _MIGRATION_FILES)

    def _stage_stock_classic_mapster(self, enrollment, program, transfer, command, timeout, *, boot_id):
        from .mapster_status import (
            CLASSIC_STOCK_FILES, _CLASSIC_RESTORE_FILES,
            _CLASSIC_STOCK_INSTALL_PROGRAM, _CLASSIC_STOCK_RELOAD_PROGRAM,
            _CLASSIC_STOCK_TRANSFER_DIGEST, _CLASSIC_STOCK_RELOAD_TRANSFER_DIGEST,
        )

        if program is _CLASSIC_STOCK_INSTALL_PROGRAM:
            selection = (_CLASSIC_STOCK_TRANSFER_DIGEST, '.mapster-classic-stock', CLASSIC_STOCK_FILES)
        elif program is _CLASSIC_STOCK_RELOAD_PROGRAM:
            selection = (_CLASSIC_STOCK_RELOAD_TRANSFER_DIGEST, '.mapster-classic-load', _CLASSIC_RESTORE_FILES)
        else:
            raise AccessDenied('MAPSTER_CLASSIC_TRANSFER_UNVERIFIED')
        return self._stage_reviewed_classic_mapster(enrollment, transfer, command, timeout, boot_id, program, *selection)

    def _stage_reviewed_classic_mapster(
        self, enrollment, transfer, command, timeout, boot_id, program, digest, directory, files,
    ):
        from .mapster_status import classic_boot_guard
        guard = classic_boot_guard(boot_id)
        if (not isinstance(transfer, bytes) or not 0 < len(transfer) <= 2 * 1024 * 1024
                or hashlib.sha256(transfer).hexdigest() != digest
                or type(timeout) is not int or not isinstance(command, str)
                or program.command_timeouts.get(hashlib.sha256(command.encode()).hexdigest()) != timeout):
            raise AccessDenied('MAPSTER_CLASSIC_TRANSFER_UNVERIFIED')
        cleanup_paths = ' '.join(f'"$stage/{name}"' for name in files)
        prepare_parent = ''
        make_stage = 'mkdir "$stage"'
        if directory == '.mapster-classic-migration':
            # The pinned worker validates the real path and hashes before
            # copying. Give each attempt its own volatile staging directory.
            # A killed SSH process cannot leave the next upload wedged.
            declaration = 'stage=/usrdata/ascent/.mapster-classic-migration\n'
            if command.count(declaration) != 1:
                raise AccessDenied('MAPSTER_CLASSIC_TRANSFER_UNVERIFIED')
            command = command.replace(declaration, '', 1)
            make_stage = 'stage=$(mktemp -d /tmp/ascent-mapster-migration.XXXXXX)'
        if directory == '.mapster-classic-stock':
            prepare_parent = ('test "$(readlink -f /usrdata)" = /usrdata\n'
                              'test ! -L /usrdata/ascent\n'
                              'mkdir -p /usrdata/ascent\n')
        staged_command = f"""set -eu
{guard}umask 077
stage=/usrdata/ascent/{directory}
{prepare_parent}test -d /usrdata/ascent
test ! -L /usrdata/ascent
test "$(readlink -f /usrdata/ascent)" = /usrdata/ascent
{make_stage}
cleanup() {{
    rm -f {cleanup_paths}
    rmdir "$stage"
}}
trap cleanup EXIT
trap 'exit 73' HUP INT TERM
tar -xf - -C "$stage"
(
{command}
)
"""
        with self._authenticated_args(
            enrollment.target, enrollment.host_public_key, enrollment.credential,
            enrollment.check, stdin=True, channel_timeout=timeout + 5,
        ) as (args, env), TemporaryFile() as source:
            source.write(transfer)
            source.seek(0)
            enrollment.check()
            code, reply = self._capture([*args, staged_command], env, source=source, timeout=timeout)
        enrollment.check()
        if code == 87:
            raise AccessDenied('WIDGET_BOOT_CHANGED')
        return {'rc': code, 'stdout': reply.decode('utf-8', errors='replace')}

    def _classic_picker_step(self, enrollment, kit, action, boot_id):
        from io import BytesIO
        from tarfile import TarFile, TarInfo
        from zipfile import ZipFile
        from .picker_unload import CLASSIC_ARCHIVES, CLASSIC_PICKER_KIT, LEGACY_ARCHIVES, classic_pair, OSD_ARCHIVES, OSD_KIT

        if (action not in ('status', 'load', 'unload') or not isinstance(boot_id, str)
                or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', boot_id)
                or (hashlib.sha256(kit).hexdigest() != OSD_ARCHIVES[OSD_KIT]
                    and not (action == 'status' and hashlib.sha256(kit).hexdigest() in (
                             CLASSIC_ARCHIVES[CLASSIC_PICKER_KIT],
                             LEGACY_ARCHIVES['ascent-picker-classic-lifecycle-1.2.10.zip'],
                             LEGACY_ARCHIVES['ascent-picker-classic-lifecycle-1.2.11.zip'])))):
            raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED')
        boot_guard = f'test "$(cat /proc/sys/kernel/random/boot_id)" = {boot_id} || exit 70'
        pair = classic_pair()
        prior = classic_pair('1.2.10')
        connected = classic_pair('1.2.11')
        predecessor = classic_pair('1.2.12')
        display = classic_pair('1.2.13')
        rack = classic_pair('1.2.14')
        sparse = classic_pair('1.2.15')
        visibility = classic_pair('1.2.17')
        progress = classic_pair('1.2.18')
        root = '/usrdata/ascent/native-widgets-v1'
        # The worker validates its supervisor, checksums and ownership before
        # every operation. A foreign paired receipt forbids even an unload. The
        # reviewed predecessor receipts are recognised for in-place upgrade.
        guard = boot_guard + '\n' + pair.probe().rstrip() + ' >/dev/null\n' + (
            f'test "$previous" = absent || test "$previous" = {pair.digest} || test "$previous" = {prior.digest} || test "$previous" = {connected.digest} || test "$previous" = {predecessor.digest} || test "$previous" = {display.digest} || test "$previous" = {rack.digest} || test "$previous" = {sparse.digest} || test "$previous" = {visibility.digest} || test "$previous" = {progress.digest} || exit 71\n')
        worker = 'classic-picker-lifecycle.sh'
        with ZipFile(BytesIO(kit)) as archive:
            if action != 'load':
                if action == 'status':
                    command = guard + f'''
state=$(sh -s status) || exit $?
manager=$(sha256sum {root}/native-start.sh) || exit 3
if [ "${{manager%% *}}" = 252f2928fbc2e91a6a662b3e0380f92d31817458a801acb6b52e0a03ec7f60f5 ]; then
    echo PICKER_LEGACY_BOOT
fi
if [ "$state" = PICKER_CLASSIC_ENABLED ] && [ "$previous" = {pair.digest} ]; then
    (
{pair.verify(root)}
    ) >/dev/null
    echo PICKER_CLASSIC_PAIRED
elif [ "$state" = PICKER_CLASSIC_ENABLED ] && [ "$previous" = {prior.digest} ]; then
    (
{prior.verify(root)}
    ) >/dev/null
    echo PICKER_CLASSIC_PRIOR
elif [ "$state" = PICKER_CLASSIC_ENABLED ] && [ "$previous" = {connected.digest} ]; then
    (
{connected.verify(root)}
    ) >/dev/null
    echo PICKER_CLASSIC_CONNECTED
elif [ "$state" = PICKER_CLASSIC_ENABLED ] && [ "$previous" = {predecessor.digest} ]; then
    (
{predecessor.verify(root)}
    ) >/dev/null
    echo PICKER_CLASSIC_PREDECESSOR
elif [ "$state" = PICKER_CLASSIC_ENABLED ] && [ "$previous" = {display.digest} ]; then
    (
{display.verify(root)}
    ) >/dev/null
    echo PICKER_CLASSIC_DISPLAY
elif [ "$state" = PICKER_CLASSIC_ENABLED ] && [ "$previous" = {rack.digest} ]; then
    (
{rack.verify(root)}
    ) >/dev/null
    echo PICKER_CLASSIC_RACK
elif [ "$state" = PICKER_CLASSIC_ENABLED ] && [ "$previous" = {sparse.digest} ]; then
    (
{sparse.verify(root)}
    ) >/dev/null
    echo PICKER_CLASSIC_SPARSE
elif [ "$state" = PICKER_CLASSIC_ENABLED ] && [ "$previous" = {visibility.digest} ]; then
    (
{visibility.verify(root)}
    ) >/dev/null
    echo PICKER_CLASSIC_VISIBILITY
elif [ "$state" = PICKER_CLASSIC_ENABLED ] && [ "$previous" = {progress.digest} ]; then
    (
{progress.verify(root)}
    ) >/dev/null
    echo PICKER_CLASSIC_PROGRESS
elif [ "$state" = PICKER_CLASSIC_ABSENT ] && [ "$previous" != absent ]; then
    echo PICKER_CLASSIC_PARTIAL
else
    echo "$state"
fi
'''
                else:
                    command = guard + f"""
sh -s unload
if [ "$previous" = {prior.digest} ]; then
    (
{prior.remove(root)}
    ) >/dev/null
elif [ "$previous" = {connected.digest} ]; then
    (
{connected.remove(root)}
    ) >/dev/null
elif [ "$previous" = {predecessor.digest} ]; then
    (
{predecessor.remove(root)}
    ) >/dev/null
elif [ "$previous" = {display.digest} ]; then
    (
{display.remove(root)}
    ) >/dev/null
elif [ "$previous" = {rack.digest} ]; then
    (
{rack.remove(root)}
    ) >/dev/null
elif [ "$previous" = {sparse.digest} ]; then
    (
{sparse.remove(root)}
    ) >/dev/null
elif [ "$previous" = {visibility.digest} ]; then
    (
{visibility.remove(root)}
    ) >/dev/null
elif [ "$previous" = {progress.digest} ]; then
    (
{progress.remove(root)}
    ) >/dev/null
else
    (
{pair.remove(root)}
    ) >/dev/null
fi
"""
                reply = self._run_reviewed_widget_command(
                    enrollment, command, 25 if action == 'unload' else 6, source_data=archive.read(worker))
                if action == 'status' and reply.get('rc') == 3:
                    from .mapster_shared import interrupted_command
                    partial = self._run_reviewed_widget_command(enrollment, interrupted_command(boot_id), 6)
                    if partial.get('rc') == 0 and partial.get('stdout') == 'STARTUP_INTERRUPTED\n':
                        return partial
                    reply = self._run_reviewed_widget_command(
                        enrollment, boot_guard + '\n' + _CLASSIC_PICKER_STOCK_STATUS, 6)
                return reply
            # A previous connection may have ended after publishing the host
            # and before attaching its boot hook. Reconcile on every Load.
            # A legacy coexisting supervisor already owns its boot path.
            from .mapster_shared import boot_command
            attach = guard + f"""
manager=$(sha256sum {root}/native-start.sh)
if [ "${{manager%% *}}" = 252f2928fbc2e91a6a662b3e0380f92d31817458a801acb6b52e0a03ec7f60f5 ]; then
    echo PICKER_LEGACY_BOOT
else
{boot_command(boot_id)}
fi
"""
            enrollment.check()
            reply = self._run_reviewed_widget_command(enrollment, attach, 20)
            enrollment.check()
            if reply.get('rc') in (70, 87):
                raise AccessDenied('WIDGET_BOOT_CHANGED')
            if reply.get('rc') != 0 or reply.get('stdout', '').strip() not in (
                    'PICKER_LEGACY_BOOT', 'SHARED_WIDGET_BOOT_ATTACHED'):
                raise AccessDenied('WIDGET_HOST_SETUP_UNCONFIRMED')
            # Only names and bytes from the digest-pinned kit enter the transfer.
            with TemporaryFile() as source:
                with TarFile(fileobj=source, mode='w') as transfer:
                    for name in archive.namelist():
                        data = archive.read(name)
                        entry = TarInfo(name)
                        entry.size = len(data)
                        transfer.addfile(entry, BytesIO(data))
                source.seek(0)
                cleanup = ' '.join(f'"$stage/{name}"' for name in archive.namelist())
                command = f"""set -eu
{guard}
umask 077
test "$(readlink -f /usrdata/ascent)" = /usrdata/ascent
stage=/tmp/ascent-picker-classic-staged
mkdir "$stage"
cleanup() {{ rm -f {cleanup}; rmdir "$stage"; }}
trap cleanup EXIT
trap 'exit 73' HUP INT TERM
tar -xf - -C "$stage"
sh "$stage/{worker}" load
{boot_guard}
{_CLASSIC_PICKER_RESUME}
if [ "$previous" = absent ]; then
    (
{pair.commit(root)}
    ) >/dev/null
elif [ "$previous" = {prior.digest} ]; then
    (
{pair.commit(root, prior.digest)}
    ) >/dev/null
elif [ "$previous" = {connected.digest} ]; then
    (
{pair.commit(root, connected.digest)}
    ) >/dev/null
elif [ "$previous" = {predecessor.digest} ]; then
    (
{pair.commit(root, predecessor.digest)}
    ) >/dev/null
elif [ "$previous" = {display.digest} ]; then
    (
{pair.commit(root, display.digest)}
    ) >/dev/null
elif [ "$previous" = {rack.digest} ]; then
    (
{pair.commit(root, rack.digest)}
    ) >/dev/null
elif [ "$previous" = {sparse.digest} ]; then
    (
{pair.commit(root, sparse.digest)}
    ) >/dev/null
elif [ "$previous" = {visibility.digest} ]; then
    (
{pair.commit(root, visibility.digest)}
    ) >/dev/null
elif [ "$previous" = {progress.digest} ]; then
    (
{pair.commit(root, progress.digest)}
    ) >/dev/null
fi
{_picker_handover_command(pair, root, boot_guard)}"""
                with self._authenticated_args(
                    enrollment.target, enrollment.host_public_key, enrollment.credential,
                    enrollment.check, stdin=True, channel_timeout=35,
                ) as (args, env):
                    enrollment.check()
                    return self._classic_picker_transfer(enrollment, args, env, command, source)

    #: The 8 common startup files of the shared Classic widget-host layout.
    _CLASSIC_WIDGET_HOST_FILES = (
        'gui_run.native.sh', 'libascent_native_qt_overlay.so',
        'libascent_native_uart_tap.so', 'manifest.json', 'native-start.sh',
        'payload.sha256', 'uart-launch.sh', 'ui-launch.sh',
    )

    def _classic_startup_version(self, enrollment, boot_id):
        """Read the installed shared-startup version under the bound boot.

        Routes a 1.2.10/1.2.11/1.2.12 host, or an interrupted prefix (which keeps
        its pre-transition payload), to the worker that completes it. Returns None
        when no verified shared payload is present.
        """
        from .picker_unload import CLASSIC_STARTUP_PAYLOADS
        if not isinstance(boot_id, str) or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', boot_id):
            raise AccessDenied('WIDGET_HOST_PAYLOAD_UNVERIFIED')
        boot_guard = f'test "$(cat /proc/sys/kernel/random/boot_id)" = {boot_id} || exit 70'
        root = '/usrdata/ascent/native-widgets-v1'
        command = (f'{boot_guard}\n'
                   f'test -f "{root}/payload.sha256" && test ! -L "{root}/payload.sha256" || exit 5\n'
                   f'sha256sum "{root}/payload.sha256"')
        with self._authenticated_args(
                enrollment.target, enrollment.host_public_key, enrollment.credential,
                enrollment.check, stdin=True, channel_timeout=20) as (args, env):
            enrollment.check()
            reply = self._classic_picker_transfer(enrollment, args, env, command, subprocess.DEVNULL)
        if reply.get('rc') == 70:
            raise AccessDenied('WIDGET_BOOT_CHANGED')
        if reply.get('rc') != 0:
            return None
        fields = reply.get('stdout', '').split()
        return CLASSIC_STARTUP_PAYLOADS.get(fields[0]) if fields else None

    def _provision_classic_widget_host(self, enrollment, startup, boot_id, *, transition=None):
        """Provision common startup files for the first-generation Ascent VRX.

        Publish the verified shared files in an empty layout. The worker
        prepares its marker and files before the final atomic rename. It
        refuses to replace a populated host or another widget's files.
        """
        from io import BytesIO
        from tarfile import TarFile, TarInfo
        from zipfile import ZipFile
        from .picker_unload import CLASSIC_ARCHIVES, CLASSIC_STARTUP_KIT, CLASSIC_STARTUP_WORKER, LEGACY_ARCHIVES

        kit_bytes, worker_bytes = startup
        if transition not in (None, 'upgrade', 'rollback'):
            raise AccessDenied('WIDGET_HOST_PAYLOAD_UNVERIFIED')
        worker = 'change-classic-startup.sh' if transition else 'stage-classic-startup.sh'
        files = self._CLASSIC_WIDGET_HOST_FILES
        # Each transition step is one pinned (kit, stage-worker) pair. Upgrade
        # advances 1.2.10->1.2.11 (observer worker) or 1.2.11->1.2.12 (display
        # worker); rollback reverses each with the same worker and the lower kit.
        kit12, stage12 = CLASSIC_ARCHIVES[CLASSIC_STARTUP_KIT], CLASSIC_ARCHIVES[CLASSIC_STARTUP_WORKER]
        kit11 = LEGACY_ARCHIVES['classic-widget-startup-1.2.11.zip']
        stage11 = LEGACY_ARCHIVES['classic-widget-stage-1.2.11.zip']
        kit10 = LEGACY_ARCHIVES['classic-widget-startup-1.2.10.zip']
        from .picker_unload import OSD_ARCHIVES, OSD_HOST, OSD_STAGE
        admitted = {'upgrade': {(OSD_ARCHIVES[OSD_HOST], OSD_ARCHIVES[OSD_STAGE]), (kit12, stage12), (kit11, stage11)},
                    'rollback': {(kit11, stage12), (kit10, stage11)},
                    None: {(kit12, stage12)}}[transition]
        pair = (hashlib.sha256(kit_bytes).hexdigest(), hashlib.sha256(worker_bytes).hexdigest())
        if (not isinstance(boot_id, str) or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', boot_id)
                or pair not in admitted):
            raise AccessDenied('WIDGET_HOST_PAYLOAD_UNVERIFIED')
        boot_guard = f'test "$(cat /proc/sys/kernel/random/boot_id)" = {boot_id} || exit 70'
        with ZipFile(BytesIO(kit_bytes)) as kit, ZipFile(BytesIO(worker_bytes)) as work:
            if set(kit.namelist()) != set(files) or worker not in work.namelist():
                raise AccessDenied('WIDGET_HOST_PAYLOAD_UNVERIFIED')
            with TemporaryFile() as source:
                with TarFile(fileobj=source, mode='w') as transfer:
                    for name in (*files, worker):
                        data = kit.read(name) if name in files else work.read(worker)
                        entry = TarInfo(name)
                        entry.size = len(data)
                        transfer.addfile(entry, BytesIO(data))
                source.seek(0)
                copies = '; '.join(f'cp "$tmp/{name}" "$input/{name}"' for name in files)
                # Cleanup removes ONLY the two input directories this call creates, and
                # only after each is created (created_* flags), so a collision with
                # another operation can never delete its files.
                command = f"""set -eu
{boot_guard}
umask 077
{'' if transition else 'mkdir -p /usrdata/ascent'}
test "$(readlink -f /usrdata/ascent)" = /usrdata/ascent
tmp=/tmp/ascent-widget-host-input
input=/tmp/ascent-classic-startup-input
created_tmp=; created_input=
cleanup() {{ [ -n "$created_input" ] && rm -rf "$input"; [ -n "$created_tmp" ] && rm -rf "$tmp"; }}
trap cleanup EXIT
trap 'exit 73' HUP INT TERM
test ! -e "$tmp" && test ! -L "$tmp" && test ! -e "$input" && test ! -L "$input"
mkdir "$tmp"; created_tmp=1
mkdir "$input"; created_input=1
tar -xf - -C "$tmp"
{copies}
"""
                if transition:
                    command += f"""
{boot_guard}
sh "$tmp/{worker}" {transition}
{boot_guard}
"""
                else:
                    command += f"""
# The pinned staging worker requests a no-target-directory rename.
# Stock BusyBox lacks -T. Give the source its final basename inside a
# private directory, then move to the known parent without overwriting.
# A competing destination leaves the source in place even on exit 0.
staged=$(sh -c '
mv() {{
    [ "$#" = 3 ] && [ "$1" = -T ] && [ "$2" = "$candidate" ] && [ "$3" = "$root" ] || return 1
    [ ! -e "$root" ] && [ ! -L "$root" ] || return 1
    slot=$(mktemp -d "$parent/.publish.XXXXXX") || return 1
    next="$slot/native-widgets-v1"
    command mv "$candidate" "$next" || {{ rmdir "$slot"; return 1; }}
    candidate="$next"
    command mv -n "$next" "$parent/" || return 1
    [ ! -e "$next" ] && [ ! -L "$next" ] || return 1
    rmdir "$slot"
}}
. "$1"
' sh "$tmp/{worker}") || exit 4
test "$staged" = CLASSIC_WIDGET_STARTUP_STAGED || exit 4
mkdir -p /usrdata/ascent/widget_state
test "$(readlink -f /usrdata/ascent/widget_state)" = /usrdata/ascent/widget_state
enable=/usrdata/ascent/native-widgets-v1/.enabled
test ! -L "$enable"
[ -e "$enable" ] || (set -C; : > "$enable")
test -f "$enable"
sync
{boot_guard}
printf '%s\\n' CLASSIC_WIDGET_HOST_READY
"""
                with self._authenticated_args(
                    enrollment.target, enrollment.host_public_key, enrollment.credential,
                    enrollment.check, stdin=True, channel_timeout=35,
                ) as (args, env):
                    enrollment.check()
                    return self._classic_picker_transfer(enrollment, args, env, command, source)

    def _classic_picker_transfer(self, enrollment, args, env, command, source):
        # Some Dropbear builds reset the channel at teardown. A stream transfer
        # never retries. Require a complete final footer and a subsequent probe.
        wrapped = ('( ' + command + '\n)\n__ac_rc=$?\n'
                   'printf "\\n%s%d\\n" ' + "'" + self._WIDGET_RC_SENTINEL + "'" + ' "$__ac_rc"\n')
        wrapped_bytes = wrapped.encode('utf-8')
        # The classic LOAD script embeds the full release manifest and per-file
        # verification three times, so it exceeds the receiver command buffer
        # (~8 KiB). Frame an oversized script through stdin with the shared upload
        # launcher -- exactly as every other reviewed widget transfer does -- so
        # the receiver never silently truncates it on argv. The tar payload the
        # script reads from stdin is carried after the script by the same launcher.
        if len(wrapped_bytes) > self._WIDGET_COMMAND_LIMIT:
            upload = _WidgetUpload(wrapped_bytes, source.read(), enrollment.check)
            _, data = self._capture([*args, upload.launcher()], env, source=upload, timeout=30)
        else:
            _, data = self._capture([*args, wrapped], env, source=source, timeout=30)
        final = re.search(rb'\n' + re.escape(self._WIDGET_RC_SENTINEL.encode()) + rb'([0-9]{1,3})\n\Z', data)
        if not final:
            raise AccessDenied('PICKER_CLASSIC_STEP_UNCONFIRMED')
        return {'rc': int(final[1]), 'stdout': data[:final.start()].decode('ascii', errors='replace')}

    _WIDGET_RC_SENTINEL = '__AC_WIDGET_RC__'
    #: Scripts larger than this are framed through stdin instead of argv, because
    #: the receiver command buffer (~8 KiB) truncates an oversized remote command.
    _WIDGET_COMMAND_LIMIT = 7000

    def read_ground17_for_stream(self, enrollment, boot):
        """Return only an exact stock Ascent VRX 19.2.17 application."""
        from .netrunner_usb import GROUND17, SIZE17, GROUND_LAUNCH
        if not boot:
            raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
        command = netrunner_boot_guard(boot) + (
            'set -e; app=/usrdata/fpv/ar_ldy_gnd; test -f "$app"; test ! -L "$app"; '
            f'test "$(sha256sum "$app" | cut -d " " -f1)" = {GROUND17}; '
            'launch=/usrdata/fpv/fpv_gnd_run.sh; '
            f'if [ "$(sha256sum "$launch" | cut -d " " -f1)" != {GROUND_LAUNCH} ]; then '
            'launch=/usrdata/ascent/native-widgets-v1/fpv_gnd_run.original.sh; fi; '
            'test -f "$launch"; test ! -L "$launch"; cat "$app" "$launch"')
        with self._authenticated_args(enrollment.target, enrollment.host_public_key,
                                      enrollment.credential, enrollment.check, channel_timeout=65) as (args, env):
            code, data = self._capture([*args,command],env,timeout=60,limit=SIZE17+755)
        enrollment.check()
        if (code or len(data)!=SIZE17+755 or hashlib.sha256(data[:SIZE17]).hexdigest()!=GROUND17
                or hashlib.sha256(data[SIZE17:]).hexdigest()!=GROUND_LAUNCH):
            raise AccessDenied('STREAM_STOCK_UNCONFIRMED')
        return data[:SIZE17], data[SIZE17:]

    def _run_reviewed_widget_command(self, enrollment, command, timeout, *, source_data=None, limit=None):
        """Execute one step already verified by the host-owned program registry.

        The reviewed command runs in a subshell whose exit status is emitted as a
        trailing sentinel. Some receiver dropbear builds reset the TCP connection at
        teardown (Windows reports WSAECONNRESET / 10054), which can corrupt ssh's own
        exit code to non-zero AFTER the command completed and its output -- including the
        sentinel -- was already received. The sentinel is therefore the authoritative
        exit status; ssh's exit code is used only when the command did not complete (no
        sentinel), which is a genuine failure. A forking subshell ( ... ) is used so a
        command that `exec`s still returns to emit the sentinel.
        """
        # Only bounded readback has an enlarged capture. Uploads keep their
        # existing transfer rules and normal commands keep the 16 KiB ceiling.
        if limit is not None and (type(limit) is not int or limit != 524288 or source_data is not None):
            raise AccessDenied('WIDGET_PROGRAM_INPUT_INVALID')
        wrapped = ('( ' + command + '\n)\n__ac_rc=$?\n'
                   'printf "\\n%s%d\\n" ' + "'" + self._WIDGET_RC_SENTINEL + "'" + ' "$__ac_rc"\n')
        framed_upload = False
        if source_data is not None:
            from .netrunner_card import verified_upload
            from .netrunner_usb import verified_upload as verified_usb_upload
            from .panel_status import verified_upload as verified_panel_upload
            from .vision_service import verified_upload as verified_visual_upload
            from .service_dependencies import verified_mirror
            from .mapster_lifecycle import verified_engine_transfer, verified_platform_transfer
            from .mapster_shared import verified_engine_transfer as verified_shared_transfer, verified_upgrade
            if not isinstance(source_data, bytes) or not source_data:
                raise AccessDenied('WIDGET_PROGRAM_INPUT_INVALID')
            # Larger reviewed scripts exceed the receiver command buffer.
            # Frame those through stdin without relaxing the input size limit.
            oversized = len(wrapped.encode("utf-8")) > self._WIDGET_COMMAND_LIMIT
            framed_upload = ((len(source_data) <= 8192 and oversized)
                             or verified_platform_transfer(command, source_data)
                             or verified_upgrade(command, source_data)
                             or verified_upload(command, source_data)
                             or verified_usb_upload(command, source_data)
                             or verified_visual_upload(command, source_data)
                             or verified_panel_upload(command, source_data))
            if (len(source_data) > 8192 and not framed_upload and not verified_mirror(source_data)
                    and not verified_engine_transfer(command, source_data)
                    and not verified_shared_transfer(command, source_data)):
                raise AccessDenied('WIDGET_PROGRAM_INPUT_INVALID')
            # Size determines transport only after payload authorization.
            framed_upload = framed_upload or oversized
        deadline = time.monotonic() + timeout
        delivery = _WidgetDelivery(wrapped.encode('utf-8'), enrollment.check)
        for attempt in range(2):
            with self._authenticated_args(
                enrollment.target, enrollment.host_public_key, enrollment.credential,
                enrollment.check, stdin=True, channel_timeout=timeout + 5
            ) as (args, env):
                if framed_upload:
                    upload = _WidgetUpload(wrapped.encode('utf-8'), source_data, enrollment.check)
                    code, output = self._capture([*args, upload.launcher()], env, source=upload, timeout=timeout)
                    break
                if source_data is not None:
                    # Uploads already use stdin. They are never replayed.
                    with TemporaryFile() as source:
                        source.write(source_data)
                        source.seek(0)
                        code, output = self._capture([*args, wrapped], env, source=source, timeout=timeout)
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AccessDenied('SSH_OBSERVATION_TIMEOUT')
                code, output = self._capture([*args, delivery.launcher()], env, source=delivery,
                                             timeout=remaining, **({'limit': limit} if limit is not None else {}))
            if delivery.started:
                break
            if code != 255 or output or attempt:
                raise AccessDenied('WIDGET_PROGRAM_RESPONSE_UNVERIFIED')
            enrollment.check()
        match = re.search(re.escape(self._WIDGET_RC_SENTINEL).encode() + rb'(\d+)', output)
        if match:
            code = int(match.group(1))
            end = match.start()
            if end > 0 and output[end - 1:end] == b'\n':
                end -= 1
            output = output[:end]
        try:
            return {'exit': code, 'rc': code, 'stdout': output.decode('utf-8')}
        except UnicodeDecodeError:
            raise AccessDenied('WIDGET_PROGRAM_RESPONSE_UNVERIFIED') from None

    def authenticate(self, target, host_public_key, credential, check):
        host_fingerprint = host_key_fingerprint(host_public_key)
        client_fingerprint = host_key_fingerprint(credential.public_key)
        # A returned marker proves BOTH publickey auth and command execution succeeded.
        # Some receiver dropbear builds reset the TCP connection at teardown (Windows
        # reports WSAECONNRESET / 10054), so ssh can exit non-zero AFTER a fully
        # successful exchange -- the marker, not the exit code, is authoritative.
        #
        # BANNER-EXCHANGE RETRY: on a slower or momentarily busy receiver (the Classic
        # Gnd485 dropbear right after enrollment), the SSH banner can arrive too late for
        # the default 2s window, so ssh exits 255 with no output -- "Connection timed out
        # during banner exchange" -- and a correctly installed key is falsely reported as
        # VERIFY FAILED. Give the banner a generous timeout and re-attempt a bounded
        # number of times, settling briefly between tries on a fresh channel each time. A
        # genuine rejection (wrong key / host identity) produces no marker on EVERY
        # attempt, so this never masks a real failure.
        attempts = 3
        last = None
        for attempt in range(1, attempts + 1):
            try:
                with self._authenticated_args(target, host_public_key, credential, check,
                                              connect_timeout=8, channel_timeout=25) as (args, env):
                    _code, _out = self._capture([*args, 'echo SSH_READINESS_OK_7F3A2B'],
                                                env, timeout=20)
            except AccessDenied as exc:
                # Transport-stage timeouts (SSH_OBSERVATION_TIMEOUT / RECEIVER_CHANNEL_*)
                # are retryable here; a selection/binding change is not and re-raises.
                if exc.args and exc.args[0] in ('RECEIVER_BINDING_CHANGED',
                                                'RECEIVER_SELECTION_REQUIRED', 'HOST_KEY_UNSUPPORTED'):
                    raise
                last = exc
                _out = b''
            if b'SSH_READINESS_OK_7F3A2B' in (_out or b''):
                proof = AuthenticationProof(target.binding, host_fingerprint, client_fingerprint,
                                            time.monotonic(), self)
                with self._lock: self._proofs[id(proof)] = proof
                return proof
            if attempt < attempts:
                check()
                time.sleep(2)
        raise last if isinstance(last, AccessDenied) else AccessDenied('SSH_READINESS_NOT_VERIFIED')

    def consume(self, proof, target, host_fingerprint, client_fingerprint):
        with self._lock: registered = self._proofs.pop(id(proof), None)
        if (registered is not proof or not isinstance(proof, AuthenticationProof) or proof.issuer is not self or
                proof.binding != target.binding or proof.host_fingerprint != host_fingerprint or
                proof.client_fingerprint != client_fingerprint or not 0 <= time.monotonic()-proof.completed <= 15):
            raise AccessDenied('SSH_AUTHENTICATION_PROOF_INVALID')

    def discard(self, proof):
        with self._lock: self._proofs.pop(id(proof), None)
