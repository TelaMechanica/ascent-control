from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

import pytest

from ascent_core.widget_sdk import PackageInvalid, inspect_package_bytes
from docs.sdk.build_checklist import build
from test_service_local_http import app, request, server, TOKEN


ROOT = Path(__file__).resolve().parents[1]


def test_author_import_sidebar_reload_and_replace(server, monkeypatch, tmp_path):
    downloads, library = tmp_path / 'Downloads', tmp_path / 'Widgets'
    downloads.mkdir()
    subprocess.run([sys.executable, '-I', str(ROOT / 'docs/sdk/build_checklist.py')],
                   cwd=downloads, check=True)
    monkeypatch.setattr(app.local_settings, 'widget_library_root', lambda: library)
    monkeypatch.setattr(app.Path, 'home', lambda: tmp_path)
    monkeypatch.setattr(app, 'ROOT', tmp_path)
    (tmp_path / 'netrunner-download-pins.json').write_text('{}')
    monkeypatch.setattr(app, '_receiver_service', lambda: pytest.fail('Unexpected receiver access'))
    route = '/api/widgets/packages/'
    code, found = request(server, 'GET', route + 'discover', token=TOKEN)
    assert code == 200 and not found['declarative'] and 'Keep checklist' not in json.dumps(found)
    [item] = found['packages']
    assert item['kind'] == 'preview' and item['id'] == 'desk-checklist'
    selection = {key: item[key] for key in ('source', 'name', 'sha256')}
    assert request(server, 'POST', route + 'import', token=TOKEN, body=selection)[0] == 200
    assert (library / item['name']).read_bytes() == (downloads / item['name']).read_bytes()
    build(downloads, version='1.1.0')
    result = subprocess.run(['node', 'tests/widget_local_form.cjs'], cwd=ROOT, timeout=20,
                            input=json.dumps({'port': server.server_address[1], 'token': TOKEN}),
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    [loaded] = server.declarative_widget_views.status()
    assert loaded['version'] == '1.1.0'
    loaded['form']['fields'].clear()
    assert server.declarative_widget_views.status()[0]['form']['fields']


@pytest.mark.parametrize('change', [
    'html', 'callback', 'url', 'extra', 'legacy', 'privilege', 'grant', 'receiver',
    'field', 'too-many', 'title', 'impersonate', 'invalid-action',
])
def test_untrusted_form_cannot_extend_host_operations(change, tmp_path):
    with ZipFile(build(tmp_path)) as source:
        manifest = json.loads(source.read('widget.json'))
        view = json.loads(source.read('view.json'))
    if change == 'html':
        view['type'] = 'html'
    elif change == 'callback':
        view['buttons'][0]['onclick'] = 'run'
    elif change == 'url':
        view['fields'][0]['url'] = 'https://example.invalid'
    elif change == 'legacy':
        manifest['sdk'] = '0.1'
    elif change == 'privilege':
        manifest['capabilities'] = ['host.version.read']
    elif change == 'grant':
        manifest['capabilities'] = ['receiver.write']
    elif change == 'receiver':
        view['buttons'][0]['action'] = 'receiver.save'
    elif change == 'field':
        view['fields'][0]['type'] = 'password'
    elif change == 'too-many':
        view['fields'] *= 5
    elif change == 'title':
        manifest['display_name'] = 'a' * 65
    elif change == 'impersonate':
        manifest['id'] = 'tracker'
    elif change == 'invalid-action':
        view['buttons'][0] = None
    data = json.dumps(view).encode()
    manifest['files']['view.json'] = sha256(data).hexdigest()
    target = BytesIO()
    with ZipFile(target, 'w') as archive:
        archive.writestr('view.json', data)
        if change == 'extra':
            manifest['files']['app.js'] = sha256(b'code').hexdigest()
            archive.writestr('app.js', b'code')
        archive.writestr('widget.json', json.dumps(manifest))
    with pytest.raises(PackageInvalid):
        inspect_package_bytes(target.getvalue(), include_view=True)


@pytest.mark.parametrize('identity', ['tracker', 'mapster', 'picker', 'netrunner'])
@pytest.mark.parametrize('sdk', ['0.1', '0.2', '0.3'])
def test_reserved_widget_names_rejected_before_catalog_or_view(identity, sdk, tmp_path):
    with ZipFile(build(tmp_path, request_profile=sdk == '0.3')) as source:
        manifest = json.loads(source.read('widget.json'))
        data = source.read('view.json')
    if sdk == '0.1':
        data = json.dumps({'type': 'text', 'text': 'Example'}).encode()
    manifest.update(sdk=sdk, id=identity, files={'view.json': sha256(data).hexdigest()})
    target = BytesIO()
    with ZipFile(target, 'w') as archive:
        archive.writestr('view.json', data)
        archive.writestr('widget.json', json.dumps(manifest))
    for include_view in (False, True):
        with pytest.raises(PackageInvalid, match='Reserved built-in'):
            inspect_package_bytes(target.getvalue(), include_view=include_view)
