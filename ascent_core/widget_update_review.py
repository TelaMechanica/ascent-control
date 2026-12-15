"""Local review of a signed update before startup registration."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading

from .widget_catalog_io import open_folder
from .widget_release_catalog import MAX_CATALOG_BYTES, MAX_TRACKER_BYTES, validate_catalog, verify_package
from .widget_sdk import PackageInvalid, _json
from .widget_update_store import UpdateStore

_LOCK = threading.Lock()


def _read(folder, name, limit):
    info = folder.stat(name)
    if not 0 < info.st_size <= limit:
        raise PackageInvalid('Invalid update size')
    return folder.read(name, info, limit)


def _policy(directory, name, fingerprint):
    try:
        with open_folder(directory) as folder:
            raw = _read(folder, name, 16384)
    except FileNotFoundError:
        return None, {}
    data = _json(raw)
    if (type(data) is not dict or set(data) != {'fingerprint', 'packages'}
            or data['fingerprint'] != fingerprint or type(data['packages']) is not dict
            or not 1 <= len(data['packages']) <= 32):
        raise PackageInvalid('Existing approval does not match')
    return raw, data['packages']


def _check_adapter(directory, widget):
    # Startup publishes process-wide registries. Never mutate the live ones
    # or execute any downloaded provider as part of the compatibility check.
    root = Path(__file__).resolve().parents[1]
    program = ('import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path; '
               'from ascent_core.widget_update_store import _configure_updates; '
               '_configure_updates(Path(sys.argv[2]), sys.argv[3])')
    try:
        result = subprocess.run([sys.executable, '-IB', '-c', program, str(root), str(directory), widget],
                                timeout=45, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise PackageInvalid('Compatibility check timed out') from None
    if result.returncode:
        raise PackageInvalid('Incompatible update')


def review(directory, downloads, body, *, approve):
    from .tracker_bench import station_catalog

    fields = {'name', 'fingerprint'} | ({'catalog_sha256', 'sha256', 'confirmed'} if approve else set())
    if (type(body) is not dict or set(body) != fields or type(body['name']) is not str
            or not re.fullmatch(r'ascent-(?:picker|tracker|netrunner|mapster)-[0-9]+[.][0-9]+[.][0-9]+[.]zip', body['name'])
            or type(body['fingerprint']) is not str
            or not re.fullmatch(r'SHA256:[A-Za-z0-9+/]{43}', body['fingerprint'])
            or (approve and body['confirmed'] is not True)):
        raise PackageInvalid('Invalid update request')
    name, fingerprint = body['name'], body['fingerprint']
    keygen = (Path(os.environ.get('SystemRoot', '')) / 'System32/OpenSSH/ssh-keygen.exe'
              if os.name == 'nt' else Path('/usr/bin/ssh-keygen'))
    store = UpdateStore(directory, baseline=station_catalog(), fingerprint=fingerprint, keygen=keygen)
    with open_folder(downloads) as folder:
        raw = _read(folder, 'catalog.json', MAX_CATALOG_BYTES)
        signature = _read(folder, 'catalog.json.sig', 4096)
        public = _read(folder, 'publisher.pub', 4096)
        store._verify(raw, signature, public)
        package = _read(folder, name, MAX_TRACKER_BYTES)
    row = verify_package(raw, name, package, previous=store.baseline)
    if row in validate_catalog(store.baseline)['releases']:
        raise PackageInvalid('Already bundled')
    widget = row['widget']
    digest = sha256(package).hexdigest()
    catalog_digest = sha256(raw).hexdigest()
    result = dict(ok=True, widget=widget, version=row['version'], name=name, sha256=digest,
                  catalog_sha256=catalog_digest, fingerprint=fingerprint, approved=False,
                  provider_sha256=row['provider']['sha256'], receiver_sha256=row['bundle']['sha256'],
                  receiver_version=row['bundle']['version'])
    if approve and (body['sha256'] != digest or body['catalog_sha256'] != catalog_digest):
        raise PackageInvalid('Changed after review')
    policy = f'reviewed-{widget}-v1.json'
    with _LOCK:
        prior, packages = _policy(directory, policy, fingerprint)
        if store.path.is_symlink() or store.path.exists():
            with store._transaction(False) as db:
                validate_catalog(raw, previous=store._current(db))
        if name in packages and packages[name] != digest:
            raise PackageInvalid('Changed approval')
        packages[name] = digest
        encoded = json.dumps(dict(fingerprint=fingerprint, packages=packages), sort_keys=True).encode()
        if len(packages) > 32 or len(encoded) > 16384:
            raise PackageInvalid('Approval limit reached')
        with tempfile.TemporaryDirectory() as scratch:
            stage = Path(scratch)
            trial = UpdateStore(stage, baseline=store.baseline, fingerprint=fingerprint, keygen=keygen)
            for filename, expected in packages.items():
                data = package if filename == name else store.snapshot(filename, expected)[1]
                trial.retain(raw, signature, public, filename, data)
            (stage / policy).write_bytes(encoded)
            _check_adapter(stage, widget)
        if not approve:
            return result
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        store.retain(raw, signature, public, name, package)
        pending = None
        try:
            with tempfile.NamedTemporaryFile(dir=directory, delete=False) as f:
                pending = Path(f.name)
                f.write(encoded)
                f.flush()
                os.fsync(f.fileno())
            if _policy(directory, policy, fingerprint)[0] != prior:
                raise PackageInvalid('Review changed')
            os.replace(pending, directory / policy)
        finally:
            if pending is not None:
                pending.unlink(missing_ok=True)
        return dict(result, approved=True)
