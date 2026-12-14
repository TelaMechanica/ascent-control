from contextlib import nullcontext
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ascent_core import tracker_bench, tracker_station as station
from ascent_core.service_access import AccessDenied

BOOT = '12345678-1234-1234-1234-123456789abc'
LIVE = dict(state='running', startup=True, legacy=True)


@pytest.fixture
def session(tmp_path, monkeypatch):
    receiver = dict(device_name='Ascent_VRX_Max_WF', firmware='Ascent_VRX_Max_19_2_17',
                    hardware='Ascent-VRX-Max-V2.2-10.0', serial_number='fixture-only', device_id='local')
    target = SimpleNamespace(binding=7)
    reviewed = (7, receiver)
    service = Mock()
    service._selector.capture.return_value = target
    service._widget_target_document.return_value = receiver
    service.enrolled.return_value = nullcontext(Mock())
    service._read_widget_session.return_value = ({'rc': 0, 'stdout': 'TRACKER_READY\n'}, {'boot_id': BOOT})
    library = tmp_path/'Widgets'
    library.mkdir()
    name = tracker_bench.STATUS_DESKTOP_BUNDLE
    data = b'synthetic reviewed package'
    package = library/name
    monkeypatch.setitem(tracker_bench.BUNDLES, name, ('fixture', sha256(data).hexdigest()))
    monkeypatch.setattr(station.recovery, '_bundle', lambda raw: raw)
    calls = []

    def run(service, reviewed, boot, action, path, before_unload=None):
        if action == 'unload':
            stored = station.recovery._persist(path, b'station')
            before_unload(stored)
        calls.append(action)

    monkeypatch.setattr(station.recovery, 'run', run)

    def observe(inventory):
        return station.observation(service, reviewed, BOOT, inventory, library, tmp_path)

    def apply(action):
        return station.apply(service, reviewed, BOOT, action, library, tmp_path)

    def lifecycle(inventory):
        report = dict(receiver=receiver, receiver_session={'boot_id': BOOT, 'receiver_id': 'local'},
                      tracker_inventory=observe(inventory))
        return tracker_bench.receiver_lifecycle(report, [])['widgets']['tracker']

    return SimpleNamespace(**locals())


def test_requires_reviewed_import_and_fresh_exact_observation(session):
    s = session
    for contents in (None, b'unreviewed'):
        if contents:
            s.package.write_bytes(contents)
        assert s.observe(LIVE)['station_reason'] == 'tracker_package_required'
        with pytest.raises(AccessDenied):
            s.apply('unload')
    s.package.write_bytes(s.data)
    assert s.observe(dict(LIVE, startup=False)) == dict(LIVE, startup=False)
    assert s.observe(dict(LIVE, legacy=False)) == dict(LIVE, legacy=False)
    assert s.observe(dict(LIVE, state='unknown')) == dict(LIVE, state='unknown')
    assert s.lifecycle(LIVE)['operations']['unload']['available']
    s.service._read_widget_session.return_value = ({'rc': 1, 'stdout': ''}, {'boot_id': BOOT})
    assert 'station_action' not in s.observe(LIVE)
    with pytest.raises(AccessDenied):
        s.apply('unload')
    s.service._read_widget_session.return_value = ({'rc': 0, 'stdout': 'TRACKER_READY\n'}, {'boot_id': 'other'})
    assert 'station_action' not in s.observe(LIVE)
    assert not s.calls


def test_private_recovery_is_receiver_specific_and_does_not_require_reimport(session):
    s = session
    absent = {'state': 'absent'}
    assert s.observe(absent) == absent
    s.package.write_bytes(s.data)
    s.apply('unload')
    s.package.unlink()
    assert s.observe(absent) == dict(absent, station_action='install')
    assert s.lifecycle(absent)['operations']['load']['available']
    s.apply('install')
    assert s.calls == ['unload', 'restore']
    path = station._private(s.tmp_path, s.receiver)
    assert s.receiver['serial_number'] not in str(path)
    s.receiver['serial_number'] = 'another'
    assert s.observe(absent) == absent
    with pytest.raises(AccessDenied):
        s.apply('install')


def test_corrupt_backup_is_not_loadable_or_a_reason_to_unload(session):
    s = session
    s.package.write_bytes(s.data)
    folder = station._private(s.tmp_path, s.receiver, create=True)
    (folder/('tracker-' + '0'*64 + '.tgz')).write_bytes(b'corrupt')
    assert s.observe({'state': 'absent'}) == {'state': 'absent'}
    for action in ('install', 'unload'):
        with pytest.raises(AccessDenied):
            s.apply(action)
    assert not s.calls


def test_rejects_linked_storage_and_wrong_model(session):
    s = session
    s.package.write_bytes(s.data)
    try:
        (s.tmp_path/'Recovery').symlink_to(s.library, target_is_directory=True)
    except OSError:
        pytest.skip('directory symlink unsupported')
    with pytest.raises(AccessDenied):
        s.apply('unload')
    assert not (s.library/'Tracker').exists()
    s.receiver['device_name'] = 'Ascent_VRX_Max_HF'
    assert s.observe(LIVE) == LIVE
    assert not s.calls


@pytest.mark.parametrize('inventory', [
    dict(state='absent'), dict(LIVE, state='runtime_unavailable', startup=False), LIVE])
