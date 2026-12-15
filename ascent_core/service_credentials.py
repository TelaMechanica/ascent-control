"""Current-user DPAPI credential storage: no plaintext fallback or receiver access.

Trusted application code only; never expose this object or raw keys to widgets.
Default implementations refuse non-Windows hosts. Tests inject synthetic adapters.
"""
import ctypes
from dataclasses import dataclass, field
import json
import hashlib
import hmac
import os
from pathlib import Path
import stat
import subprocess
import tempfile
from threading import RLock
from .service_records import host_key_fingerprint

MAX_BYTES = 65536
MAGIC = b'ASCENT-DPAPI-1\n'


class CredentialError(RuntimeError):
    pass


class CurrentUserDpapi:
    def _call(self, raw, *, decrypt):
        if os.name != 'nt':
            raise CredentialError('WINDOWS_PROTECTION_REQUIRED')
        if not isinstance(raw, bytes) or not 1 <= len(raw) <= MAX_BYTES:
            raise CredentialError('CREDENTIAL_DATA_INVALID')
        from ctypes import wintypes
        class Blob(ctypes.Structure):
            _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]
        source_buffer = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
        source = Blob(len(raw), source_buffer)
        result = Blob()
        crypt = ctypes.WinDLL('crypt32', use_last_error=True)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        kernel.LocalFree.restype = ctypes.c_void_p
        # UI_FORBIDDEN only. Never LOCAL_MACHINE: protection is current-user scope.
        function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
        function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                             ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
        function.restype = wintypes.BOOL
        if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
            raise CredentialError('CREDENTIAL_UNPROTECT_FAILED' if decrypt else 'CREDENTIAL_PROTECT_FAILED')
        try:
            if not 1 <= result.size <= MAX_BYTES:
                raise CredentialError('CREDENTIAL_DATA_INVALID')
            return ctypes.string_at(result.data, result.size)
        finally:
            kernel.LocalFree(result.data)

    def protect(self, raw): return self._call(raw, decrypt=False)
    def unprotect(self, raw): return self._call(raw, decrypt=True)


@dataclass(frozen=True)
class ManagedCredential:
    public_key: str
    private_key: bytes = field(repr=False)

    def encode(self):
        if not isinstance(self.private_key, bytes) or not 1 <= len(self.private_key) <= 16384:
            raise CredentialError('CREDENTIAL_DATA_INVALID')
        try:
            private = self.private_key.decode('ascii')
            host_key_fingerprint(self.public_key)
            if self.public_key.split()[0] == 'ssh-rsa':
                raise ValueError('Legacy RSA applies only to receiver host keys')
        except (ValueError, RuntimeError):
            raise CredentialError('CREDENTIAL_DATA_INVALID') from None
        if not private.startswith('-----BEGIN OPENSSH PRIVATE KEY-----\n') or not private.rstrip().endswith('-----END OPENSSH PRIVATE KEY-----'):
            raise CredentialError('CREDENTIAL_DATA_INVALID')
        return json.dumps({'schema': 'ascent.host-credential.v1', 'public_key': self.public_key,
                           'private_key': private,
                           'sha256': hashlib.sha256(self.public_key.encode() + b'\0' + self.private_key).hexdigest()}, sort_keys=True).encode()

    @classmethod
    def decode(cls, raw):
        try:
            def unique(pairs):
                doc = {}
                for key, value in pairs:
                    if key in doc: raise ValueError('duplicate')
                    doc[key] = value
                return doc
            doc = json.loads(raw, object_pairs_hook=unique)
            if not isinstance(doc, dict) or set(doc) != {'schema', 'public_key', 'private_key', 'sha256'} or doc['schema'] != 'ascent.host-credential.v1':
                raise ValueError('schema')
            credential = cls(doc['public_key'], doc['private_key'].encode('ascii'))
            credential.encode()
            expected = hashlib.sha256(credential.public_key.encode() + b'\0' + credential.private_key).hexdigest()
            if not isinstance(doc['sha256'], str) or not hmac.compare_digest(expected, doc['sha256']):
                raise ValueError('checksum')
            return credential
        except (ValueError, TypeError, AttributeError, RecursionError):
            raise CredentialError('CREDENTIAL_DATA_INVALID') from None


