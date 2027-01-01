import os
import shutil
import subprocess
from pathlib import Path

import pytest

from test_service_local_http import app, server, request, TOKEN

PATH = '/api/widgets/map-library'
SQL = b'SQLite format 3\x00' + bytes(80)


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    monkeypatch.setattr(app, 'APP_EDITION', app.EDITION_ACPLUS)
    root = app.local_settings.config_root()
    source = root / 'maps'
    source.mkdir(parents=True)
    return source, root / 'WidgetViewData' / 'Mapster' / 'maps'


def test_preview_and_confirmed_import(server, library, monkeypatch):
    source, target = library
    (source / 'city.sqlite').write_bytes(SQL)
    (source / 'city.manifest.json').write_bytes(b'{}')
    (source / 'plain.sqlite').write_bytes(SQL)
    (source / 'ignored.txt').write_text('ignored')
    for verb in ('GET', 'POST'):
        assert request(server, verb, PATH)[0] == 403
    assert request(server, 'GET', PATH, token=TOKEN)[1]['available'] == 2
    for body in ({}, {'confirmed': 1}, {'confirmed': True, 'source': 'elsewhere'}):
        assert request(server, 'POST', PATH, token=TOKEN, body=body)[0] == 400
    assert not target.exists()
    def copy():
        return request(server, 'POST', PATH, token=TOKEN, body={'confirmed': True})
    assert copy() == (200, dict(ok=True, available=2, copied=2, failed=0))
    assert sorted(p.name for p in target.iterdir()) == ['city.manifest.json', 'city.sqlite', 'plain.sqlite']
    for p in target.iterdir():
        assert p.read_bytes() == (source / p.name).read_bytes()
    (source / 'city.sqlite').write_bytes(SQL + b'new')
    assert copy()[1]['available'] == 0
    assert (target / 'city.sqlite').read_bytes() == SQL
    monkeypatch.setattr(app, 'APP_EDITION', app.EDITION_AC)
    assert copy()[0] == 404


def test_handle_timestamp_difference_is_not_a_different_file(library, monkeypatch):
    source, target = library
    (source / 'test.sqlite').write_bytes(SQL)
    original = os.fstat
    def different_timestamp(fd):
        st = original(fd)
        return os.stat_result((*st[:9], st.st_ctime + 1))
    with monkeypatch.context() as patch:
        patch.setattr(os, 'fstat', different_timestamp)
        assert app.local_settings.legacy_maps(copy=True)['copied'] == 1
    assert (target / 'test.sqlite').read_bytes() == SQL


def test_skip_active_broken_and_colliding_maps(library, monkeypatch):
    source, target = library
    (source / 'bad.sqlite').write_bytes(b'bad')
    (source / 'active.sqlite').write_bytes(SQL)
    (source / 'active.sqlite-wal').touch()
    (source / 'race.sqlite').write_bytes(SQL)
    (source / 'race.manifest.json').write_bytes(b'{}')
    link = os.link
    def collision(src, dst):
        if dst.suffix == '.sqlite':
            dst.write_bytes(b'existing')
        link(src, dst)
    monkeypatch.setattr(os, 'link', collision)
    assert app.local_settings.legacy_maps(copy=True)['failed'] == 3
    assert list(target.iterdir()) == [target / 'race.sqlite']
    assert (target / 'race.sqlite').read_bytes() == b'existing'


def test_library_ui():
    if not shutil.which('node'):
        pytest.skip('Node is not installed')
    subprocess.run(['node', 'tests/map_library_render.cjs'], check=True,
                   cwd=Path(__file__).resolve().parents[1], timeout=15)


def test_library_refuses_redirected_directory(library, tmp_path):
    source, target = library
    (source / 'city.sqlite').write_bytes(SQL)
    target.parent.mkdir(parents=True)
    try:
        target.symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        pytest.skip('Directory symlinks unavailable')
    with pytest.raises(OSError):
        app.local_settings.legacy_maps(copy=True)
    assert not (tmp_path / 'city.sqlite').exists()
