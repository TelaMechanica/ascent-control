"""Host admission for reviewed visual workers. Package metadata grants no operations.

Each release is a self-contained unified ZIP. Its desktop member is literal
text. Neither discovery nor import extracts a program into the desktop library.
"""
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

from . import vision_registry
from .widget_catalog_io import open_folder
from .widget_sdk import PackageInvalid, _archive_names, _json


@dataclass(frozen=True)
class Family:
    label: str
    repository: str


@dataclass(frozen=True)
class Release:
    widget: str
    version: str
    package_sha256: str
    worker_sha256: str
    worker_bytes: int

    @property
    def name(self):
        return f'ascent-{self.widget}-{self.version}.zip'

    def release_id(self, profile):
        if profile not in PROFILES:
            raise PackageInvalid('Unsupported vision profile')
        return f'{self.widget}-{profile[4:].replace(".", "-")}-{self.version}'

    def matches(self, entry):
        return (entry['widget'] == self.widget and entry['version'] == self.version
                and entry['package'] == {'name': self.name, 'sha256': self.package_sha256}
                and entry['bundle']['version'] == self.version)


FAMILIES = {key: Family(label, repository) for key, label, repository in vision_registry.FAMILIES}
PROFILES = ('vrx.max.wf', 'vrx.max.hf')
RELEASES = {r.name: r for r in (Release(*fields) for fields in vision_registry.RELEASES)}


def _require(condition):
    if not condition:
        raise PackageInvalid('Visual widget differs from the reviewed contract')


def _members(archive, expected, limit):
    names = _archive_names(archive, max_files=len(expected), max_expanded_bytes=limit)
    _require(set(names) == expected and all(
        x.orig_filename == x.filename and x.file_size > 0 for x in archive.infolist()))


def _view(archive, entry, manifest, name):
    _members(archive, {name, 'view.json'}, 8192)
    raw = archive.read('view.json')
    widget = entry['widget']
    _require(manifest == {
        'schema': 'ascent.vision.provider.v1', 'id': widget,
        'source_commit': entry['provider']['revision'], 'files': {'view.json': sha256(raw).hexdigest()}
    })
    view = _json(raw)
    _require(isinstance(view, dict) and view.keys() == {'schema', 'display_name', 'summary'}
             and view['schema'] == 'ascent.vision.view.v1'
             and view['display_name'] == FAMILIES[widget].label
             and isinstance(view['summary'], str) and 0 < len(view['summary']) <= 200
             and view['summary'].isprintable() and view['summary'].strip() == view['summary'])
    return view


def _variant(data, release, profile):
    from .tracker_bench import verify_receiver_variant

    with ZipFile(BytesIO(data)) as archive:
        _members(archive, {'package.json', 'receiver-profile.json', 'payload/worker'},
                 release.worker_bytes + 8192)
        verify_receiver_variant(data, release.widget, profile, release.version, {'worker'})
        worker = archive.read('payload/worker')
    _require(64 <= len(worker) == release.worker_bytes <= 2 * 1024 * 1024
             and worker[:7] == b'\x7fELF\x02\x01\x01' and worker[16:20] == b'\x02\0\xb7\0'
             and sha256(worker).hexdigest() == release.worker_sha256)
    return worker


def verify_component(archive, entry, manifest, name, provider):
    release = RELEASES.get(entry['package']['name'])
    _require(release and release.matches(entry))
    if provider:
        _view(archive, entry, manifest, name)
        return
    files = {p: f'variants/{p}.zip' for p in PROFILES}
    _members(archive, {name, *files.values()}, 2 * release.worker_bytes + 32768)
    profiles = {}
    for profile, filename in files.items():
        raw = archive.read(filename)
        profiles[profile] = {'file': filename, 'sha256': sha256(raw).hexdigest(),
                             'version': release.version}
        _variant(raw, release, profile)
    _require(manifest == {'schema': 'ascent.receiver_widget_bundle.v1', 'id': release.widget,
                          'version': release.version, 'profiles': profiles})


def verify(data, name):
    from . import tracker_bench, widget_release_catalog
    entry = widget_release_catalog.verify_package(tracker_bench.manager_catalog(), name, data)
    _require(name in RELEASES and RELEASES[name].matches(entry))
    return entry


def describe(data, name):
    entry = verify(data, name)
    with ZipFile(BytesIO(data)) as outer, ZipFile(BytesIO(outer.read(entry['provider']['name']))) as provider:
        view = _json(provider.read('view.json'))
    return {'id': entry['widget'], 'version': entry['version'], 'kind': 'unified',
            'sha256': entry['package']['sha256'], 'vision': view}


def read_worker(library, release, profile):
    """Reopen the exact imported snapshot and check all profiles before selecting one."""
    _require(profile in PROFILES and RELEASES.get(release.name) == release)
    with open_folder(library) as folder:
        data = folder.read(release.name, folder.stat(release.name), 10 * 1024 * 1024)
    entry = verify(data, release.name)
    with ZipFile(BytesIO(data)) as outer, ZipFile(BytesIO(outer.read(entry['bundle']['name']))) as bundle:
        return _variant(bundle.read(f'variants/{profile}.zip'), release, profile)
