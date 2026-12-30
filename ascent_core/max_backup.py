"""Private, content-addressed PC backups for the shared MAX repair.

Only fixed deployment files are read. Maps, logs, layout data and credentials
stay on the receiver. Never extract paths or execute content from an archive.
"""
from base64 import b64decode, b64encode
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile

from .legacy_max import INSPECT, report
from .receiver_profiles import resolve_receiver_profile
from .service_access import AccessDenied
from .service_records import host_key_fingerprint


_ROOT = '/opt/ascent'
_MIRROR = '/usrdata/ascent/runtime/ascent_runtime_bridge'
_HOOK = '/etc/init.d/S99zascent'
_VENDOR = '/etc/init.d/S99ar8030'
_FILES = {
    _ROOT + '/ascent.manifest': 4096,
    _ROOT + '/ascent-start.sh': 65536,
    _ROOT + '/bin/ascent_map_engine': 2097152,
    _ROOT + '/bin/ascent_picker_overlay': 2097152,
    _ROOT + '/bin/ascent_runtime_bridge': 2097152,
    _ROOT + '/bin/libascent_frame_overlay.so': 2097152,
    _MIRROR: 2097152, _HOOK: 65536, _VENDOR: 65536,
}
_DIRS = (_ROOT, _ROOT + '/bin', _ROOT + '/maps', _ROOT + '/var')
_CHUNK = 384000  # 512000 base64 characters, below the explicit 512 KiB reply limit.
_MAX_BYTES = 6 * 1024 * 1024
_BOOT = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
_HEX = re.compile(r'[0-9a-f]{64}')
_MAGIC = b'ASCENT-MAX-BACKUP-1\n'


def _require(condition, code='MAX_BACKUP_UNVERIFIED'):
    if not condition:
        raise AccessDenied(code)


