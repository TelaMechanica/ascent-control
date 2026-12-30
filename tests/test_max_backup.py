"""Synthetic MAX filesystem and enrollment. Never contacts a receiver."""
from base64 import b64encode
from contextlib import nullcontext
from hashlib import sha256
import json
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from ascent_core import max_backup as backup
from ascent_core.service_access import AccessDenied, ReceiverBinding
from ascent_core.service_receiver import ReceiverService

_BOOT = '11111111-2222-3333-4444-555555555555'
_OTHER = _BOOT.replace('1', '6')
_VENDOR = b'#!/bin/sh\n  nice -n -6 /ar8030soc/ar_ldy_gnd --fixture &\n'
_KEY = 'ssh-ed25519 ' + b64encode(b'\0\0\0\x0bssh-ed25519\0\0\0 ' + b'a' * 32).decode()


@pytest.fixture
def bench(tmp_path):
    if not shutil.which('sh'):
        pytest.skip('POSIX shell fixture')
    pc = tmp_path / 'desktop'
    mount = tmp_path / 'receiver'
    path = lambda name: mount / name.lstrip('/')
    root = path('/opt/ascent')
    for directory in backup._DIRS:
        path(directory).mkdir(parents=True, exist_ok=True)
    files = {p: p.encode() for p in backup._FILES}
    files[backup._VENDOR] = _VENDOR
    files[backup._HOOK] = b'ascent-start.sh\n'
    files[backup._MIRROR] = files['/opt/ascent/bin/ascent_runtime_bridge'] = (
        bytes(range(256)) * 1510)
    manifest = ''.join(sha256(raw).hexdigest() + '  ' + name.removeprefix('/opt/ascent/') + '\n'
                       for name, raw in files.items() if name.startswith('/opt/ascent/')
                       and not name.endswith('.manifest'))
    files['/opt/ascent/ascent.manifest'] = manifest.encode()
    for name, raw in files.items():
        file = path(name)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(raw)
        file.chmod(0o755)
    (root / 'var' / 'private.log').write_text('excluded-log-token')
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'first'), serial_number='synthetic-serial',
                             device_name='Ascent_VRX_max_WF', firmware='Ascent_VRX_Max_19_2_14',
                             hardware='fixture-board', host='fixture', source_ip=None)
    enrollment = SimpleNamespace(host_public_key=_KEY, check=lambda: None)
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=SimpleNamespace(lookup=lambda key: enrollment), transport=None,
                              enabled=lambda: True)
    service.enrolled = lambda *args, **kwargs: nullcontext(enrollment)
    calls = []

    def run(lease, selected, command, timeout, **kwargs):
        assert lease is enrollment and selected is target
        calls.append(command)
        assert kwargs == ({'limit': 524288} if 'dd if=' in command else {})
        assert len(command) < 6500
        for prefix in ('/opt/', '/etc/init.d/', '/usrdata/ascent/'):
            command = command.replace(prefix, str(mount) + prefix)
        command = command.replace('readlink "/proc/$ids/exe"', 'echo "$root/bin/$1"')
        # Simulate files owned by root even under an unprivileged test account.
        script = """pidof() { echo 123; }
ls() { command ls "$@" | awk '{$3=0; $4=0; print}'; }
""" + command
        result = subprocess.run(['sh', '-c', script], text=True, capture_output=True, timeout=5)
        return (dict(rc=result.returncode, stdout=result.stdout),
                dict(boot_id=_BOOT, receiver_id=target.binding.receiver_identity))
    service._read_widget_session = run
    options = dict(root=pc, reviewed_target=(target.binding, service._widget_target_document(target)),
                   boot_id=_BOOT)
    return SimpleNamespace(svc=service, options=options, files=files, path=path, calls=calls,
                           target=target, enrollment=enrollment, root=pc)


def test_capture_reopen_and_renew_selection(bench):
    b = bench
    assert backup.backup_status(b.svc, **b.options) == {'verified': False, 'state': 'missing'}
    result = backup.create_backup(b.svc, **b.options)
    assert result['verified'] and result['files'] == 9 and result['same_boot']
    assert result['bytes'] == sum(map(len, b.files.values()))
    assert b.calls.count(backup._INVENTORY) == b.calls.count(backup.INSPECT) == 2
    assert sum('dd if=' in cmd for cmd in b.calls) == 11
    archive, = b.root.glob('*/*.acbackup')
    raw = archive.read_bytes()
    assert sha256(raw).hexdigest() == result['transaction_id'] == archive.stem
    assert all(data in raw for data in b.files.values())
    assert b'excluded-log-token' not in raw
    for private in (_BOOT, str(b.root), _KEY, b.target.serial_number):
        assert private not in json.dumps(result) and private.encode() not in raw
    b.svc.enrolled = None
    b.target.binding = ReceiverBinding(9, 'fixture', 'new-interface')
    b.target.source_ip = 'local-fixture'
    b.options.update(reviewed_target=(b.target.binding, b.svc._widget_target_document(b.target)),
                     boot_id=_OTHER)
    assert backup.backup_status(b.svc, **b.options) == {**result, 'same_boot': False}
    with pytest.raises(AccessDenied, match='WIDGET_BOOT_CHANGED'):
        backup.load_backup(b.svc, **b.options, transaction_id=archive.stem)
    del b.options['boot_id']
    snapshot = backup.load_backup(b.svc, **b.options, transaction_id=archive.stem)
    assert set(snapshot) == set(b.files).union(backup._DIRS)
    for path, data in b.files.items():
        assert snapshot[path] == dict(kind='file', mode=0o755, size=len(data),
                                      sha256=sha256(data).hexdigest())
    with pytest.raises(AccessDenied):
        backup.load_backup(b.svc, **b.options, transaction_id='0' * 64)
    for field in ('serial_number', 'hardware', 'firmware'):
        original = getattr(b.target, field)
        setattr(b.target, field, 'Ascent_VRX_Max_19_2_17' if field == 'firmware' else 'different')
        b.options.update(reviewed_target=(b.target.binding, b.svc._widget_target_document(b.target)))
        assert backup.backup_status(b.svc, **b.options)['state'] == 'missing'
        setattr(b.target, field, original)
    b.options.update(reviewed_target=(b.target.binding, b.svc._widget_target_document(b.target)))
    b.enrollment.host_public_key = _KEY[:-4] + 'YmJi'
    assert backup.backup_status(b.svc, **b.options)['state'] == 'missing'


