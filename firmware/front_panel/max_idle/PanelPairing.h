#pragma once
#include <stdint.h>
#include <string.h>
#include <MatcChoice.h>

// Main-loop only. The ESP-NOW callback supplies timestamped observations via a queue.
namespace panel_pairing {
constexpr uint8_t requestOpcode=0xf7, replyOpcode=0x77;
enum Result : uint8_t { Ok, Invalid, Stale, Busy, Timeout, Radio, Storage, Uncertain };
enum Operation : uint8_t { Inspect=1, Replace=2 };
struct Message {
  uint8_t version, op, result, reserved;
  uint8_t transaction[8], challenge[8], panel[6], effective[6], candidate[6];
};
static_assert(sizeof(Message)==38,"Pairing wire format");
inline bool empty(const uint8_t *p,unsigned n) {
  while(n--) if(*p++) return false;
  return true;
}
inline bool usable(const uint8_t *p) { return matc::usablePeer(p); }

// Preserve the old NVS record (including the legacy bit) on any unverified write.
template<class Store>
Result persist(Store &store,const Message &m) {
  matc::Choice old{}, next{1,matc::Role::Forward,{},0,0}, check{};
  const auto prior=store.read(old);
  if(prior==matc::Record::Invalid) return Storage;
  if(prior==matc::Record::Data && (!matc::validChoice(old,matc::Role::Forward) ||
      !matc::samePeer(old.peer,m.effective))) return Stale;
  if(prior==matc::Record::Empty && !empty(m.effective,6)) return Stale;
  memcpy(next.peer,m.candidate,6);
  if(store.write(next) && store.read(check)==matc::Record::Data &&
     !memcmp(&next,&check,sizeof(next))) return Ok;
  if(prior==matc::Record::Data) store.write(old);
  else store.erase();
  if(store.read(check)!=prior || (prior==matc::Record::Data && memcmp(&check,&old,sizeof(old))))
    return Uncertain;
  return Storage;
}

template<class Adapter>
class Controller {
  Adapter &io;
  Message pending{};
  uint8_t challenge[8]{}, sequence=0;
  uint32_t issued=0, started=0, sent=0;
  bool active=false, uncertain=false;
  void reply(Message m,Result status) {
    m.result=status;
    memcpy(m.panel,io.local(),6);
    memcpy(m.effective,io.peer(),6);
    io.respond(m);
  }
  void finish(Result status) {
    active=false;
    if(status!=Ok) io.discard(pending.candidate);
    if(status==Uncertain) uncertain=true;
    reply(pending,status);
  }
  bool probe(uint32_t now) {
    sent=now;
    return io.probe(pending.candidate,++sequence);
  }
public:
  explicit Controller(Adapter &adapter):io(adapter){}
  void request(const uint8_t *data,unsigned size,uint32_t now,bool current) {
    if(size!=sizeof(Message))return;
    Message m{};
    memcpy(&m,data,sizeof(m));
    if(m.version!=1 || m.result || m.reserved || empty(m.transaction,8) ||
       (m.op!=Inspect && m.op!=Replace))return;
    if(active) { reply(m,Busy); return; }
    if(uncertain) { reply(m,Uncertain); return; }
    if(!current || !usable(io.local())) { reply(m,Radio); return; }
    if(!io.storageOk()) { reply(m,Storage); return; }
    if(m.op==Inspect) {
      if(!empty(m.challenge,8)||!empty(m.panel,6)||!empty(m.effective,6)||!empty(m.candidate,6)) {
        reply(m,Invalid); return;
      }
      io.randomBytes(challenge,sizeof(challenge));
      if(empty(challenge,sizeof(challenge))) { reply(m,Radio); return; }
      issued=now;
      memcpy(m.challenge,challenge,8);
      reply(m,Ok);
      return;
    }
    if(empty(challenge,8)||memcmp(m.challenge,challenge,8)||now-issued>=60000 ||
       !matc::samePeer(m.panel,io.local()) || !matc::samePeer(m.effective,io.peer())) {
      reply(m,Stale); return;
    }
    memset(challenge,0,sizeof(challenge));
    if(!usable(m.candidate)||matc::samePeer(m.candidate,m.panel)||
       matc::samePeer(m.candidate,m.effective)) { reply(m,Invalid); return; }
    if(!io.stage(m.candidate)) { reply(m,Radio); return; }
    active=true;
    pending=m;
    started=now;
    io.randomBytes(&sequence,1);
    if(!probe(now)) finish(Radio);
  }
  void poll(uint32_t now,bool current) {
    if(!active)return;
    if(!current || now-started>=4500) { finish(Timeout); return; }
    if(now-sent>=750 && !probe(now)) finish(Radio);
  }
  void ack(const uint8_t *mac,uint8_t seq,uint32_t received,uint32_t now,bool current) {
    if(!active || !current || now-started>=4500 || seq!=sequence ||
       !matc::samePeer(mac,pending.candidate) || received-sent>=750 || now-received>=750) return;
    if(!matc::samePeer(io.peer(),pending.effective)) { finish(Stale); return; }
    Result status=persist(io.store,pending);
    if(status==Ok) io.activate(pending.candidate);
    finish(status);
  }
};
}
