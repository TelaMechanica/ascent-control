#pragma once
#include <stdint.h>
#include <string.h>

namespace menus {
inline uint32_t panelCrc(const uint8_t *p,unsigned n) {
  uint32_t crc=~0u;
  while(n--) {
    crc^=*p++;
    for(int bit=0;bit<8;++bit) crc=(crc>>1)^((crc&1)?0xedb88320u:0u);
  }
  return ~crc;
}
inline bool checksummed(const uint8_t *p,unsigned size) {
  if(size<4) return false;
  uint32_t expected;
  memcpy(&expected,p+size-4,4);
  return expected==panelCrc(p,size-4);
}
// One row at a time. A token binds the proposed change to the receiver's
// snapshot. Progress polls never repeat an Apply, even after a lost reply.
struct Action {
  enum State : uint8_t { Ready, Selected, Blocked, Working, Verified, Failed, Loading };
  uint8_t kind=0, index=0, count=0;
  State state=Loading;
  uint32_t counter=0, pending=0, sent=0, seen=0, reviewAt=0, started=0;
  uint64_t token=0;
  bool dirty=false, review=false, applying=false;
  char active[25]{}, choice[25]{}, detail[25]{};
  void clear() {
    auto sequence=counter;
    *this=Action{};
    counter=sequence;
  }
  void open(uint8_t page,uint8_t row=0) {
    clear(); kind=page; index=row; dirty=true;
  }
  void move(int delta) {
    if(applying || !count) return;
    open(kind,(index+count+delta)%count);
  }
  void press(uint32_t now) {
    if(applying || pending) return;
    if(state!=Ready || !token || now-seen>=8000) { open(kind,index); return; }
    if(!review || now-reviewAt>=5000) { review=true; reviewAt=now; return; }
    review=false; applying=true; started=now; dirty=true; state=Working;
  }
  void tick(uint32_t now) {
    if(!kind) return;
    if(review && now-reviewAt>=5000) review=false;
    if((pending && now-sent>=4000) || (applying && now-started>=75000)) {
      strcpy(detail,applying?"Result unconfirmed":"Service unavailable");
      pending=0; token=0; state=Failed; applying=review=dirty=false;
      active[0]=0;
    }
    if(!pending && !applying && !review && state!=Loading && state!=Failed &&
       now-seen>=4000) dirty=true;
  }
  template<class Port> void send(Port &port,uint32_t now) {
    if(!kind || pending || (!dirty && !(applying && now-seen>=500))) return;
    uint8_t frame[29]={0xfe,0xef,0x79,0,20,1,kind,uint8_t(applying?(dirty?1:2):0),index};
    if(!++counter) ++counter;
    pending=counter;
    memcpy(frame+9,&pending,4);
    if(applying) memcpy(frame+13,&token,8);
    uint32_t crc=panelCrc(frame+5,16);
    memcpy(frame+21,&crc,4);
    uint16_t sum=0;
    for(int i=5;i<25;++i) sum+=frame[i];
    frame[25]=sum>>8;frame[26]=sum;frame[27]=13;frame[28]=10;
    sent=now; dirty=false;
    port.write(frame,sizeof frame);
  }
  bool reply(const uint8_t *p,unsigned size,uint32_t now) {
    if(!pending || now-sent>=4000 || size!=93 || !checksummed(p,size) || p[0]!=1 || p[1]!=kind ||
       p[2]>Failed || p[3]!=index || memcmp(p+4,&pending,4) ||
       p[16]>8 || (p[16] && index>=p[16])) return false;
    uint64_t id; memcpy(&id,p+8,8);
    if(applying ? id!=token || p[2]<Working :
       (p[2]==Working || p[2]==Verified || (p[2]==Ready && (!id || !p[16])))) return false;
    for(int i=17;i<89;++i) if(p[i] && (p[i]<32 || p[i]>126)) return false;
    memcpy(active,p+17,24); memcpy(choice,p+41,24); memcpy(detail,p+65,24);
    token=id; pending=0; seen=now; state=State(p[2]); count=p[16];
    applying=state==Working;
    return true;
  }
};
}
