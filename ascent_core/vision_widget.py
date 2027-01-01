"""Host admission for reviewed visual workers. Package metadata grants no operations.

Each release is a self-contained unified ZIP. Its desktop member is literal
text. Neither discovery nor import extracts a program into the desktop library.
"""
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import Lock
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
    aux_channels: tuple = ()

    def aux_mask(self):
        channels = self.aux_channels
        if (not isinstance(channels, tuple) or len(channels) > 12
                or any(type(n) is not int or not 5 <= n <= 16 for n in channels)
                or tuple(sorted(set(channels))) != channels):
            raise ValueError('Invalid visual worker switch channels')
        return sum(1 << n for n in channels)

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


def _valid_value(field, value):
    if field['type'] == 'percentage':
        return type(value) is int and 0 <= value <= 100
    if field['type'] == 'toggle':
        return type(value) is bool
    return type(value) is str and value in field['choices']


def _text(value, limit):
    return (isinstance(value, str) and 0 < len(value) <= limit
            and value.isprintable() and value.strip() == value)


def _simulation(fields):
    """Fixed local data controls, with no URLs, callbacks or package commands."""
    _require(isinstance(fields, list) and 1 <= len(fields) <= 8)
    seen = set()
    for field in fields:
        _require(isinstance(field, dict) and field.get('type') in ('percentage', 'toggle', 'select'))
        keys = {'key', 'type', 'label', 'default'}
        if field['type'] == 'select':
            keys.add('choices')
            choices = field.get('choices')
            _require(isinstance(choices, list) and 2 <= len(choices) <= 16
                     and all(_text(v, 32) for v in choices) and len(set(choices)) == len(choices))
        _require(field.keys() == keys and _text(field['label'], 48)
                 and isinstance(field['key'], str) and re.fullmatch('[a-z][a-z0-9_]{0,23}', field['key'])
                 and field['key'] not in seen and _valid_value(field, field['default']))
        seen.add(field['key'])
    return fields


def _view(archive, entry, manifest, name):
    _members(archive, {name, 'view.json'}, 8192)
    raw = archive.read('view.json')
    widget = entry['widget']
    _require(manifest == {
        'schema': 'ascent.vision.provider.v1', 'id': widget,
        'source_commit': entry['provider']['revision'], 'files': {'view.json': sha256(raw).hexdigest()}
    })
    view = _json(raw)
    required = {'schema', 'display_name', 'summary'}
    _require(isinstance(view, dict) and required <= view.keys() <= required | {'simulation'}
             and view['schema'] == 'ascent.vision.view.v1'
             and view['display_name'] == FAMILIES[widget].label
             and _text(view['summary'], 200))
    if 'simulation' in view:
        _simulation(view['simulation'])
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


def _snapshot(library, release):
    _require(RELEASES.get(release.name) == release)
    with open_folder(library) as folder:
        return folder.read(release.name, folder.stat(release.name), 10 * 1024 * 1024)


def read_worker(library, release, profile):
    """Reopen the exact imported snapshot and check all profiles before selecting one."""
    _require(profile in PROFILES)
    data = _snapshot(library, release)
    entry = verify(data, release.name)
    with ZipFile(BytesIO(data)) as outer, ZipFile(BytesIO(outer.read(entry['bundle']['name']))) as bundle:
        return _variant(bundle.read(f'variants/{profile}.zip'), release, profile)


_SIMULATION_LOCK = Lock()


def simulation_profile(library, config, body):
    """Read/save one package's local simulation settings. Never open a receiver session."""
    _require(isinstance(body, dict) and body.get('action') in ('read', 'save'))
    save = body['action'] == 'save'
    _require(body.keys() == {'action', 'id', 'sha256'} | ({'values', 'revision'} if save else set()))
    release = next((r for r in RELEASES.values()
                    if (r.widget, r.package_sha256) == (body['id'], body['sha256'])), None)
    _require(release is not None)
    view = describe(_snapshot(library, release), release.name)['vision']
    fields = _simulation(view.get('simulation'))
    defaults = {f['key']: f['default'] for f in fields}
    identity = dict(schema='ascent.vision.simulation.v1', id=release.widget,
                    version=release.version, sha256=release.package_sha256)
    folder = Path(config) / 'VisionSimulation'
    name = release.package_sha256 + '.json'

    def checked(values):
        _require(isinstance(values, dict) and values.keys() == defaults.keys()
                 and all(_valid_value(f, values[f['key']]) for f in fields))
        return values

    with _SIMULATION_LOCK:
        try:
            with open_folder(folder) as opened:
                prior = opened.read(name, opened.stat(name), 4096)
        except FileNotFoundError:
            prior = None
        revision = None if prior is None else sha256(prior).hexdigest()
        values = defaults
        if prior is not None:
            doc = _json(prior)
            _require(isinstance(doc, dict) and doc == dict(identity, values=doc.get('values')))
            values = checked(doc['values'])
        if save:
            _require(body['revision'] == revision)
            values = checked(body['values'])
            raw = (json.dumps(dict(identity, values=values), sort_keys=True) + '\n').encode('ascii')
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            with open_folder(folder):
                with NamedTemporaryFile(dir=folder, delete=False) as output:
                    tmp = Path(output.name)
                    try:
                        output.write(raw)
                        output.flush()
                        os.fsync(output.fileno())
                        output.close()
                        os.replace(tmp, folder / name)
                    finally:
                        tmp.unlink(missing_ok=True)
            revision = sha256(raw).hexdigest()
        return dict(ok=True, values=values, revision=revision)
