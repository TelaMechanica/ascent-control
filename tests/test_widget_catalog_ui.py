"""Actual first-party catalog DOM/controller contracts; no browser/device claims."""
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def test_text_only_catalog_actions_truth_navigation_and_late_responses():
    result = subprocess.run(['node', 'tests/widget_catalog_render.cjs'], cwd=ROOT,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


def test_mapster_catalog_actions_roundtrip_through_browser_and_host(monkeypatch):
    """Feed real host offers into the controller and dispatch the exact emitted requests."""
    import json
    from types import SimpleNamespace
    from unittest.mock import Mock
    from runtime import dev_harness as host
    from ascent_core import tracker_bench
    from ascent_core.mapster_lifecycle import SETTINGS_VERSION, VERSION

    target = dict(device_id='fixture-id', serial_number='fixture', device_name='Ascent_VRX_Max_WF',
                  firmware='Ascent_VRX_Max_19_2_17', hardware='Ascent-VRX-Max-V2.2-10.0')
    session = dict(receiver_id=target['device_id'], boot_id='12345678-1234-1234-1234-123456789abc')
    release = 'mapster-max-' + SETTINGS_VERSION

    def report(version):
        present = version is not None
        inventory = dict(ok=True, stock=False, installed_version=version, lifecycle_release=release,
                         files_present=present, runtime_verified=present,
                         unload_available=present, load_available=not present)
        value = dict(ok=True, receiver=target, receiver_session=session, selection_epoch=1,
                     mapster_inventory=inventory, picker_inventory={'state': 'Absent'})
        value['lifecycle'] = tracker_bench.receiver_lifecycle(value, [
            dict(id='mapster', kind='unified', version=SETTINGS_VERSION)])
        return value

    result = subprocess.run(
        ['node', 'tests/widget_catalog_render.cjs', '--mapster-host'],
        input=json.dumps([report(VERSION), report(SETTINGS_VERSION), report(None), report(SETTINGS_VERSION)]),
        cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    actions = json.loads(result.stdout)
    assert [item['action'] for item in actions] == ['update', 'unload', 'install']
    service = Mock()
    binding = SimpleNamespace(selection_epoch=1)
    service.widget_manager_session.return_value = binding, session
    monkeypatch.setattr(host, '_receiver_service', lambda: service)
    monkeypatch.setattr(host.local_settings, 'widget_library_root', lambda: ROOT)
    for body in actions:
        assert body['release_id'] == release
        assert body['expected_target'] == target and body['expected_boot_id'] == session['boot_id']
        assert host.netrunner_widget_action(body)['ok'] is True
        service.mapster_max_operation.assert_called_once_with(
            reviewed_target=(binding, target), boot_id=session['boot_id'], library=ROOT,
            action=body['action'], release_id=release)
        service.mapster_max_operation.reset_mock()


def test_pending_mapster_import_requires_a_fresh_matching_host_offer():
    import json
    from ascent_core import tracker_bench

    target = dict(device_id='fixture-id', serial_number='fixture', device_name='Ascent_VRX_Max_WF',
                  firmware='Ascent_VRX_Max_19_2_17', hardware='Ascent-VRX-Max-V2.2-10.0')
    session = dict(receiver_id=target['device_id'], boot_id='12345678-1234-1234-1234-123456789abc')
    package = dict(id='mapster', name='ascent-mapster-1.2.10.zip', source='downloads',
                   kind='unified', version='1.2.10', sha256='a' * 64)

    def report(installed, provider, *, epoch=1, running=True):
        inventory = dict(ok=True, installed_version=installed, files_present=True,
                         runtime_verified=running, lifecycle_release='mapster-max-' + provider)
        value = dict(ok=True, receiver=target, receiver_session=session, selection_epoch=epoch,
                     mapster_inventory=inventory, picker_inventory={'state': 'Absent'})
        value['lifecycle'] = tracker_bench.receiver_lifecycle(value, [
            dict(id='mapster', kind='unified', source='library', version=provider)])
        return value

    before = report('1.2.4', '1.2.4')
    row = before['lifecycle']['widgets']['mapster']
    assert not row['operations']['update']['available']
    assert row['importable_upgrades'] == ['1.2.10', '1.2.9', '1.2.8', '1.2.6', '1.2.5']
    done = report('1.2.10', '1.2.10')
    for snapshot in (done, report('1.2.4', '1.2.4', running=False)):
        assert not snapshot['lifecycle']['widgets']['mapster'].get('importable_upgrades')
    inputs = dict(pkg=package, before=before, done=done, ready=report('1.2.4', '1.2.10'),
                  changed=report('1.2.4', '1.2.10', epoch=3))
    result = subprocess.run(['node', 'tests/widget_catalog_render.cjs', '--mapster-import'],
                            input=json.dumps(inputs), cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout == 'verified'
