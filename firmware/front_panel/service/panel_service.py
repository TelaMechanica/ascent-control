"""Single Max UART owner. Optional providers publish data, never serial bytes."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack
import fcntl
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import secrets
import stat
import struct
import termios
import time
import zlib

from panel_actions import (Actions, Modes, Maps, Rack, MAPS, MODE, PICKER, APPLY, READ,
                           QUERY, WORKING, FAILED, REQUEST, RESPONSE, read_file, saved_role)
import panel_observations as observed
import panel_station as station
import panel_mode
from panel_quality import Quality

RUN = Path('/tmp/ascent-panel')
TRACKER = Path('/tmp/ascent-tracker')
BOOT = Path('/proc/sys/kernel/random/boot_id')
REPLIES = {1:(3,4,6),2:(5,6,7),8:(9,10),11:(10,12),13:(14,),15:(16,),17:(18,)}
ADMIN = {0x71:12,0x73:21,0x74:7,0x76:39,0x77:38,0x78:46}


def frame(op, data=b''):
    return b'\xfe\xef'+struct.pack('>BH',op,len(data))+data+struct.pack('>H',sum(data))+b'\r\n'


def protect(data):
    return data+struct.pack('<I',zlib.crc32(data))


class Decoder:
    def __init__(self):
        self.buf=bytearray()
        self.last=0

    def feed(self, data, now):
        if now-self.last>.25:
            self.buf.clear()
        self.last=now
        self.buf.extend(data)
        while len(self.buf)>=5:
            pos=self.buf.find(b'\xfe\xef')
            if pos<0:
                del self.buf[:-1]
                break
            del self.buf[:pos]
            if len(self.buf)<5:
                break
            op,n=struct.unpack_from('>BH',self.buf,2)
            if n!={0x72:57,0x79:20,0x33:0,3:0,**ADMIN}.get(op):
                del self.buf[0]
                continue
            if len(self.buf)<n+9:
                break
            payload=bytes(self.buf[5:5+n])
            if self.buf[:n+9]!=frame(op,payload):
                del self.buf[0]
                continue
            del self.buf[:n+9]
            yield op,payload


@contextmanager
def endpoint(path):
    with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as sock:
        sock.setblocking(False)
        # The exclusive service lock is held in a verified private directory.
        if os.path.lexists(path):
            old=path.lstat()
            if not stat.S_ISSOCK(old.st_mode) or old.st_uid!=os.geteuid():
                raise PermissionError('Unexpected endpoint')
            with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as probe:
                try:
                    probe.connect(str(path))
                except ConnectionRefusedError:
                    if not os.path.samestat(old,path.lstat()):
                        raise PermissionError('Endpoint changed')
                    path.unlink()
                else:
                    raise RuntimeError('Live endpoint')
        sock.bind(str(path))
        path.chmod(0o600)
        saved=path.lstat()
        try:
            yield sock
        finally:
            if path.exists() and os.path.samestat(saved,path.lstat()):
                path.unlink()


def management(client,data):
    if client=='panel-status.sock' and data==b'STAT?':
        return 0x71,b'',lambda r:r[:2]==b'\x01\x03'
    if client=='panel-pairing.sock' and data==b'PAIR?':
        return 0x73,b'',lambda r:r[0]==1
    if client=='panel-recovery.sock' and len(data)==9 and data[:5]==b'BOOT?':
        return 0x74,data[5:],lambda r:r[0]==1 and r[3:]==data[5:]
    if client=='panel-options.sock':
        if len(data)==4 and any(data):
            return 0x76,data,lambda r:r[3:7]==data
        if len(data)==38 and data[0]==1 and any(data[2:10]) and not data[37]:
            if ((data[1]==1 and not any(data[10:])) or
                (data[1]==2 and not data[10]&1 and any(data[10:16]) and any(data[16:24])
                 and station._valid_options(data[28:37]))):
                return 0x78,data,lambda r:r[:10]==data[:10]
    if client=='panel-peer.sock' and len(data)==38 and data[0]==1 and not any(data[2:4]) and any(data[4:12]):
        if ((data[1]==1 and not any(data[12:])) or
            (data[1]==2 and any(data[12:20]) and not (data[20]|data[26]|data[32])&1
             and any(data[20:26]) and any(data[32:]) and data[32:] not in (data[20:26],data[26:32]))):
            return 0x77,data,lambda r:r[:2]==data[:2] and r[4:12]==data[4:12]


def mode_state():
    role=panel_mode.active()
    doc=json.loads(read_file('/factory/fact_env.json',1048576))
    supported=doc['stSetBase']['bb_stb']
    if type(supported) is not int or supported not in (0,7):
        raise ValueError('Unsupported mode control')
    return role,observed.link(station),BOOT.read_text().strip()


def defaults():
    providers={MODE:Modes(mode_state,panel_mode.change), PICKER:Rack()}
    try:
        from panel_mapster import PanelMaps
    except ImportError:
        pass
    else:
        providers[MAPS]=Maps(PanelMaps())
    return Actions(providers)


class Service:
    def __init__(self, uart, *, actions=None, root=RUN, tracker=TRACKER, clock=time.monotonic):
        self.uart=uart
        self.clock=clock
        self.root=root
        self.worker=str(tracker/'panel-station.sock')
        self.tracks=str(tracker/'panel-track.sock')
        self.decoder=Decoder()
        self.local=station.Ground()
        self.rf=station.Ground()
        self.power=station.Ground()
        self.quality=Quality()
        self.level=None
        self.measured=-10
        self.setting=None
        self.last_setting=self.last_msl=self.last_name=-10
        self.msl=self.msl_query=None
        self.name=b''
        self.tracker_until=0
        self.needs_name=False
        self.actions=actions or defaults()
        self.pending={}
        self.admin={}
        self.jobs={}
        self.next={}
        self.epoch=0
        self.observation=(None,None)
        self.last_rf=-10
        self.last_poll=clock()
        self.task=None

    def send(self, data):
        # Single event loop, complete frames only. Abandon a stalled lease.
        end=self.clock()+.25
        while data:
            if self.clock()>=end or not select.select([], [self.uart], [], max(0,end-self.clock()))[1]:
                raise TimeoutError('Panel write timeout')
            n=os.write(self.uart,data)
            if n<=0:
                raise OSError('Serial link closed')
            data=data[n:]

    def station_reply(self, data):
        response=station.unpack(data)
        if not response:
            return
        kind,seq,value,revision=response
        pending=self.pending.get(seq)
        if not pending or self.clock()>=pending[0] or kind not in REPLIES[pending[1]]:
            return
        del self.pending[seq]
        if kind in (16,18):
            fields=bytearray(revision)
            frequency,power=self.observation if self.clock()-self.last_rf<2.5 else (None,None)
            if type(frequency) is int and 0<frequency<65535 and fields[4]&1:
                fields[4]|=4
                struct.pack_into('<H',fields,6,frequency)
            now=self.clock()
            if 6 in fields[:4] and self.msl is not None and now<self.tracker_until and now-self.last_msl<3:
                fields[4]|=2
                value=self.msl
            self.needs_name=9 in fields[:4]
            if self.needs_name and now-self.last_name<2.5:
                fields[10:10+len(self.name)]=self.name
            data=station.message(kind,seq,value,bytes(fields))
            # Keep the uncalibrated Ground code separate from physical mW.
            valid=type(power) is int and 0<=power<=255 and bool(fields[4]&1)
            unit,reading=(1,power) if valid else (0,0)
            if self.setting is not None and now-self.last_setting<2.5:
                unit,reading=2,self.setting&255
            self.send(frame(0xfa,protect(struct.pack('<QBB',seq,unit,reading))))
        self.send(frame(0xf2,data))

    def station_poll(self,data):
        req=station.unpack(data)
        if not req or req[0] not in REPLIES:
            return
        kind,seq=req[:2]
        now=self.clock()
        if seq in self.pending or len(self.pending)>=16:
            return
        self.last_poll=now
        self.pending[seq]=(now+(5 if kind in (1,2) else .95),kind)
        if kind in (15,17):
            # Receiver work always starts locally, even on an empty receiver.
            self.jobs[('poll',seq)]=self.pool.submit(self.local.handle,data)
            if (kind==15 or 6 in req[3][:4]) and now<self.tracker_until:
                nonce=secrets.randbits(64) or 1
                if nonce not in self.pending and self.ask(station.message(1,nonce)):
                    self.msl_query=(nonce,now+.9)
        elif kind in (8,11):
            if req[2] or any(req[3]):
                return
            if not self.ask(station.message(8,seq)):
                self.station_reply(station.message(10,seq))
        elif kind in (1,2):
            if not self.ask(data):
                self.station_reply(station.message(6,seq))
        else:
            del self.pending[seq]

    def ask(self,data):
        try:
            self.peer.sendto(data,self.worker)
            return True
        except OSError:
            return False

    def tracker_reply(self,data):
        response=station.unpack(data)
        if not response:
            return
        kind,seq,value,rev=response
        now=self.clock()
        if self.msl_query and seq==self.msl_query[0] and now<self.msl_query[1]:
            self.msl_query=None
            self.msl=value if kind==4 else None
            self.last_msl=now
            return
        pending=self.pending.get(seq)
        if not pending or now>=pending[0]:
            return
        if pending[1] in (8,11) and kind in (9,10) and not value and not any(rev):
            self.tracker_until=now+3.5 if kind==9 else 0
            if kind==9 and pending[1]==11:
                data=station.message(12,seq,revision=b'\xff\xff'+bytes(30))
            self.station_reply(data)
        elif pending[1] in (1,2) and kind in REPLIES[pending[1]]:
            if kind==5:
                self.msl=value
                self.last_msl=now
            self.station_reply(data)

    def action_reply(self,data):
        if data:
            self.send(frame(0xf9,protect(data)))

    def action(self,data):
        if protect(data[:-4])!=data:
            return
        payload=data[:-4]
        ver,page,verb,index,seq,token=REQUEST.unpack(payload)
        if ver!=1 or not seq or page not in (MODE,MAPS,PICKER) or index>=8:
            return
        if verb==QUERY and self.task and self.task[:3]==(page,index,token):
            result=self.task[3]
            if result:
                fields=list(RESPONSE.unpack(result))
                fields[4]=seq
                self.action_reply(RESPONSE.pack(*fields))
            else:
                self.action_reply(RESPONSE.pack(1,page,WORKING,index,seq,token,0,b'',b'',b'Working'))
            return
        if verb not in (READ,APPLY) or (verb==APPLY)!=bool(token):
            return
        if 'action' in self.jobs:
            self.action_reply(RESPONSE.pack(1,page,FAILED,index,seq,token,0,b'',b'',b'Busy. IN to refresh'))
            return
        if verb==APPLY:
            self.task=(page,index,token,None)
            self.action_reply(RESPONSE.pack(1,page,WORKING,index,seq,token,0,b'',b'',b'Working'))
        else:
            self.task=None
        self.jobs['action']=self.pool.submit(self.actions.handle,payload)

    def receive(self,op,data):
        if op==0x72:
            self.station_poll(data)
        elif op==0x79:
            self.action(data)
        elif op==3:
            if self.level is not None and self.clock()-self.measured<2.5:
                self.send(frame(0x83,bytes([self.level])))
        elif op==0x33 and 'reveal' not in self.jobs:
            self.jobs['reveal']=self.pool.submit(observed.wifi,True)
        elif op in self.admin:
            expires,sender,check=self.admin[op]
            if self.clock()<expires and check(data):
                del self.admin[op]
                try:
                    self.control.sendto(data,sender)
                except OSError:
                    pass

    def datagram(self,sock):
        data,sender=sock.recvfrom(130)
        if not sender:
            return
        if sock==self.peer:
            if sender==self.worker and len(data)==57:
                self.tracker_reply(data)
            elif (sender==self.tracks and len(data)==129 and data[0]==1 and any(data[1:5])
                  and 0<int.from_bytes(data[5:7],'little')<=3000 and not data[31] and 0<data[32]<=96):
                self.send(frame(0xf0,data))
        elif isinstance(sender,str) and Path(sender).parent==self.root:
            request=management(Path(sender).name,data)
            if request:
                op,payload,check=request
                if op not in self.admin or self.clock()>=self.admin[op][0]:
                    self.admin[op]=(self.clock()+(6 if op==0x77 else 1.5),sender,check)
                    self.send(frame(op|128,payload))

    def schedule(self):
        now=self.clock()
        self.pending={s:p for s,p in self.pending.items() if now<p[0]}
        if now-self.last_poll>=7:
            raise TimeoutError('Lost panel heartbeat')
        for name,future in list(self.jobs.items()):
            if not future.done():
                continue
            del self.jobs[name]
            try:
                result=future.result()
            except (OSError,ValueError,KeyError,TypeError,StopIteration,RuntimeError,ImportError,subprocess.SubprocessError):
                continue
            if name=='action':
                if self.task:
                    self.task=(*self.task[:3],result)
                else:
                    self.action_reply(result)
            elif name=='quality':
                self.level,self.measured=result,now
            elif name=='power':
                self.setting,self.last_setting=result,now
            elif name=='name':
                self.name,self.last_name=result,now
            elif name=='rf':
                self.observation=result
                self.last_rf=now
            elif name=='interfaces':
                self.network=result
            elif isinstance(name,tuple):
                if result:
                    self.station_reply(result)
            else:
                self.send(result)
        if self.network:
            self.send(self.network.pop(0))
        if self.needs_name and now>=self.next.get('name',0) and 'name' not in self.jobs:
            self.next['name']=now+1
            self.jobs['name']=self.pool.submit(Rack().selected_name)
        for name,delay,fn,args in (('quality',1.5,self.quality.read,()),('power',2,self.power.read_ground_tx_setting_dbm,()),('status',1,observed.status,(station,)),('rf',2,self.rf.read_rf,()),
                                   ('interfaces',2,observed.addresses,(self.epoch,)),('wifi',2,observed.wifi,())):
            if now>=self.next.get(name,0) and name not in self.jobs:
                self.next[name]=now+delay
                self.jobs[name]=self.pool.submit(fn,*args)
                if name=='interfaces':
                    self.epoch+=1

    def run(self, retained):
        self.root.mkdir(mode=0o700,exist_ok=True)
        st=self.root.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_mode&0o077 or st.st_uid!=os.geteuid():
            raise PermissionError('Panel directory not private')
        self.network=[]
        with ExitStack() as stack:
            lock=stack.enter_context((self.root/'service.lock').open('a'))
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.peer=stack.enter_context(endpoint(self.root/'tracker.sock'))
            self.control=stack.enter_context(endpoint(self.root/'panel-reply.sock'))
            self.pool=ThreadPoolExecutor(max_workers=7)
            stack.callback(self.pool.shutdown,wait=False,cancel_futures=True)
            while retained():
                ready=select.select([self.uart,self.peer,self.control],[],[],.02)[0]
                for source in ready:
                    if source==self.uart:
                        buf=os.read(self.uart,1024)
                        if not buf:
                            raise OSError('Disconnected panel')
                        for op,body in self.decoder.feed(buf,self.clock()):
                            self.receive(op,body)
                    else:
                        self.datagram(source)
                self.schedule()
