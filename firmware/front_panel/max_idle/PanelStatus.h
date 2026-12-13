#pragma once
#include <string.h>
#include "StatusWire.h"
namespace panel {
struct Status {
  char role='?', link='?';
  int quality=-1;
  unsigned pos=0;
  char buffer[9]{};
  uint32_t snapshot=0, measured=0, sent=0;
  bool pending=false;
  void expire(uint32_t now) {
    if (now-snapshot>=4500) { role=link='?'; quality=-1; pending=false; }
    if (now-measured>=3500) quality=-1;
    if (now-sent>=500) pending=false;
  }
  void feed(uint8_t c,uint32_t now) {
    if(c=='!') pos=0;
    else if(!pos) return;
    buffer[pos++]=c;
    if(pos!=sizeof(buffer)) return;
    pos=0;
    char r=buffer[4], l=buffer[5], expected[9];
    status_packet(expected,r,l);
    if(memcmp(expected,buffer,9) || !r || !l || !strchr("023?",r) || !strchr("012?",l)) return;
    if (link!=l || role!=r) { quality=-1; pending=false; }
    role=r; link=l; snapshot=now;
  }
  bool request(uint32_t now) {
    if(link!='2' || now-sent<1000) return false;
    sent=now; pending=true; return true;
  }
  void reply(uint8_t level, uint16_t length,uint32_t now) {
    if(!pending || link!='2' || now-sent>=500) return;
    pending=false;
    if(length==1 && level<=4) { measured=now; quality=level; }
  }
  const char *mode() const { return role=='0'?"NORMAL":(role=='2'||role=='3')?"RELAY":"?"; }
  int bars() const { return link=='0'?0:link=='2'?quality:-1; }
};
}
