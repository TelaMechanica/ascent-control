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
import sys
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


# Some Industrial installations leave the common supervisor enabled but stopped.
# Only restart the reviewed Picker-only layout; a mixed layout has its own lifecycle.
_CLASSIC_PICKER_RESUME = r"""
root=/usrdata/ascent/native-widgets-v1
if [ -f "$root/.enabled" ] && [ ! -L "$root/.enabled" ] &&
   [ -f "$root/native-start.sh" ] && [ ! -L "$root/native-start.sh" ] &&
   [ ! -e "$root/ascent_map_engine" ] && [ ! -L "$root/ascent_map_engine" ] &&
   [ ! -e "$root/ascent_runtime_bridge" ] && [ ! -L "$root/ascent_runtime_bridge" ] &&
   [ ! -e /tmp/ascent-native-supervisor ] && [ ! -L /tmp/ascent-native-supervisor ] &&
   ! pidof ascent_picker_rt >/dev/null 2>&1 && ! pidof ascent_picker_overlay >/dev/null 2>&1; then
    manager=$(sha256sum "$root/native-start.sh") || exit 3
    manifest=$(sha256sum "$root/payload.sha256") || exit 3
    if [ "${manager%% *}" = 3fa5aeabfba79e974999184c096e0fcc0626fd0e371c70f52e6123e2c62c6718 ] &&
       [ "${manifest%% *}" = 40b68effea1b7ccaf7a770da9698e953935347315420686203a0a62152354cdd ]; then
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


def _capture_keyscan(args, env, *, source=subprocess.DEVNULL, timeout=5):
    data = bytearray(); errdata = bytearray(); oversized = Event()
    with subprocess.Popen(args, stdin=source, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=env, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
        def drain(pipe, keep):
            buf = data if keep else errdata
            cap = 16384 if keep else 4096
            try:
                while True:
                    chunk = pipe.read(4096)
                    if not chunk: break
                    if len(buf) + len(chunk) > cap:
                        if keep:
                            oversized.set()
                            process.kill()
                            break
                        continue
                    buf.extend(chunk)
            except OSError:
                pass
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
        if errdata:
            try:
                sys.stderr.write("[sm-diag] ssh-subproc exit=%r stderr=%r\n"
                                 % (result, bytes(errdata)[:400])); sys.stderr.flush()
            except Exception:
                pass
        return result, bytes(data)


@dataclass(frozen=True, repr=False)
class AuthenticationProof:
    binding: object
    host_fingerprint: str
    client_fingerprint: str
    completed: float
    issuer: object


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
        allows_rsa = _allows_classic_rsa_host(target)
        algorithms = ('ecdsa', 'ed25519', 'rsa') if allows_rsa else ('ecdsa', 'ed25519')
        try:
            sys.stderr.write("[sm-diag] observe dn=%r hw=%r fw=%r allows_rsa=%s algos=%r\n"
                             % (getattr(target, 'device_name', None), getattr(target, 'hardware', None),
                                getattr(target, 'firmware', None), allows_rsa, algorithms)); sys.stderr.flush()
        except Exception:
            pass
        for algorithm in algorithms:
            check()
            with self._key_directory() as (root, env, tools):
                with self._channel.open(target, check) as (host, port):
                    args = [str(tools/'OpenSSH/ssh-keyscan.exe'), '-T', '2', '-p', str(port), '-t', algorithm, host]
                    code, output = self._capture(args, env)
            check()
            try:
                sys.stderr.write("[sm-diag] keyscan algo=%s code=%r out=%r\n"
                                 % (algorithm, code, (output or b'')[:240])); sys.stderr.flush()
            except Exception:
                pass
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
    def _authenticated_args(self, target, host_public_key, credential, check, *, stdin=False, channel_timeout=None):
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
            options = {
                'BatchMode':'yes', 'IdentitiesOnly':'yes', 'IdentityAgent':'none', 'CertificateFile':'none',
                'StrictHostKeyChecking':'yes', 'UserKnownHostsFile':_option_path(known),
                'GlobalKnownHostsFile':_option_path(empty), 'HostKeyAlias':alias,
                'HostKeyAlgorithms':host_public_key.split()[0], 'UpdateHostKeys':'no', 'VerifyHostKeyDNS':'no',
                'KnownHostsCommand':'none', 'PreferredAuthentications':'publickey', 'PasswordAuthentication':'no',
                'KbdInteractiveAuthentication':'no', 'GSSAPIAuthentication':'no', 'AddKeysToAgent':'no',
                'ForwardAgent':'no', 'ForwardX11':'no', 'ClearAllForwardings':'yes', 'ControlMaster':'no',
                'ControlPath':'none', 'ProxyCommand':'none', 'ProxyJump':'none', 'PermitLocalCommand':'no',
                'CanonicalizeHostname':'no', 'ConnectTimeout':'5', 'ConnectionAttempts':'1',
                'ServerAliveInterval':'5', 'ServerAliveCountMax':'3',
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
            _, output = self._capture([*args, command], env)
        # This receiver's dropbear resets the TCP at session teardown, so the service-channel
        # relay closes and ssh exits nonzero (WSAECONNRESET / 10054) even when the command ran
        # to completion. The trailing __NETWORK_INVENTORY_END__ marker is authoritative here --
        # the same reason _run_reviewed_widget_command trusts its rc sentinel over ssh's exit
        # code. Validate the marker shape below, not the teardown exit code.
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
        """Read the installed tool hashes without executing any receiver binary."""
        root = _NETRUNNER_ROOT
        commands = ['set -e', f'test ! -L {root}']
        for name in _NETRUNNER_TOOLS:
            path = f'{root}/{name}'
            commands.append(f'test ! -L {path}; if [ -f {path} ]; then '
                            f'printf "%s " {name}; sha256sum {path} | cut -d \' \' -f1; '
                            f'elif [ ! -e {path} ]; then echo {name} absent; else exit 7; fi')
        commands.append('echo NETRUNNER_INVENTORY_COMPLETE')
        with self._authenticated_args(enrollment.target, enrollment.host_public_key,
                                      enrollment.credential, enrollment.check) as (args, env):
            _, output = self._capture([*args, '; '.join(commands)], env)
        # See read_network_inventory: the dropbear teardown reset makes ssh exit nonzero even on
        # success, so the trailing NETRUNNER_INVENTORY_COMPLETE marker and the exact line count
        # are authoritative, not ssh's teardown exit code.
        try:
            lines = output.decode('ascii').splitlines()
        except UnicodeError:
            raise AccessDenied('NETRUNNER_INVENTORY_UNVERIFIED') from None
        if len(lines) != len(_NETRUNNER_TOOLS) + 1 or lines[-1] != 'NETRUNNER_INVENTORY_COMPLETE':
            raise AccessDenied('NETRUNNER_INVENTORY_UNVERIFIED')
        inventory = {}
        for name, line in zip(_NETRUNNER_TOOLS, lines):
            observed, _, digest = line.partition(' ')
            if observed != name or not re.fullmatch('absent|[0-9a-f]{64}', digest):
                raise AccessDenied('NETRUNNER_INVENTORY_UNVERIFIED')
            inventory[name] = None if digest == 'absent' else digest
        return inventory

    def prepare_netrunner_stage(self, enrollment):
        root = _NETRUNNER_ROOT
        command = (f'set -e; umask 077; test ! -L /usrdata/ascent; test ! -L {root}; '
                   f'mkdir -p {root}; test "$(readlink -f {root})" = {root}; '
                   'echo NETRUNNER_STAGING_READY')
        with self._authenticated_args(enrollment.target, enrollment.host_public_key,
                                      enrollment.credential, enrollment.check) as (args, env):
            _, output = self._capture([*args, command], env)
        # Trust the success marker, not ssh's teardown exit code -- the receiver's dropbear
        # resets the TCP at teardown so ssh exits nonzero even on success (see
        # read_network_inventory). The marker is the last echo under set -e, so it is present
        # only on full success; a failure (marker absent) still raises below.
        if output.strip() != b'NETRUNNER_STAGING_READY':
            raise AccessDenied('NETRUNNER_STAGING_NOT_READY')

    def stage_netrunner_tool(self, enrollment, *, filename, transaction, payload, expected_digest):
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
        with self._authenticated_args(enrollment.target, enrollment.host_public_key,
                                      enrollment.credential, enrollment.check, stdin=True) as (args, env):
            with TemporaryFile() as source:
                source.write(payload)
                source.seek(0)
                _, output = self._capture([*args, command], env, source=source)
        # Marker is authoritative over ssh's teardown exit code (see prepare_netrunner_stage).
        if output.strip() != b'NETRUNNER_STAGE_VERIFIED':
            raise AccessDenied('NETRUNNER_TOOL_STAGE_UNCONFIRMED')

    def verify_netrunner_stage(self, enrollment, *, transaction, expected_files):
        """Verify the full staged set on the enrolled receiver before activation."""
        if set(expected_files) != set(_NETRUNNER_TOOLS):
            raise AccessDenied('NETRUNNER_TOOL_INVENTORY_INVALID')
        checks = []
        for name in _NETRUNNER_TOOLS:
            digest = expected_files[name]
            if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
                raise AccessDenied('NETRUNNER_TOOL_DIGEST_MISMATCH')
            path = _netrunner_stage_path(name, transaction)
            checks.append(f'test -f {path}; test ! -L {path}; '
                          f'test "$(sha256sum {path} | cut -d \' \' -f1)" = {digest}')
        root = _NETRUNNER_ROOT
        command = (f'set -e; test ! -L {root}; test "$(readlink -f {root})" = {root}; '
                   + '; '.join(checks) + '; echo NETRUNNER_BUNDLE_VERIFIED')
        with self._authenticated_args(enrollment.target, enrollment.host_public_key,
                                      enrollment.credential, enrollment.check) as (args, env):
            _, output = self._capture([*args, command], env)
        # Marker is authoritative over ssh's teardown exit code (see prepare_netrunner_stage).
        if output.strip() != b'NETRUNNER_BUNDLE_VERIFIED':
            raise AccessDenied('NETRUNNER_BUNDLE_UNCONFIRMED')

    def activate_netrunner_stage(self, enrollment, *, transaction, expected_files, expected_current):
        """Activate a verified bundle with a compare-and-swap check on live files."""
        names = _NETRUNNER_TOOLS
        if set(expected_files) != set(names) or (expected_current and set(expected_current) != set(names)):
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
            moves.append(f'chmod 755 {path}; mv -f {path} {live}')
        lock = f'{root}/.install-lock'
        unlock = f'rmdir {lock}'
        command = '; '.join([
            'set -e', 'umask 077', f'test ! -L {root}', f'test "$(readlink -f {root})" = {root}',
            f'mkdir {lock}', f"trap '{unlock}' 0", *tests, f'mkdir {backup}', *copy,
            "trap '" + '; '.join(['set +e', *restore, unlock]) + "' 0",
            "trap 'exit 73' HUP INT TERM", *moves, 'sync',
            f"trap '{unlock}' 0", 'echo NETRUNNER_BUNDLE_ACTIVATED',
        ])
        with self._authenticated_args(enrollment.target, enrollment.host_public_key,
                                      enrollment.credential, enrollment.check) as (args, env):
            _, output = self._capture([*args, command], env)
        # Marker is authoritative over ssh's teardown exit code (see prepare_netrunner_stage).
        # It is the last echo after sync under set -e with restore traps, so it is present only
        # when the compare-and-swap fully succeeded.
        if output.strip() != b'NETRUNNER_BUNDLE_ACTIVATED':
            raise AccessDenied('NETRUNNER_ACTIVATION_UNCONFIRMED')

    def remove_netrunner(self, enrollment, *, transaction, expected_files, approved_backups=(), startup_hashes=()):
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
        test ! -L {root}
        test "$(readlink -f {root})" = {root}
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
        mkdir {retired}
        restore() {{
            failure=$?
            set +e
            for file in {retired}/*; do
                live="{root}/${{file##*/}}"
                if [ -f "$file" ] && [ ! -e "$live" ] && [ ! -L "$live" ]; then mv "$file" "$live"; fi
            done
            if [ -f {retired_startup} ] && [ ! -e {_NETRUNNER_STARTUP} ] && [ ! -L {_NETRUNNER_STARTUP} ] &&
               ({' && '.join(tests)}); then
                mv {retired_startup} {_NETRUNNER_STARTUP}
            fi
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
        for attempt in 1 2 3 4 5; do
            network_inventory
            if [ -z "$owned" ]; then break; fi
            sleep 1
        done
        test -z "$owned"
        for name in {tool_names}; do mv "{root}/$name" {retired}/; done
        for name in boot.conf wpa.conf; do
            if [ -e "{root}/$name" ] || [ -L "{root}/$name" ]; then
                test -f "{root}/$name"
                test ! -L "{root}/$name"
                mv "{root}/$name" {retired}/
            fi
        done
        network_inventory
        test -z "$owned"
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
        verify_transient
        rm -f {transient_files}
        if [ -d {control} ]; then rm -f {socket}; rmdir {control}; fi
        for file in {transient_files} {control}; do test ! -e "$file"; test ! -L "$file"; done
        rm -f {' '.join(f'{retired}/{name}' for name in (*_NETRUNNER_TOOLS, 'boot.conf', 'wpa.conf'))}
        rm -f {retired_startup}
        rmdir {retired}
        rmdir {lock}
        trap - 0
        rmdir {root}
        test ! -e {root}
        test ! -L {root}
        test ! -e {_NETRUNNER_STARTUP}
        test ! -L {_NETRUNNER_STARTUP}
        sync
        echo NETRUNNER_TOOLS_REMOVED
        """
        with self._authenticated_args(enrollment.target, enrollment.host_public_key,
                                      enrollment.credential, enrollment.check,
                                      channel_timeout=30) as (args, env):
            try:
                _, output = self._capture([*args, command], env, timeout=25)
            except AccessDenied as error:
                if str(error) == 'SSH_OBSERVATION_TIMEOUT':
                    raise AccessDenied('NETRUNNER_REMOVAL_TIMEOUT') from None
                raise
        # The receiver emits exactly one terminal marker as its whole output; it is authoritative
        # over ssh's teardown exit code (the dropbear teardown reset makes ssh exit nonzero even
        # on success -- see read_network_inventory). Honour the receiver's own soft-failure
        # markers regardless of that exit code rather than masking them as REMOVAL_UNCONFIRMED.
        receipt = output.strip()
        if receipt in (b'NETRUNNER_OWNERSHIP_UNVERIFIED', b'NETRUNNER_NETWORK_STATE_UNVERIFIED',
                       b'NETRUNNER_LEGACY_DHCP_ACTIVE', b'NETRUNNER_RECEIVER_LOCK_HELD'):
            raise AccessDenied(receipt.decode('ascii'))
        if receipt != b'NETRUNNER_TOOLS_REMOVED':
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

    def _upload_reviewed_picker_asset(self, enrollment, filename, payload):
        from .picker_unload import PICKER_MAX_FILES

        name = filename.removeprefix('picker-') if isinstance(filename, str) else ''
        digest = PICKER_MAX_FILES.get(name)
        if (digest is None or filename != 'picker-' + name or not isinstance(payload, bytes)
                or not 0 < len(payload) <= 1024 * 1024
                or hashlib.sha256(payload).hexdigest() != digest):
            raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED')
        path = f'/tmp/{filename}'
        command = (
            f'set -e; umask 077; test ! -L {path}; '
            f'if [ ! -e {path} ]; then (set -C; cat > {path}); fi; '
            f'test -f {path}; test ! -L {path}; '
            f"""test "$(sha256sum {path} | cut -d ' ' -f1)" = {digest}; """
            'echo PICKER_TRANSFER_VERIFIED'
        )
        with self._authenticated_args(
            enrollment.target, enrollment.host_public_key, enrollment.credential,
            enrollment.check, stdin=True, channel_timeout=30,
        ) as (args, env), TemporaryFile() as source:
            source.write(payload)
            source.seek(0)
            _, reply = self._capture([*args, command], env, source=source, timeout=25)
        # Trust the marker over ssh's teardown exit code (see read_network_inventory): the
        # receiver's dropbear teardown reset makes ssh exit nonzero even on a completed command.
        if reply.strip() != b'PICKER_TRANSFER_VERIFIED':
            raise AccessDenied('PICKER_TRANSFER_UNCONFIRMED')
        return {'remote_path': path}

    def _restore_reviewed_classic_mapster(self, enrollment, transfer, command, timeout):
        from .mapster_status import CLASSIC_RESTORE_TRANSFER_DIGEST, _CLASSIC_LOAD_PROGRAM

        if (not isinstance(transfer, bytes) or not 0 < len(transfer) <= 2 * 1024 * 1024
                or hashlib.sha256(transfer).hexdigest() != CLASSIC_RESTORE_TRANSFER_DIGEST
                or _CLASSIC_LOAD_PROGRAM.command_timeouts.get(hashlib.sha256(command.encode()).hexdigest()) != timeout):
            raise AccessDenied('MAPSTER_CLASSIC_TRANSFER_UNVERIFIED')
        staged_command = f"""set -eu
umask 077
stage=/usrdata/ascent/.mapster-classic-load
test -d /usrdata/ascent
test ! -L /usrdata/ascent
test "$(readlink -f /usrdata/ascent)" = /usrdata/ascent
mkdir "$stage"
cleanup() {{
    rm -f "$stage/ascent_map_engine" "$stage/manifest.json" "$stage/payload.sha256"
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
            code, reply = self._capture([*args, staged_command], env, source=source, timeout=timeout)
        return {'rc': code, 'stdout': reply.decode('utf-8', errors='replace')}

    def _install_reviewed_mapster_files(self, enrollment, transfer):
        from .mapster_status import INSTALLER_DIGEST

        if not isinstance(transfer, bytes) or not 0 < len(transfer) <= 2 * 1024 * 1024:
            raise AccessDenied('MAPSTER_TRANSFER_INVALID')
        command = f"""set -e