def _json(data):
    return json.dumps(data, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('ascii')


def _hash(raw):
    return sha256(raw).hexdigest()


def _target(service, reviewed_target):
    service._require()
    target = service._selector.capture()
    _require(reviewed_target == (target.binding, service._widget_target_document(target)),
             'RECEIVER_BINDING_CHANGED')
    profile = resolve_receiver_profile(target.device_name, target.firmware)
    _require(profile.get('status') == 'matched' and profile.get('definition_id') in
             ('vrx.max.wf', 'vrx.max.hf'), 'LEGACY_PROFILE_UNSUPPORTED')
    record = service._enrollments.lookup(service._record_identity(target))
    _require(record is not None, 'RECEIVER_ENROLLMENT_REQUIRED')
    identity = _hash(_json([service._unit_identity(target), target.firmware,
                            host_key_fingerprint(record.host_public_key)]))
    return target, identity


# The receiver does not require GNU stat. Reject special modes, aliases, non-root
# ownership and multiply linked files before any contents are read.
_GUARD = r"""(
set -eu
export LC_ALL=C
for marker in /opt/.ascent-max-recovery*; do
    test ! -e "$marker" && test ! -L "$marker" || exit 2
done
inspect() {
    p=$1; bound=$2
    test ! -L "$p" && test "$(readlink -f "$p")" = "$p" || exit 2
    metadata=$(ls -ldn "$p") || exit 2
    set -- $metadata
    test "$3" = 0 && test "$4" = 0 || exit 2
    mode=$1
    if test "$bound" -eq 0; then
        test -d "$p" || exit 2
        echo "$mode 0 -"
    else
        test -f "$p" && test "$2" = 1 || exit 2
        size=$(wc -c < "$p")
        test "$size" -gt 0 && test "$size" -le "$bound" || exit 2
    fi
}
"""
_INVENTORY = _GUARD + r"""
for d in /opt/ascent /opt/ascent/bin /opt/ascent/maps /opt/ascent/var; do
    if test -e "$d" || test -L "$d"; then inspect "$d" 0; else echo absent; fi
done
""" + ''.join(f'inspect {p} {limit}\nsum=$(sha256sum "$p")\necho "$mode $size ${{sum%% *}}"\n'
              for p, limit in _FILES.items()) + 'echo END\n)'


def _chunk(path, offset):
    # Neither the path nor any ranges originate from a request or a manifest.
    return (_GUARD + f'inspect {path} {_FILES[path]}\n' +
            f'dd if="$p" bs={_CHUNK} skip={offset // _CHUNK} count=1 2>/dev/null | '
            "base64 | tr -d '\\n'; echo\n)")


def _inventory(text):
    lines = text.splitlines()
    paths = (*_DIRS, *_FILES)
    _require(len(lines) == len(paths) + 1 and lines[-1] == 'END')
    snapshot = {}
    for path, line in zip(paths, lines):
        if path in _DIRS[2:] and line == 'absent':
            continue
        match = re.fullmatch(r'([d-])((?:[r-][w-][x-]){3}) ([0-9]{1,8}) (-|[0-9a-f]{64})', line)
        _require(match)
        mode = int(''.join('0' if c == '-' else '1' for c in match[2]), 2)
        size = int(match[3])
        if path in _DIRS:
            _require(match[1] == 'd' and not size and match[4] == '-')
            snapshot[path] = dict(kind='dir', mode=mode, size=0, sha256='')
        else:
            _require(match[1] == '-' and 0 < size <= _FILES[path] and match[4] != '-')
            snapshot[path] = dict(kind='file', mode=mode, size=size, sha256=match[4])
    _require(sum(entry['size'] for entry in snapshot.values()) <= _MAX_BYTES)
    return snapshot


def _validate_file(path, data, snapshot):
    entry = snapshot[path]
    _require(len(data) == entry['size'] and _hash(data) == entry['sha256'])
    if path == _ROOT + '/ascent.manifest':
        expected = sorted((snapshot[p]['sha256'].encode(), p[len(_ROOT) + 1:].encode())
                          for p in _FILES if p.startswith(_ROOT + '/') and p != path)
        records = sorted(tuple(line.split()) for line in data.splitlines())
        _require(records == expected and snapshot[_MIRROR]['sha256'] ==
                 snapshot[_ROOT + '/bin/ascent_runtime_bridge']['sha256'])
    elif path == _HOOK:
        _require(b'ascent-start.sh' in data and b'\x00' not in data)
    elif path == _VENDOR:
        launch = b'nice -n -6 /ar8030soc/ar_ldy_gnd'
        _require(data.count(launch) == 1 and b'LD_PRELOAD' not in data and
                 b'libascent_uart_mirror_tap' not in data and b'\x00' not in data and
                 any(line.lstrip().startswith(launch + b' ') for line in data.splitlines()),
                 'MAX_BACKUP_VENDOR_CONFLICT')


def _capture(service, target, enrollment, boot_id):
    def read(command, chunk=False):
        enrollment.check()
        reply, session = service._read_widget_session(
            enrollment, target, command, 20, **({'limit': 524288} if chunk else {}))
        enrollment.check()
        _require(session.get('boot_id') == boot_id, 'WIDGET_BOOT_CHANGED')
        _require(session.get('receiver_id') == target.binding.receiver_identity, 'RECEIVER_BINDING_CHANGED')
        data = reply.get('stdout')
        _require(reply.get('rc') == 0 and isinstance(data, str) and data.endswith('\n') and
                 len(data) <= (524288 if chunk else 16384))
        return data

    def inspect():
        _require(report(dict(rc=0, stdout=read(INSPECT)))['state'] == 'legacy', 'MAX_BACKUP_LAYOUT_CHANGED')
        return _inventory(read(_INVENTORY))

    snapshot = inspect()
    contents = {}
    for path in (_VENDOR, *[p for p in _FILES if p != _VENDOR]):
        size = snapshot[path]['size']
        data = bytearray()
        for offset in range(0, size, _CHUNK):
            encoded = read(_chunk(path, offset), chunk=True)[:-1]
            try:
                part = b64decode(encoded, validate=True)
            except ValueError:
                raise AccessDenied('MAX_BACKUP_UNVERIFIED') from None
            _require(len(part) == min(_CHUNK, size - offset) and b64encode(part).decode() == encoded)
            data.extend(part)
        _validate_file(path, data, snapshot)
        contents[path] = bytes(data)
    _require(snapshot == inspect(), 'MAX_BACKUP_LAYOUT_CHANGED')
    return snapshot, contents


def _encode(identity, boot_id, snapshot, contents):
    # Canonical index followed by nine raw, length-delimited records in fixed
    # order. No compression, path interpretation, shell commands or extraction.
    index = _json(dict(identity=identity, boot=_hash(boot_id.encode()), snapshot=snapshot))
    return _MAGIC + index + b'\n' + b''.join(contents[p] for p in _FILES)


def _decode(raw, transaction_id, identity):
    _require(_hash(raw) == transaction_id and raw.startswith(_MAGIC))
    header, separator, body = raw[len(_MAGIC):].partition(b'\n')
    _require(separator and len(header) <= 8192 and len(body) <= _MAX_BYTES)
    try:
        index = json.loads(header)
        _require(isinstance(index, dict) and set(index) == {'identity', 'boot', 'snapshot'}
                 and index['identity'] == identity and _HEX.fullmatch(index['boot'])
                 and _json(index) == header)
        snapshot = index['snapshot']
        _require(isinstance(snapshot, dict) and set(_FILES).union(_DIRS[:2]) <= set(snapshot)
                 <= set(_FILES).union(_DIRS))
        for path, entry in snapshot.items():
            _require(isinstance(entry, dict) and set(entry) == {'kind', 'size', 'mode', 'sha256'}
                     and type(entry['mode']) is int and 0 <= entry['mode'] <= 0o777
                     and type(entry['size']) is int)
            if path in _DIRS:
                _require(entry['kind'] == 'dir' and entry['size'] == 0 and entry['sha256'] == '')
            else:
                _require(entry['kind'] == 'file' and 0 < entry['size'] <= _FILES[path])
        offset = 0
        for path in _FILES:
            end = offset + snapshot[path]['size']
            _validate_file(path, body[offset:end], snapshot)
            offset = end
        _require(offset == len(body))
        return index
    except (TypeError, ValueError, RecursionError):
        raise AccessDenied('MAX_BACKUP_UNVERIFIED') from None


def _directory(root, identity):
    root = Path(root)
    destination = root / identity
    for path in (root, destination):
        _require(not path.is_symlink() and not getattr(path, 'is_junction', lambda: False)()
                 and (not path.exists() or path.is_dir()), 'MAX_BACKUP_CORRUPT')
    return destination


def _read(path, limit):
    info = path.lstat()
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= limit,
             'MAX_BACKUP_CORRUPT')
    with path.open('rb') as stream:
        _require(os.path.samestat(info, os.fstat(stream.fileno())), 'MAX_BACKUP_CORRUPT')
        raw = stream.read(limit + 1)
    _require(len(raw) == info.st_size, 'MAX_BACKUP_CORRUPT')
    return raw


