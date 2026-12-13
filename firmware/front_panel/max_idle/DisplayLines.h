#pragma once
#include "StationMslMenu.h"
#include "PanelMenus.h"

// Wire IDs are shared with the receiver. The first three selectors refer
// to local Tracker state and therefore carry no values over the serial link.
class DisplayLines {
  using Message = StationMslMenu::Message;
  uint64_t pending=0;
  uint32_t sent=0, received=0;
  bool requested=false, configured=false, local=false;
  bool elevationCurrent=false;
  uint8_t ids[4]={4,7,8,5};
  uint8_t flags=0, mcs=0;
  unsigned mhz=0, mw=0;
  double metres=0;
public:
  void trackerChanged() {
    // Retain independent RF readings and cadence. A pending reply spans
    // the session boundary, so only its elevation is ineligible.
    flags &= ~2u;
    elevationCurrent=false;
  }
  const uint8_t *layout() const { return ids; }
  void select(const uint8_t *rows) {
    memcpy(ids,rows,4);
    local=configured=true;
    pending=0;
    requested=false;
    flags=0;
  }
  template<class Next, class Send>
  void poll(uint32_t now, Next next, Send send) {
    if(requested && now-sent<2000) return;
    Message m{};
    memcpy(m.magic,"MSL1",4);
    m.kind=local?17:15;
    if(local) memcpy(m.revision,ids,4);
    pending=next();
    if(!pending) pending=1;
    m.sequence=pending;
    m.crc=StationMslMenu::checksum(m);
    sent=now;
    requested=true;
    elevationCurrent=true;
    send(m);
  }
  bool reply(uint32_t now,const uint8_t *data,size_t size) {
    if(!pending || now-sent>=1000 || size!=sizeof(Message)) return false;
    Message m;
    memcpy(&m,data,size);
    if(memcmp(m.magic,"MSL1",4) || m.kind!=(local?18:16) || m.sequence!=pending ||
       StationMslMenu::checksum(m)!=m.crc) return false;
    const auto p=m.revision;
    if(local && memcmp(p,ids,4)) return false;
    for(int i=0;i<4;++i) if(p[i]>8) return false;
    for(int i=10;i<32;++i) if(p[i]) return false;
    const unsigned freq=p[6]+256u*p[7], power=p[8]+256u*p[9];
    if(p[4]>15 || p[5]==255 || (!(p[4]&1) && p[5]) ||
       !isfinite(m.metres) || fabs(m.metres)>StationMslMenu::limit ||
       (!(p[4]&2) && m.metres!=0) || bool(p[4]&4)!=bool(freq) ||
       (!(p[4]&8) && power)) return false;
    memcpy(ids,p,4);
    flags=elevationCurrent ? p[4] : (p[4] & ~2u);
    mcs=p[5]; metres=m.metres; mhz=freq; mw=power;
    pending=0;
    configured=true;
    received=now;
    return true;
  }
  bool selected() const { return configured; }
  using Labels=char[4][12];
  void format(Labels &out,uint32_t now,const char *mode,bool tracker,
              bool ready,bool linked,unsigned sources,bool forwarding) {
    if(now-received>=3500) flags=0;
    for(int i=0;i<4;++i){
      auto &s=out[i];
      switch(ids[i]){
        case 1: strcpy(s,!tracker||!ready?"AAT -":linked?"AAT OK":"AAT 0"); break;
        case 2: if(tracker) snprintf(s,sizeof s,"SRC %u",sources);
                else strcpy(s,"SRC -");
                break;
        case 3: strcpy(s,!tracker||!ready?"STREAM -":forwarding?"STREAM 1":"STREAM 0"); break;
        case 4: strcpy(s,!strcmp(mode,"NORMAL")?"NORMAL":!strcmp(mode,"RELAY")?"RELAY":"MODE -"); break;
        case 5: if(flags&1) snprintf(s,sizeof s,"MCS %u",unsigned(mcs));
                else strcpy(s,"MCS -");
                break;
        case 6: if(tracker && (flags&2)) snprintf(s,sizeof s,"MSL %ld",lround(metres));
                else strcpy(s,"MSL -");
                break;
        case 7: if(flags&4) snprintf(s,sizeof s,"%u MHZ",mhz);
                else strcpy(s,"FREQ -");
                break;
        case 8: if(flags&8) snprintf(s,sizeof s,"%u MW",mw);
                else strcpy(s,"POWER -");
                break;
        default: s[0]=0;
      }
    }
  }
};
