"""Synthetic device files validate the service pack without changing any receiver."""
from contextlib import nullcontext
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from ascent_core import service_dependencies as deps
from ascent_core.receiver_profiles import widget_dependency_plan
from ascent_core.service_receiver import ReceiverService
from tools.stage_public_inputs import stage_max_uart2
from tools.verify_public_build import expected_files


BOOT = '12345678-1234-1234-1234-123456789abc'
WF = 'Ascent_VRX_max_WF'
BOARD = 'Ascent-VRX-Max-V2.2-10.0'
VENDOR = b'#!/bin/sh\nnice -n -6 /ar8030soc/ar_ldy_gnd &\n'
MIRROR = b'fixture mirror'
TARGET = 'service/max-uart2-v1/libascent_uart_mirror_tap.so'


def test_only_observed_board_and_firmware_have_a_stock_preimage():
    plan = widget_dependency_plan(WF, BOARD, 'Ascent_VRX_Max_19_2_17')
    assert len(plan['vendor_init_sha256']) == 64
    assert 'vendor_init_sha256' not in widget_dependency_plan(WF, BOARD, '19.2.14')
    hf = widget_dependency_plan('Ascent_VRX_max_HF', 'Ascent-VRX-Max-V2.2-3.0', '19.2.17')
    assert 'vendor_init_sha256' not in hf
    board = 'Ascent-VRX-Max-V2.1-3.0'
    live = widget_dependency_plan('Ascent_VRX_max_HF', board, 'Ascent_VRX_Max_19_2_17')
    assert live['vendor_init_sha256'] == plan['vendor_init_sha256']
    assert 'vendor_init_sha256' not in widget_dependency_plan('Ascent_VRX_max_HF', board, '19.2.14')


def test_build_stages_only_the_exact_public_mirror(tmp_path):
    archive = tmp_path / 'package.zip'
    variant = BytesIO()
    with ZipFile(variant, 'w') as inner:
        inner.writestr('payload/' + deps._TAP, MIRROR)
        inner.writestr('payload/other', b'omit')
    with ZipFile(archive, 'w') as outer:
        outer.writestr('variants/max.zip', variant.getvalue())
    record = {'bytes': archive.stat().st_size, 'sha256': sha256(archive.read_bytes()).hexdigest(),
              'files': {TARGET: {'bytes': len(MIRROR), 'sha256': sha256(MIRROR).hexdigest()}}}
    output = tmp_path / 'output'
    stage_max_uart2(record, archive, tmp_path, output)
    assert [p for p in output.rglob('*') if p.is_file()] == [output / TARGET]
    assert (output / TARGET).read_bytes() == MIRROR
    (output / TARGET).write_bytes(b'wrong')
    with pytest.raises(ValueError, match='Existing UART mirror'):
        stage_max_uart2(record, archive, tmp_path, output)
    archive.write_bytes(b'corrupt')
    with pytest.raises(ValueError, match='pinned identity'):
        stage_max_uart2(record, archive, tmp_path, output)


def test_publish_pins_and_transport_only_admit_the_exact_mirror():
    root = Path(__file__).resolve().parents[1]
    records = json.loads((root / 'release/dependencies.json').read_text())
    expected = expected_files({'files': []}, records)
    assert expected['runtime/device_tools/' + TARGET] == {'bytes': 17720, 'sha256': deps._TAP_HASH}
    assert not deps.verified_mirror(bytes(17720))


@pytest.fixture
def fixture(tmp_path):
    parent = tmp_path / 'ascent'
    vendor = tmp_path / 'S99ar8030'
    vendor.write_bytes(VENDOR)
    vendor.chmod(0o755)
    boot = tmp_path / 'boot'
    boot.write_text(BOOT + '\n')
    def run(prefix='', data=MIRROR, *, inspect=False):
        command = deps.MAX_UART2 if inspect else deps.fresh_install(BOOT, sha256(VENDOR).hexdigest())
        for old, new in (('/usrdata/ascent', parent), ('/etc/init.d', tmp_path),
                         ('/tmp/fpvdata', tmp_path/'native'), ('/proc/sys/kernel/random/boot_id', boot)):
            command = command.replace(old, str(new))
        command = command.replace(deps._TAP_HASH, sha256(MIRROR).hexdigest())
        return subprocess.run(['sh', '-c', 'sync() { :; }; pidof() { return 1; }; ' + prefix + command],
                              input=data, capture_output=True, timeout=5)
    return vendor, parent, boot, run


