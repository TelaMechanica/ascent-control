"""Read the operator-selected AAT setup console without changing its peer."""
import re
import time


def usb_ports():
    from caddx_read_bundle import VID_PNP_RE
    from windows_device_inventory import collect
    rows = collect(r'(?i)^USB\\VID_')['usb']
    ports = []
    for row in rows:
        identity = row.get('PNPDeviceID', '')
        if row.get('PNPClass', '').lower() != 'ports' or re.search(VID_PNP_RE, identity, re.I):
            continue
        name = row.get('Name') or ''
        match = re.search(r'\((COM[1-9][0-9]*)\)$', name, re.I)
        if match and row.get('Status') == 'OK':
            ports.append({'id': identity, 'port': match[1].upper(), 'name': name})
    return ports


def _address(value):
    return bool(re.fullmatch(rb'[0-9A-F][02468ACE](?::[0-9A-F]{2}){5}', value) and
                value != b':'.join([b'00'] * 6))


def read_console(link):
    def query(command):
        link.write(command + b'\n')
        deadline = time.monotonic() + 2
        line = bytearray()
        while time.monotonic() < deadline:
            char = link.read_some(1)
            if char == b'\n':
                value = bytes(line).rstrip(b'\r')
                if command == b'mac' and _address(value):
                    return value.decode('ascii')
                if command == b'peer?':
                    if value in (b'peer none', b'peer unavailable'):
                        return value[5:].decode('ascii')
                    if value.startswith(b'peer ') and _address(value[5:]):
                        return value[5:].decode('ascii')
                line.clear()
            elif len(line) < 256:
                line.extend(char)
        return None
    station = query(b'mac')
    if not station:
        raise ValueError('The selected adapter did not report an AAT station address.')
    return {'local': station, 'saved': query(b'peer?')}


def read_selected(identity, port):
    from caddx_legacy_serial import WindowsSerialPort
    if not any(row['id'] == identity and row['port'] == port for row in usb_ports()):
        raise ValueError('The selected USB adapter changed. Refresh the adapter list.')
    with WindowsSerialPort(port, baud=57600) as link:
        return read_console(link)