def test_resume_requires_current_receiver_exact_archive_and_fresh_inspection(session, inventory):
    s = session
    s.package.write_bytes(s.data)
    s.apply('unload')
    s.service._read_widget_session.return_value = ({'rc': 0, 'stdout': 'TRACKER_RESUME\n'}, {'boot_id': BOOT})
    row = s.lifecycle(inventory)
    assert row['receiver_state'] == 'interrupted'
    assert {k for k, v in row['operations'].items() if v['available']} == {'recover'}
    assert row['operations']['recover']['offers'][0]['release_id'] == station.RELEASE
    with pytest.raises(AccessDenied):
        s.apply('install')
    s.apply('recover')
    assert s.calls == ['unload', 'restore']
    s.service._read_widget_session.return_value = ({'rc': 0, 'stdout': 'TRACKER_READY\n'}, {'boot_id': BOOT})
    assert s.lifecycle(LIVE)['operations']['unload']['available']
    with pytest.raises(AccessDenied):
        s.apply('recover')
    s.service._read_widget_session.return_value = ({'rc': 0, 'stdout': 'TRACKER_RESUME\n'}, {'boot_id': 'other'})
    assert 'station_action' not in s.observe(inventory)
    with pytest.raises(AccessDenied):
        s.apply('recover')
    s.service._read_widget_session.return_value = ({'rc': 0, 'stdout': 'TRACKER_RESUME\n'}, {'boot_id': BOOT})
    s.receiver['serial_number'] = 'other'
    with pytest.raises(AccessDenied):
        s.apply('recover')
    assert 'station_action' not in s.observe(inventory)
    assert s.calls == ['unload', 'restore']


@pytest.mark.parametrize('second', ['ready', 'busy', 'reboot', 'selection'])
def test_post_unload_recheck_is_bounded_and_bound_to_the_original_session(session, monkeypatch, second):
    s = session
    s.package.write_bytes(s.data)
    s.apply('unload')
    probe = s.service._read_widget_session
    probe.reset_mock()
    busy = ({'rc': 1, 'stdout': ''}, {'boot_id': BOOT})
    ready = ({'rc': 0, 'stdout': 'TRACKER_READY\n'}, {'boot_id': 'different' if second == 'reboot' else BOOT})
    probe.side_effect = [busy, busy if second == 'busy' else ready]
    wait = Mock()
    if second == 'selection':
        wait.side_effect = lambda _: setattr(s.target, 'binding', 8)
    monkeypatch.setattr(station.time, 'sleep', wait)
    result = s.observe({'state': 'absent'})
    assert result.get('station_action') == ('install' if second == 'ready' else None)
    wait.assert_called_once()
    assert probe.call_count == (1 if second == 'selection' else 2)
    assert s.calls == ['unload']


def test_post_unload_never_retries_after_boot_change(session):
    s = session
    s.package.write_bytes(s.data)
    s.apply('unload')
    probe = s.service._read_widget_session
    probe.reset_mock()
    probe.return_value = ({'rc': 1}, {'boot_id': 'different'})
    assert 'station_action' not in s.observe({'state': 'absent'})
    assert probe.call_count == 1
    assert s.calls == ['unload']


@pytest.mark.parametrize('failure,pending', [
    (TimeoutError(), True), (station.subprocess.TimeoutExpired('probe', 30), True),
    (AccessDenied('RECEIVER_BINDING_CHANGED'), False), (PermissionError(), False)])
def test_absent_station_offers_only_fresh_read_after_transient_failure(session, failure, pending):
    s = session
    s.package.write_bytes(s.data)
    s.apply('unload')
    probe = s.service._read_widget_session
    probe.reset_mock()
    probe.side_effect = failure
    result = s.observe({'state': 'absent'})
    assert result.get('station_pending', False) is pending
    assert (result.get('station_reason') == 'access_denied') is not pending
    assert 'station_action' not in result
    assert probe.call_count == 1
    assert s.calls == ['unload']


@pytest.mark.parametrize('outcome', ['ready', 'busy', 'selection', 'reboot', 'resume', 'denied', 'slow'])
def test_install_rechecks_only_a_short_inconclusive_preflight(session, monkeypatch, outcome):
    s = session
    s.package.write_bytes(s.data)
    s.apply('unload')
    probe = s.service._read_widget_session
    probe.reset_mock()
    pending = ({'rc': 1, 'stdout': ''}, {'boot_id': BOOT})
    ready = ({'rc': 0, 'stdout': 'TRACKER_RESUME\n' if outcome == 'resume' else 'TRACKER_READY\n'},
             {'boot_id': 'new' if outcome == 'reboot' else BOOT})
    probe.side_effect = [PermissionError() if outcome == 'denied' else pending,
                         pending if outcome == 'busy' else ready]
    wait = Mock()
    if outcome == 'selection':
        wait.side_effect = lambda _: setattr(s.target, 'binding', object())
    monkeypatch.setattr(station, 'time', SimpleNamespace(sleep=wait, monotonic=Mock(side_effect=[0, 11 if outcome == 'slow' else 1])))
    if outcome == 'ready':
        s.apply('install')
        assert s.calls == ['unload', 'restore']
    else:
        with pytest.raises(AccessDenied):
            s.apply('install')
        assert s.calls == ['unload']
    assert probe.call_count == (1 if outcome in ('selection', 'denied', 'slow') else 2)
    assert wait.call_count == (0 if outcome in ('denied', 'slow') else 1)


def test_uncertain_tracker_restore_never_repeats_write(session, monkeypatch):
    s = session
    s.package.write_bytes(s.data)
    s.apply('unload')
    transfer = Mock(side_effect=TimeoutError())
    monkeypatch.setattr(station.recovery, 'run', transfer)
    with pytest.raises(AccessDenied):
        s.apply('install')
    transfer.assert_called_once()
