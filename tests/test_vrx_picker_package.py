"""Supply ASCENT_PICKER_PACKAGE_DIR containing the unified release on Linux.

This runs the actual admission, provisioning, receipt and lifecycle scripts on
a temporary receiver filesystem. The radio, display and ARM supervisor are
not exercised. Receiver-specific firmware and paths are fixture substitutions.
"""
from contextlib import nullcontext
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
from tarfile import TarFile
from types import SimpleNamespace

import pytest

from ascent_core import mapster_shared, picker_unload as picker, receiver_ssh, tracker_bench
from ascent_core.service_access import AccessDenied

pytestmark = pytest.mark.skipif(
    sys.platform != 'linux' or not os.environ.get('ASCENT_PICKER_PACKAGE_DIR'),
    reason='Requires Linux and the unified Picker archive in ASCENT_PICKER_PACKAGE_DIR',
)

BOOT = '12345678-1234-1234-1234-123456789abc'
GUI = b'#!/bin/sh\necho GUI\n'
GROUND = (b'#!/bin/sh\nnice -n -2 ./ar_ldy_gnd --board_type $board_type --board_ver $board_ver '
          b'--rf_board $RF_BOARD &\n')
FIRMWARE = {
    '19.2.14': ('1abc70673b05110c79833d85e9e066193f4c10f962c18e26805f1fe88699ae19',
                '4da6a97374139187246fd7b0869720ccafb5c8cf531951d72a5c1c03b5022b06'),
    '19.2.17': ('28d82894a1e11f3ae59b69b1ee6d53e975bce725e0283c25e55269c620a7b99d',
                'b05695c528c7e582eeb51324c63b01c6ff2767c377cc66bf78dad0353b92d935'),
}


