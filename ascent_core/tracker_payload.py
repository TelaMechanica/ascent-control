"""Offline preparation of a station tree. No receiver access or code execution."""
from dataclasses import dataclass, field
import gzip
from hashlib import sha256
from io import BytesIO
from pathlib import PurePosixPath
import re
import tarfile
import zlib
from zipfile import ZipFile

from .tracker_recovery import _GRID, _LINKS, _ROOTS, StationInventory
from .widget_release import PairedRelease
from .widget_release_catalog import verify_package
from .widget_sdk import PackageInvalid, _json


@dataclass(frozen=True)
class StationPackage:
    version: str
    profile: str
    profiles: frozenset[str]
    package_digest: str
    settings_digest: str
    tree_digest: str
    archive: bytes = field(repr=False)
    regular_files: int
    expanded_bytes: int
    omitted_caches: int
    inventory: StationInventory
    release: PairedRelease = field(repr=False)
    application: bytes = field(repr=False)
    grid: bytes = field(repr=False)


def _require(condition):
    if not condition:
        raise PackageInvalid('Invalid Tracker station archive')


def _members(data, limit, roots, links):
    """No extraction to disk. Permit only reviewed relative library links."""
    with gzip.GzipFile(fileobj=BytesIO(data)) as stream:
        raw = stream.read(limit + 1)
    _require(len(raw) <= limit)
    seen, files, aliases = set(), {}, {}
    with tarfile.open(fileobj=BytesIO(raw), mode='r:') as archive:
        for info in archive:
            name = info.name
            path = PurePosixPath(name)
            _require(len(seen) < 1024 and name not in seen and len(name) <= 255
                     and path.parts and str(path) == name and path.parts[0] in roots
                     and '..' not in path.parts and re.fullmatch('[a-zA-Z0-9_./-]+', name)
                     and info.pax_headers in ({}, {'path': name}) and info.sparse is None)
            seen.add(name)
            if info.isdir():
                continue
            if info.issym():
                _require(links.get(name) == info.linkname)
                aliases[name] = info.linkname
                continue
            _require(info.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and 0 <= info.size <= limit)
            files[name] = archive.extractfile(info).read(), (0o700 if info.mode & 0o111 else 0o600)
    _require(links == aliases)
    for name in seen:
        for ancestor in PurePosixPath(name).parents:
            _require(str(ancestor) not in files and str(ancestor) not in links)
    for name, relative in links.items():
        _require(str(PurePosixPath(name).parent / relative) in files)
    return files


def _encode(files, links):
    packed = BytesIO()
    with gzip.GzipFile(fileobj=packed, mode='wb', mtime=0, compresslevel=3) as output:
        with tarfile.open(fileobj=output, mode='w', format=tarfile.GNU_FORMAT) as tar:
            for name, (blob, mode) in sorted(files.items()):
                entry = tarfile.TarInfo(name)
                entry.size = len(blob)
                entry.mode = mode
                tar.addfile(entry, BytesIO(blob))
            for name, dest in sorted(links.items()):
                entry = tarfile.TarInfo(name)
                entry.type = tarfile.SYMTYPE
                entry.linkname = dest
                entry.mode = 0o777
                tar.addfile(entry)
    return packed.getvalue()


# Keep the stock-display handoff bound to the reviewed 0.2.2 startup contract.
# Receiver executables may advance without changing ownership of the display.
_PANEL_STARTUP = {
    'uart-session': '71ed7dba68722d25d3671ee36c6fa3652674e965bb3f9659758d03cf28792949',
    'S99ztracker': 'cc203d6197b61b40046f6b2b686b831ccb641ed47d9a401a5c409f02213d5e4c',
}


_FIELD_PROVIDER_STARTUP = {
    'S99ztracker': '34482966b8c564da7eee066f9acf709757c12cc07d4a0e8905c4ff5514b0501f',
    'uart-session': '938a2016c6259e5cd7406b866d8d6d19146a4e689423c41246249dbf38600637',
    'tracker-ingress': '10f823de700515d1d2ff683a5367b414c1efe887b345f96a9017fd450c4a8c8c',
}


