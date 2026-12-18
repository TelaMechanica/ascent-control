"""Read the existing Max display level without acquiring a second UI channel.

Based on the reviewed Max 19.2.17 periodic decoder and capture_max_rf from
eb57b01. Keep only one bounded, in-memory window from the paired processes.
"""
from functools import reduce
from hashlib import file_digest
from operator import xor
from pathlib import Path
import socket
import struct
import time

import panel_station as station

UI_SHA256='3230408b80f8f94f0b1ae392ecfd28045291a4aae481b306fa3064b6c7b5eb01'
UI_PORT=2765
ETH_P_IP=0x0800


def ground_payload(packet, source_port):
    if len(packet) < 40 or packet[0] >> 4 != 4 or packet[9] != socket.IPPROTO_TCP:
        return None
    ip_header = (packet[0] & 15) * 4
    total, = struct.unpack_from("!H", packet, 2)
    fragment, = struct.unpack_from("!H", packet, 6)
    if ip_header < 20 or not ip_header + 20 <= total <= len(packet) or fragment & 0x3FFF:
        return None
    if packet[12:20] != b"\x7f\x00\x00\x01" * 2:
        return None
    sport, dport, sequence = struct.unpack_from("!HHI", packet, ip_header)
    tcp_header = (packet[ip_header + 12] >> 4) * 4
    flags = packet[ip_header + 13]
    payload_start = ip_header + tcp_header
    if (sport != source_port or dport != UI_PORT or tcp_header < 20
            or not payload_start < total or flags & 0x07):
        return None
    return sequence, packet[payload_start:total]


def sockets(proc):
    result=set()
    for entry in (proc/'fd').iterdir():
        try:
            result.add(entry.readlink().name)
        except FileNotFoundError:
            continue
    return result


def identify():
    ground=station._ground_identity()
    if not ground:
        raise ValueError('No unique Ground process')
    ui=[p.parent for p in Path('/proc').glob('[0-9]*/exe')
        if p.resolve()==Path('/ar8030soc/GlassesUI')]
    if len(ui)!=1:
        raise ValueError('No unique UI')
    ui=ui[0]
    gnd=ground[0].parent
    owners=sockets(gnd),sockets(ui)
    endpoint=f'0100007F:{UI_PORT:04X}'
    local,reverse={},{}
    for line in (gnd/'net/tcp').read_text().splitlines()[1:]:
        cols=line.split()
        if len(cols)<10 or cols[3]!='01':
            continue
        src,dst=cols[1:3]
        key='socket:['+cols[9]+']'
        if dst==endpoint and src.startswith('0100007F:') and key in owners[0]:
            local[src]=key
        if src==endpoint and key in owners[1]:
            reverse[dst]=key
    pair=local.keys()&reverse.keys()
    if len(pair)!=1:
        raise ValueError('Ambiguous display channel')
    peer=pair.pop()
    exe=ui/'exe'
    st=exe.stat()
    starts=tuple((path/'stat').read_bytes().rsplit(b')',1)[-1].split()[19] for path in (gnd,ui))
    return (ground,(exe,st.st_dev,st.st_ino,st.st_size,st.st_ctime_ns),
            starts,local[peer],reverse[peer],int(peer.split(':')[1],16))


def level(segments):
    # Reassemble the exact TCP byte sequence. Never average or scale MCS.
    if not segments:
        return
    start=min(s for s,_ in segments)
    stream=bytearray()
    for seq,data in sorted(segments):
        offset=seq-start
        if offset>len(stream):
            return
        overlap=min(len(data),len(stream)-offset)
        if stream[offset:offset+overlap]!=data[:overlap]:
            return
        stream.extend(data[overlap:])
    position=stream.find(b'\x8e\x25')
    last=quality=None
    while position>=0 and position+8<=len(stream):
        header=stream[position:position+8]
        size=int.from_bytes(header[6:],'little')
        end=position+8+size
        if header[:2]!=b'\x8e\x25':
            return
        if end>len(stream):
            break
        if reduce(xor,stream[position+3:end],0)!=header[2]:
            return
        body=stream[position+8:end]
        if header[4:6]==b'\x01\x00' and body[:1]==b'\x01':
            if size!=301:
                return
            bars,_,linked=struct.unpack_from('<III',body,1)
            elapsed=struct.unpack_from('<I',body,177)[0]
            if linked!=1 or bars>4:
                return
            if last is not None:
                if not 0<(elapsed-last)&0xffffffff<3000:
                    return
                quality=bars
            last=elapsed
        position=end
    return quality


class Quality:
    verified=None

    def read(self):
        if not hasattr(socket,'AF_PACKET'):
            return
        identity=identify()
        if self.verified!=identity[:2]:
            for image,digest in zip(identity[:2],(station.MAX_19_2_17_GROUND_SHA256,UI_SHA256)):
                with image[0].open('rb') as binary:
                    if file_digest(binary,'sha256').hexdigest()!=digest:
                        return
            if identify()!=identity:
                return
            self.verified=identity[:2]
        peer=station._linked_pair()
        if not peer:
            return
        segments=[]
        with socket.socket(socket.AF_PACKET,socket.SOCK_DGRAM,socket.htons(ETH_P_IP)) as reader:
            reader.bind(('lo',ETH_P_IP))
            end=time.monotonic()+1.2
            size=0
            while (remaining:=end-time.monotonic())>0:
                reader.settimeout(remaining)
                try:
                    packet,addr=reader.recvfrom(65535)
                except TimeoutError:
                    break
                if addr[2]!=socket.PACKET_HOST:
                    continue
                result=ground_payload(packet,identity[-1])
                if result is None:
                    continue
                seq,data=result
                if not segments:
                    origin=seq
                size+=len(data)
                if size>65536 or len(segments)>=256:
                    return
                segments.append((((seq-origin+2**31)%2**32)-2**31,data))
        if identify()==identity and station._linked_pair()==peer:
            return level(segments)
