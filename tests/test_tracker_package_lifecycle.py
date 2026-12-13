from hashlib import sha256
from zipfile import ZipFile

import pytest

from ascent_core import tracker_bench


def test_home_view_retains_reviewed_flash_controls_without_bundled_image(tmp_path, monkeypatch):
    name = tracker_bench.HOME_DESKTOP_BUNDLE
    package = tmp_path / name
    server = "import sys\nprint('http://127.0.0.1:45678/', flush=True)\nsys.stdin.read()\n"
    with ZipFile(package, 'w') as archive:
        for entry in tracker_bench.VIEW_FILES + tracker_bench.FLASH_VIEW_FILES:
            archive.writestr(entry, server if entry == 'host/widget_server.py' else 'fixture')
    monkeypatch.setitem(tracker_bench.BUNDLES, name, ('test', sha256(package.read_bytes()).hexdigest()))
    calls = []
    monkeypatch.setattr(tracker_bench, '_flash_image', lambda library, **kwargs: calls.append(kwargs) or None)
    view = tracker_bench.TrackerView()
    try:
        assert view.open(tmp_path, tmp_path / 'status.json', name) == 'http://127.0.0.1:45678/'
        assert calls == [{'consolidated_bundle': None}]
        assert view.status()['loaded'] is True
    finally:
        view.close()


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
                     'version': 'test', 'kind': 'host', 'sha256': sha256(package.read_bytes()).hexdigest()}
    with pytest.raises(ValueError, match='changed after discovery'):
        tracker_bench.import_candidate(roots, library, 'downloads', name, {}, expected_sha256='0' * 64)
    assert not (library / name).exists()
    assert tracker_bench.import_candidate(roots, library, 'downloads', name, {}, expected_sha256=found['sha256'])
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


def test_tracker_embedded_view_allows_only_selected_host(tmp_path, monkeypatch):
    from urllib.request import urlopen

    name = 'tracker-test.zip'
    server = '''from http.server import BaseHTTPRequestHandler, HTTPServer
class TrackerHandler(BaseHTTPRequestHandler):
 def do_GET(self):
  self.send_response(200)
  self.send_header('Content-Security-Policy', "default-src 'none'; frame-ancestors 'none'")
  self.end_headers()
 def log_message(self, *args): pass
def main():
 server = HTTPServer(('127.0.0.1', 0), TrackerHandler)
 print('http://127.0.0.1:%s/' % server.server_port, flush=True)
 server.serve_forever()
if __name__ == '__main__': main()
'''
    with ZipFile(tmp_path / name, 'w') as archive:
        for entry in tracker_bench.VIEW_FILES:
            archive.writestr(entry, server if entry == 'host/widget_server.py' else 'fixture')
    monkeypatch.setitem(tracker_bench.BUNDLES, name, ('test', sha256((tmp_path / name).read_bytes()).hexdigest()))
    view = tracker_bench.TrackerView()
    try:
        url = view.open(tmp_path, tmp_path / 'status', name, parent_origin='http://127.0.0.1:4567')
        with urlopen(url, timeout=3) as response:
            policy = response.headers['Content-Security-Policy']
        assert "frame-ancestors http://127.0.0.1:4567" in policy
        assert 'frame-ancestors *' not in policy
        url = view.open(tmp_path, tmp_path / 'status', name)
        with urlopen(url, timeout=3) as response:
            assert "frame-ancestors 'none'" in response.headers['Content-Security-Policy']
        with pytest.raises(ValueError):
            view.open(tmp_path, tmp_path / 'status', name, parent_origin='https://example.org')
    finally:
        view.close()


def test_reviewed_tracker_discovery_does_not_depend_on_directory_listing_order(tmp_path, monkeypatch):
    from contextlib import contextmanager

    name = 'ascent-tracker-standalone-0.1.3.zip'
    data = b'synthetic reviewed archive'
    (tmp_path / name).write_bytes(data)
    monkeypatch.setitem(tracker_bench.BUNDLES, name, ('0.1.3', sha256(data).hexdigest()))
    open_folder = tracker_bench.open_folder

    @contextmanager
    def folder_with_truncated_listing(path):
        with open_folder(path) as folder:
            @contextmanager
            def entries():
                yield iter(())
            monkeypatch.setattr(folder, 'entries', entries)
            yield folder

    monkeypatch.setattr(tracker_bench, 'open_folder', folder_with_truncated_listing)
    assert tracker_bench.discover({'downloads': tmp_path}, {}) == [
        {'source': 'downloads', 'name': name, 'id': 'tracker', 'version': '0.1.3', 'kind': 'host',
         'sha256': sha256(data).hexdigest()},
    ]


def test_versioned_tracker_home_is_checked_before_large_legacy_bundles(tmp_path, monkeypatch):
    name = tracker_bench.HOME_DESKTOP_BUNDLE
    (tmp_path / name).write_bytes(b'latest')
    # These names sort before the home view and consume the entire scan budget
    # when package discovery does not prioritize Tracker's release version.
    for index in range(4):
        old = f'ascent-a-fixture-{index}.zip'
        with (tmp_path / old).open('wb') as archive:
            archive.truncate(8 * 1024 * 1024)
        monkeypatch.setitem(tracker_bench.BUNDLES, old, ('f2310b8', ''))

    def inspect(_folder, candidate, _pins, _size, **kwargs):
        return None, {'id':'tracker', 'kind':'host','version':tracker_bench.BUNDLES[candidate][0]}, None

    monkeypatch.setattr(tracker_bench, '_package', inspect)
    result = tracker_bench.discover({'library':tmp_path}, {})
    assert any(item['name'] == name for item in result)