def _inventory(files, links, current):
    """Match the receiver's LC_ALL=C find/sort/sha256sum output."""
    _require({name.split('/')[0] for name in files} == set(_ROOTS.split()))
    _require(links == {**_LINKS, 'station-settings/current': current})
    dirs = {str(parent) for name in (*files, *links) for parent in PurePosixPath(name).parents
            if str(parent) != '.'}
    _require(not (dirs & (files.keys() | links.keys())) and not (files.keys() & links.keys()))
    _require('station-settings/' + current in dirs)
    manifest = ''.join(sha256(files[k][0]).hexdigest() + '  ' + k + '\n' for k in sorted(files))
    folders = ''.join(name + '\n' for name in sorted(dirs))
    return StationInventory(sha256(manifest.encode()).hexdigest(),
                            sha256(folders.encode()).hexdigest(), current, len(files),
                            optional_panel=any(
                                all(sha256(files[path][0]).hexdigest() == pin for path, pin in pins.items())
                                for pins in (_PANEL_STARTUP, _FIELD_PROVIDER_STARTUP)))


def prepare(catalog, filename, data, *, profile, previous=None):
    """Return a deterministic staging archive from a separately verified catalog."""
    entry = verify_package(catalog, filename, data, previous=previous)
    _require(entry['widget'] == 'tracker' and isinstance(profile, str))
    with ZipFile(BytesIO(data)) as outer:
        bundle = outer.read(entry['bundle']['name'])
    with ZipFile(BytesIO(bundle)) as inner:
        profiles = _json(inner.read('bundle.json'))['profiles']
        _require(profile in profiles)
        manifest = profiles[profile]
        runtime = inner.read('tracker-max-payload.tgz')
        settings = inner.read('settings.tgz')
    links = {k: v for k, v in _LINKS.items() if k.startswith('python/')}
    try:
        files = _members(runtime, 48 << 20, {'S99ztracker', 'tracker-ingress', 'uart-session',
                         'python', 'deps', 'host', 'data'}, links)
        extra = _members(settings, 8 << 20, {'host', 'receiver', 'wheels', 'source.commit', 'SHA256SUMS'}, {})
    except (tarfile.TarError, OSError, EOFError, OverflowError, zlib.error) as exc:
        raise PackageInvalid('Malformed Tracker station archive') from exc
    for path in ('S99ztracker', 'tracker-ingress', 'uart-session', 'python/bin/python3.11'):
        _require(path in files and files[path][1] == 0o700)
    for path in ('host/receiver_ingress.py', 'host/bridge.py', 'data/egm96_15.gtx'):
        _require(path in files)
    _require('receiver/S99ztracker-settings' in extra and extra['receiver/S99ztracker-settings'][1] == 0o700)
    _require(extra.get('source.commit', (None,))[0] == (manifest['source_commit'] + '\n').encode())
    expected = [sha256(blob).hexdigest() + '  ' + name for name, (blob, _) in extra.items()
                if name != 'SHA256SUMS']
    _require(extra.get('SHA256SUMS', (None,))[0] == ('\n'.join(expected) + '\n').encode())
    omitted = 0
    for path in tuple(files):
        if path.endswith('.pyc') or '__pycache__' in path.split('/'):
            match = re.fullmatch(r'(deps/.+)/__pycache__/([^/]+)\.cpython-[0-9]+\.pyc', path)
            _require(match and match[1] + '/' + match[2] + '.py' in files)
            del files[path]
            omitted += 1
    digest = sha256(settings).hexdigest()
    files.update({f'station-settings/{digest}/{k}': v for k, v in extra.items()})
    files['station-settings/install.lock'] = b'', 0o600
    links['station-settings/current'] = digest
    tree = ''.join(sha256(files[k][0]).hexdigest() + '  ' + k + '\n' for k in sorted(files))
    # Keep the grid and any existing position outside the removable tree.
    # Neither the shared RTC hook nor a station elevation is installed here.
    archive = _encode(files, links)
    expanded = sum(len(v[0]) for v in files.values())
    count = len(files)
    grid = files.pop('data/egm96_15.gtx')[0]
    _require(sha256(grid).hexdigest() == _GRID)
    _require('host/station_supervisor.py' in extra)
    inventory = _inventory(files, links, digest)
    release = PairedRelease('tracker', 'max', entry['version'], entry['bundle']['version'],
                            entry['provider']['sha256'], entry['bundle']['sha256'],
                            {k: sha256(blob).hexdigest() for k, (blob, _) in files.items()})
    return StationPackage(entry['version'], profile, frozenset(profiles),
                          entry['package']['sha256'], digest,
                          sha256(tree.encode()).hexdigest(), archive, count, expanded, omitted,
                          inventory, release, _encode(files, links), grid)
