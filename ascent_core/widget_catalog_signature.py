"""Offline OpenSSH signature verification for the official widget catalog.

The host supplies the approved fingerprint and trusted verifier location.
An authenticated catalog carries no execution or receiver permissions.
"""
import base64
from hashlib import sha256
import hmac
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from .widget_release_catalog import MAX_CATALOG_BYTES, validate_catalog
from .widget_sdk import PackageInvalid

_NAMESPACE = 'ascent.widget.release-catalog.v1'
_IDENTITY = 'TelaMechanica/ascent-control'
_KEY_PREFIX = bytes.fromhex('0000000b') + b'ssh-ed25519' + bytes.fromhex('00000020')


def _require(condition):
    if not condition:
        raise PackageInvalid('Widget catalog publisher verification failed')


def _publisher(public_key):
    _require(type(public_key) is bytes and 0 < len(public_key) <= 4096)
    match = re.fullmatch(rb'ssh-ed25519 ([A-Za-z0-9+/]{68})(?: [^\r\n\x00]*)?\r?\n?', public_key)
    _require(match)
    blob = base64.b64decode(match[1], validate=True)
    _require(blob.startswith(_KEY_PREFIX) and len(blob) == len(_KEY_PREFIX) + 32)
    fingerprint = 'SHA256:' + base64.b64encode(sha256(blob).digest()).decode('ascii').rstrip('=')
    return match[1], fingerprint


def authenticate(data, signature, public_key, *, fingerprint, keygen, previous=None):
    """Check exact bytes with SSHSIG before parsing. Prior bytes must be host-retained."""
    _require(type(data) is bytes and 0 < len(data) <= MAX_CATALOG_BYTES)
    _require(type(signature) is bytes and 0 < len(signature) <= 4096)
    _require(re.fullmatch(rb'-----BEGIN SSH SIGNATURE-----\r?\n(?:[A-Za-z0-9+/=]+\r?\n)+'
                          rb'-----END SSH SIGNATURE-----\r?\n?', signature))
    key, observed = _publisher(public_key)
    _require(type(fingerprint) is str and fingerprint.isascii()
             and hmac.compare_digest(fingerprint, observed))
    verifier = Path(keygen)
    _require(verifier.is_absolute() and verifier.is_file())
    try:
        with TemporaryDirectory() as temp:
            signers = Path(temp) / 'allowed_signers'
            detached = Path(temp) / 'catalog.sig'
            # A key comment must never be interpreted as an allowed-signers option.
            signers.write_bytes(_IDENTITY.encode('ascii') + b' ssh-ed25519 ' + key + b'\n')
            detached.write_bytes(signature)
            result = subprocess.run(
                [str(verifier), '-Y', 'verify', '-f', str(signers), '-I', _IDENTITY,
                 '-n', _NAMESPACE, '-s', str(detached)], input=data, timeout=10,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            _require(result.returncode == 0)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PackageInvalid('Widget catalog signature verifier unavailable') from exc
    return validate_catalog(data, previous=previous)
