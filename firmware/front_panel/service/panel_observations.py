"""Read-only display data for the single Max panel connection."""
import ipaddress
import own_ap
import fcntl
import os
from pathlib import Path
import re
import socket
import subprocess
from panel_actions import read_file
from panel_mode import active as saved_role

AP_CONFIG = '/tmp/ascent_hostapd.conf'
CLIENT_CONFIG = '/usrdata/ascent/netrunner/wpa.conf'


def crc(data):
    value=0
    for byte in data:
        value ^= byte
        for _ in range(8):
            value=((value<<1) ^ (7 if value & 128 else 0)) & 255
    return value


def line(body):
    return body+b'*%02X\n' % crc(body)


def addresses(epoch, output=None):
    if output is None:
        binary = next((p for p in ('/usr/sbin/ip','/sbin/ip','/bin/ip','/usr/bin/ip') if os.access(p,os.X_OK)),None)
        if not binary:
            raise OSError('Missing interface reader')
        output=subprocess.check_output([binary,'-o','addr','show'],timeout=.5,stderr=subprocess.DEVNULL)
    rows=set()
    for raw in output.splitlines():
        items=raw.split()
        if len(items)<4 or items[2] not in (b'inet',b'inet6'):
            continue
        name=items[1]
        if not re.fullmatch(rb'[\w.@-]{1,15}',name):
            continue
        address=ipaddress.ip_interface(items[3].decode('ascii')).ip
        rows.add((name,str(address).encode('ascii')))
    if len(rows)>64:
        raise ValueError('Too many addresses')
    return [line(b'~N%04X,%02X,%02X,%s,%s'%(epoch&65535,i,len(rows),name,ip))
            for i,(name,ip) in enumerate(sorted(rows) or [(b'',b'')])]


def netrunner_owner():
    owners=[]
    for file in Path('/proc').glob('[0-9]*/cmdline'):
        try:
            args=file.read_bytes()[:2048].split(b'\0')
        except OSError:
            continue
        exe=args[0].rsplit(b'/',1)[-1]
        if exe==b'hostapd':
            for config in own_ap.CTRL:
                if config.encode() in args[1:]:
                    owners.append(('A',file.parent.name,config))
        if exe==b'wpa_supplicant' and any(a in args[1:] for a in
                (CLIENT_CONFIG.encode(),b'-c'+CLIENT_CONFIG.encode())):
            owners.append(('C',file.parent.name))
    return owners[0] if len(owners)==1 else ('?',None)


def wifi_status(state, config=AP_CONFIG):
    endpoint={'A':own_ap.CTRL[config],'C':'/tmp/ascent_wpa_ctrl/wlan0'}[state]
    with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as sock:
        sock.settimeout(.35)
        sock.bind('')
        sock.connect(endpoint)
        sock.send(b'STATUS')
        text=sock.recv(8193)
    if len(text)>8192:
        raise ValueError('Oversized status')
    fields=dict(row.split(b'=',1) for row in text.splitlines() if b'=' in row)
    if state=='A' and fields.get(b'state')==b'ENABLED':
        return fields.get(b'ssid[0]')
    if state=='C' and fields.get(b'wpa_state')==b'COMPLETED':
        return fields.get(b'ssid')


def wifi(reveal=False):
    owner=netrunner_owner()
    state=owner[0]
    if state=='?':
        if not Path('/usrdata/ascent/netrunner/boot.conf').exists():
            return line(b'~WI2,,')
        return line(b'~W?2,,')
    name=wifi_status(state,owner[2] if state=="A" else AP_CONFIG)
    if not name or len(name)>32 or netrunner_owner()!=owner:
        return line(b'~WT2,,')
    secret=b''
    flag=b'0' if state=='A' else b'2'
    if reveal and state=='A':
        # Never read client configuration. Refuse duplicate fields, changed
        # network ownership and stale saved credentials.
        try:
            secret=own_password('show')
            if netrunner_owner()!=owner or wifi_status(state,owner[2])!=name:
                raise ValueError('AP changed')
        except (ValueError,OSError):
            secret=b''
        flag=b'1'
    return line(b'~W'+state.encode()+flag+b','+name.hex().upper().encode()+b','+secret.hex().upper().encode())


def link(station):
    mcs,bars=station.read_ground_status()
    return '2' if mcs is not None else '0' if bars==0 else '?'


def status(station):
    try:
        role=saved_role()
    except (OSError,KeyError,TypeError,ValueError):
        role='?'
    try:
        state=link(station)
    except (OSError,ValueError):
        state='?'
    body=b'!AC4'+role.encode()+state.encode()
    return body+b'%02X\n'%crc(body)


def active_ap():
    owner=netrunner_owner()
    if owner[0]!='A':
        raise ValueError('No receiver hotspot')
    config=owner[2]
    name=wifi_status('A',config)
    if not name or netrunner_owner()!=owner:
        raise ValueError('Hotspot unavailable')
    return owner,own_ap.identity(config,read_file(config,65536),name)


def own_password(action, secret=None):
    folder=Path('/usrdata/ascent/panel-settings')
    if action=='save':
        folder.mkdir(mode=0o700,exist_ok=True)
    fd=os.open(folder,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX)
        if action=='show':
            return own_ap.reveal(fd,active_ap)
        if action=='save':
            own_ap.remember(fd,active_ap,secret)
        elif action=='clear':
            own_ap.forget(fd)
        else:
            raise ValueError('Unsupported action')
    finally:
        os.close(fd)
