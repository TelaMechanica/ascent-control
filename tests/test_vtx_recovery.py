from zipfile import ZipFile
import hashlib
import pytest

from test_service_local_http import request, server, TOKEN, app
import vtx_recovery as recovery

DEVICE = {'PNPDeviceID': r'USB\VID_3361&PID_D001\SYNTHETIC', 'Service': 'libusb0', 'Status': 'OK'}


def test_inventory_rejects_prefix_driver_alias_and_multiple_devices():
    wrong_device = dict(DEVICE, PNPDeviceID=r'USB\VID_3361&PID_D0010\SYNTHETIC')
    wrong_driver = dict(DEVICE, Service='winusb', Name='libusb-win32')
    assert recovery.usbburn_inventory(lambda: [wrong_device])['state'] == 'NOT_DETECTED'
    assert recovery.usbburn_inventory(lambda: [wrong_driver])['state'] == 'DRIVER_REQUIRED'
    assert recovery.usbburn_inventory(lambda: [DEVICE, DEVICE])['state'] == 'MULTIPLE_DEVICES'
    assert recovery.usbburn_inventory(lambda: [DEVICE])['state'] == 'READY'


def test_exact_kit_and_changed_target_guard(tmp_path, monkeypatch):
    monkeypatch.setattr(recovery.platform, 'system', lambda: 'Windows')
    root = tmp_path / 'RecoveryKit'
    root.mkdir()
    archive = root / recovery.TOOL_ARCHIVE
    with ZipFile(archive, 'w') as bundle:
        for path in (recovery.TOOL_EXE_MEMBER, recovery.CHIP_PROFILE_MEMBER, recovery.BURN_PLUGIN_MEMBER):
            bundle.writestr(path, b'synthetic fixture')
    data = archive.read_bytes()
    monkeypatch.setattr(recovery, 'ARTIFACTS', (
        {'key': 'tool_platform', 'label': 'fixture', 'path': recovery.TOOL_ARCHIVE,
         'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()},
    ))
    monkeypatch.setattr(recovery, '_kit_root', lambda: root)
    assert recovery.page_document(lambda: [DEVICE])['ready_for_guided_recovery']
    other = dict(DEVICE, PNPDeviceID=r'USB\VID_3361&PID_D001\SECOND')
    observations = iter(([DEVICE], [other]))
    monkeypatch.setattr(recovery, '_run_powershell_inventory', lambda: next(observations))
    monkeypatch.setattr(recovery, '_launch_executable', lambda *_: pytest.fail('target changed'))
    with pytest.raises(recovery.RecoveryError, match='changed during preparation'):
        recovery.perform_action('launch_tool')
    assert not list((tmp_path / 'RecoveryRuns').iterdir())
    archive.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    assert not recovery.page_document(lambda: [DEVICE])['ready_for_guided_recovery']
    with pytest.raises(recovery.RecoveryError, match='Verify every'):
        recovery.perform_action('launch_tool')


@pytest.mark.parametrize('acplus', [False, True])
def test_routes_require_desktop_and_reject_caller_paths(server, monkeypatch, acplus):
    monkeypatch.setattr(app, 'SERVICE_MODE_AVAILABLE', acplus)
    monkeypatch.setattr(recovery, 'page_document', lambda: {'ok': True})
    for method,path in [('GET', '/api/vtx-recovery'), ('POST', '/api/vtx-recovery/action')]:
        assert request(server, method, path)[0] == 403
    assert request(server, 'GET', '/api/vtx-recovery', token=TOKEN) == (200, {'ok': True})
    assert request(server, 'POST', '/api/vtx-recovery/action', token=TOKEN,
                   body={'action': 'launch_tool', 'path': 'external.exe'})[0] == 400
    assert request(server, 'POST', '/api/vtx-recovery/action', token=TOKEN,
                   body={'action': 'write_nand'})[0] == 400
