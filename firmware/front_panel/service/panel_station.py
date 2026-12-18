"""AC+ private panel protocol, receiver readings and installed settings.
Derived from panel_station (eb57b01), with the Max 19.2.17 Ground reads.
No widget runtime, worker, settings or Python path is needed.
"""
import hashlib
import math
import os
from pathlib import Path
import socket
import stat
import struct
import time
from typing import NamedTuple
import zlib

# Little-endian, like the ESP32-S3. The revision is the opaque, full SHA-256
# from the same configuration transaction used by the Wi-Fi settings page.
BODY = struct.Struct('<4sBQd32s')
CHECK = struct.Struct('<I')
SIZE = BODY.size + CHECK.size
MAGIC = b'MSL1'
GET, SET, UNSET, STORED, SAVED, FAILED, CHANGED, REPORT, REPORTING, WAITING = range(1, 11)
REPORT_WITH_BARS, REPORTING_WITH_BARS = 11, 12
FIELDS, FIELD_LAYOUT = 13, 14
ROWS, ROW_SNAPSHOT = 15, 16
PANEL_ROWS, PANEL_SNAPSHOT = 17, 18
FIELD_LAYOUT_ROWS = 4
DEFAULT_ROWS = bytes((4, 7, 8, 5))
RUNTIME = Path('/tmp/ascent-panel')
PANEL_PEER = Path('/tmp/ascent-panel/tracker.sock')

def message(kind, sequence, value=0., revision=bytes(32)):
    body = BODY.pack(MAGIC, kind, sequence, value, revision)
    return body + CHECK.pack(zlib.crc32(body))


def unpack(data):
    if len(data) != SIZE or zlib.crc32(data[:-4]) != CHECK.unpack(data[-4:])[0]:
        return None
    magic, kind, sequence, value, revision = BODY.unpack(data[:-4])
    if magic != MAGIC or not sequence or not math.isfinite(value) or abs(value) > 100000:
        return None
    return kind, sequence, value, revision


# Ground STATUS on receiver loopback. The header is the reviewed fixed
# command 0x01000000 with a two-byte zero request, complement-XOR and footer.
STATUS_REQUEST = bytes.fromhex('aa02000000010000000000000000000000560000bb')


def decode_ground_status(packet):
    if len(packet) != 319:
        return None, None
    header = packet[:18]
    checksum = 0xff
    for byte in header[:17]:
        checksum ^= byte
    if (header[0] != 0xaa or int.from_bytes(header[1:5], 'little') != 300
            or header[5:9] != STATUS_REQUEST[5:9] or any(header[13:17])
            or header[17] != checksum or packet[-1] != 0xbb):
        return None, None
    # meta1 is an opaque tag allocated by Ground. The 300-byte data body
    # identifies the local link state at 252 and the receive MCS at 253.
    state, mcs = packet[18 + 252:18 + 254]
    # Only confirmed idle has a known bar count. Linked quality comes from
    # GlassesUI, which does not own the UART while Tracker is running.
    if state == 0:
        return None, 0
    return (mcs if state == 2 and mcs < 255 else None), None


def _loopback(request):
    # One new loopback connection per sample keeps delayed replies from being
    # attributed to later requests. Bound the entire operation, including
    # fragmented reads, well inside the panel's one-second request window.
    if request not in (STATUS_REQUEST, DEBUG_REQUEST, POWER_SETTING_REQUEST):
        raise ValueError('Unsupported Ground read')
    size = {STATUS_REQUEST: 319, DEBUG_REQUEST: 235, POWER_SETTING_REQUEST: 21}[request]
    deadline = time.monotonic() + 0.3
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        sock.connect(('127.0.0.1', 50000))
        sock.settimeout(max(0., deadline - time.monotonic()))
        sock.sendall(request)
        packet = bytearray()
        while len(packet) < size:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return b''
            sock.settimeout(remaining)
            chunk = sock.recv(size - len(packet))
            if not chunk:
                return b''
            packet.extend(chunk)
        return bytes(packet) if time.monotonic() <= deadline else b''


def read_ground_status():
    return decode_ground_status(_loopback(STATUS_REQUEST))


