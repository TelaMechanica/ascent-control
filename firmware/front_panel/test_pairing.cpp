#include <cassert>
#include "max_idle/PanelPairing.h"
using namespace panel_pairing;
const uint8_t station[]={2,1,2,3,4,5}, oldPeer[]={2,2,3,4,5,6}, replacement[]={2,3,4,5,6,7};
struct Memory {
  matc::Choice value{};
  unsigned writes=0;
  int fail=0;
  matc::Record read(matc::Choice &out) {
    if(writes && fail) { --fail; return matc::Record::Invalid; }
    out=value;
    return value.version?matc::Record::Data:matc::Record::Empty;
  }
  bool write(matc::Choice v){ ++writes; value=v; return true; }
  bool erase(){value={};return true;}
};
struct Host {
  Memory store;
  Message response{};
  uint8_t address[6]{},nonce=1,seq=0;
  unsigned staged=0,discarded=0,activated=0;
  bool online=true;
  const uint8_t *local(){return station;}
  const uint8_t *peer(){return address;}
  void respond(Message m){response=m;}
  void randomBytes(uint8_t *p,int n){memset(p,++nonce,n);}
  bool storageOk(){return true;}
  bool stage(const uint8_t *){++staged;return online;}
  bool probe(const uint8_t *,uint8_t n){seq=n;return true;}
  void discard(const uint8_t *){++discarded;}
  void activate(const uint8_t *p){memcpy(address,p,6);++activated;}
  Controller<Host> control;
  Host(bool paired):control(*this) {
    if(paired){
      memcpy(address,oldPeer,6);
      store.value={1,matc::Role::Forward,{},0,1};
      memcpy(store.value.peer,address,6);
    }
  }
  void send(Message m,uint32_t t){control.request(reinterpret_cast<uint8_t*>(&m),sizeof(m),t,true);}
  Message inspect(uint32_t t=100) {
    Message m{};
    m.version=1; m.op=Inspect; m.transaction[0]=1;
    send(m,t);
    m=response; m.op=Replace; m.transaction[0]=2;
    memcpy(m.candidate,replacement,6);
    return m;
  }
};
int main(){
  for(int paired=0;paired<2;++paired){
    Host h(paired);
    auto m=h.inspect();
    assert(!h.store.writes && !h.staged && !m.result);
    auto stale=m;
    m=h.inspect(101);
    h.send(stale,102);
    assert(h.response.result==Stale && !h.staged);
    stale=m; stale.panel[1]^=1;
    h.send(stale,103);
    assert(h.response.result==Stale && !h.staged);
    stale=m; stale.effective[1]^=1;
    h.send(stale,104);
    assert(h.response.result==Stale && !h.staged);
    h.send(m,105);
    h.send(m,106);
    assert(h.response.result==Busy && h.staged==1);
    h.control.ack(oldPeer,h.seq,107,107,true);
    h.control.ack(replacement,h.seq+1,107,107,true);
    h.control.ack(replacement,h.seq,104,107,true);
    assert(!h.store.writes && !h.activated);
    h.control.ack(replacement,h.seq,110,111,true);
    assert(h.activated==1 && h.response.result==Ok && h.response.transaction[0]==2);
    assert(matc::samePeer(h.response.effective,replacement));
    matc::ChoiceMemory<Memory> reboot(matc::Role::Forward,h.store);
    assert(reboot.loadSaved() && matc::samePeer(reboot.current.peer,replacement));
    h.send(m,112);
    assert(h.response.result==Stale && h.store.writes==1);
    for(int failure=1;failure<=2;++failure){
      Host f(paired);
      auto old=f.store.value;
      f.store.fail=failure;
      f.send(f.inspect(),105);
      f.control.ack(replacement,f.seq,112,113,true);
      assert(f.response.result==(failure==1?Storage:Uncertain));
      assert(!f.activated && f.discarded && !memcmp(&old,&f.store.value,sizeof(old)));
      if(failure==2) { f.inspect(); assert(f.response.result==Uncertain); }
    }
    Host lost(paired);
    m=lost.inspect();
    lost.send(m,60100);
    assert(lost.response.result==Stale && !lost.staged);
    lost.send(lost.inspect(0xfffffff0u),0xfffffff5u);
    lost.control.poll(900,true);
    lost.control.poll(4500,true);
    assert(lost.response.result==Timeout && !lost.store.writes && lost.discarded==1);
    lost.control.ack(replacement,lost.seq,4501,4501,true);
    assert(!lost.activated);
    lost.send(lost.inspect(5000),5010);
    lost.control.poll(5011,false);
    assert(lost.response.result==Timeout && !lost.store.writes);
    lost.online=false;
    lost.send(lost.inspect(5100),5110);
    assert(lost.response.result==Radio && !lost.store.writes);
  }
}
