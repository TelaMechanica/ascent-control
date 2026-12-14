"""Synthetic archives never touch receiver storage or execute any widget code."""
from io import BytesIO
import tarfile

import pytest

from ascent_core.tracker_payload import _encode, _members
from ascent_core.widget_sdk import PackageInvalid


def test_station_stream_normalizes_metadata_and_preserves_relative_links():
    files = {'host/main.py': (b'fixture', 0o600), 'python/bin/runner': (b'executable', 0o700)}
    links = {'python/bin/current': 'runner'}
    data = _encode(files, links)
    assert data == _encode(dict(reversed(list(files.items()))), links)
    assert _members(data, 32768, {'host', 'python'}, links) == files
    with pytest.raises(PackageInvalid):
        _members(data, 1024, {'host', 'python'}, links)


@pytest.mark.parametrize('name', ['/host/main.py', 'host/../outside', 'host//x', 'host/./x',
                                  'host/path with spaces', 'host/a\nb', 'position.conf',
                                  'station-settings/current', 'host/main.py/cache'])
def test_forbid_escape_user_files_and_regular_ancestors(name):
    data = _encode({'host/main.py': (b'original', 0o600), name: (b'fixture', 0o600)}, {})
    with pytest.raises(PackageInvalid):
        _members(data, 32768, {'host'}, {})


@pytest.mark.parametrize('kind', [tarfile.LNKTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE, tarfile.SYMTYPE,
                                  tarfile.REGTYPE])
def test_duplicate_or_special_members_refused(kind):
    stream = BytesIO()
    with tarfile.open(fileobj=stream, mode='w:gz') as archive:
        archive.addfile(tarfile.TarInfo('host/source'))
        entry = tarfile.TarInfo('host/source' if kind == tarfile.REGTYPE else 'host/other')
        entry.type = kind
        entry.linkname = '../forbidden'
        archive.addfile(entry)
    with pytest.raises(PackageInvalid):
        _members(stream.getvalue(), 32768, {'host'}, {})


def test_link_must_resolve_to_included_regular_file_and_cannot_be_a_parent():
    links = {'python/link': 'target'}
    for files in ({}, {'python/target': (b'x', 0o600), 'python/link/child': (b'x', 0o600)}):
        with pytest.raises(PackageInvalid):
            _members(_encode(files, links), 32768, {'python'}, links)


def _application():
    from ascent_core.tracker_recovery import _LINKS
    current = 'c' * 64
    links = {**_LINKS, 'station-settings/current': current}
    files = {name: (b'program', 0o700) for name in (
        'S99ztracker', 'tracker-ingress', 'uart-session', 'python/bin/python3.11',
        'station-settings/' + current + '/receiver/S99ztracker-settings',
        'deps/dep.py', 'host/example.py')}
    for name, dest in links.items():
        if name.startswith('python/'):
            files[name.rsplit('/', 1)[0] + '/' + dest] = b'library', 0o600
    return files, links, current


def test_release_archive_round_trip_and_legacy_separation():
    from ascent_core import tracker_recovery as recovery
    from ascent_core.tracker_payload import _inventory
    from ascent_core.service_access import AccessDenied
    files, links, current = _application()
    inventory = _inventory(files, links, current)
    archive = _encode(files, links)
    assert recovery._bundle(archive, inventory=inventory) == archive
    with pytest.raises(AccessDenied):
        recovery._bundle(archive)
    files['tracker-ingress'] = b'changed', 0o700
    with pytest.raises(AccessDenied):
        recovery._bundle(_encode(files, links), inventory=inventory)


@pytest.mark.parametrize('extra', ['position.conf', 'data/egm96_15.gtx', 'station-settings/current/other'])
def test_release_never_takes_ownership_of_preserved_data_or_alias_descendants(extra):
    from ascent_core.tracker_payload import _inventory
    files, links, current = _application()
    files[extra] = b'foreign', 0o600
    with pytest.raises(PackageInvalid):
        _inventory(files, links, current)


def test_release_inventory_matches_real_shell_and_rejects_drift(tmp_path):
    import os
    import subprocess
    from ascent_core.tracker_payload import _inventory
    from ascent_core.tracker_recovery import _verification_script

    if os.name != 'posix':
        pytest.skip('requires POSIX receiver shell')
    files, links, current = _application()
    inventory = _inventory(files, links, current)
    for name, (data, mode) in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(mode)
    for name, dest in links.items():
        (tmp_path / name).symlink_to(dest)
    script = _verification_script(inventory).split('\ncheck_system\n')[0]
    script = script.replace('$3!=0', f'$3!={os.getuid()}')

    def verify():
        return subprocess.run(['sh', '-ec', script + '\nverify "$1"', 'fixture', str(tmp_path)],
                              capture_output=True).returncode
    assert verify() == 0
    (tmp_path / 'position.conf').write_bytes(b'operator data')
    assert verify() == 0
    (tmp_path / 'host/other').mkdir()
    assert verify() != 0
    (tmp_path / 'host/other').rmdir()
    (tmp_path / 'host/example.py').write_bytes(b'drift')
    assert verify() != 0
