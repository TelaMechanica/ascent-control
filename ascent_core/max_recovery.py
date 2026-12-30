"""Coordinate the MAX repair steps. The browser never supplies paths or commands."""
from contextlib import contextmanager
import re
import time

from . import max_backup, max_repair
from .mapster_inventory import supported_versions
from .mapster_status import mapster_max_release
from .picker_unload import picker_max_load_available, releases
from .service_access import AccessDenied


def summary(state, verified=False):
    return {'state': state, 'backup_verified': verified,
            'reboot_required': state in ('restart_required', 'restored_restart_required'),
            'rollback_allowed': verified and state in (
                'restart_required', 'ready', 'partial', 'quarantined', 'restoring')}


def _packages(library):
    if (not mapster_max_release(library) or
            not any(picker_max_load_available(library, v) for v in reversed(tuple(releases())))):
        raise AccessDenied('MAX_REPAIR_PACKAGES_REQUIRED')


@contextmanager
def _commands(service, reviewed_target, boot):
    service._require()
    target = service._selector.capture()
    if (target.binding != reviewed_target[0] or not target.serial_number or not target.hardware
            or service._widget_target_document(target) != reviewed_target[1]):
        raise AccessDenied('RECEIVER_BINDING_CHANGED')
    if '1.2.3' not in supported_versions(reviewed_target[1]):
        raise AccessDenied('MAX_REPAIR_CONFLICT')
    if not isinstance(boot, str) or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', boot):
        raise AccessDenied('WIDGET_BOOT_CHANGED')
    with service.enrolled(target, key_type=None) as lease:
        def check():
            service._require()
            lease.check()
            selected = service._selector.capture()
            if (selected.binding, service._widget_target_document(selected)) != reviewed_target:
                raise AccessDenied('RECEIVER_BINDING_CHANGED')

        def execute(command, timeout):
            check()
            wrapped = ('(\ntest "$(cat /proc/sys/kernel/random/boot_id)" = "' + boot +
                       '" || exit 9\n' + command + '\n)')
            reply, session = service._read_widget_session(lease, target, wrapped, timeout)
            check()
            if session.get('boot_id') != boot or reply.get('rc') == 9:
                raise AccessDenied('WIDGET_BOOT_CHANGED')
            return reply
        yield execute


def _inspect(service, target, boot, root, legacy=None):
    with _commands(service, target, boot) as execute:
        journal = max_repair.journal_state(execute)
    if journal == 'none':
        if (legacy or {}).get('state') == 'legacy':
            return summary('original'), None
        return None, None
    if journal == 'install':
        return None, None
    if journal != 'active':
        raise AccessDenied('MAX_REPAIR_CONFLICT')
    params = dict(reviewed_target=target, root=root)
    backup = max_backup.backup_status(service, **params, boot_id=boot)
    if backup.get('verified') is not True:
        raise AccessDenied('MAX_BACKUP_UNVERIFIED')
    tx = backup['transaction_id']
    evidence = dict(transaction_id=tx, snapshot=max_backup.load_backup(
        service, **params, transaction_id=tx))
    with _commands(service, target, boot) as execute:
        result = max_repair.run(execute, action='status', boot_id=boot, **evidence)
    return summary(result['state'], True), evidence


def status(service, target, boot, root, report):
    # Routine MAX refreshes do not need extra SSH sessions. Active transactions
    # always create a local backup before the first receiver-side operation.
    if not root.exists() and (report.get('legacy_max') or {}).get('state') != 'legacy':
        return None
    info, evidence = _inspect(service, target, boot, root, report.get('legacy_max'))
    if info and evidence and _pending:
        tx, old_boot, deadline = _pending
        if tx == evidence['transaction_id'] and time.monotonic() < deadline:
            info['automatic'] = info['state'] == (
                'restart_required' if boot == old_boot else 'ready')
    return info


# Serialized by DEVICE_MUTATION_LOCK. Never persist permission across app exits.
_pending = None
_RESTART = """sync || exit 1
( sleep 2; /etc/sys_reboot.sh 2>/dev/null || reboot ) </dev/null >/dev/null 2>&1 &
echo REBOOTING"""


def _repair(service, target, boot, root, library, expected):
    global _pending
    args = service, target, boot, root, library
    if expected == 'original':
        expected = apply(*args, 'retire', expected)['state']
    if expected == 'restart_required':
        current, evidence = _inspect(service, target, boot, root)
        if not evidence or not current or current['state'] != expected:
            raise AccessDenied('MAX_REPAIR_CONFLICT')
        _packages(library)
        tx = evidence['transaction_id']
        if _pending and _pending[:2] == (tx, boot) and time.monotonic() < _pending[2]:
            raise AccessDenied('MAX_REPAIR_CONFLICT')
        with _commands(service, target, boot) as execute:
            reply = execute(_RESTART, 15)
            if reply.get('rc') != 0 or reply.get('stdout', '').strip() != 'REBOOTING':
                raise AccessDenied('MAX_REPAIR_CONFLICT')
        _pending = tx, boot, time.monotonic() + 300
        return dict(current, automatic=True)
    _pending = None
    if expected in ('ready', 'partial'):
        expected = apply(*args, 'continue', expected)['state']
    if expected != 'quarantined':
        raise AccessDenied('MAX_REPAIR_CONFLICT')
    return apply(*args, 'continue', expected)


def apply(service, target, boot, root, library, action, expected):
    if action == 'repair':
        return _repair(service, target, boot, root, library, expected)
    params = dict(reviewed_target=target, boot_id=boot)
    legacy = service.legacy_max_inventory(**params) if action == 'retire' else None
    current, evidence = _inspect(service, target, boot, root, legacy)
    if not current or current['state'] != expected:
        raise AccessDenied('MAX_REPAIR_CONFLICT')
    if action == 'retire' and expected == 'original' and legacy.get('state') == 'legacy':
        _packages(library)
        if evidence is None:
            backup = max_backup.create_backup(service, **params, root=root)
            if backup.get('verified') is not True:
                raise AccessDenied('MAX_BACKUP_UNVERIFIED')
            tx = backup['transaction_id']
            evidence = dict(transaction_id=tx, snapshot=max_backup.load_backup(
                service, **params, root=root, transaction_id=tx))
        step = 'disable'
    elif action == 'continue' and expected in ('ready', 'partial'):
        _packages(library)
        step = 'quarantine'
    elif action == 'continue' and expected == 'quarantined':
        # Keep rollback available until the actual installers agree the two
        # destinations are empty and both reviewed packages still exist.
        _packages(library)
        picker = service.picker_max_inventory(reviewed_target=target[1])
        maps = service.mapster_max_operation(**params, library=library)
        if ((picker or {}).get('state') != 'Absent' or not maps.get('ok')
                or maps.get('platform_required') is not True):
            raise AccessDenied('MAX_REPAIR_CONFLICT')
        step = 'commit'
    elif action == 'rollback' and current['rollback_allowed']:
        step = 'rollback'
    else:
        raise AccessDenied('MAX_REPAIR_CONFLICT')
    if not evidence:
        raise AccessDenied('MAX_BACKUP_UNVERIFIED')
    with _commands(service, target, boot) as execute:
        result = max_repair.run(execute, action=step, boot_id=boot, **evidence)
    return summary(result['state'], True)