@pytest.mark.parametrize('firmware', FIRMWARE)
def test_ascent_vrx_picker_verified_package(tmp_path, firmware, monkeypatch):
    # The stock Ascent VRX mv rejects GNU no-target-directory.
    mv = tmp_path / 'mv'
    mv.write_text('#!/bin/sh\nif [ "$1" = -T ]; then exit 1; fi\nexec /bin/mv "$@"\n')
    mv.chmod(0o755)
    monkeypatch.setenv('PATH', str(tmp_path) + os.pathsep + os.environ['PATH'])
    downloads = Path(os.environ['ASCENT_PICKER_PACKAGE_DIR'])
    library = tmp_path / 'widgets'
    assert tracker_bench.import_candidate(
        {'downloads': downloads}, library, 'downloads', picker.CLASSIC_PACKAGE, {})
    startup = picker.read_classic_picker_startup(library)
    kit = picker.read_classic_picker_kit(library)
    # The same package must retain the existing Max worker, even when both
    # profiles' payloads are present in the library.
    assert picker.picker_max_load_available(library, picker.CLASSIC_VERSION)

    fpv = tmp_path / 'usrdata/fpv'
    fpv.mkdir(parents=True)
    for name, data in [('ar_ldy_gnd', firmware.encode()), ('gui_run.sh', GUI), ('fpv_gnd_run.sh', GROUND)]:
        (fpv / name).write_bytes(data)
        (fpv / name).chmod(0o755)
    boot = tmp_path / 'boot'
    boot.write_text(BOOT)
    ui = tmp_path / 'ui'
    ui.write_bytes(b'wrong-image')
    observer = mapster_shared._ATTACH.split("<<'OBSERVER'\n")[1].split('\nOBSERVER')[0]
    attached = GROUND.replace(GROUND.splitlines()[1], observer.encode())
    ground_pin, ui_pin = FIRMWARE[firmware]
    pins = {
        'd6cba209b085430e7af8493ba19cbd09b6d15c23ae8169acde4a68afaf549de5': GUI,
        '4702a8049dfe33956610913d96b6f55386216333a419a991c58ceae3a2c818d7': GROUND,
        'f64dc6ba29f4118b2ff42ebe907ec0c71544a9890d9e5234df640442d235b93f': attached,
        ground_pin: firmware.encode(),
        ui_pin: ('ui-' + firmware).encode(),
    }

    def translate(text):
        # Preserve the embedded launcher as data. Never run the receiver's
        # executables or modify the content of the transferred native files.
        for pin, payload in pins.items():
            text = text.replace(pin, sha256(payload).hexdigest())
        return (text.replace(observer, '@@OBSERVER@@')
                .replace('/usrdata', str(tmp_path / 'usrdata'))
                .replace('/tmp/ascent-', str(tmp_path / 'ascent-'))
                .replace('/tmp/fpvdata/bin/GlassesUI', str(ui))
                .replace('/proc/sys/kernel/random/boot_id', str(boot))
                .replace('/bin/sh "$root/native-start.sh" start', ': simulated-supervisor')
                .replace('sync\n', ':\n')
                .replace('@@OBSERVER@@', observer))

    def run(command, payload):
        return subprocess.run(['sh', '-c', translate(command)], input=payload, capture_output=True, timeout=15)

    def capture(args, env, *, source, timeout):
        # An oversized classic command (e.g. Load) is framed through stdin with the
        # shared _WidgetUpload launcher: the payload is script+tar and args[-1] is
        # the splitter launcher. Emulate the launcher here -- split the payload at
        # its boundary and run the embedded script with the tar on stdin -- rather
        # than passing the whole script on argv, which the receiver would truncate.
        if isinstance(source, receiver_ssh._WidgetUpload):
            command = source.payload[:source.boundary].decode()
            tar_source = BytesIO(source.payload[source.boundary:])
        else:
            command = args[-1]
            tar_source = source
        stream = BytesIO()
        with TarFile(fileobj=tar_source) as archive, TarFile(fileobj=stream, mode='w') as tar:
            for info in archive:
                data = archive.extractfile(info).read()
                if info.name in ('stage-classic-startup.sh', 'change-classic-startup.sh', 'classic-picker-lifecycle.sh'):
                    data = translate(data.decode()).encode()
                info.size = len(data)
                tar.addfile(info, BytesIO(data))
        # The reviewed stream must handle a lost SSH exit after a valid footer.
        return 255, run(command, stream.getvalue()).stdout

    def reviewed(enrollment, script, timeout, *, source_data=None):
        result = run(script, translate(source_data.decode()).encode() if source_data else None)
        return {'rc': result.returncode, 'stdout': result.stdout.decode()}

    ssh = receiver_ssh.ReadinessSsh(channel=None, capture=capture)
    ssh._authenticated_args = lambda *a, **kw: nullcontext((['fixture'], {}))
    ssh._run_reviewed_widget_command = reviewed
    lease = SimpleNamespace(target=None, host_public_key=None, credential=None, check=lambda: None)

    def step(action, expected, rc=0):
        result = ssh._classic_picker_step(lease, kit, action, BOOT)
        assert (result['rc'], result['stdout'].strip()) == (rc, expected)

    step('status', 'PICKER_CLASSIC_STOCK_ABSENT')
    receipt = ssh._provision_classic_widget_host(lease, startup, BOOT)
    assert receipt == {'rc': 0, 'stdout': 'CLASSIC_WIDGET_HOST_READY\n'}
    parent = tmp_path / 'usrdata/ascent'
    root = parent / 'native-widgets-v1'
    neighbour = root / 'ascent_map_engine'
    config = parent / 'widget_state/picker.conf'
    neighbour.write_text('preserved')
    config.write_text('preserved')
    from zipfile import ZipFile
    # The shipped upgrade is the 1.2.11 -> 1.2.12 display transition. Its
    # predecessor kit (the exact 1.2.11 startup) is the rollback target and the
    # base the interrupted prefixes are built from.
    with ZipFile(downloads / picker.CLASSIC_PACKAGE) as previous:
        old = previous.read('classic-widget-startup-1.2.11.zip')
    # Exercise each exact interrupted prefix through the real status and transfer
    # code, never through an unverified write to the installed tree. The transfer
    # writes the four changed files in a fixed order, so every prefix is a
    # genuine crash point the worker must still complete.
    changes = ('libascent_native_qt_overlay.so', 'ui-launch.sh', 'manifest.json', 'payload.sha256')
    for prefix in (1, 2, 3):
        with ZipFile(BytesIO(old)) as earlier, ZipFile(BytesIO(startup[0])) as current:
            for name in earlier.namelist():
                (root/name).write_bytes((current if name in changes[:prefix] else earlier).read(name))
        step('status', 'STARTUP_INTERRUPTED')
        assert run(mapster_shared.interrupted_command(BOOT), None).stdout == b'STARTUP_INTERRUPTED\n'
        receipt = ssh._provision_classic_widget_host(lease, startup, BOOT, transition='upgrade')
        assert receipt == dict(rc=0, stdout='CLASSIC_WIDGET_STARTUP_VERIFIED\n')
        assert run(mapster_shared.interrupted_command(BOOT), None).returncode != 0
    for direction, candidate in [('rollback', old), ('upgrade', startup[0]), ('upgrade', startup[0])]:
        receipt = ssh._provision_classic_widget_host(lease, (candidate, startup[1]), BOOT, transition=direction)
        assert receipt == dict(rc=0, stdout='CLASSIC_WIDGET_STARTUP_VERIFIED\n')
        with ZipFile(BytesIO(candidate)) as expected:
            for key in expected.namelist():
                assert (root/key).read_bytes() == expected.read(key)
    osd = picker.read_classic_picker_transitions(library)['osd']
    for prefix in (1, 2, 0):
        with ZipFile(BytesIO(startup[0])) as earlier, ZipFile(BytesIO(osd[0])) as current:
            for name in earlier.namelist():
                replaced = ('native-start.sh', 'manifest.json')[:prefix]
                (root/name).write_bytes((current if name in replaced else earlier).read(name))
        if prefix:
            step('status', 'STARTUP_INTERRUPTED')
        receipt = ssh._provision_classic_widget_host(lease, osd, BOOT, transition='upgrade')
        assert receipt == dict(rc=0, stdout='CLASSIC_WIDGET_STARTUP_VERIFIED\n')
        with ZipFile(BytesIO(osd[0])) as expected:
            for key in expected.namelist():
                assert (root/key).read_bytes() == expected.read(key)
    step('status', 'PICKER_CLASSIC_ABSENT')
    with pytest.raises(AccessDenied, match='WIDGET_HOST_SETUP_UNCONFIRMED'):
        step('load', 'unexpected')
    assert (fpv / 'fpv_gnd_run.sh').read_bytes() == GROUND
    assert not (parent / 'widget_state/picker.enabled').exists()
    ui.write_bytes(pins[ui_pin])

    for _ in range(2):
        step('load', 'PICKER_CLASSIC_LOAD_STAGED')
        step('status', 'PICKER_CLASSIC_PAIRED')
        boot.write_text('stale')
        step('unload', '', 70)
        boot.write_text(BOOT)
        step('status', 'PICKER_CLASSIC_PAIRED')
        step('unload', 'PICKER_CLASSIC_UNLOADED')
        step('status', 'PICKER_CLASSIC_ABSENT')
        assert (fpv / 'fpv_gnd_run.sh').read_bytes() == attached
        assert (root / 'gui_run.original.sh').read_bytes() == GUI
        assert (root / 'fpv_gnd_run.original.sh').read_bytes() == GROUND
        assert neighbour.read_text() == config.read_text() == 'preserved'
        assert not (parent / '.picker-release-v1').exists()

    for previous, marker in [('1.2.10', 'PICKER_CLASSIC_PRIOR'),
                             ('1.2.11', 'PICKER_CLASSIC_CONNECTED'),
                             ('1.2.12', 'PICKER_CLASSIC_PREDECESSOR'),
                             ('1.2.13', 'PICKER_CLASSIC_DISPLAY'),
                             ('1.2.14', 'PICKER_CLASSIC_RACK'),
                             ('1.2.15', 'PICKER_CLASSIC_SPARSE'),
                             ('1.2.17', 'PICKER_CLASSIC_VISIBILITY'),
                             ('1.2.18', 'PICKER_CLASSIC_PROGRESS')]:
        for action in ('load', 'unload'):
            step('load', 'PICKER_CLASSIC_LOAD_STAGED')
            with ZipFile(library / picker.CLASSIC_PICKER_KIT) as prior:
                for name in picker.PRIOR_FILES:
                    (root/name).write_bytes(prior.read(name))
            (parent / '.picker-release-v1').write_text(picker.classic_pair(previous).document)
            step('status', marker)
            if action == 'load':
                step('load', 'PICKER_CLASSIC_LOAD_STAGED')
                step('status', 'PICKER_CLASSIC_PAIRED')
            step('unload', 'PICKER_CLASSIC_UNLOADED')
            step('status', 'PICKER_CLASSIC_ABSENT')
            assert neighbour.read_text() == config.read_text() == 'preserved'

    (library / picker.CLASSIC_PICKER_KIT).write_bytes(b'changed')
    with pytest.raises(AccessDenied, match='PICKER_PAYLOAD_UNVERIFIED'):
        picker.read_classic_picker_kit(library)


