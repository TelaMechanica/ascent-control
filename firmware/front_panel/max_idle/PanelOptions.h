#pragma once
#include <stdint.h>
#include <string.h>

namespace panel_options {
constexpr uint8_t requestOpcode=0xf8, responseOpcode=0x78;
enum Status : uint8_t { Ok, Invalid, WrongPanel, OldBoot, Conflict, Storage, Identity };
enum class Read { Missing, Valid, Failed };
struct Values {
  uint8_t keys[5];
  uint8_t rows[4];
  bool valid() const {
    for(auto key:keys)
      if(key && key!=2 && key!=3 && key!=4 && key!=6 && key!=10 && key!=11 && key!=12 && key!=13) return false;
    for(auto row:rows) if(row>9) return false;
    return true;
  }
};
static_assert(sizeof(Values)==9,"wire options");
inline uint32_t get32(const uint8_t *p) {
  return uint32_t(p[0])<<24 | uint32_t(p[1])<<16 | uint32_t(p[2])<<8 | p[3];
}
inline void put32(uint8_t *p,uint32_t v) {
  for(int i=3;i>=0;--i) { p[i]=uint8_t(v); v>>=8; }
}
inline bool zero(const uint8_t *p,unsigned n) {
  while(n--) if(*p++) return false;
  return true;
}
// NVS protects the single blob with its own CRC. No telemetry is stored.
struct Record {
  uint8_t version=1, generation[4]{};
  Values values{};
  bool valid() const { return version==1 && get32(generation) && values.valid(); }
};
static_assert(sizeof(Record)==14,"persistent options");
class Controller {
  Record current;
  uint8_t station[6]{}, boot[8]{};
  bool healthy=false;
public:
  uint32_t generation() const {return get32(current.generation);}
  const Values &values() const {return current.values;}
  template<class Store>
  void begin(Store &store,const uint8_t *mac,const uint8_t *nonce,const Values &defaults) {
    memcpy(station,mac,6);
    memcpy(boot,nonce,8);
    current=Record{};
    current.values=defaults;
    Record saved;
    auto state=store.read(saved);
    healthy=state==Read::Missing || (state==Read::Valid && saved.valid());
    if(healthy && state==Read::Valid) current=saved;
  }
  template<class Store>
  Status process(Store &store,const uint8_t *p,const uint8_t *digest) {
    if(!digest || zero(station,6) || (station[0]&1) || zero(boot,8)) return Identity;
    if(!healthy) return Storage;
    if(p[0]!=1 || zero(p+2,8) || p[37]) return Invalid;
    if(p[1]==1) return zero(p+10,28) ? Ok : Invalid;
    if(p[1]!=2) return Invalid;
    if(memcmp(station,p+10,6)) return WrongPanel;
    if(memcmp(boot,p+16,8)) return OldBoot;
    if(get32(p+24)!=generation() || generation()==UINT32_MAX) return Conflict;
    Record next;
    memcpy(&next.values,p+28,sizeof(Values));
    if(!next.values.valid()) return Invalid;
    put32(next.generation,generation()+1);
    Record check;
    if(!store.write(next) || store.read(check)!=Read::Valid || memcmp(&check,&next,sizeof(next))) {
      // An uncertain commit must not be overwritten by another stale request.
      healthy=false;
      return Storage;
    }
    current=check;
    return Ok;
  }
  template<class Store>
  bool handle(Store &store,const uint8_t *p,size_t size,const uint8_t *digest,
              const uint8_t *legacyRows,uint8_t (&frame)[55]) {
    if(size!=38) return false;
    Status status=process(store,p,digest);
    uint8_t header[]={0xfe,0xef,responseOpcode,0,46,1,p[1]};
    memcpy(frame,header,sizeof header);
    auto out=frame+5;
    memcpy(out+2,p+2,8);
    memcpy(out+10,station,6);
    memcpy(out+16,boot,8);
    put32(out+24,generation());
    memcpy(out+28,&current.values,sizeof(Values));
    if(!generation() && legacyRows) memcpy(out+33,legacyRows,4);
    out[37]=status;
    if(digest) memcpy(out+38,digest,8);
    else memset(out+38,0,8);
    unsigned sum=0;
    for(unsigned i=0;i<46;++i) sum+=out[i];
    frame[51]=sum>>8; frame[52]=sum; frame[53]=13; frame[54]=10;
    return true;
  }
};
}