@pytest.mark.parametrize('fault', ['link', 'hardlink', 'bad_mode', 'preload', 'duplicate', 'no_launch',
                                    'journal', 'boot', 'selection', 'partial', 'hash', 'change', 'failed',
                                    'oversized', 'disabled'])
def test_abort_before_publication(bench, fault):
    b = bench
    vendor = b.path(backup._VENDOR)
    if fault in ('link', 'hardlink'):
        other = vendor.with_suffix('.copy')
        vendor.rename(other)
        (vendor.symlink_to if fault == 'link' else vendor.hardlink_to)(other)
    elif fault == 'bad_mode':
        vendor.chmod(0o4755)
    elif fault == 'preload':
        vendor.write_bytes(_VENDOR + b'LD_PRELOAD=foreign')
    elif fault == 'duplicate':
        vendor.write_bytes(_VENDOR * 2)
    elif fault == 'no_launch':
        vendor.write_bytes(b'#!/bin/sh\n')
    elif fault == 'oversized':
        vendor.write_bytes(_VENDOR + b' ' * 65536)
    elif fault == 'journal':
        b.path('/opt/.ascent-max-recovery-invalid').mkdir()
    elif fault == 'disabled':
        b.svc._enabled = lambda: False
    original = b.svc._read_widget_session
    def read(*args, **kwargs):
        response, session = original(*args, **kwargs)
        if kwargs:
            if fault == 'boot':
                session['boot_id'] = _OTHER
            elif fault == 'selection':
                b.target.binding = ReceiverBinding(2, 'different', 'other')
            elif fault == 'partial':
                response['stdout'] = response['stdout'][:-5] + '\n'
            elif fault == 'hash':
                response['stdout'] = 'AAAA' + response['stdout'][4:]
            elif fault == 'change':
                vendor.write_bytes(_VENDOR + b'\n')
            elif fault == 'failed':
                response['rc'] = 1
        return response, session
    b.svc._read_widget_session = read
    with pytest.raises(AccessDenied):
        backup.create_backup(b.svc, **b.options)
    assert not b.root.exists()


@pytest.mark.parametrize('corruption', ['path', 'truncated', 'extra', 'symlink', 'index', 'missing'])
def test_local_corruption_cannot_reach_repair(bench, corruption):
    b = bench
    backup.create_backup(b.svc, **b.options)
    archive, = b.root.glob('*/*.acbackup')
    pointer = archive.with_name('current')
    raw = archive.read_bytes()
    if corruption == 'path':
        pointer.write_text('../' + archive.name)
    elif corruption == 'truncated':
        archive.write_bytes(raw[:-1])
    elif corruption == 'extra':
        archive.write_bytes(raw + b'X')
    elif corruption == 'symlink':
        other = archive.with_suffix('.copy')
        archive.rename(other)
        archive.symlink_to(other)
    elif corruption == 'missing':
        archive.unlink()
    else:
        raw = raw.replace(b'/etc/init.d/S99ar8030', b'../../outside', 1)
        archive = archive.with_name(sha256(raw).hexdigest() + '.acbackup')
        archive.write_bytes(raw)
        pointer.write_text(archive.stem)
    assert backup.backup_status(b.svc, **b.options) == {'verified': False, 'state': 'corrupt'}
    with pytest.raises(AccessDenied, match='MAX_BACKUP_CORRUPT'):
        backup.load_backup(b.svc, **b.options, transaction_id=archive.stem)


@pytest.mark.parametrize('malformed', ['bridge', 'manifest', 'hook'])
def test_self_consistent_digests_still_require_the_shared_layout(bench, malformed):
    b = bench
    result = backup.create_backup(b.svc, **b.options)
    snapshot = backup.load_backup(b.svc, **b.options, transaction_id=result['transaction_id'])
    path = {'bridge': backup._MIRROR, 'manifest': '/opt/ascent/ascent.manifest',
            'hook': backup._HOOK}[malformed]
    b.files[path] = b'replaced'
    snapshot[path].update(size=len(b.files[path]), sha256=sha256(b.files[path]).hexdigest())
    raw = backup._encode('a' * 64, _BOOT, snapshot, b.files)
    with pytest.raises(AccessDenied):
        backup._decode(raw, sha256(raw).hexdigest(), 'a' * 64)
