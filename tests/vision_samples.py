"""Synthetic non-runnable test data for the host's visual package contract."""
from hashlib import sha256
from io import BytesIO
import json
from zipfile import ZipFile, ZipInfo

from ascent_core import tracker_bench as bench, vision_widget as vision, widget_release_catalog as catalog


def encode(value):
    return json.dumps(value, sort_keys=True).encode()


def digest(data):
    return sha256(data).hexdigest()


def archive(entries):
    data = BytesIO()
    with ZipFile(data, 'w') as z:
        for name, raw in entries.items():
            z.writestr(ZipInfo(name), raw)
    return data.getvalue()


# Just enough ELF identification bytes for parser tests. This is never executed.
HEADER = b'\x7fELF\x02\x01\x01' + bytes(9) + b'\x02\0\xb7\0' + bytes(44)


def sample(*, version='0.1.0', fault='', worker=HEADER, simulation=None):
    widget = 'outline'
    revision = 'a' * 40
    provider = f'ascent-outline-bench-{revision[:7]}.zip'
    bundle = f'ascent-outline-{version}-bundle.zip'
    view = dict(schema='ascent.vision.view.v1', display_name='OUTLINE', summary='Outline only')
    if simulation is not None:
        view['simulation'] = simulation
    if fault == 'view_operation':
        view.update(action='evaluate')
    if fault == 'long':
        view.update(summary='x' * 201)
    if fault == 'control':
        view.update(summary='abc\nxyz')
    provider_files = {
        'view.json': encode(view),
        'outline-bundle.json': encode(dict(
            id=widget, schema='ascent.vision.provider.v1',
            source_commit='d' * 40 if fault == 'revision' else revision,
            files={'view.json': '0' * 64 if fault == 'view_hash' else digest(encode(view))}))}
    if fault == 'desktop_code':
        provider_files['helper.py'] = b'pass'
    profiles, contents = {}, {}
    for profile in vision.PROFILES:
        path = f'variants/{profile}.zip'
        files = {'package.json': encode(dict(package_id=widget, kind='widget',
                     family=widget, version=version, requires_product='ascent-control')),
                 'payload/worker': worker,
                 'receiver-profile.json': encode({'profile': profile})}
        # Break only the other profile. A WF-only operation must still reject it.
        if profile.endswith('hf'):
            if fault == 'swapped':
                files['receiver-profile.json'] = encode({'profile': 'vrx.max.wf'})
            if fault == 'extra':
                files['payload/extra'] = b'unexpected'
            if fault == 'substituted':
                files['payload/worker'] = bytes(len(worker))
            if fault == 'duplicate':
                files['PAYLOAD/worker'] = worker
            if fault == 'case':
                files['receiver-profile.json'] = b'{"profile":"a","profile":"vrx.max.hf"}'
            if fault == 'missing':
                continue
        contents[path] = archive(files)
        profiles[profile] = dict(file=path, version=version, sha256=digest(contents[path]))
    if fault == 'path':
        profiles[vision.PROFILES[0]]['file'] = '../worker'
    contents['bundle.json'] = encode(dict(id=widget, schema='ascent.receiver_widget_bundle.v1',
                                          version=version, profiles=profiles))
    members = {provider: archive(provider_files), bundle: archive(contents),
               'widget-package.json': encode(dict(id=widget, version=version, schema=catalog.PACKAGE_SCHEMA))}
    raw = archive(members)
    release = vision.Release(widget, version, digest(raw), digest(worker), len(worker))
    entry = dict(widget=widget, version=version, repository='TelaMechanica/outline-sample',
                 package_schema=catalog.PACKAGE_SCHEMA, sdk=catalog.RUNTIME_SCHEMA, additional_permissions=[],
                 package=dict(name=release.name, sha256=digest(raw)),
                 provider=dict(name=provider, revision=revision, sha256=digest(members[provider])),
                 bundle=dict(name=bundle, version=version, sha256=digest(members[bundle])))
    return release, entry, raw


def admit(monkeypatch, *samples):
    from ascent_core import vision_service
    monkeypatch.setattr(vision_service, 'HOST_SHA256', '1'*64)
    monkeypatch.setattr(vision, 'FAMILIES', {'outline': vision.Family('OUTLINE', 'TelaMechanica/outline-sample')})
    monkeypatch.setattr(catalog, 'WIDGETS', (*catalog.WIDGETS,'outline'))
    entries = [item[1] for item in samples]
    raw = encode(dict(schema=catalog.SCHEMA, repository=catalog.REPOSITORY, sequence=1, releases=entries))
    monkeypatch.setattr(bench, '_active_catalog', raw)
    monkeypatch.setattr(vision, 'RELEASES', {item[0].name: item[0] for item in samples})
    return raw
