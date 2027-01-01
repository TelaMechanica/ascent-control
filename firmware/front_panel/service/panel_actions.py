"""Receiver-side menu transactions. All I/O runs outside the serial loop."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import struct
import time

READ, APPLY, QUERY = range(3)
READY, SELECTED, BLOCKED, WORKING, VERIFIED, FAILED = range(6)
MODE, MAPS, PICKER = 3, 12, 13
REQUEST = struct.Struct('<BBBBIQ')
RESPONSE = struct.Struct('<BBBBIQB24s24s24s')


def label(text):
    return bytes(c if 32 <= c < 127 else 63 for c in str(text or '').encode('ascii', 'replace')[:24])


def read_file(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_size > limit or st.st_uid!=os.geteuid()
                or st.st_mode & 0o022):
            raise ValueError('Invalid status file')
        data = f.read(limit + 1)
        if len(data) > limit:
            raise ValueError('Status too large')
        return data


@dataclass(frozen=True)
class Choice:
    identity: tuple
    active: str
    name: str
    detail: str
    state: int = READY


class Maps:
    def __init__(self, api):
        self.api = api

    def rows(self):
        doc = self.api.snapshot()
        if not doc['scan_complete']:
            raise ValueError('Incomplete storage scan')
        active = doc['active'] or 'None'
        rows = []
        for m in doc['maps']:
            storage = 'SD' if m['storage'] == 'sd' else 'Internal'
            state = SELECTED if m['active'] else READY if m['selectable'] else BLOCKED
            hint = {READY:'IN to review', SELECTED:'Active', BLOCKED:'Unavailable'}[state]
            identity = (m['id'], m['token'], m['storage'], doc['active_id'])
            rows.append(Choice(identity, active, str(int(m['id'])+1)+' '+m['name'], storage+' '+hint, state))
        return rows or [Choice((), active, '', 'No stored maps', BLOCKED)]

    def apply(self, choice):
        slot, token, storage, _ = choice.identity
        result = self.api.select(slot, token)
        if (not result['scan_complete'] or result['active_id'] != slot or not result['active']
                or not any(m['id']==slot and m['active'] and m['storage']==storage
                           for m in result['maps'])):
            raise ValueError('Map readback missing')
        return result['active']


def picker_request(line):
    from caddx_picker_runtime import parse
    deadline = time.monotonic() + (62 if line.startswith('SELECT ') else 2)
    with socket.create_connection(('127.0.0.1', 50126), timeout=1) as conn:
        conn.sendall(line.encode('ascii')+b'\n')
        data = bytearray()
        while len(data) <= 4096:
            conn.settimeout(max(0, deadline - time.monotonic()))
            part = conn.recv(4097-len(data))
            if not part:
                return parse(data.decode('ascii'))
            data.extend(part)
    raise ValueError('Invalid Picker reply')


class Rack:
    config = Path('/usrdata/ascent/widgets/picker/config.txt')
    fleet = Path('/factory/user_cfg.json')
    reserved = frozenset(':'.join([byte] * 4) for byte in ('00', 'FF'))

    def __init__(self, request=picker_request):
        self.request = request

    def rows(self):
        status = self.request('STATUS')
        if (status.get('result') != 'status' or not status['enabled'] or status['busy']
                or status['faulted'] or status.get('loaded') != 1):
            raise ValueError('Picker not ready')
        raw = read_file(self.config, 2048)
        fleet = json.loads(read_file(self.fleet, 1048576))
        members = set()
        for key, value in fleet.items():
            if (re.fullmatch(r'bb_mac_addr(?:_[0-9]+)?',key) and isinstance(value,list) and len(value)==4
                    and all(isinstance(b,str) and re.fullmatch(r'0[xX][0-9A-Fa-f]{1,2}',b) for b in value)):
                members.add(':'.join(f'{int(b,16):02X}' for b in value))
        lines = raw.decode('ascii').splitlines()
        if not lines or lines[0]!='ascent_picker_rt v1':
            raise ValueError('Invalid rack')
        choices = {}
        slots = []
        for line in lines:
            if line=='empty':
                slots.append(None)
                continue
            if not line.startswith('cell '):
                continue
            _, bb, name = line.split(' ', 2)
            if (not re.fullmatch(r'(?:[0-9A-F]{2}:){3}[0-9A-F]{2}',bb) or bb in choices
                    or bb in self.reserved or bb not in members):
                raise ValueError('Rack changed')
            if not re.fullmatch(r'[ -~]{1,23}',name):
                raise ValueError('Invalid short name')
            choices[bb] = name
            slots.append(bb)
        current = status['cur']
        if (len(slots)>8 or int(status.get('configured',status['active']))!=len(slots)
                or (current!=-1 and (not 0<=current<len(slots) or not slots[current]
                                    or slots[current]!=status['target']))
                or (current==-1 and status['target'] is not None)):
            raise ValueError('Picker slot mismatch')
        if len(choices) != status['active'] or not 2 <= len(choices) <= 8:
            raise ValueError('Refresh rack')
        active = choices.get(status['target'], 'None')
        stamp = hashlib.sha256(raw).digest()
        return [Choice((bb, stamp, status['target']), active, name, bb) for bb,name in choices.items()]

    def selected_name(self):
        # The runtime parser requires a verified transaction and matching
        # target/commanded BBID. A linked hint never authorizes this field.
        rows = self.rows()
        selected = [row for row in rows if row.identity[0] == row.identity[2]]
        if len(selected) != 1:
            return b''
        value = label(selected[0].name)
        return value if len(value) <= 11 else value[:10]+b'~'

    def apply(self, choice):
        target = choice.identity[0]
        result = self.request('SELECT BBID '+target)
        if result.get('result')!='verified':
            raise ValueError('Not verified')
        observed = self.request('STATUS')
        for s in (result, observed):
            if (s.get('target') != target or s.get('commanded') != target or s.get('phase')!=5
                    or s.get('busy') or s.get('faulted') or not s.get('enabled')):
                raise ValueError('Selection unconfirmed')
        if observed.get('result')!='status':
            raise ValueError('Missing status')
        return choice.name


def saved_role():
    settings = json.loads(read_file('/factory/fact_env.json', 1048576))
    mode = settings['stSetDev']['cur_mode']
    if type(mode) is int and mode in (0,2,3):
        return str(mode)
    return '?'


class Modes:
    def __init__(self, read, switch=None):
        self.read, self.switch = read, switch

    def rows(self):
        role, link, boot = self.read()
        active = {'0':'NORMAL','2':'RELAY','3':'RELAY'}.get(role,'?')
        rows = []
        for value, name in (('0','NORMAL'),('2','RELAY')):
            state, hint = READY, 'IN to review'
            if active==name:
                state, hint = SELECTED, 'Already active'
            elif active=='?' or not boot:
                state, hint = BLOCKED, 'Readback unavailable'
            elif link!='0':
                state, hint = BLOCKED, 'Disconnect aircraft'
            elif not self.switch:
                state, hint = BLOCKED, 'Stock action unavailable'
            rows.append(Choice((value,role,link,boot),active,name,hint,state))
        return rows

    def apply(self, choice):
        value, _, _, old_boot = choice.identity
        self.switch(value,choice.identity[1],old_boot)
        role, _, boot = self.read()
        if not boot or boot==old_boot or role!=value:
            raise ValueError('Mode unconfirmed')
        return choice.name


class Actions:
    """Serial loop dispatches one operation at a time on a dedicated worker."""
    def __init__(self, providers, clock=time.monotonic):
        self.providers, self.clock = providers, clock
        self.offer = self.result = None

    def handle(self, data):
        if len(data)!=REQUEST.size:
            return
        version, kind, verb, index, seq, token = REQUEST.unpack(data)
        if (version!=1 or not seq or index>=8 or verb>QUERY or kind not in (MODE,MAPS,PICKER)
                or (verb==READ) != (token==0)):
            return
        def reply(state, detail, active='', name='', count=0, ticket=token):
            return RESPONSE.pack(1,kind,state,index,seq,ticket,count,label(active),label(name),label(detail))
        if verb==QUERY:
            if self.result and self.result[:3]==(kind,index,token):
                return reply(*self.result[3:])
            return reply(FAILED,'Result unconfirmed')
        previous = self.offer
        self.offer = None
        if verb==APPLY and (not previous or previous[:3]!=(kind,index,token) or self.clock()>=previous[3]):
            return reply(FAILED,'Expired. IN to refresh')
        try:
            provider = self.providers[kind]
            rows = provider.rows()
            if not index<len(rows)<=8:
                return reply(FAILED,'Reopen to refresh')
            row = rows[index]
            if verb==READ:
                ticket = secrets.randbits(64) or 1
                if row.state==READY:
                    self.offer = (kind,index,ticket,self.clock()+8,row)
                return reply(row.state,row.detail,row.active,row.name,len(rows),ticket)
            if row!=previous[4] or row.state!=READY or self.clock()>=previous[3]:
                return reply(FAILED,'Changed. IN to refresh')
            active = provider.apply(row)
            self.result = (kind,index,token,VERIFIED,'Confirmed',active,row.name,len(rows))
            return reply(*self.result[3:])
        except Exception:
            if verb==READ:
                return reply(FAILED,{MAPS:'Mapster unavailable',PICKER:'Check Picker rack',MODE:'Mode unavailable'}[kind])
            return reply(FAILED,'Result unconfirmed')