def _publish(path, data):
    stream = NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        _require(_read(temp, len(data)) == data, 'MAX_BACKUP_CORRUPT')
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _lookup(folder, identity, transaction_id=None):
    current = _read(folder / 'current', 64).decode('ascii')
    _require(_HEX.fullmatch(current) and (transaction_id is None or current == transaction_id),
             'MAX_BACKUP_CORRUPT')
    raw = _read(folder / (current + '.acbackup'), _MAX_BYTES + 8300)
    return current, _decode(raw, current, identity)


def _status(current, index, boot_id):
    return dict(verified=True, state='verified', transaction_id=current, files=len(_FILES),
                bytes=sum(entry['size'] for entry in index['snapshot'].values()),
                same_boot=bool(isinstance(boot_id, str) and _BOOT.fullmatch(boot_id) and
                               index['boot'] == _hash(boot_id.encode())))


def backup_status(service, *, reviewed_target, root, boot_id=None):
    """Read the current archive without opening SSH or exposing local paths."""
    _, identity = _target(service, reviewed_target)
    try:
        folder = _directory(root, identity)
        if not folder.exists():
            return dict(verified=False, state='missing')
        current, index = _lookup(folder, identity)
    except (OSError, ValueError, AccessDenied):
        return dict(verified=False, state='corrupt')
    _require(_target(service, reviewed_target)[1] == identity, 'RECEIVER_BINDING_CHANGED')
    return _status(current, index, boot_id)


def load_backup(service, *, reviewed_target, root, transaction_id, boot_id=None):
    """Supply the verified inventory to repair. Retire must pass the live boot."""
    _, identity = _target(service, reviewed_target)
    _require(isinstance(transaction_id, str) and _HEX.fullmatch(transaction_id), 'MAX_BACKUP_REQUIRED')
    try:
        _, index = _lookup(_directory(root, identity), identity, transaction_id)
    except (OSError, ValueError, AccessDenied):
        raise AccessDenied('MAX_BACKUP_CORRUPT') from None
    if boot_id is not None:
        _require(isinstance(boot_id, str) and _BOOT.fullmatch(boot_id), 'WIDGET_BOOT_UNVERIFIED')
        _require(_status(transaction_id, index, boot_id)['same_boot'], 'WIDGET_BOOT_CHANGED')
    _require(_target(service, reviewed_target)[1] == identity, 'RECEIVER_BINDING_CHANGED')
    return index['snapshot']


def create_backup(service, *, reviewed_target, boot_id, root):
    """Capture under enrollment, recheck, then publish a verified private copy."""
    target, identity = _target(service, reviewed_target)
    _require(isinstance(boot_id, str) and _BOOT.fullmatch(boot_id), 'WIDGET_BOOT_UNVERIFIED')
    folder = _directory(root, identity)
    with service.enrolled(target, key_type=None) as enrollment:
        enrollment.check()
        _require(identity == _hash(_json([service._unit_identity(target), target.firmware,
                                          host_key_fingerprint(enrollment.host_public_key)])),
                 'RECEIVER_ENROLLMENT_CHANGED')
        snapshot, files = _capture(service, target, enrollment, boot_id)
        enrollment.check()
    _require(_target(service, reviewed_target)[1] == identity, 'RECEIVER_BINDING_CHANGED')
    raw = _encode(identity, boot_id, snapshot, files)
    current = _hash(raw)
    _decode(raw, current, identity)
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        _directory(root, identity)
        archive = folder / (current + '.acbackup')
        if not archive.exists():
            _publish(archive, raw)
        _decode(_read(archive, _MAX_BYTES + 8300), current, identity)
        _require(_target(service, reviewed_target)[1] == identity, 'RECEIVER_BINDING_CHANGED')
        _publish(folder / 'current', current.encode('ascii'))
        _, index = _lookup(folder, identity, current)
    except (OSError, ValueError):
        raise AccessDenied('MAX_BACKUP_WRITE_FAILED') from None
    return _status(current, index, boot_id)
