// Execute the firmware's real setup/loop, UART parser, gate, renderer and decoder.
// All hardware effects are local test doubles. Never open a serial port.
#include <cassert>
#include <cstdio>
#include <cstring>
#include <atomic>
#include <deque>
#include <vector>
#include <MatcFrame.h>
#include <MatcSourceList.h>
#include "StationMslMenu.h"

static uint32_t nowMs, elapsedMs;
static bool answerReceiver, answerTracker;
static uint32_t draws, leftDuration;
static std::deque<uint8_t> incoming;
static void reply(uint8_t op,const uint8_t *data,uint8_t n) {
  incoming.insert(incoming.end(),{0xfe,0xef,op,0,n});
  unsigned sum=0;
  for(int i=0;i<n;++i) { sum+=data[i]; incoming.push_back(data[i]); }
  incoming.insert(incoming.end(),{uint8_t(sum>>8),uint8_t(sum),13,10});
}
static std::vector<uint8_t> receipt;
struct SerialPort {
  void begin(int,int,int,int){}
  void setRxBufferSize(int){}
  bool available(){return !incoming.empty();}
  uint8_t read(){auto c=incoming.front();incoming.pop_front();return c;}
  void printf(const char*,...){}
  void write(const uint8_t *request,size_t size) {
    if(size>9 && (request[2]==0x74 || request[2]==0x76 || request[2]==0x78))
      receipt.assign(request,request+size);
    if(size!=9 || !answerReceiver) return;
    uint8_t ok=1;
    reply(request[2]|128,&ok,1);
  }
} Serial1;
struct PanelDisplay {
  void begin(){}
  void line(int,int,const char*){assert(leftDuration);}
  void drawRGB(const uint8_t*){++draws;}
};
enum {ESP_OK,ESP_PARTITION_TYPE_APP,ESP_PARTITION_SUBTYPE_ANY,INPUT_PULLDOWN,SERIAL_8N1};
struct esp_partition_t { unsigned address; };
static esp_partition_t active{1}, alternate{2};
static bool present, failSelection;
static uint8_t alternateDigest[32];
static unsigned selections, restarts;
esp_partition_t *esp_ota_get_running_partition(){return &active;}
int esp_partition_find(int,int,void*){return 1;}
int esp_partition_next(int it){return it==1 && present?2:0;}
void esp_partition_iterator_release(int){}
esp_partition_t *esp_partition_get(int it){return it==1?&active:&alternate;}
int esp_partition_get_sha256(const esp_partition_t *p,uint8_t *out){
  if(p==&alternate) memcpy(out,alternateDigest,32);
  else memset(out,0x36,32);
  return ESP_OK;
}
int esp_ota_set_boot_partition(const esp_partition_t *p){
  assert(p==&alternate);
  ++selections;
  return failSelection?-1:ESP_OK;
}
struct Restart {void restart(){++restarts;}} ESP;
uint32_t millis(){return nowMs;}
void delay(int ms){if(leftDuration) nowMs+=ms;}
void pinMode(int,int){}
static int pressed=-1;
bool digitalRead(int pin){return pressed==pin && (!leftDuration || nowMs<leftDuration);}
unsigned esp_random(){return elapsedMs+31;}

namespace tracker_radio {
matc::SourceList sources;
bool ready=false;
uint8_t bootPhase=0;
std::atomic<uint32_t> peerAckAt{0};
uint64_t stationRequestId(){static uint64_t id=0;return ++id;}
void sendStationRequest(StationMslMenu::Message m) {
  if(!answerTracker || (m.kind!=8 && m.kind!=11)) return;
  ++m.kind;
  m.crc=StationMslMenu::checksum(m);
  reply(0xf2,reinterpret_cast<uint8_t*>(&m),sizeof m);
}
void sendStatus(){}
void sendPairingStatus(){}
void beginRadio(){ready=true;}
bool receiveTrack(const matc::Track &){return true;}
void sendPresence(uint32_t){}
}

