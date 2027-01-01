"""Synthetic MAX trees and enrolled transport replies, without hardware."""
from contextlib import nullcontext
from hashlib import sha256
import json
import shutil
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ascent_core import legacy_max, picker_unload
from ascent_core.service_access import AccessDenied, ReceiverBinding
from ascent_core.service_receiver import ReceiverService

BOOT = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
GOOD = '1 1 1 0 0\n' + 'legacy_path\n' * 3 + 'END\n'


@pytest.mark.parametrize('bad', ['', GOOD + 'extra', GOOD[:-1], GOOD.replace('legacy_path', 'private'),
                                 'CLEAR\nextra', 'x' * 1024, None])
def test_invalid_receipt_withholds_all_evidence(bad):
    assert legacy_max.report(dict(rc=0, stdout=bad)) == legacy_max.report()
    assert legacy_max.report(dict(rc=1, stdout=GOOD)) == legacy_max.report()


@pytest.mark.skipif(not shutil.which('sh'), reason='POSIX fixture')
@pytest.mark.parametrize('variant', ['legacy', 'corrupt', 'modern', 'stopped', 'symlink',
                                     'missing', 'partial', 'oversized', 'clear'])
def test_actual_inventory_and_prewrite_guard(tmp_path, variant):
    root = tmp_path / 'opt/ascent'
    (root / 'bin').mkdir(parents=True)
    mirror = tmp_path / 'usrdata/ascent/runtime/ascent_runtime_bridge'
    mirror.parent.mkdir(parents=True)
    hook = tmp_path / 'etc/init.d/S99zascent'
    hook.parent.mkdir(parents=True)
    hook.write_text('ascent-start.sh\n')
    hook.chmod(0o755)
    manifest = root / 'ascent.manifest'
    lines = []
    for name in ('ascent-start.sh', 'bin/ascent_runtime_bridge', 'bin/ascent_map_engine',
                 'bin/libascent_frame_overlay.so', 'bin/ascent_picker_overlay'):
        path = root / name
        path.write_text(name)
        path.chmod(0o755)
        lines.append(f'{sha256(path.read_bytes()).hexdigest()}  {name}\n')
    mirror.write_bytes((root / 'bin/ascent_runtime_bridge').read_bytes())
    manifest.write_text(''.join(lines))
    prefix = 'pidof() { echo 42; }\n'
    if variant == 'corrupt':
        path.write_bytes(b'changed')
    elif variant == 'modern':
        (root / '.mapster-release-v1').touch()
    elif variant == 'stopped':
        prefix = 'pidof() { return 1; }\n'
    elif variant == 'symlink':
        path.unlink()
        path.symlink_to(mirror)
    elif variant == 'missing':
        path.unlink()
    elif variant == 'partial':
        manifest.write_text(''.join(lines[:-1]))
    elif variant == 'oversized':
        manifest.write_text('A' * 4097)
    elif variant == 'clear':
        path.unlink()
        manifest.write_text(''.join(lines[:-1]))

    def run(command):
        for base in ('/opt/ascent', '/usrdata/ascent', '/etc/init.d'):
            command = command.replace(base, str(tmp_path) + base)
        command = command.replace('readlink "/proc/$ids/exe"', 'echo "$root/bin/$1"')
        return subprocess.run(['sh', '-c', prefix + command], timeout=5, capture_output=True, text=True)

    reply = run(legacy_max.INSPECT)
    assert reply.returncode == 0, reply.stderr
    result = legacy_max.report(dict(rc=reply.returncode, stdout=reply.stdout))
    assert result['state'] == (variant if variant in ('clear', 'legacy') else 'mixed')
    assert result['recovery_allowed'] is False
    assert str(tmp_path) not in json.dumps(result)
    if variant == 'legacy':
        assert reply.stdout == GOOD
    for claim in (picker_unload.acquire_lock, picker_unload.reconcile_claim):
        cmd = claim('a' * 32, True)
        assert cmd.startswith(legacy_max.WRITE_GUARD)
        assert run(legacy_max.WRITE_GUARD + 'echo ready').returncode == (0 if variant == 'clear' else 6)


@pytest.mark.parametrize('change', ['stable', 'boot', 'selection', 'inactive', 'wrong_model'])
def test_bound_inspection(change):
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'), serial_number='fixture',
                             device_name='Ascent_VRX' if change == 'wrong_model' else 'Ascent_VRX_max_WF',
                             firmware='Ascent_VRX_Max_19_2_14', hardware='fixture', host='fixture', source_ip=None)
    selected = [target]
    check = Mock()
    def run(lease, command, timeout):
        assert command.startswith(legacy_max.INSPECT) and timeout == 6
        if change == 'selection':
            selected[0] = SimpleNamespace(binding=ReceiverBinding(2, 'fixture', 'attached'))
        boot = BOOT.replace('a', '1') if change == 'boot' else BOOT
        return dict(rc=0, stdout=GOOD + 'BOOT_ID ' + boot + '\n')
    svc = ReceiverService(selector=SimpleNamespace(capture=lambda: selected[0]), credentials=None,
                          enrollments=None, enabled=lambda: change != 'inactive',
                          transport=SimpleNamespace(_run_reviewed_widget_command=run))
    svc.enrolled = lambda *a, **kw: nullcontext(SimpleNamespace(check=check))
    kwargs = dict(reviewed_target=(target.binding, svc._widget_target_document(target)), boot_id=BOOT)
    if change == 'stable':
        result = svc.legacy_max_inventory(**kwargs)
        assert check.call_count == 2 and result == legacy_max.report(dict(rc=0, stdout=GOOD))
        assert BOOT not in json.dumps(result) and 'fixture' not in json.dumps(result)
    else:
        with pytest.raises(AccessDenied, match={'boot': 'WIDGET_BOOT_CHANGED', 'selection': 'RECEIVER_BINDING_CHANGED',
                'inactive': 'SERVICE_MODE_PROVIDER_UNAVAILABLE', 'wrong_model': 'LEGACY_PROFILE_UNSUPPORTED'}[change]):
            svc.legacy_max_inventory(**kwargs)