class ProtectedEnvelopeStore:
    """Trusted-host codec over one create-only protected envelope; not a widget API."""
    def __init__(self, root, *, name, codec, protector=None):
        self._root = Path(root)
        self._path = self._root/name
        self._codec = codec
        self._protector = protector if protector is not None else CurrentUserDpapi()
        self._lock = RLock()

    def _read(self):
        try:
            info = self._path.lstat()
            if not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                raise CredentialError('CREDENTIAL_FILE_INVALID')
            with self._path.open('rb') as source: raw = source.read(MAX_BYTES + 1)
        except FileNotFoundError:
            raise CredentialError('CREDENTIAL_NOT_PRESENT') from None
        except OSError:
            raise CredentialError('CREDENTIAL_READ_FAILED') from None
        if len(raw) > MAX_BYTES or not raw.startswith(MAGIC):
            raise CredentialError('CREDENTIAL_FILE_INVALID')
        return raw[len(MAGIC):]

    def load(self):
        with self._lock:
            try: raw = self._protector.unprotect(self._read())
            except CredentialError: raise
            except Exception: raise CredentialError('CREDENTIAL_UNPROTECT_FAILED') from None
            return self._codec.decode(raw)

    def create(self, credential):
        with self._lock:
            # Encrypt before creating the store directory or any persistent file.
            encoded = credential.encode()
            try: protected = self._protector.protect(encoded)
            except CredentialError: raise
            except Exception: raise CredentialError('CREDENTIAL_PROTECT_FAILED') from None
            if not isinstance(protected, bytes) or not protected or len(protected) + len(MAGIC) > MAX_BYTES or protected == encoded:
                raise CredentialError('CREDENTIAL_PROTECT_FAILED')
            try:
                if self._protector.unprotect(protected) != encoded:
                    raise CredentialError('CREDENTIAL_PROTECT_FAILED')
            except Exception:
                raise CredentialError('CREDENTIAL_PROTECT_FAILED') from None
            try:
                self._root.mkdir(parents=True, exist_ok=True)
                if self._root.is_symlink(): raise CredentialError('CREDENTIAL_FILE_INVALID')
                fd, name = tempfile.mkstemp(prefix='.protected-', dir=self._root)
                temporary = Path(name)
                try:
                    with os.fdopen(fd, 'wb') as target:
                        target.write(MAGIC + protected)
                        target.flush()
                        os.fsync(target.fileno())
                    # Atomic create-only link: never replaces prior/corrupt state.
                    os.link(temporary, self._path)
                finally:
                    temporary.unlink(missing_ok=True)
            except FileExistsError:
                raise CredentialError('CREDENTIAL_ALREADY_PRESENT') from None
            except OSError:
                raise CredentialError('CREDENTIAL_WRITE_FAILED') from None
        return self.load()

    def replace(self, credential):
        """Controlled atomic replacement of an EXISTING protected envelope.

        `create()` stays strictly create-only (os.link, never replaces). This is the
        single mutating path and is used ONLY by the enrollment replace-after-proof
        flow, after a live SSH authentication with the current credential has proven
        the connected device authorizes it. Atomic via os.replace, so a crash leaves
        either the old or the new envelope intact, never a partial file.
        """
        with self._lock:
            encoded = credential.encode()
            try: protected = self._protector.protect(encoded)
            except CredentialError: raise
            except Exception: raise CredentialError('CREDENTIAL_PROTECT_FAILED') from None
            if not isinstance(protected, bytes) or not protected or len(protected) + len(MAGIC) > MAX_BYTES or protected == encoded:
                raise CredentialError('CREDENTIAL_PROTECT_FAILED')
            try:
                if self._protector.unprotect(protected) != encoded:
                    raise CredentialError('CREDENTIAL_PROTECT_FAILED')
            except Exception:
                raise CredentialError('CREDENTIAL_PROTECT_FAILED') from None
            try:
                self._root.mkdir(parents=True, exist_ok=True)
                if self._root.is_symlink(): raise CredentialError('CREDENTIAL_FILE_INVALID')
                fd, name = tempfile.mkstemp(prefix='.protected-', dir=self._root)
                temporary = Path(name)
                try:
                    with os.fdopen(fd, 'wb') as target:
                        target.write(MAGIC + protected)
                        target.flush()
                        os.fsync(target.fileno())
                    os.replace(temporary, self._path)   # atomic swap over the existing envelope
                except BaseException:
                    temporary.unlink(missing_ok=True)
                    raise
            except OSError:
                raise CredentialError('CREDENTIAL_WRITE_FAILED') from None
        return self.load()