def test_prior_picker_kit_observes_only_and_never_masks_broken_current_import(tmp_path, monkeypatch):
    from ascent_core.service_receiver import ReceiverService
    downloads = Path(os.environ['ASCENT_PICKER_PACKAGE_DIR'])
    prior = 'ascent-picker-1.2.10.zip'
    if not (downloads / prior).is_file():
        pytest.skip('Requires the prior verified Picker package')
    lib = tmp_path / 'widgets'
    assert tracker_bench.import_candidate({'downloads': downloads}, lib, 'downloads', prior, {})
    service = ReceiverService(selector=None, credentials=None, enrollments=None, transport=None, enabled=lambda: True)
    calls = []
    def status(target, boot, kit, action):
        expected = (picker.OSD_ARCHIVES[picker.OSD_KIT] if (lib / picker.CLASSIC_PACKAGE).exists()
                    else picker.LEGACY_ARCHIVES['ascent-picker-classic-lifecycle-1.2.10.zip'])
        assert sha256(kit).hexdigest() == expected
        calls.append(action)
        return 'PICKER_CLASSIC_STOCK_ABSENT'

    monkeypatch.setattr(service, '_classic_picker_step', status)
    target = dict(device_id='unit', device_name='Ascent_VRX', firmware='19.2.17')
    def inventory():
        return service.picker_classic_inventory(reviewed_target=target, boot_id=BOOT, library=lib)
    inv = inventory()
    report = dict(receiver=target, receiver_session=dict(receiver_id='unit', boot_id=BOOT), picker_inventory=inv)
    row = tracker_bench.receiver_lifecycle(report, [])['widgets']['picker']
    assert row['receiver_state'] == 'absent'
    assert row['required_package_version'] == picker.CLASSIC_VERSION
    assert not any(op['offers'] for op in row['operations'].values())
    with pytest.raises(AccessDenied, match='PICKER_REVIEWED_PACKAGE_REQUIRED'):
        service.apply_picker_classic_action(reviewed_target=target, library=lib, boot_id=BOOT, action='install')
    assert calls == ['status']
    assert tracker_bench.import_candidate({'downloads': downloads}, lib, 'downloads', picker.CLASSIC_PACKAGE, {})
    assert inventory()['load_available'] is True
    (lib / picker.CLASSIC_PACKAGE).write_bytes(b'broken')
    with pytest.raises(AccessDenied, match='PICKER_PAYLOAD_UNVERIFIED'):
        inventory()
    assert calls == ['status', 'status']
