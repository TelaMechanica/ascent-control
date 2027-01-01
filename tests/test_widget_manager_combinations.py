"""Verify the manager response for every combination of four receiver inventories."""
from itertools import product
from types import SimpleNamespace
from unittest.mock import Mock
import pytest

import runtime.dev_harness as dh
from ascent_core import tracker_bench, tracker_station, mapster_inventory, mapster_status, picker_unload

BOOT = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
UNIT = 'unit-1'
RECEIVER = {'device_name': 'ascent_vrx_max_wf', 'firmware': 'Ascent_VRX_Max_19_2_17',
            'hardware': 'Ascent-VRX-Max-V2.2-10.0', 'serial_number': 'fixture', 'device_id': UNIT}
CUR, LEG = picker_unload.PICKER_RELEASE.version, picker_unload.PICKER_RELEASE.component_version


def _service(n, p, t, m, *, session2=None):
    binding = SimpleNamespace(selection_epoch=1)
    s1 = (binding, {'boot_id': BOOT, 'receiver_id': UNIT})
    s2 = session2 if session2 is not None else s1
    svc = Mock()
    svc.vision_widget_operation.return_value = {
        'profile': 'vrx.max.wf', 'state': 'unknown', 'reason': 'vision_host_unavailable'}
    svc.widget_manager_session.side_effect = [s1, s2]
    svc.netrunner_widget_status.return_value = {
        'receiver': dict(RECEIVER),
        'installed_version': '2.10.12' if n else None,
        'files_present': bool(n),
        'available_releases': [{
            'id': 'netrunner-max-2.10.2' if n else 'netrunner-max-2.10.2@2.10.12',
            'version': '2.10.12', 'action': 'unload' if n else 'install'}],
    }
    svc.picker_max_inventory.return_value = (
        {'state': 'Loaded', 'version': CUR, 'libraries_mapped': False, 'component_version': LEG}
        if p else {'state': 'Absent', 'version': None})
    svc.picker_max_visibility.return_value = {'visible': True}
    svc.tracker_inventory.return_value = (
        {'state': 'running', 'legacy': True, 'startup': True, 'station_action': 'unload'}
        if t else {'state': 'absent', 'legacy': False, 'startup': False, 'station_action': 'install'})
    svc.tracker_boot_inventory.return_value = None
    svc.panel_updater_inventory.return_value = None
    svc.mapster_max_operation.return_value = (
        {'ok': True, 'stock': False, 'files_present': True, 'installed_version': '1.2.3',
         'runtime_verified': True, 'unload_available': True, 'load_available': False}
        if m else
        {'ok': True, 'stock': False, 'files_present': False, 'installed_version': None,
         'load_available': True, 'unload_available': False})
    return svc, binding


def run_assembly(monkeypatch, tmp_path, n, p, t, m, *, session2=None, mapster_version="1.2.3", include_panel=True):
    svc, _ = _service(n, p, t, m, session2=session2)
    monkeypatch.setattr(dh, '_receiver_service', lambda: svc)
    monkeypatch.setattr(dh, 'APP_EDITION', dh.EDITION_ACPLUS)
    monkeypatch.setattr(picker_unload, 'picker_max_load_available', lambda lib, version=CUR: version == CUR)
    monkeypatch.setattr(mapster_inventory, 'supported_versions', lambda target: ['1.2.3'])
    monkeypatch.setattr(mapster_status, 'mapster_max_release', lambda lib: mapster_version)
    # Control tracker representation directly; the recheck itself is covered elsewhere.
    monkeypatch.setattr(tracker_station, 'observation',
                        lambda service, rt, boot, inv, lib, cfg: inv)
    monkeypatch.setattr(tracker_bench, 'discover', lambda roots, pins: [])
    monkeypatch.setattr(dh.local_settings, 'widget_library_root', lambda: tmp_path)
    monkeypatch.setattr(dh.local_settings, 'config_root', lambda: tmp_path)
    svc.tracker_boot_inventory.return_value = {'installed': t}
    svc.panel_updater_inventory.return_value = {'state': 'tracker'}
    svc.tracker_pairing_inventory.return_value = {'state': 'fixture'}
    svc.panel_recovery_inventory.return_value = {'stock': 'fixture'}
    result = dh.netrunner_widget_status(include_panel=include_panel)
    assert svc.widget_manager_session.call_count == 2
    svc.tracker_boot_inventory.assert_called_once()
    assert svc.panel_updater_inventory.call_count == int(include_panel)
    assert svc.tracker_pairing_inventory.call_count == int(include_panel and t)
    assert svc.panel_recovery_inventory.call_count == int(include_panel)
    return result


COMBOS = list(product((False, True), repeat=4))  # 16 distinct (n,p,t,m)