class ProtectedCredentialStore(ProtectedEnvelopeStore):
    """Only managed host private-key store. Enrollment storage contains no private key."""
    def __init__(self, root, *, protector=None):
        super().__init__(root, name='credential.dpapi', codec=ManagedCredential, protector=protector)

    def create(self, credential):
        super().create(credential)
        return self.status()

    def status(self):
        try:
            credential = self.load()
        except CredentialError as error:
            if str(error) == 'CREDENTIAL_NOT_PRESENT':
                return {'credential_present': False, 'receiver_access': False}
            raise
        return {'credential_present': True, 'fingerprint': host_key_fingerprint(credential.public_key),
                'protection': 'dpapi-current-user', 'receiver_access': False}


class PortableKeyStore:
    """Portable Access Key: the receiver key is a normal OpenSSH private key file you can
    copy between machines (``config_root/Keys/receiver_access``), not a machine-locked DPAPI
    envelope. Default per owner directive (2026-11-29), restoring the original Portable
    Access Key behaviour so one key works on every laptop.

    Only the private file is authoritative; the public key is derived from it with
    ``ssh-keygen -y`` and never trusted from a sidecar. Trade-off vs ProtectedCredentialStore:
    the private key is plaintext at rest (under the per-user LOCALAPPDATA root), so anyone who
    can read the file can use it. That is the point of a portable key and is the operator's
    choice; the Windows-protected store stays selectable in Settings -> Advanced.
    """

    KEY_NAME = 'receiver_access'
    protection = 'portable'

    def __init__(self, root):
        self._root = Path(root)
        self._path = self._root / self.KEY_NAME
        self._pub = self._root / (self.KEY_NAME + '.pub')
        self._lock = RLock()

    def _derive_public(self, path=None):
        executable = 'ssh-keygen'
        if os.name == 'nt':
            system = os.environ.get('SystemRoot')
            if system:
                candidate = Path(system) / 'System32' / 'OpenSSH' / 'ssh-keygen.exe'
                if candidate.is_file():
                    executable = str(candidate)
        try:
            result = subprocess.run(
                [executable, '-y', '-P', '', '-f', str(self._path if path is None else path)],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except (OSError, ValueError, subprocess.SubprocessError):
            raise CredentialError('PORTABLE_KEY_UNUSABLE') from None
        public = (result.stdout or '').strip()
        if result.returncode or not public:
            raise CredentialError('PORTABLE_KEY_UNUSABLE')
        return public

    def load(self):
        with self._lock:
            try:
                info = self._path.lstat()
                if not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                    raise CredentialError('CREDENTIAL_FILE_INVALID')
                private = self._path.read_bytes()
            except FileNotFoundError:
                raise CredentialError('CREDENTIAL_NOT_PRESENT') from None
            except OSError:
                raise CredentialError('CREDENTIAL_READ_FAILED') from None
            credential = ManagedCredential(self._derive_public(), private)
            credential.encode()
            return credential

    def _create_windows(self, credential):
        # Stage on the same volume so the owner-only file ACL survives the move.
        # Windows rename refuses an existing destination. Never use replace here.
        from .windows_key_material import materialized_credential
        with materialized_credential(credential, parent=self._root) as (path, _, _):
            if host_key_fingerprint(self._derive_public(path)) != host_key_fingerprint(credential.public_key):
                raise CredentialError('CREDENTIAL_KEY_PAIR_MISMATCH')
            try:
                os.rename(path, self._path)
            except FileExistsError:
                raise CredentialError('CREDENTIAL_ALREADY_PRESENT') from None

    def create(self, credential):
        with self._lock:
            if not isinstance(credential, ManagedCredential):
                raise CredentialError('CREDENTIAL_DATA_INVALID')
            credential.encode()
            try:
                self._root.mkdir(parents=True, exist_ok=True)
                if self._root.is_symlink() or getattr(self._root.lstat(), 'st_file_attributes', 0) & 0x400:
                    raise CredentialError('CREDENTIAL_FILE_INVALID')
                if os.name == 'nt':
                    self._create_windows(credential)
                else:
                    descriptor = os.open(self._path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(descriptor, 'wb') as target:
                        target.write(credential.private_key)
                        target.flush()
                        os.fsync(target.fileno())
                # Public sidecar is compatibility metadata only; load() re-derives it.
                try:
                    with self._pub.open('x', encoding='utf-8') as sidecar:
                        sidecar.write(credential.public_key.strip() + '\n')
                except OSError:
                    pass
            except FileExistsError:
                raise CredentialError('CREDENTIAL_ALREADY_PRESENT') from None
            except CredentialError:
                raise
            except OSError:
                raise CredentialError('CREDENTIAL_WRITE_FAILED') from None
        return self.status()

    def status(self):
        try:
            credential = self.load()
        except CredentialError as error:
            if str(error) == 'CREDENTIAL_NOT_PRESENT':
                return {'credential_present': False, 'receiver_access': False}
            raise
        return {'credential_present': True,
                'fingerprint': host_key_fingerprint(credential.public_key),
                'protection': self.protection,
                'key_path': str(self._path),
                'receiver_access': False}


class PortableEcdsaStore(PortableKeyStore):
    """Dedicated portable P-256 key, independent of the default portable file."""
    KEY_NAME = 'receiver_access_ecdsa'

    def __init__(self, root, *, retained=()):
        super().__init__(root)
        self._retained = retained

    def load_for_enrollment(self, fingerprint):
        # Compare locally before any authentication. Never try a list of keys
        # against the receiver or overwrite a credential during selection.
        primary = self.load()
        if host_key_fingerprint(primary.public_key) == fingerprint:
            return primary
        for store in self._retained:
            try:
                previous = store.load()
            except CredentialError as error:
                if str(error) == 'CREDENTIAL_NOT_PRESENT':
                    continue
                raise
            if (previous.public_key.startswith('ecdsa-sha2-nistp256 ') and
                    host_key_fingerprint(previous.public_key) == fingerprint):
                return previous
        raise CredentialError('CREDENTIAL_NOT_PRESENT')


def restore_portable_copy(folder, source):
    """Import only from the native picker. No receiver or existing key is modified."""
    from .windows_key_material import staged_private_file
    if os.name != 'nt':
        raise CredentialError('WINDOWS_PROTECTION_REQUIRED')
    if (not source.is_absolute() or len(source.drive) != 2 or ':' in str(source)[2:]
            or source.name not in (PortableKeyStore.KEY_NAME, PortableEcdsaStore.KEY_NAME)):
        raise CredentialError('CREDENTIAL_FILE_INVALID')
    try:
        info = source.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
                getattr(info, 'st_file_attributes', 0) & 0x400 or not 1 <= info.st_size <= 16384):
            raise CredentialError('CREDENTIAL_FILE_INVALID')
        with source.open('rb') as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                raise CredentialError('CREDENTIAL_FILE_INVALID')
            raw = stream.read(16385)
        if (len(raw) != info.st_size or not raw.startswith(b'-----BEGIN OPENSSH PRIVATE KEY-----\n')
                or not raw.rstrip().endswith(b'-----END OPENSSH PRIVATE KEY-----')):
            raise CredentialError('CREDENTIAL_DATA_INVALID')
        with staged_private_file(raw) as (identity, _, _):
            public = PortableKeyStore(folder)._derive_public(identity)
        algorithm = public.split()[0]
        if algorithm == 'ssh-ed25519' and source.name == PortableKeyStore.KEY_NAME:
            store = PortableKeyStore(folder)
        elif algorithm == 'ecdsa-sha2-nistp256':
            store = PortableEcdsaStore(folder)
            # An older installation may already keep P-256 in the shared slot.
            if os.path.lexists(folder / PortableKeyStore.KEY_NAME):
                if PortableKeyStore(folder).load().public_key.startswith('ecdsa-'):
                    raise CredentialError('CREDENTIAL_ALREADY_PRESENT')
        else:
            raise CredentialError('CLIENT_KEY_ALGORITHM_MISMATCH')
        if os.path.lexists(folder / store.KEY_NAME):
            raise CredentialError('CREDENTIAL_ALREADY_PRESENT')
        result = store.create(ManagedCredential(public, raw))
        return {'ok': True, 'algorithm': algorithm, 'fingerprint': result['fingerprint'],
                'receiver_access': False}
    except OSError:
        raise CredentialError('CREDENTIAL_READ_FAILED') from None


def generate_windows_credential(store, *, key_type='ed25519'):
    """Explicit local preparation; no imported, replacement or alternate plaintext key."""
    if key_type not in {'ed25519', 'ecdsa'}:
        raise CredentialError('CREDENTIAL_KEY_TYPE_UNSUPPORTED')
    if os.name != 'nt':
        raise CredentialError('WINDOWS_PROTECTION_REQUIRED')
    if store.status().get('credential_present'):
        raise CredentialError('CREDENTIAL_ALREADY_PRESENT')
    from .windows_key_material import private_key_directory
    from .windows_tools import _windows_run
    from .service_access import AccessDenied
    try:
        with private_key_directory() as (root, env, tools):
            private = root/'managed-key'
            args = [str(tools/'OpenSSH/ssh-keygen.exe'), '-q', '-t', key_type,
                    *(['-b', '256'] if key_type == 'ecdsa' else []), '-N', '',
                    '-C', 'ascent-control-service-mode', '-f', str(private)]
            if _windows_run(args, env): raise CredentialError('CREDENTIAL_GENERATION_FAILED')
            credential = ManagedCredential((root/'managed-key.pub').read_text().strip(), private.read_bytes())
            return store.create(credential)
    except CredentialError: raise
    except (OSError, ValueError, subprocess.SubprocessError, AccessDenied):
        raise CredentialError('CREDENTIAL_GENERATION_FAILED') from None


def adopt_windows_credential(store, credential, *, device_name, firmware=None):
    """Adopt an explicitly selected legacy key into an empty protected store."""
    from .service_key_policy import require_compatible_key_type
    from .windows_key_material import materialized_credential

    if not isinstance(credential, ManagedCredential):
        raise CredentialError('CREDENTIAL_DATA_INVALID')
    credential.encode()
    algorithm = credential.public_key.split()[0]
    key_type = {'ssh-ed25519': 'ed25519', 'ecdsa-sha2-nistp256': 'ecdsa'}.get(algorithm)
    require_compatible_key_type(key_type, device_name, firmware)

    if store.status().get('credential_present'):
        raise CredentialError('CREDENTIAL_ALREADY_PRESENT')
    try:
        with materialized_credential(credential) as (path, env, tools):
            result = subprocess.run(
                [str(tools/'OpenSSH/ssh-keygen.exe'), '-y', '-P', '', '-f', str(path)],
                env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                timeout=10, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            if result.returncode or not hmac.compare_digest(
                host_key_fingerprint(result.stdout.strip()),
                host_key_fingerprint(credential.public_key),
            ):
                raise CredentialError('CREDENTIAL_KEY_PAIR_MISMATCH')
    except CredentialError:
        raise
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        raise CredentialError('CREDENTIAL_VERIFICATION_FAILED') from None
    return store.create(credential)