using nvs_handle_t=unsigned;
enum {NVS_READONLY, NVS_READWRITE, ESP_ERR_NVS_NOT_FOUND, ESP_MAC_WIFI_STA};
static std::vector<uint8_t> persisted, staged;
static unsigned commits, boots;
static bool failCommit;
int nvs_open(const char *name,int mode,unsigned *h) {
  assert(!strcmp(name,"nw-options"));
  if(mode==NVS_READONLY && persisted.empty()) return ESP_ERR_NVS_NOT_FOUND;
  *h=1;return ESP_OK;
}
int nvs_get_blob(unsigned,const char *name,void *out,size_t *n) {
  assert(!strcmp(name,"profile") && persisted.size()<=*n);
  *n=persisted.size();
  memcpy(out,persisted.data(),*n);
  return ESP_OK;
}
int nvs_set_blob(unsigned,const char *name,const void *in,size_t n) {
  assert(!strcmp(name,"profile"));
  const auto data=static_cast<const uint8_t*>(in);
  staged.assign(data,data+n);
  return ESP_OK;
}
int nvs_commit(unsigned) {
  if(failCommit) return -1;
  persisted=staged;
  ++commits;
  return ESP_OK;
}
void nvs_close(unsigned){}
int esp_read_mac(uint8_t *mac,int) { memset(mac,2,6); return ESP_OK; }
void esp_fill_random(void *data,unsigned n) {memset(data,++boots,n);}

#include "max_idle.ino"

void testOptions() {
  setup();
  uint8_t q[38]={1,1,7};
  auto exchange=[&](unsigned status) {
    receipt.clear();
    reply(0xf8,q,sizeof q);
    pollStatus(nowMs);
    assert(receipt.size()==55 && receipt[2]==0x78 && receipt[4]==46);
    auto r=receipt.data()+5;
    assert(!memcmp(q,r,10) && r[37]==status);
    unsigned sum=0;
    for(int i=0;i<46;i++) sum+=r[i];
    assert(sum==256*r[46]+r[47] && r[48]==13 && r[49]==10);
    for(int i=38;i<46;i++) assert(r[i]==0x36);
    return r;
  };
  auto first=exchange(0);
  const uint8_t defaults[]={0,2,3,4,0,4,7,8,5};
  assert(!memcmp(first+28,defaults,9) && !panel_options::get32(first+24));
  memcpy(q+10,first+10,27);
  q[1]=2;
  q[10]^=1;exchange(2);q[10]^=1;
  q[16]^=1;exchange(3);q[16]^=1;
  q[28]=1;exchange(1);
  q[28]=3;q[36]=10;exchange(1);
  assert(!commits);
  const uint8_t next[]={3,6,10,11,2,5,2,4,7};
  memcpy(q+28,next,9);
  auto saved=exchange(0);
  assert(!memcmp(saved+28,next,9) && panel_options::get32(saved+24)==1);
  exchange(4);
  assert(commits==1);
  options=panel_options::Controller{};
  tracker_provider::displayLines=DisplayLines{};
  loadOptions();
  exchange(3);
  memset(q+10,0,28);
  q[1]=1;
  auto current=exchange(0);
  assert(!memcmp(current+28,next,9) && panel_options::get32(current+24)==1);
  assert(!memcmp(tracker_provider::displayLines.layout(),next+5,4));
  memcpy(q+10,current+10,27);
  // Use the remapped physical Up in the actual idle loop with no Tracker.
  answerReceiver=true;
  for(nowMs=0;nowMs<7000;nowMs+=10) loop();
  assert(!intro && controls.page==menus::Idle);
  pressed=joyPins[menus::Up-1];
  for(;nowMs<7080;nowMs+=10) loop();
  assert(controls.page==menus::Mode);
  pressed=-1;
  for(;nowMs<7160;nowMs+=10) loop();
  pressed=joyPins[menus::Down-1];
  for(;nowMs<7240;nowMs+=10) loop();
  assert(controls.page==menus::Idle && !intro);
  pressed=-1;
  q[1]=2;q[28]=0;
  failCommit=true;
  exchange(5);
  assert(commits==1 && options.values().keys[0]==3);
  loadOptions();
  assert(options.generation()==1 && options.values().keys[0]==3);
  persisted[0]=99;
  loadOptions();
  exchange(5);
  assert(!options.generation() && commits==1 && !restarts);
  puts("Persistent panel options, readback and stale edits passed");
}

