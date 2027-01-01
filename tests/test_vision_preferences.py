"""The sidebar can edit a local simulation file. It never opens a device."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess

import pytest

from ascent_core import vision_widget as vision
from ascent_core.widget_sdk import PackageInvalid
from test_service_local_http import TOKEN, app, request, server
from vision_samples import admit, sample

ROOT = Path(__file__).resolve().parents[1]
ROUTE = '/api/widgets/packages/simulation'
FIELDS = [
    dict(key='amount', label='Amount', type='percentage', default=0),
    dict(key='detail', label='Detail', type='toggle', default=False),
    dict(key='selector', label='Selector', type='select', choices=['Unset', 'A', 'B'], default='Unset'),
]
DEFAULT = {'amount': 0, 'detail': False, 'selector': 'Unset'}
SAVED = {'amount': 37, 'detail': True, 'selector': 'B'}


@pytest.fixture
def library(monkeypatch, tmp_path):
    record = sample(simulation=FIELDS)
    admit(monkeypatch, record)
    release, _, data = record
    lib = tmp_path / 'lib'
    lib.mkdir()
    (lib / release.name).write_bytes(data)
    monkeypatch.setattr(app.local_settings, 'config_root', lambda: tmp_path / 'config')
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: lib)
    monkeypatch.setattr(app.Path, 'home', lambda: tmp_path)
    monkeypatch.setattr(app, 'ROOT', tmp_path)
    (tmp_path / 'netrunner-download-pins.json').write_text('{}')
    monkeypatch.setattr(app, '_receiver_service', lambda: pytest.fail('Device access from local settings'))
    return lib, dict(id=release.widget, sha256=release.package_sha256)


def test_sidebar_uses_real_local_http_without_receiver(server, library, tmp_path):
    _, identity = library
    result = subprocess.run(['node', 'tests/widget_local_form.cjs'], cwd=ROOT, timeout=20,
                            input=json.dumps(dict(port=server.server_address[1], token=TOKEN, vision=True)),
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    [setting] = (tmp_path / 'config' / 'VisionSimulation').iterdir()
    assert setting.name == identity['sha256'] + '.json'
    assert json.loads(setting.read_bytes()) == dict(identity, values=SAVED, version='0.1.0',
                                                     schema='ascent.vision.simulation.v1')


def test_largest_valid_controls_roundtrip_without_expanding_other_routes(server, library, tmp_path, monkeypatch):
    folder, _ = library
    choices = ['Unset', '\U0001f7e6' * 32]
    fields = [dict(key='option' + str(i).zfill(18), type='select', choices=choices, label='Choice',
                   default=choices[0]) for i in range(8)]
    record = sample(simulation=fields)
    release, _, data = record
    admit(monkeypatch, record)
    (folder/release.name).write_bytes(data)
    values = {field['key']: choices[1] for field in fields}
    body = dict(action='save', id=release.widget, sha256=release.package_sha256, values=values, revision=None)
    for _ in range(2):
        assert 1024 < len(json.dumps(body).encode()) <= 4096
        code, doc = request(server,'POST',ROUTE,body=body,token=TOKEN)
        assert code == 200 and doc['values'] == values
        body['revision'] = doc['revision']
    identity = dict(action='read',id=release.widget,sha256=release.package_sha256)
    assert request(server,'POST',ROUTE,body=identity,token=TOKEN) == (200,doc)
    assert len(next((tmp_path/'config'/'VisionSimulation').iterdir()).read_bytes()) <= 4096
    from http.client import HTTPConnection
    for route,limit in ((ROUTE,4096),('/api/widgets/packages/load',1024)):
        text = json.dumps(identity)
        wire = text.ljust(limit+1)
        conn = HTTPConnection('127.0.0.1',server.server_address[1],timeout=5)
        try:
            conn.request('POST',route,wire,{'X-Ascent-Host-Token': TOKEN, 'Content-Type': 'application/json'})
            assert conn.getresponse().status == 409
        finally:
            conn.close()


def test_host_auth_revision_and_revalidation(server, library, tmp_path):
    lib, identity = library

    def post(**fields):
        return request(server, 'POST', ROUTE, body=dict(identity, **fields), token=TOKEN)

    assert request(server, 'POST', ROUTE, body=dict(identity, action='read'))[0] == 403
    assert post(action='read') == (200, dict(ok=True, values=DEFAULT, revision=None))
    assert not (tmp_path / 'config').exists()
    assert post(action='read', receiver='unknown')[0] == 409
    assert post(action='save', values=SAVED)[0] == 409
    for invalid in (dict(SAVED, amount=True), dict(SAVED, detail=1), dict(SAVED, selector='C'),
                    dict(SAVED, amount=100.1), dict(SAVED, amount=-1), dict(SAVED, mode='live'), {}):
        assert post(action='save', revision=None, values=invalid)[0] == 409
    assert post(action='save', revision=None, values=SAVED, sha256='1'*64)[0] == 409
    assert post(action='save', revision=None, values=SAVED, id='other')[0] == 409
    code, saved = post(action='save', revision=None, values=SAVED)
    assert code == 200 and saved['values'] == SAVED
    path = tmp_path / 'config' / 'VisionSimulation' / (identity['sha256'] + '.json')
    assert saved['revision'] == sha256(path.read_bytes()).hexdigest()
    assert post(action='save', revision=None, values=DEFAULT)[0] == 409
    assert post(action='read') == (200, saved)
    assert post(action='save', revision=saved['revision'], values=DEFAULT)[0] == 200
    previous = path.read_bytes()
    path.write_text('{}')
    assert post(action='read')[0] == 409
    assert post(action='save', revision=None, values=DEFAULT)[0] == 409
    assert path.read_text() == '{}'
    path.write_bytes(previous)
    next(lib.iterdir()).write_bytes(b'damaged')
    assert post(action='read')[0] == 409
    assert path.read_bytes() == previous


@pytest.mark.parametrize('fields', [
    [], {}, [None], FIELDS + FIELDS, [dict(FIELDS[0], default=True)], [dict(FIELDS[0], default=101)],
    [dict(FIELDS[0], label='label\n')], [dict(FIELDS[1], callback='run')], [dict(FIELDS[1], key='bad/name')],
    [dict(FIELDS[2], choices=['Unset', 'Unset'])], [dict(FIELDS[2], default='C')],
    [dict(FIELDS[2], choices=[None, 'Unset'])],
])
def test_bound_local_controls(monkeypatch, fields):
    record = sample(simulation=fields)
    admit(monkeypatch, record)
    release, _, data = record
    with pytest.raises(PackageInvalid):
        vision.describe(data, release.name)
