#pragma once
#include <Arduino.h>
#include <esp_system.h>
#include <MatcWire.h>
#include "PanelPairing.h"

namespace panel_pairing {
struct Observation {
  uint8_t sender[6];
  matc::PresenceAck ack;
  uint32_t at;
};
static QueueHandle_t observations=nullptr;
inline void queueAck(const uint8_t *sender,const uint8_t *data,int size) {
  if(!observations || !sender || !data || size!=sizeof(matc::PresenceAck))return;
  Observation o{};
  memcpy(o.sender,sender,6);
  memcpy(&o.ack,data,sizeof(o.ack));
  o.at=millis();
  if(matc::valid(o.ack))xQueueSend(observations,&o,0);
}
}

#define MATC_RUNTIME_PAIRING
#include "TrackerRadio.h"

namespace panel_pairing {
struct RadioAdapter {
  matc::ChoiceNvs store{"max-forward"};
  uint8_t station[6]{};
  const uint8_t *local() const {return station;}
  const uint8_t *peer() const {return tracker_radio::peerMac;}
  bool storageOk() const {return !tracker_radio::forwardingSaveFailed;}
  void randomBytes(uint8_t *out,unsigned n){esp_fill_random(out,n);}
  void respond(const Message &msg) {
    uint8_t frame[sizeof(Message)+9]={0xfe,0xef,replyOpcode,0,sizeof(Message)};
    memcpy(frame+5,&msg,sizeof(msg));
    unsigned sum=0;
    for(unsigned i=5;i<sizeof(frame)-4;++i)sum+=frame[i];
    frame[sizeof(frame)-4]=sum>>8;
    frame[sizeof(frame)-3]=sum;
    frame[sizeof(frame)-2]=13;
    frame[sizeof(frame)-1]=10;
    tracker_radio::panel.write(frame,sizeof(frame));
  }
  bool stage(const uint8_t *mac) {
    if(!tracker_radio::radioOnline || !observations)return false;
    esp_now_peer_info_t config{};
    memcpy(config.peer_addr,mac,6);
    config.channel=matc::channel;
    config.ifidx=WIFI_IF_STA;
    return esp_now_add_peer(&config)==ESP_OK;
  }
  bool probe(const uint8_t *mac,uint8_t seq) {
    const matc::Presence packet{matc::presenceTag,matc::version,0,0,seq};
    return esp_now_send(mac,reinterpret_cast<const uint8_t*>(&packet),sizeof(packet))==ESP_OK;
  }
  void discard(const uint8_t *mac){esp_now_del_peer(mac);}
  void activate(const uint8_t *mac) {
    using namespace tracker_radio;
    if(usable(peerMac))discard(peerMac);
    peerAckAt.store(0);
    sources.setStreaming(false);
    memcpy(peerMac,mac,6);
    ready=true;
    // Require the new peer to acknowledge a regular heartbeat before delivery.
  }
};
static RadioAdapter adapter;
static Controller<RadioAdapter> controller(adapter);
inline void begin(){
  observations=xQueueCreate(12,sizeof(Observation));
  if(esp_read_mac(adapter.station,ESP_MAC_WIFI_STA)!=ESP_OK)memset(adapter.station,0,6);
}
inline void poll(bool current) {
  Observation o{};
  for(unsigned i=0;observations && i<12 && xQueueReceive(observations,&o,0)==pdTRUE;++i){
    uint32_t now=millis();
    if(now-o.at>=750)continue;
    if(matc::samePeer(o.sender,adapter.peer()))
      tracker_radio::receiveAck(o.sender,reinterpret_cast<uint8_t*>(&o.ack),sizeof(o.ack));
    else controller.ack(o.sender,o.ack.sequence,o.at,now,current);
  }
  controller.poll(millis(),current);
}
}