@pytest.mark.parametrize('n,p,t,m', COMBOS)
def test_assembly_projects_each_widget_state(monkeypatch, tmp_path, n, p, t, m):
    r = run_assembly(monkeypatch, tmp_path, n, p, t, m)
    assert r['ok'] is True
    w = r['lifecycle']['widgets']
    for name, loaded, version in (
        ('netrunner', n, '2.10.12'), ('picker', p, CUR),
        ('tracker', t, 'Legacy'), ('mapster', m, '1.2.3'),
    ):
        row = w[name]
        state = 'present' if name == 'netrunner' else 'running'
        assert row['receiver_state'] == (state if loaded else 'absent')
        assert row['receiver_payload_version'] == (version if loaded and name != 'tracker' else None)
        for action, available in [('unload', loaded), ('load', not loaded)]:
            operation = row['operations'][action]
            assert operation['available'] is available
            assert [o['receiver_payload_version'] for o in operation['offers']] == ([version] if available else [])


@pytest.mark.parametrize('target', ('netrunner', 'picker', 'tracker', 'mapster'))
@pytest.mark.parametrize('own', (False, True))
def test_projection_independent_of_other_three(monkeypatch, tmp_path, target, own):
    idx = {'netrunner': 0, 'picker': 1, 'tracker': 2, 'mapster': 3}[target]
    seen = set()
    for others in product((False, True), repeat=3):   # the other three widgets
        combo = list(others)
        combo.insert(idx, own)
        r = run_assembly(monkeypatch, tmp_path, *combo)
        seen.add(repr(r['lifecycle']['widgets'][target]))
    assert len(seen) == 1, f"{target} changed with others: {seen}"



def test_assembly_rejects_report_on_reboot(monkeypatch, tmp_path):
    binding = SimpleNamespace(selection_epoch=1)
    changed = (binding, {'boot_id': 'ffffffff-0000-0000-0000-000000000000', 'receiver_id': UNIT})
    r = run_assembly(monkeypatch, tmp_path, True, True, True, True, session2=changed)
    assert r['ok'] is False and r['error'] == 'WIDGET_BOOT_CHANGED'


def test_assembly_rejects_report_on_receiver_change(monkeypatch, tmp_path):
    other = (SimpleNamespace(selection_epoch=2), {'boot_id': BOOT, 'receiver_id': 'OTHER-UNIT'})
    r = run_assembly(monkeypatch, tmp_path, True, True, True, True, session2=other)
    assert r['ok'] is False and r['error'] == 'RECEIVER_BINDING_CHANGED'


def test_reselection_invalidates_same_receiver_report(monkeypatch, tmp_path):
    later = (SimpleNamespace(selection_epoch=3), {'boot_id': BOOT, 'receiver_id': UNIT})
    report = run_assembly(monkeypatch, tmp_path, True, True, True, True, session2=later)
    assert report['ok'] is False and report['error'] == 'RECEIVER_BINDING_CHANGED'
    assert 'lifecycle' not in report


@pytest.mark.parametrize('n,p,t,m', COMBOS)
def test_mapster_upgrade_offers_match_live_receiver(monkeypatch, tmp_path, n, p, t, m):
    r = run_assembly(monkeypatch, tmp_path, n, p, t, m, mapster_version='1.2.4')
    assert r['ok']
    row = r['lifecycle']['widgets']['mapster']
    assert row['receiver_payload_version'] == ('1.2.3' if m else None)
    for operation, version in [('load', None if m else '1.2.4'), ('update', '1.2.4' if m else None),
                               ('unload', '1.2.3' if m else None)]:
        expected = [] if not version else [{'release_id': 'mapster-max-' + version, 'receiver_payload_version': version}]
        assert row['operations'][operation]['offers'] == expected


@pytest.mark.parametrize('combo', COMBOS)
def test_table_keeps_sidebar_and_offers_without_panel_probes(monkeypatch, tmp_path, combo):
    detail = run_assembly(monkeypatch, tmp_path, *combo)
    status = run_assembly(monkeypatch, tmp_path, *combo, include_panel=False)
    panel = {'panel_selection_epoch', 'tracker_pairing', 'panel_updater', 'panel_recovery'}
    assert detail['ok'] and detail['panel_selection_epoch'] == 1
    assert status == {key: value for key, value in detail.items() if key not in panel}
    assert status['tracker_boot'] == {'installed': combo[2]}


@pytest.mark.parametrize('detail', [False, True])
def test_repair_available_in_manager_status_and_detail(monkeypatch, tmp_path, detail):
    from ascent_core import max_recovery
    # Widget Manager fetches /status. The panel overview uses the detail route.
    state = max_recovery.summary('ready', True)
    monkeypatch.setattr(max_recovery, 'status', lambda *args: state)
    report = run_assembly(monkeypatch, tmp_path, False, False, False, False, include_panel=detail)
    assert report['ok'] and report['max_repair'] == state
    for name in ('mapster', 'picker'):
        assert not report['lifecycle']['widgets'][name]['operations']['load']['available']