# Fixed DEBUG read. The station and standalone panel each ship this file
# alone. Keep the second pin and offsets aligned with ascent_rf_qos and
# max_rf_rpc. The Ground executable and the RPC daemon have different hashes.
DEBUG_REQUEST = bytes.fromhex('aa040000000100006b00000000000000003b00000000bb')
GROUND_SHA256 = '313102f1bfdf3be77a90e2b6bb17eacd94431aeb40ccf54cdcf8c349038e0bef'
MAX_19_2_17_GROUND_SHA256 = '3168957c0e259f4fe6ccc68c0752bef431c4a5e79e123252966bf0014ba71db0'
# 19.2.17 Ground GET_CUR_POWER. Its one-byte selector is zero. The two
# tables at 0x32b1e8 and 0x32b260 feed the dBm comparison at 0xa90a4.
# Some hardware profiles subtract two before comparing (0xa9010).
POWER_SETTING_REQUEST = bytes.fromhex('aa010000000100000800000000000000005d00bb')
_TABLE_DBM = frozenset((11, 17, 19, 20, 24, 25, 27, 28, 30, 31, 32, 34, 37))
_GROUND_SETTINGS_DBM = _TABLE_DBM | {value - 2 for value in _TABLE_DBM}


class GroundRF(NamedTuple):
    frequency_mhz: int | None
    ground_tx_power_code: int | None


def _linked_pair():
    packet = _loopback(STATUS_REQUEST)
    if decode_ground_status(packet)[0] is None:
        return None
    local, peer = packet[18 + 6:18 + 10], packet[18 + 254:18 + 258]
    return (local, peer) if any(local) and any(peer) else None


def _ground_identity():
    found = []
    for entry in Path('/proc').glob('[0-9]*/comm'):
        try:
            if entry.read_bytes().strip() == b'ar_ldy_gnd':
                exe = entry.parent / 'exe'
                info = exe.stat()
                found.append((exe, info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns))
        except (FileNotFoundError, ProcessLookupError):
            continue
    return found[0] if len(found) == 1 else None


def _decode_frequency(packet, *, tagged=False):
    if len(packet) != 235:
        return None
    header = packet[:18]
    checksum = 0xff
    for byte in header[:17]:
        checksum ^= byte
    if (header[0] != 0xaa or int.from_bytes(header[1:5], 'little') != 216
            or header[5:9] != DEBUG_REQUEST[5:9] or any(header[13:17])
            or (not tagged and any(header[9:13]))
            or header[17] != checksum or packet[-1] != 0xbb):
        return None
    # Aircraft video downlink uses peer TX at +12 in the second 76-byte
    # record. Follow the receiver's integer MHz display conversion.
    mhz = struct.unpack_from('<I', packet, 18 + 76 + 12)[0] // 1000
    return mhz if 0 < mhz < 65535 else None


# Shared receiver settings are independent of Tracker's install and runtime trees.
PANEL_ROOT = Path('/usrdata/ascent/panel-settings')
FIELD_IDS = ('none', 'tracker.link', 'tracker.sources', 'tracker.forwarding',
             'receiver.mode', 'receiver.mcs', 'tracker.msl', 'receiver.frequency', 'receiver.power', 'picker.name')


def _layout_directory(create=False):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open(PANEL_ROOT.parent, flags)
    try:
        info = os.fstat(parent)
        if info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise PermissionError('Unsafe settings parent')
        if create:
            try:
                os.mkdir(PANEL_ROOT.name, 0o700, dir_fd=parent)
                os.fsync(parent)
            except FileExistsError:
                pass
        directory = os.open(PANEL_ROOT.name, flags, dir_fd=parent)
    finally:
        os.close(parent)
    info = os.fstat(directory)
    if info.st_uid != os.geteuid() or info.st_mode & 0o077:
        os.close(directory)
        raise PermissionError('Unsafe panel settings directory')
    return directory