umask 077
stage=$(mktemp -d /tmp/ascent-mapster.XXXXXX)
cleanup() {{
    rm -f "$stage/install-max.sh" "$stage/ascent_map_engine" "$stage/ascent_runtime_bridge" \
        "$stage/libascent_frame_overlay.so" "$stage/ascent-start.sh" "$stage/S99zascent"
    rmdir "$stage"
}}
trap cleanup EXIT
trap 'exit 73' HUP INT TERM
tar -xf - -C "$stage"
test "$(sha256sum "$stage/install-max.sh" | cut -d ' ' -f1)" = {INSTALLER_DIGEST}
sh "$stage/install-max.sh" "$stage"
"""
        with TemporaryFile() as source:
            source.write(transfer)
            source.seek(0)
            with self._authenticated_args(
                enrollment.target, enrollment.host_public_key, enrollment.credential,
                enrollment.check, stdin=True, channel_timeout=65
            ) as (args, env):
                _, reply = self._capture([*args, command], env, source=source, timeout=60)
        # Trust the marker over ssh's teardown exit code (see read_network_inventory).
        if reply.strip() != b'MAPSTER_FILES_VERIFIED':
            raise AccessDenied('MAPSTER_INSTALL_UNCONFIRMED')

    def _install_reviewed_pro_files(self, enrollment, transfer):
        """Stream the pinned VRX Pro unified-widget transfer into install-pro.sh.

        Mirrors _install_reviewed_mapster_files: a staged, digest-gated installer
        runs the pinned install-pro.sh over the enrolled session. The Pro payload
        is larger (picker + mapster together), so the size/timeout budgets are
        wider. The marker, not ssh's teardown exit code, is authoritative."""
        from .pro_deploy import INSTALLER_DIGEST_PRO

        if not isinstance(transfer, bytes) or not 0 < len(transfer) <= 8 * 1024 * 1024:
            raise AccessDenied('PRO_WIDGET_TRANSFER_INVALID')
        command = f"""set -e
umask 077
stage=$(mktemp -d /tmp/ascent-pro.XXXXXX)
cleanup() {{
    for f in install-pro.sh ascent-start.sh ascent_map_engine ascent_picker_overlay \
        ascent_picker_rt ascent_runtime_bridge libascent_frame_overlay.so \
        libascent_uart_mirror_tap.so picker-start.sh picker_ascent_picker_overlay \
        picker_libascent_frame_overlay.so S99zascent S99zascentpicker; do
        rm -f "$stage/$f"
    done
    rmdir "$stage"
}}
trap cleanup EXIT
trap 'exit 73' HUP INT TERM
tar -xf - -C "$stage"
test "$(sha256sum "$stage/install-pro.sh" | cut -d ' ' -f1)" = {INSTALLER_DIGEST_PRO}
sh "$stage/install-pro.sh" "$stage"
"""
        with TemporaryFile() as source:
            source.write(transfer)
            source.seek(0)
            with self._authenticated_args(
                enrollment.target, enrollment.host_public_key, enrollment.credential,
                enrollment.check, stdin=True, channel_timeout=95
            ) as (args, env):
                _, reply = self._capture([*args, command], env, source=source, timeout=90)
        if reply.strip() != b'PRO_WIDGET_FILES_VERIFIED':
            raise AccessDenied('PRO_WIDGET_INSTALL_UNCONFIRMED')

    def _classic_picker_step(self, enrollment, kit, action, boot_id):
        from io import BytesIO
        from tarfile import TarFile, TarInfo
        from zipfile import ZipFile
        from .picker_unload import CLASSIC_PICKER_KITS

        if (action not in ('status', 'load', 'unload')
                or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', boot_id)
                or hashlib.sha256(kit).hexdigest() not in CLASSIC_PICKER_KITS.values()):
            raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED')
        boot_guard = f'test "$(cat /proc/sys/kernel/random/boot_id)" = {boot_id} || exit 70'
        worker = 'classic-picker-lifecycle.sh'
        with ZipFile(BytesIO(kit)) as archive:
            if action != 'load':
                reply = self._run_reviewed_widget_command(
                    enrollment, boot_guard + '\nexec sh -s ' + action, 25 if action == 'unload' else 6,
                    source_data=archive.read(worker))
                if action == 'status' and reply.get('rc') == 3:
                    reply = self._run_reviewed_widget_command(
                        enrollment, boot_guard + '\n' + _CLASSIC_PICKER_STOCK_STATUS, 6)
                return reply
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
{boot_guard}
umask 077
test "$(readlink -f /usrdata/ascent)" = /usrdata/ascent
stage=/usrdata/ascent/.picker-classic-staged
mkdir "$stage"
cleanup() {{ rm -f {cleanup}; rmdir "$stage"; }}
trap cleanup EXIT
trap 'exit 73' HUP INT TERM
tar -xf - -C "$stage"
sh "$stage/{worker}" load
{boot_guard}
{_CLASSIC_PICKER_RESUME}
"""
                with self._authenticated_args(
                    enrollment.target, enrollment.host_public_key, enrollment.credential,
                    enrollment.check, stdin=True, channel_timeout=35,
                ) as (args, env):
                    code, output = self._capture([*args, self._sentinel_wrap(command)], env, source=source, timeout=30)
                code, output = self._recover_sentinel_rc(code, output)
                return {'rc': code, 'stdout': output.decode('ascii', errors='replace')}

    #: The 8 common startup files of the shared Classic widget-host layout.
    _CLASSIC_WIDGET_HOST_FILES = (
        'gui_run.native.sh', 'libascent_native_qt_overlay.so',
        'libascent_native_uart_tap.so', 'manifest.json', 'native-start.sh',
        'payload.sha256', 'uart-launch.sh', 'ui-launch.sh',
    )

    def _provision_classic_widget_host(self, enrollment, startup, boot_id):
        """Bring a STOCK Classic to a loadable widget-host state, independently of
        any other widget. Runs the package's own reviewed stage-classic-startup.sh to
        create /usrdata/ascent/native-widgets-v1, then adds the two pieces that script
        omits but the widget lifecycle requires: the widget_state directory and the
        native-widgets-v1/.enabled marker. Proven end to end against the packaged
        workers: after this, lifecycle status reports PICKER_CLASSIC_ABSENT (loadable)
        and a subsequent load reaches PICKER_CLASSIC_ENABLED.

        Only digest-pinned names/bytes from the reviewed startup archives reach the
        receiver. Idempotent and non-destructive: an existing layout is left as found
        by stage-classic-startup.sh, and only this call's own transient input
        directories are ever removed. Starting the supervisor / attaching a boot hook
        (the runtime that drives HDMI + RC) is a separate, reboot-gated step.
        """
        from io import BytesIO
        from tarfile import TarFile, TarInfo
        from zipfile import ZipFile
        from .picker_unload import CLASSIC_STARTUP_DIGEST, CLASSIC_STARTUP_WORKER_DIGEST

        kit_bytes, worker_bytes = startup
        worker = 'stage-classic-startup.sh'
        files = self._CLASSIC_WIDGET_HOST_FILES
        if (not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', boot_id)
                or hashlib.sha256(kit_bytes).hexdigest() != CLASSIC_STARTUP_DIGEST
                or hashlib.sha256(worker_bytes).hexdigest() != CLASSIC_STARTUP_WORKER_DIGEST):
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
mkdir -p /usrdata/ascent
test "$(readlink -f /usrdata/ascent)" = /usrdata/ascent
tmp=/usrdata/ascent/.widget-host-input
input=/usrdata/ascent/.classic-startup-input
created_tmp=; created_input=
cleanup() {{ [ -n "$created_input" ] && rm -rf "$input"; [ -n "$created_tmp" ] && rm -rf "$tmp"; }}
trap cleanup EXIT
trap 'exit 73' HUP INT TERM
test ! -e "$tmp" && test ! -L "$tmp" && test ! -e "$input" && test ! -L "$input"
mkdir "$tmp"; created_tmp=1
mkdir "$input"; created_input=1
tar -xf - -C "$tmp"
{copies}
sh "$tmp/{worker}"
mkdir -p /usrdata/ascent/widget_state
test "$(readlink -f /usrdata/ascent/widget_state)" = /usrdata/ascent/widget_state
[ -e /usrdata/ascent/native-widgets-v1/.enabled ] || (set -C; : > /usrdata/ascent/native-widgets-v1/.enabled)
sync
{boot_guard}
printf '%s\\n' CLASSIC_WIDGET_HOST_READY
"""
                with self._authenticated_args(
                    enrollment.target, enrollment.host_public_key, enrollment.credential,
                    enrollment.check, stdin=True, channel_timeout=35,
                ) as (args, env):
                    code, output = self._capture([*args, self._sentinel_wrap(command)], env, source=source, timeout=30)
                code, output = self._recover_sentinel_rc(code, output)
                return {'rc': code, 'stdout': output.decode('ascii', errors='replace')}

    _WIDGET_RC_SENTINEL = '__AC_WIDGET_RC__'

    def _sentinel_wrap(self, command):
        # A forking subshell so a command that `exec`s still returns to emit the sentinel.
        return ('( ' + command + '\n)\n__ac_rc=$?\n'
                'printf "\\n%s%d\\n" ' + "'" + self._WIDGET_RC_SENTINEL + "'" + ' "$__ac_rc"\n')

    def _recover_sentinel_rc(self, code, output):
        # The final sentinel line is authoritative: a dropbear teardown reset (Windows
        # 10054) can corrupt ssh's exit code AFTER a complete exchange. Take the LAST
        # marker (a later footer may report a failure an earlier one did not), and never
        # report success on a missing footer -- an incomplete reply is unconfirmed, not a
        # success, so a raw exit 0 with no marker is forced to a failure rc.
        marks = list(re.finditer(re.escape(self._WIDGET_RC_SENTINEL).encode() + rb'(\d+)', output))
        if not marks:
            return (code if code != 0 else 1), output
        last = marks[-1]
        end = last.start()
        if end > 0 and output[end - 1:end] == b'\n':
            end -= 1
        return int(last.group(1)), output[:end]

    def _run_reviewed_widget_command(self, enrollment, command, timeout, *, source_data=None):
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
        wrapped = self._sentinel_wrap(command)
        with self._authenticated_args(
            enrollment.target, enrollment.host_public_key, enrollment.credential,
            enrollment.check, stdin=source_data is not None, channel_timeout=timeout + 5
        ) as (args, env):
            if source_data is None:
                code, output = self._capture([*args, wrapped], env, timeout=timeout)
            else:
                if not isinstance(source_data, bytes) or not 0 < len(source_data) <= 8192:
                    raise AccessDenied('WIDGET_PROGRAM_INPUT_INVALID')
                with TemporaryFile() as source:
                    source.write(source_data)
                    source.seek(0)
                    code, output = self._capture([*args, wrapped], env, source=source, timeout=timeout)
        code, output = self._recover_sentinel_rc(code, output)
        try:
            return {'exit': code, 'rc': code, 'stdout': output.decode('utf-8')}
        except UnicodeDecodeError:
            raise AccessDenied('WIDGET_PROGRAM_RESPONSE_UNVERIFIED') from None

    def authenticate(self, target, host_public_key, credential, check):
        host_fingerprint = host_key_fingerprint(host_public_key)
        client_fingerprint = host_key_fingerprint(credential.public_key)
        with self._authenticated_args(target, host_public_key, credential, check) as (args, env):
            # A returned marker proves BOTH publickey auth and command execution
            # succeeded. Some receiver dropbear builds reset the TCP connection at
            # teardown (Windows reports WSAECONNRESET / 10054), so ssh can still exit
            # non-zero AFTER a fully successful exchange -- the historical VERIFY-stage
            # false negative. Trust the marker over the exit code: require it in the
            # output, and treat a non-zero exit with the marker present as a benign
            # teardown reset rather than an auth failure.
            _code, _out = self._capture([*args, 'echo SSH_READINESS_OK_7F3A2B'], env)
            if b'SSH_READINESS_OK_7F3A2B' not in (_out or b''):
                raise AccessDenied('SSH_READINESS_NOT_VERIFIED')
        proof = AuthenticationProof(target.binding, host_fingerprint, client_fingerprint, time.monotonic(), self)
        with self._lock: self._proofs[id(proof)] = proof
        return proof

    def consume(self, proof, target, host_fingerprint, client_fingerprint):
        with self._lock: registered = self._proofs.pop(id(proof), None)
        if (registered is not proof or not isinstance(proof, AuthenticationProof) or proof.issuer is not self or
                proof.binding != target.binding or proof.host_fingerprint != host_fingerprint or
                proof.client_fingerprint != client_fingerprint or not 0 <= time.monotonic()-proof.completed <= 15):
            raise AccessDenied('SSH_AUTHENTICATION_PROOF_INVALID')

    def discard(self, proof):
        with self._lock: self._proofs.pop(id(proof), None)