// Consume the exact query, expected reply and request from the desktop
// maintenance command. No shell commands are executed by this test.
static void recovery(unsigned patch) {
  uint8_t query[13],expected[16],request[19];
  uint8_t verify[13],build[build_receipt::frameSize];
  assert(fread(query,1,sizeof query,stdin)==sizeof query);
  assert(fread(expected,1,sizeof expected,stdin)==sizeof expected);
  assert(fread(request,1,sizeof request,stdin)==sizeof request);
  assert(fread(verify,1,sizeof verify,stdin)==sizeof verify);
  assert(fread(build,1,sizeof build,stdin)==sizeof build);
  auto exchange=[](const uint8_t *bytes,size_t n) {
    incoming.insert(incoming.end(),bytes,bytes+n);
    receipt.clear();
    nowMs+=10;
    loop();
    assert(incoming.empty());
  };
  auto probe=[&](){exchange(query,sizeof query);};
  auto apply=[&](){exchange(request,sizeof request);};
  setup();
  probe();
  assert(receipt.size()==16 && receipt[7]==0);
  apply();
  present=true;
  findStock(); // Unknown alternate digest.
  probe();
  assert(receipt.size()==16 && receipt[7]==0);
  apply();
  memcpy(alternateDigest,stockDigest[patch-4],32);
  findStock();
  exchange(verify,sizeof verify);
  assert(receipt.size()==sizeof build && !memcmp(receipt.data(),build,sizeof build));
  apply(); // A build receipt alone must never authorize return.
  assert(!selections && !restarts);
  probe();
  assert(receipt.size()==16 && !memcmp(receipt.data(),expected,16));
  nowMs+=4990;
  apply(); // Exactly 5 seconds, expired.
  probe();
  alternateDigest[0]^=1;
  apply(); // A changed partition must fail the second digest check.
  assert(!selections && !restarts);
  alternateDigest[0]^=1;
  findStock();
  failSelection=true;
  probe(); apply(); apply();
  assert(selections==1 && !restarts);
  failSelection=false;
  probe(); apply(); apply();
  assert(selections==2 && restarts==1);
  // Physical LEFT remains a boot fallback even if assigned to another action.
  pressed=leftPin;
  nowMs=0; leftDuration=2990;
  checkLeft();
  assert(selections==2 && restarts==1);
  nowMs=0; leftDuration=3010;
  checkLeft();
  assert(selections==3 && restarts==2);
  present=false;
  findStock();
  nowMs=0;
  checkLeft();
  assert(selections==3 && restarts==2);
  printf("C01 simulated factory 1.18.%u recovery checks passed\n",patch);
}