def save_field_layout(fields):
    """Persist only the line selectors. Actual display requires a fresh panel poll."""
    import secrets
    if (not isinstance(fields, list) or len(fields) not in (3, FIELD_LAYOUT_ROWS)
            or any(f not in (FIELD_IDS[:4] if len(fields) == 3 else FIELD_IDS) for f in fields)):
        raise ValueError('Unsupported panel layout')
    if len(fields) == 3 and not widget_reporting():
        raise RuntimeError('Tracker is unavailable')
    data = bytes(FIELD_IDS.index(f) for f in fields)
    name = '.fields-' + secrets.token_hex(12)
    directory = _layout_directory(create=True)
    try:
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, 'wb') as output:
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
            os.replace(name, 'panel-fields', src_dir_fd=directory, dst_dir_fd=directory)
            os.fsync(directory)
        finally:
            try:
                os.unlink(name, dir_fd=directory)
            except FileNotFoundError:
                pass
    finally:
        os.close(directory)
    if read_field_layout() != data:
        raise RuntimeError('Layout changed during save')
    return {'persistent': True, 'fields': fields}


def read_field_layout():
    # Missing settings preserve the existing HUD. Three zeros explicitly hide it.
    try:
        directory = _layout_directory()
        try:
            fd = os.open('panel-fields', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        finally:
            os.close(directory)
        with os.fdopen(fd, 'rb') as source:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                return None
            data = source.read(FIELD_LAYOUT_ROWS + 1)
            if len(data) == FIELD_LAYOUT_ROWS and max(data) < len(FIELD_IDS):
                return data
            return data if len(data) == 3 and max(data) <= 3 else None
    except OSError:
        return None


class Ground:
    def __init__(self, radio=read_ground_status):
        self.radio = radio
        self._ground = self._digest = None

    def _profile(self):
        identity = _ground_identity()
        if identity is None:
            return None, None
        if self._ground != identity:
            with identity[0].open('rb') as image:
                info = os.fstat(image.fileno())
                if identity[1:] != (info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns):
                    return None, None
                digest = hashlib.file_digest(image, 'sha256').hexdigest()
            self._digest = digest if digest in (GROUND_SHA256, MAX_19_2_17_GROUND_SHA256) else None
            self._ground = identity
        if self._digest is None or _ground_identity() != identity:
            return None, None
        return identity, self._digest

    def _sample(self, *, linked_row=False):
        identity, digest = self._profile()
        if identity is None:
            return GroundRF(None, None)
        modern = digest == MAX_19_2_17_GROUND_SHA256
        # Preserve the original 19.2.14 row poll after its linked STATUS.
        # The independent read and 19.2.17 require the same local and peer
        # IDs on both sides of DEBUG. A response tag is opaque on 19.2.17.
        bracket = modern or not linked_row
        if bracket:
            before = _linked_pair()
            if before is None:
                return GroundRF(None, None)
        packet = _loopback(DEBUG_REQUEST)
        frequency = _decode_frequency(packet, tagged=modern)
        if (frequency is None or (bracket and _linked_pair() != before)
                or _ground_identity() != identity):
            return GroundRF(None, None)
        # Local 76-byte record, offset +10. Never infer watts or use peer power.
        return GroundRF(frequency, packet[18 + 10] if modern else None)

    def read_rf(self):
        """One linked Ground observation. Neither field is cached across calls."""
        try:
            return self._sample()
        except (OSError, ValueError):
            return GroundRF(None, None)

    def read_ground_tx_setting_dbm(self) -> int | None:
        """Return the local configured TX setting, independent of link and DEBUG."""
        try:
            identity, digest = self._profile()
            if digest != MAX_19_2_17_GROUND_SHA256:
                return None
            packet = _loopback(POWER_SETTING_REQUEST)
            if (len(packet) != 21 or packet[:5] != b'\xaa\x02\x00\x00\x00'
                    or packet[5:9] != POWER_SETTING_REQUEST[5:9] or any(packet[13:17])
                    or packet[18] != 0 or packet[19] not in _GROUND_SETTINGS_DBM
                    or packet[20] != 0xbb or _ground_identity() != identity):
                return None
            checksum = 0xff
            for byte in packet[:17]:
                checksum ^= byte
            return packet[19] if packet[17] == checksum else None
        except (OSError, ValueError):
            return None


    def handle(self, data):
        request = unpack(data)
        if request is None:
            return
        kind, sequence, value, revision = request
        if value or kind not in (ROWS, PANEL_ROWS):
            return
        if kind == PANEL_ROWS:
            layout = revision[:4]
            if any(revision[4:]) or max(layout) >= len(FIELD_IDS):
                return
        elif any(revision):
            return
        else:
            layout = read_field_layout() or DEFAULT_ROWS
            if len(layout) == 3:
                layout = bytes((4,)) + layout
        fields = bytearray(32)
        fields[:4] = layout
        try:
            mcs, _ = self.radio()
            if type(mcs) is int and 0 <= mcs < 255:
                fields[4:6] = bytes((1, mcs))
        except (ValueError, OSError):
            pass
        return message(kind + 1, sequence, revision=bytes(fields))


def _panel_query(name, request):
    import fcntl
    info = RUNTIME.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise RuntimeError('Panel runtime directory owner or permissions invalid')
    path = RUNTIME / f'panel-{name}.sock'
    target = str(RUNTIME / 'panel-reply.sock')
    with (RUNTIME / f'panel-{name}.lock').open('a') as lock, socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path.unlink(missing_ok=True)
        sock.bind(str(path))
        try:
            sock.connect(target)
            sock.settimeout(6 if name == 'peer' and request[1] == 2 else 2)
            sock.send(request)
            data = sock.recv(47 if name == 'options' else 39 if name == 'peer' else 22)
        finally:
            path.unlink(missing_ok=True)
    return data


def _panel_build():
    nonce = os.urandom(4)
    if not any(nonce):
        raise RuntimeError('Missing build nonce')
    data = _panel_query('options', nonce)
    if (len(data) != 39 or data[0] != 1 or data[1] not in (1, 2) or data[2] not in (4, 5)
            or data[3:7] != nonce or not any(data[7:])):
        raise ValueError('Unverified panel build')
    return data[:3] + data[7:]


def _valid_options(options):
    return (len(options) == 9 and all(v in (0, 2, 3, 4, 6, 10, 11, 12, 13) for v in options[:5])
            and all(v < len(FIELD_IDS) for v in options[5:]))


def _options_exchange(build, update=None):
    txn = os.urandom(8)
    if not any(txn):
        raise RuntimeError('Missing transaction ID')
    header = bytes((1, 1 if update is None else 2)) + txn
    request = header + (bytes(27) if update is None else update) + bytes(1)
    data = _panel_query('options', request)
    if (len(data) != 46 or data[:10] != header or data[37] or data[38:] != build[3:11]
            or data[10] & 1 or not any(data[10:16]) or not any(data[16:24])
            or not _valid_options(data[28:37])):
        raise ValueError('Panel settings unavailable or changed')
    return data[10:37]


def _options_document(build, state):
    # An opaque revision binds the complete read. Keep panel identity local.
    return dict(revision=hashlib.sha256(build + state).hexdigest(),
                costume='C0' + str(build[1]), factory='1.18.' + str(build[2]),
                digest=build[3:].hex(), generation=int.from_bytes(state[14:18], 'big'),
                buttons=list(state[18:23]), fields=list(state[23:]))


def panel_options(expected=None, selectors=None):
    """Read, or apply exactly one change bound to an inspected configuration."""
    build = _panel_build()
    state = _options_exchange(build)
    if expected is not None or selectors is not None:
        if (expected != _options_document(build, state)['revision'] or type(selectors) is not list
                or any(type(i) is not int or not 0 <= i <= 255 for i in selectors)
                or not _valid_options(bytes(selectors))):
            raise ValueError('Inspect current panel settings before saving')
        generation = int.from_bytes(state[14:18], 'big')
        if generation == 0xffffffff:
            raise ValueError('Panel settings generation exhausted')
        wanted = state[:14] + (generation + 1).to_bytes(4, 'big') + bytes(selectors)
        if _options_exchange(build, state[:18] + bytes(selectors)) != wanted:
            raise ValueError('Panel save result uncertain')
        state = _options_exchange(build)
        if state != wanted:
            raise ValueError('Panel save readback differs')
    if _panel_build() != build:
        raise ValueError('Panel build changed')
    return _options_document(build, state)


def decode_panel_status(data):
    """Older Tracker apps expose the local identity but no partner addresses."""
    if (len(data) != 12 or data[:2] != bytes((1, 3)) or data[2] > 1 or
            data[3] > 1 or data[11] > 1 or data[5] & 1 or
            (not data[2] and (any(data[5:11]) or data[11]))):
        raise ValueError('Invalid Tracker status')
    mac = data[5:11]
    return dict(ready=bool(data[2]), forwarding=bool(data[3]), sources=data[4],
                local=mac.hex(':').upper() if any(mac) else None, linked=bool(data[11]))


def read_panel_status():
    return decode_panel_status(_panel_query('status', b'STAT?'))


def read_recovery():
    nonce = os.urandom(4)
    data = _panel_query('recovery', b'BOOT?' + nonce)
    if (len(data) != 7 or data[0] != 1 or data[1] not in (1, 2) or
            data[2] not in (0, 4, 5) or data[3:] != nonce):
        raise ValueError('Invalid panel recovery reply')
    return {'mode': 'default' if data[1] == 1 else 'tracker',
            'stock': f'1.18.{data[2]}' if data[2] else None}


def read_pairing():
    try:
        data = _panel_query('pairing', b'PAIR?')
    except socket.timeout:
        # Older 0x71 replies expose local identity and link activity only.
        return {'status_only': read_panel_status()}
    if len(data) != 21 or data[0] != 1 or data[1] & ~7 or data[2] > 2:
        raise ValueError('Invalid panel pairing reply')
    flags, state = data[1:3]
    result = {}
    for name, start, present in (('local', 3, flags & 1), ('effective', 9, flags & 2), ('saved', 15, state == 1)):
        mac = data[start:start+6]
        if (bool(any(mac)) != bool(present)) or mac[0] & 1:
            raise ValueError('Invalid panel pairing address')
        result[name] = mac.hex(':').upper() if present else None
    result.update(saved_state=('absent', 'valid', 'unavailable')[state], linked=bool(flags & 4))
    return result


# Runtime pairing is separate from the read-only PAIR? status request.
PEER = struct.Struct('<BBBB8s8s6s6s6s')


def _peer_exchange(op, challenge=bytes(8), panel=bytes(6), expected=bytes(6), candidate=bytes(6)):
    transaction = os.urandom(8)
    if not any(transaction):
        raise RuntimeError('Invalid transaction ID')
    request = PEER.pack(1, op, 0, 0, transaction, challenge, panel, expected, candidate)
    reply = _panel_query('peer', request)
    if len(reply) != PEER.size:
        raise ValueError('Invalid pairing response size')
    version, action, code, reserved, tag, token, local, current, target = PEER.unpack(reply)
    if (version != 1 or action != op or reserved or tag != transaction or code > 7 or
            target != candidate or (op == 2 and (token != challenge or local != panel))):
        raise ValueError('Unmatched pairing response')
    if code:
        raise RuntimeError('Panel pairing rejected', code)
    if (not any(local) or not any(token) or local[0] & 1 or current[0] & 1 or local == current):
        raise ValueError('Invalid panel peer observation')
    return local, current, token


def inspect_peer():
    """Identify the panel and its effective peer. Does not change a pairing."""
    panel, current, _ = _peer_exchange(1)
    return dict(panel=panel.hex(':').upper(), peer=current.hex(':').upper() if any(current) else None)


def replace_peer(panel, expected, candidate):
    """Require the reviewed panel and previous peer. Never retry an uncertain write."""
    def address(value):
        if not isinstance(value, str) or len(value) != 17:
            raise ValueError('Invalid station address')
        data = bytes.fromhex(value.replace(':', ''))
        if len(data) != 6 or value.upper() != data.hex(':').upper() or not any(data) or data[0] & 1:
            raise ValueError('Invalid station address')
        return data
    local, old, new = address(panel), bytes(6) if expected is None else address(expected), address(candidate)
    if new in (old, local) or local == old:
        raise ValueError('Select a different AAT station')
    observed, current, token = _peer_exchange(1)
    if (observed, current) != (local, old):
        raise ValueError('Panel or previous peer changed')
    try:
        _peer_exchange(2, token, local, old, new)
    except (TimeoutError, ValueError, RuntimeError, OSError) as error:
        try:
            latest = inspect_peer()
        except (ValueError, RuntimeError, OSError):
            latest = None
        raise RuntimeError('Replacement not confirmed', latest) from error
    latest = inspect_peer()
    if latest != dict(panel=panel.upper(), peer=candidate.upper()):
        raise RuntimeError('Replacement readback differs')
    return latest