def test_clean_install_and_repeat_preserve_vendor_and_need_no_picker(fixture):
    vendor, parent, boot, run = fixture
    probe = run(inspect=True)
    assert probe.stdout == b'PACK_INPUT_REQUIRED ' + sha256(VENDOR).hexdigest().encode() + b'\n'
    assert not parent.exists()
    ok = run()
    assert ok.returncode == 0, ok.stderr
    assert ok.stdout == b'PACK_RESTART_REQUIRED\n'
    pack = parent / 'widget-deps-v1'
    assert (pack / deps._TAP).read_bytes() == MIRROR
    assert (pack / 'S99ar8030.orig').read_bytes() == VENDOR
    assert vendor.stat().st_mode & 0o777 == 0o755
    assert vendor.read_bytes() == VENDOR.replace(b'nice', f'LD_PRELOAD={pack / deps._TAP} nice'.encode())
    inode = vendor.stat().st_ino
    assert run(inspect=True).stdout == b'PACK_RESTART_REQUIRED\n'
    assert vendor.stat().st_ino == inode
    assert not (parent / 'widgets').exists()


@pytest.mark.parametrize('case', ['tamper', 'short_asset', 'boot', 'foreign', 'lock', 'symlink', 'backup'])
def test_unknown_or_changed_receiver_untouched(fixture, case):
    vendor, parent, boot, run = fixture
    pack = parent / 'widget-deps-v1'
    data = MIRROR
    if case == 'tamper':
        vendor.write_bytes(VENDOR + b'echo unrecognized\n')
    elif case == 'short_asset':
        data = MIRROR[:-1]
    elif case == 'boot':
        boot.write_text(BOOT[::-1] + '\n')
    elif case == 'lock':
        (parent / 'widgets/picker/.install-lock').mkdir(parents=True)
    else:
        pack.mkdir(parents=True)
        if case == 'symlink':
            (pack / deps._TAP).symlink_to(vendor)
        else:
            (pack / ('S99ar8030.orig' if case == 'backup' else deps._TAP)).write_bytes(b'foreign')
    original = vendor.read_bytes()
    assert run(data=data).returncode != 0
    assert vendor.read_bytes() == original
    if case in ('foreign', 'backup'):
        assert next(pack.iterdir()).read_bytes() == b'foreign'


def test_interrupted_install_is_retryable(fixture):
    vendor, parent, boot, run = fixture
    assert run('mv() { return 7; }; ').returncode != 0
    assert vendor.read_bytes() == VENDOR
    old_inode = (parent / 'widget-deps-v1' / deps._TAP).stat().st_ino
    assert run().stdout == b'PACK_RESTART_REQUIRED\n'
    assert (parent / 'widget-deps-v1' / deps._TAP).stat().st_ino == old_inode


@pytest.mark.parametrize('case', ['stale_boot', 'wrong_preimage', 'unavailable', 'fresh'])
def test_fresh_install_bound_to_observed_boot_and_preimage(monkeypatch, case):
    target = SimpleNamespace(device_name=WF, hardware=BOARD, firmware='19.2.17',
                             binding=SimpleNamespace(selection_epoch=5), serial_number='fixture')
    identity = dict(device_id='fixture', device_name=WF, hardware=BOARD, firmware=target.firmware)
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=None, enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)))
    def payload():
        if case == 'unavailable':
            raise OSError()
        return MIRROR
    monkeypatch.setattr(deps, 'mirror_payload', payload)
    calls = []
    def execute(enrollment, current, command, timeout, *, source_data=None):
        calls.append(command)
        if len(calls) == 1:
            assert source_data is None
            stock = widget_dependency_plan(WF, BOARD, '19.2.17')['vendor_init_sha256']
            if case == 'wrong_preimage':
                stock = '0' * 64
            return {'rc': 0, 'stdout': 'PACK_INPUT_REQUIRED ' + stock + '\n'}, {'boot_id': BOOT}
        assert source_data == MIRROR and BOOT in command
        return {'rc': 0, 'stdout': 'PACK_RESTART_REQUIRED\n'}, {'boot_id': BOOT[::-1] if case == 'stale_boot' else BOOT}
    monkeypatch.setattr(service, '_read_widget_session', execute)
    result = service.prepare_widget_dependencies(5, identity)
    assert result['status'] == {'stale_boot': 'unconfirmed', 'wrong_preimage': 'unqualified_startup',
                                'unavailable': 'input_required', 'fresh': 'restart_required'}[case]
    assert len(calls) == (1 if case in ('wrong_preimage', 'unavailable') else 2)