int main(int argc,char **argv) {
  assert(argc==2);
  if(!strcmp(argv[1],"4") || !strcmp(argv[1],"5")) {
    recovery(argv[1][0]-'0');
    return 0;
  }
  if(!strcmp(argv[1],"wire4") || !strcmp(argv[1],"wire5")) {
    present=true;
    memcpy(alternateDigest,stockDigest[argv[1][4]-'4'],32);
    setup();
    int byte;
    while((byte=getchar())!=EOF) {
      incoming.push_back(uint8_t(byte));
      receipt.clear();
      pollStatus(++nowMs);
      if(!receipt.empty()) {
        assert(fwrite(receipt.data(),1,receipt.size(),stdout)==receipt.size());
        fflush(stdout);
      }
    }
    assert(commits==1 && !selections && !restarts);
    return 0;
  }
  if(!strcmp(argv[1],"options")) { testOptions(); return 0; }
  bool drop=!strcmp(argv[1],"drop");
  bool offline=!strcmp(argv[1],"offline"), early=!strcmp(argv[1],"early");
  bool tracker=!strcmp(argv[1],"tracker"), wrap=!strcmp(argv[1],"wrap");
  const uint32_t base=wrap?UINT32_MAX-5650u:0;
  nowMs=base;
  setup();
  if(!strcmp(argv[1],"rounds")) {
    unsigned seen=0, slots=0, frames=0;
    unsigned allowed=0;
    for(unsigned id:{1,4,12,5,2,6,7,9,3,13}) allowed|=1u<<id;
    for(elapsedMs=0;elapsedMs<196640;elapsedMs+=10) {
      nowMs=elapsedMs;
      answerTracker=elapsedMs>=13500 && elapsedMs<19000;
      const unsigned previous=draws;
      loop();
      if(elapsedMs<16640) continue;
      assert(!intro && clipId<16 && (allowed & (1u<<clipId)));
      if((elapsedMs-16640)%40) continue;
      assert(draws==previous+1 && decoded==int(frames%150));
      if(frames%150==0) {
        assert(!(seen & (1u<<clipId)));
        seen|=1u<<clipId;
        if(++slots%10==0) { assert(seen==allowed); seen=0; }
      }
      ++frames;
    }
    assert(slots==30 && frames==4500 && !restarts && !selections);
    puts("Tracker dropped, three idle rounds verified, 4500 frames");
    return 0;
  }
  unsigned releaseAt=0, idleAt=0, waits=0;
  for(elapsedMs=0;elapsedMs<=30000;elapsedMs+=10) {
    nowMs=base+elapsedMs;
    answerReceiver=!drop && !tracker && !offline && (early || elapsedMs>=13500);
    answerTracker=(tracker || (drop && elapsedMs<19000)) && elapsedMs>=13500;
    const unsigned before=draws;
    loop();
    if(drop && elapsedMs>=23000) assert(!intro && !receiverReady(nowMs) && clipId>0 && clipId<19);
    if(elapsedMs<3600) assert(intro && clipId==0);
    if(offline || (!early && elapsedMs<13500)) assert(intro && !receiverReady(nowMs));
    if(clipId==25) {
      assert(!releaseAt && !idleAt);
      if(decoded==0 && draws!=before) ++waits;
    } else if(clipId==26) {
      assert(receiverReady(nowMs) && intro);
      if(!releaseAt) { releaseAt=elapsedMs; assert(decoded==0); }
    } else if(clipId!=0) {
      assert(!intro && releaseAt && elapsedMs>=releaseAt+1880);
      if(!idleAt) { idleAt=elapsedMs; assert(decoded==0); }
    }
    assert(decoded>=0 && unsigned(decoded)<media::length(clipId));
    assert(draws==redraws);
    if(elapsedMs%40==0 && !releaseAt) assert(draws==before+1);
  }
  if(offline) assert(waits>=8 && !idleAt && !releaseAt);
  else {
    assert(idleAt==releaseAt+1880);
    if(early) assert(!waits && releaseAt==3600);
    else assert(waits>=3 && releaseAt>=13500 && releaseAt<19000);
  }
  // Exercise debounced physical edges, including a press during the loading hold.
  auto advance=[&](int pin,unsigned ticks) {
    pressed=pin;
    for(unsigned i=0;i<ticks;++i) {
      nowMs=base+elapsedMs;
      loop();
      elapsedMs+=10;
    }
  };
  advance(leftPin,3);
  assert(controls.page==menus::Idle); // below debounce threshold
  advance(-1,6);
  advance(leftPin,6);
  if(offline) {
    assert(controls.page==menus::Idle && intro && clipId==25);
  } else {
    assert(controls.page==menus::Mode);
    advance(-1,6);
    advance(joyPins[menus::Up-1],6);
    assert(controls.item==1 && controls.page==menus::Mode);
    advance(-1,6);
    advance(joyPins[menus::Right-1],5);
    assert(controls.page==menus::Idle && decoded==0 && slotStart==nowMs);
    assert(!intro && clipId!=0 && clipId<19);
    uint8_t neutral[sizeof rgb]{};
    rest::apply(neutral,1,0);
    // The idle HUD includes the quality glyph below the four rows.
    wordmark::signalBars(neutral,157,38,hud.bars()>=0?hud.bars():tracker_provider::report.bars(nowMs));
    for(int y=0;y<80;++y)
      assert(!memcmp(rgb+480*y,neutral+480*y,3*(y<32?93:160)));
    advance(-1,6);
    advance(joyPins[menus::Down-1],6);
    assert(controls.page==menus::Wifi);
    advance(-1,2000);
    assert(controls.page==menus::Idle && decoded==0);
  }
  printf("%s wait loops=%u release=%u idle=%u ms draws=%u\n",argv[1],waits,releaseAt,idleAt,draws);
}