def test_current_picker_is_checked_before_large_older_bundles(tmp_path, monkeypatch):
    old_size = 8 * 1024 * 1024
    for index in range(4):
        name = f'older-{index}.zip'
        with (tmp_path / name).open('wb') as archive:
            archive.truncate(old_size)
        reviewed = f'ascent-netrunner-legacy-{index}.zip'
        (tmp_path / name).rename(tmp_path / reviewed)
        monkeypatch.setitem(tracker_bench.RECEIVER_BUNDLES, reviewed, ('netrunner', '2.0.0', ''))
    picker = 'ascent-picker-1.2.6.zip'
    (tmp_path / picker).write_bytes(b'picker')

    def package(_folder, name, _pins, _budget, **kwargs):
        if name != picker:
            raise ValueError('unusable older archive')
        return b'picker', {'id': 'picker', 'version': '1.2.6', 'kind': 'unified'}, None

    monkeypatch.setattr(tracker_bench, '_package', package)
    assert tracker_bench.discover({'library': tmp_path}, {}) == [
        {'source': 'library', 'name': picker, 'id': 'picker', 'version': '1.2.6', 'kind': 'unified'},
    ]


def test_netrunner_bundle_profiles_are_local_and_conflicting_import_is_non_mutating(tmp_path, monkeypatch):
    import json
    from pathlib import Path

    downloads = tmp_path / 'downloads'
    library = tmp_path / 'library'
    downloads.mkdir()
    library.mkdir()
    roots = {'downloads': downloads, 'library': library}
    name = tracker_bench.NETRUNNER_BUNDLE
    package = downloads / name
    pins = json.loads((Path(__file__).resolve().parents[1] /
                       'runtime/netrunner-download-pins.json').read_text())
    profiles = {
        profile: {'file': f'variants/{profile}.zip', 'version': version}
        for profile, version in (('classic', '2.10.1'), ('max', '2.10.2'), ('pro', '2.10.1'))
    }
    derived = {release_id + '.zip': profile.encode() for profile, release_id in
               tracker_bench.NETRUNNER_VARIANTS.items()}
    with ZipFile(package, 'w') as outer:
        outer.writestr('bundle.json', json.dumps({
            'schema': 'ascent.receiver_widget_bundle.v1', 'id': 'netrunner',
            'version': '2.10.2', 'profiles': profiles,
        }))
    monkeypatch.setitem(tracker_bench.RECEIVER_BUNDLES, name, (
        'netrunner', '2.10.2', sha256(package.read_bytes()).hexdigest()))
    monkeypatch.setattr(tracker_bench, '_netrunner_flat_archives', lambda data, pins: derived)
    [item] = tracker_bench.discover(roots, pins)
    assert item['profiles'] == [
        {'profile': 'classic', 'version': '2.10.1', 'manager_release': None},
        {'profile': 'max', 'version': '2.10.2', 'manager_release': 'netrunner-max-2.10.2'},
        {'profile': 'pro', 'version': '2.10.1', 'manager_release': 'netrunner-pro-2.10.1'},
    ]
    conflict = library / 'netrunner-pro-2.10.1.zip'
    conflict.write_bytes(b'old')
    with pytest.raises(OSError):
        tracker_bench.import_candidate(roots, library, 'downloads', name, pins)
    assert list(library.iterdir()) == [conflict] and conflict.read_bytes() == b'old'
    conflict.unlink()
    assert tracker_bench.import_candidate(roots, library, 'downloads', name, pins)
    assert not tracker_bench.import_candidate(roots, library, 'downloads', name, pins)
    assert (library / name).read_bytes() == package.read_bytes()
    assert all((library / filename).read_bytes() == data for filename, data in derived.items())


def test_sidebar_prefers_newest_verified_desktop_release_over_commit_order(tmp_path, monkeypatch):
    # Old Picker's build sorts first alphabetically. NetRunner exercises 9 vs 10.
    packages = ['ascent-picker-1.2.6.zip', 'ascent-picker-1.2.7.zip',
                'ascent-netrunner-2.10.9.zip', 'ascent-netrunner-2.10.10.zip',
                'ascent-netrunner-2.10.11.zip']
    names = [tracker_bench.UNIFIED_WIDGET_SPECS[package][3] for package in packages]
    for name in names:
        (tmp_path / name).write_bytes(b'fixture')
    monkeypatch.setattr(tracker_bench.reviewed_views, 'verify_view', lambda data, review: None)
    rows = tracker_bench.discover({'library': tmp_path}, {})
    for widget, expected in [('picker', names[:2]), ('netrunner', names[2:])]:
        assert [row['name'] for row in rows if row['id'] == widget] == expected[::-1]
