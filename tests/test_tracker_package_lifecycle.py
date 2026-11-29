from hashlib import sha256
from zipfile import ZipFile

import pytest

from ascent_core import tracker_bench


def test_verified_packages_are_discovered_imported_loaded_and_unloaded(tmp_path, monkeypatch):
    downloads = tmp_path / 'downloads'
    application = tmp_path / 'application'
    library = tmp_path / 'library'
    for folder in (downloads, application, library):
        folder.mkdir()
    name = 'tracker-test.zip'
    package = downloads / name
    server = ("import sys, time\nprint('http://127.0.0.1:45678/', flush=True)\n"
              "while True: time.sleep(1)\n")
    with ZipFile(package, 'w') as archive:
        for entry in tracker_bench.VIEW_FILES:
            archive.writestr(entry, server if entry == 'host/widget_server.py' else 'fixture')
    monkeypatch.setitem(tracker_bench.BUNDLES, name, ('test', sha256(package.read_bytes()).hexdigest()))
    (application / 'unrelated.zip').write_bytes(b'unrelated')
    roots = {'application': application, 'downloads': downloads, 'library': library}
    [found] = tracker_bench.discover(roots, {})
    assert found == {'source': 'downloads', 'name': name, 'id': 'tracker',
                     'version': 'test', 'kind': 'host'}
    assert tracker_bench.import_candidate(roots, library, 'downloads', name, {})
    assert package.exists() and package.read_bytes() == (library / name).read_bytes()
    assert not tracker_bench.import_candidate(roots, library, 'downloads', name, {})
    view = tracker_bench.TrackerView()
    try:
        assert view.open(library, tmp_path / 'tracker-status.json', name) == 'http://127.0.0.1:45678/'
        assert view.status()['name'] == name
        view.unload()
        assert view.status() == {'loaded': False}
    finally:
        view.close()
    (library / name).write_bytes(b'conflict')
    with pytest.raises(OSError):
        tracker_bench.import_candidate(roots, library, 'downloads', name, {})
    assert (library / name).read_bytes() == b'conflict'
