// Simulated transport and storage. Compile the production UART parser and ESP callback path.
#include <cassert>
#include <cstring>
#include <cstdio>
#include <deque>
#include <vector>
#include <MatcChoice.h>
#include <MatcWire.h>
#include "max_idle/BootGate.h"
namespace matc {
static Choice saved{};
struct ChoiceNvs {
  const char *key;
  Record read(Choice &v){v=saved;return v.version?Record::Data:Record::Empty;}
  bool write(const Choice &v){saved=v;return true;}
  bool erase(){saved={};return true;}
};
}
static uint32_t tick=1000;
static const uint8_t localMac[]={2,0,0,0,0,1}, remoteMac[]={2,0,0,0,0,2};
static matc::Presence probe{};
static std::vector<uint8_t> response;
struct HardwareSerial {
  void write(const uint8_t *p,size_t size){response.assign(p,p+size);}
} Serial1;
struct Wifi { bool mode(int){return true;} } WiFi;
enum { ESP_OK, WIFI_STA, WIFI_SECOND_CHAN_NONE, WIFI_IF_STA, ESP_MAC_WIFI_STA };
struct esp_now_peer_info_t {uint8_t peer_addr[6]; int channel,ifidx;};
uint32_t millis(){return tick;}
int esp_random(){return 42;}
void esp_fill_random(void *p,size_t n){static uint8_t id=1;memset(p,++id,n);}
int esp_wifi_set_channel(int,int){return 0;}
int esp_now_init(){return 0;}
int esp_now_add_peer(esp_now_peer_info_t*){return 0;}
int esp_now_del_peer(const uint8_t*){return 0;}
template<typename F> int esp_now_register_recv_cb(F){return 0;}
int esp_read_mac(uint8_t *p,int){memcpy(p,localMac,6);return 0;}
int esp_wifi_get_mac(int,uint8_t *p){return esp_read_mac(p,0);}
int esp_now_send(const uint8_t *mac,const uint8_t *p,size_t n){
  assert(!memcmp(mac,remoteMac,6) && n==sizeof(probe));
  memcpy(&probe,p,n);
  return 0;
}
struct Queue {size_t size;std::deque<std::vector<uint8_t>> rows;};
using QueueHandle_t=Queue*;
QueueHandle_t xQueueCreate(int,size_t size){static Queue q; q.size=size;return &q;}
const int pdTRUE=1;
void xQueueSend(Queue *q,const void *p,int){
  auto data=static_cast<const uint8_t*>(p);
  q->rows.emplace_back(data,data+q->size);
}
int xQueueReceive(Queue *q,void *p,int){
  if(q->rows.empty())return 0;
  memcpy(p,q->rows.front().data(),q->size);q->rows.pop_front();return 1;
}
#include "max_idle/PairingRadio.h"
#include "max_idle/TrackerProvider.h"
using namespace panel_pairing;
Message readback(){
  boot::FrameReader reader;
  boot::Reply out;
  bool done=false;
  for(uint8_t b:response)done=reader.feed(b,tick,out);
  assert(done && out.opcode==0x77 && out.length==38);
  Message result{};
  memcpy(&result,out.nonce,sizeof(result));
  response.clear();
  return result;
}
int main(int argc,char**){
  begin();
  tracker_radio::beginRadio();
  assert(!tracker_radio::ready && tracker_radio::radioOnline);
  if(argc==2){
    boot::FrameReader frames;
    boot::Reply packet;
    for(int b;(b=getchar())!=EOF;){
      if(!frames.feed(b,tick,packet))continue;
      assert(packet.opcode==requestOpcode && packet.length==sizeof(Message));
      controller.request(packet.nonce,packet.length,++tick,true);
      if(response.empty()){
        matc::PresenceAck event{matc::presenceAckTag,matc::version,probe.sequence};
        tracker_radio::receiveRadio(remoteMac,reinterpret_cast<uint8_t*>(&event),sizeof(event));
        poll(true);
      }
      assert(response.size()==47);
      fwrite(response.data(),1,response.size(),stdout);
      fflush(stdout);
      response.clear();
    }
    return 0;
  }
  Message msg{};
  msg.version=1;msg.op=Inspect;msg.transaction[0]=77;
  auto send=[&](){controller.request(reinterpret_cast<uint8_t*>(&msg),sizeof(msg),tick,true);};
  send();
  msg=readback();
  assert(!msg.result && msg.transaction[0]==77 && !memcmp(msg.panel,localMac,6));
  assert(empty(msg.effective,6) && !empty(msg.challenge,8));
  msg.op=Replace;msg.transaction[0]=78;
  memcpy(msg.candidate,remoteMac,6);
  send();
  assert(response.empty() && !matc::saved.version && !probe.forwarding);
  matc::PresenceAck ack{matc::presenceAckTag,matc::version,probe.sequence};
  tracker_radio::receiveRadio(remoteMac,reinterpret_cast<uint8_t*>(&ack),sizeof(ack));
  assert(!matc::saved.version);
  ++tick;poll(true);
  Message done=readback();
  assert(done.result==Ok && done.transaction[0]==78 && !memcmp(done.effective,remoteMac,6));
  assert(tracker_radio::ready && !tracker_radio::refreshLink());
  tracker_radio::sendPresence(tick);
  ack.sequence=probe.sequence;
  tracker_radio::receiveRadio(remoteMac,reinterpret_cast<uint8_t*>(&ack),sizeof(ack));
  ++tick;poll(true);
  assert(tracker_radio::refreshLink());
  send();
  assert(readback().result==Stale);
  tracker_radio::beginRadio();
  assert(!memcmp(tracker_radio::peerMac,remoteMac,6));
}
