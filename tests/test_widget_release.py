"""Exercise the receipt shell in an isolated, synthetic deployment directory."""
from dataclasses import replace
from hashlib import sha256
import json
import subprocess

import pytest

from ascent_core.picker_unload import PICKER_MAX_FILES, PICKER_RELEASE
from ascent_core.tracker_bench import RECEIVER_BUNDLES, UNIFIED_WIDGET_SPECS, receiver_lifecycle


ROOT = '/usrdata/ascent/widgets/picker'


@pytest.fixture
def device(tmp_path):
    folder = tmp_path / ROOT[1:]
    folder.mkdir(parents=True)
    binary = folder / 'app'
    binary.write_bytes(b'component')
    release = replace(PICKER_RELEASE, files={'app': sha256(binary.read_bytes()).hexdigest()})

    def run(script, *, fails=False):
        script = script.replace('/usrdata/', str(tmp_path) + '/usrdata/')
        command = 'sync() { :; }\n' + script
        process = subprocess.run(['/bin/sh', '-c', command], capture_output=True, text=True, timeout=5)
        assert bool(process.returncode) == fails, process.stderr
        return process.stdout.strip()

    return release, run, binary, tmp_path / 'usrdata/ascent/.picker-release-v1'


def test_receipt_atomic_replacement_and_removal(device):
    release, run, binary, receipt = device
    assert run(release.probe()) == 'release absent'
    assert run(release.commit(ROOT)) == 'RELEASE_COMMITTED'
    assert receipt.read_text() == release.document
    assert run(release.probe()) == 'release ' + release.digest
    assert run(release.verify(ROOT)) == 'RELEASE_VERIFIED'
    replacement = replace(release, version='1.2.10')
    run(replacement.commit(ROOT), fails=True)
    run(replacement.commit(ROOT, release.digest).replace('mv -f', 'exit 9\nmv -f'), fails=True)
    assert receipt.read_text() == release.document
    assert run(replacement.commit(ROOT, release.digest)) == 'RELEASE_COMMITTED'
    run(release.verify(ROOT), fails=True)
    run(replacement.remove(ROOT), fails=True)
    binary.unlink()
    run(release.remove(ROOT), fails=True)
    assert receipt.read_text() == replacement.document
    assert run(replacement.remove(ROOT)) == 'RELEASE_REMOVED'
    assert run(replacement.remove(ROOT)) == 'RELEASE_REMOVED'
    assert not receipt.exists()


def test_refuses_replaced_binary_or_receipt_and_preserves_unowned_data(device):
    release, run, binary, receipt = device
    binary.write_bytes(b'different')
    run(release.commit(ROOT), fails=True)
    assert not receipt.exists()
    binary.write_bytes(b'component')
    run(release.commit(ROOT))
    binary.write_bytes(b'different')
    run(release.verify(ROOT), fails=True)
    receipt.write_text('unknown')
    binary.unlink()
    run(release.remove(ROOT), fails=True)
    assert receipt.read_text() == 'unknown'
    binary.symlink_to(receipt)
    run(release.remove(ROOT), fails=True)
    binary.unlink()
    receipt.unlink()
    receipt.symlink_to(binary)
    run(release.probe(), fails=True)
    run(release.remove(ROOT), fails=True)


@pytest.mark.parametrize('entry', ['../bad', 'bad file', '/tmp/app', 'shell$x', 'a/b;exit', 'a//b'])
def test_release_files_require_safe_relative_paths(entry):
    with pytest.raises(ValueError):
        replace(PICKER_RELEASE, files={entry: 'a' * 64})


def test_picker_release_matches_both_parts_of_imported_package():
    widget, version, review, _, bundle = UNIFIED_WIDGET_SPECS['ascent-picker-1.2.9.zip']
    assert (widget, version, review.digest) == ('picker', PICKER_RELEASE.version, PICKER_RELEASE.provider_sha256)
    assert RECEIVER_BUNDLES[bundle][:3] == (widget, PICKER_RELEASE.component_version, PICKER_RELEASE.bundle_sha256)
    assert json.loads(PICKER_RELEASE.document)['files'] == PICKER_MAX_FILES


def test_picker_upgrade_and_recovery_require_fresh_receiver_state():
    report = {'receiver': {'device_name': 'Ascent VRX Max WF', 'device_id': 'fixture'},
              'receiver_session': {'receiver_id': 'fixture', 'boot_id': 'boot'},
              'picker_inventory': {'state': 'Loaded', 'version': '1.2.1', 'load_available': True,
                                   'libraries_mapped': False}}
    def status():
        return receiver_lifecycle(report, [])['widgets']['picker']
    assert status()['receiver_payload_version'] == '1.2.1'
    assert status()['importable_upgrades'] == ['1.2.20', '1.2.19', '1.2.18', '1.2.17', '1.2.15', '1.2.14', '1.2.13', '1.2.12', '1.2.11', '1.2.10', '1.2.9']
    report['picker_inventory']['load_available'] = False
    assert not status()['operations']['update']['available']
    assert status()['importable_upgrades'] == ['1.2.20', '1.2.19', '1.2.18', '1.2.17', '1.2.15', '1.2.14', '1.2.13', '1.2.12', '1.2.11', '1.2.10', '1.2.9']
    report['picker_inventory']['load_available'] = True
    assert status()['operations']['update']['offers'] == [
        {'release_id': 'picker-max-1.2.9', 'receiver_payload_version': '1.2.9'}]
    report['picker_inventory'].update(version='1.2.9', component_version='1.2.1')
    assert status()['receiver_payload_version'] == '1.2.9'
    assert status()['receiver_component_version'] == '1.2.1'
    assert not status()['operations']['update']['available']
    assert status()['operations']['unload']['available']
    assert status()['importable_upgrades'] == ['1.2.20', '1.2.19', '1.2.18', '1.2.17', '1.2.15', '1.2.14', '1.2.13', '1.2.12', '1.2.11', '1.2.10']
    # Only an imported and verified upgrade can become actionable. Keep
    # rollback available while the older release is still in the library.
    report['picker_inventory']['available_versions'] = ['1.2.9', '1.2.10']
    assert status()['operations']['update']['offers'] == [
        {'release_id': 'picker-max-1.2.10', 'receiver_payload_version': '1.2.10'}]
    report['picker_inventory']['version'] = '1.2.10'
    assert status()['operations']['rollback']['offers'] == [
        {'release_id': 'picker-max-1.2.9', 'receiver_payload_version': '1.2.9'}]
    assert not status()['operations']['update']['available']
    report['picker_inventory'] = {'state': 'Interrupted', 'load_available': True}
    assert status()['operations']['recover']['available']
    assert not status()['operations']['load']['available']
    report['receiver_session'] = {}
    assert not any(entry['available'] for entry in status()['operations'].values())
    assert status()['receiver_payload_version'] is None
