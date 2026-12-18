// Compile against the pinned Tracker headers, replacing only the ESP radio.
#include <cassert>
#include <atomic>
#include <cstring>
#include <MatcFrame.h>
#include <MatcSourceList.h>
#include "StationMslMenu.h"
namespace tracker_radio {
matc::SourceList sources;
bool ready=false;
uint8_t bootPhase=0;
std::atomic<uint32_t> peerAckAt{0};
unsigned starts=0, status=0, pairs=0;
StationMslMenu::Message request;
uint64_t stationRequestId(){static uint64_t id=0;return ++id;}
void sendStationRequest(const StationMslMenu::Message &m){request=m;}
void sendStatus(){++status;}
void sendPairingStatus(){++pairs;}

void beginRadio(){++starts;ready=true;}
bool receiveTrack(const matc::Track &){return true;}
void sendPresence(uint32_t){}
}
#include "max_idle/TrackerProvider.h"

static void deliver(StationMslMenu::Message message,uint32_t now,bool corrupt=false){
  message.crc=StationMslMenu::checksum(message);
  boot::FrameReader input;
  boot::Reply reply;
  const uint8_t header[]={0xfe,0xef,0xf2,0,sizeof message};
  for(auto b:header) assert(!input.feed(b,now,reply));
  auto data=reinterpret_cast<uint8_t*>(&message);
  unsigned sum=0;
  for(unsigned i=0;i<sizeof message;++i) {
    sum+=data[i];
    assert(!input.feed(data[i],now,reply));
  }
  assert(!input.feed(sum>>8,now,reply));
  assert(!input.feed(sum^unsigned(corrupt),now,reply));
  assert(!input.feed(13,now,reply));
  bool valid=input.feed(10,now,reply);
  assert(valid!=corrupt);
  if(valid) tracker_provider::receive(reply,now);
}
int main(){
  using namespace tracker_radio;
  namespace t=tracker_provider;
  t::poll(100);
  auto response=request;
  assert(response.kind==11 && !starts);
  response.kind=12;
  response.revision[0]=255;
  deliver(response,101,true);
  assert(!t::report.current(101));
  deliver(response,1100);
  assert(!t::report.current(1100));
  t::poll(1101);
  response=request;
  response.kind=response.kind==11?12:9;
  deliver(response,1102);
  assert(t::report.current(1102));
  t::poll(1103);
  assert(starts==1 && status==1 && request.kind==13);
  auto layout=request;
  layout.kind=14;
  layout.revision[0]=2;
  layout.revision[1]=1;
  layout.revision[2]=3;
  deliver(layout,1104);
  uint8_t rgb[160*80*3]{};
  assert(t::draw(rgb,1104,"RELAY"));
  // The initial report has no fresh quality. Only the unavailable dash is lit.
  assert(rgb[(160*36+157)*3]==0x99);
  for(int level=0;level<=4;++level) {
    memset(rgb,0,sizeof rgb);
    assert(t::draw(rgb,1104,"RELAY",level));
    for(int i=0;i<4;++i) {
      const auto at=(160*38+147+3*i)*3;
      assert(rgb[at]==(i<level?0x6c:0x77));
      assert(rgb[at+1]==(i<level?0xd3:0x7c));
      assert(!rgb[at-160*3*(2+i)]);
    }
  }
  bool seen[4]{};
  for(int y=0;y<32;++y) for(int x=0;x<160;++x)
    if(rgb[(160*y+x)*3]) { assert(x>=110 && y>=1 && y<32 && y%8); seen[y/8]=true; }
  for(bool ink:seen) assert(ink);
  assert(t::input(1110,6,menus::Up,1) && t::browsing);
  assert(t::input(1111,6,menus::Down,2) && !t::browsing);
  assert(t::input(1112,9,menus::Center,16) && !sources.streaming());
  assert(t::input(1113,8,menus::Right,8) && !sources.streaming());
  for(auto open:{menus::Up,menus::Down,menus::Left,menus::Right}) {
    menus::FieldKeys field;
    field.open(open);
    assert(t::input(1113,6,open,0) && t::browsing);
    assert(t::input(1113,10,field.next(),0) && t::browsing && !t::editing());
    assert(t::input(1113,2,field.previous(),0) && t::browsing);
    assert(t::input(1113,3,field.back(),0) && !t::browsing);
  }
  assert(t::input(1114,10,menus::Right,8) && t::editing());
  assert(request.kind==StationMslMenu::Get);
  auto stored=request;
  stored.kind=StationMslMenu::Stored;
  stored.metres=-1.5;
  stored.revision[0]=77;
  deliver(stored,1115);
  assert(t::editor.page==t::Page::Edit);
  t::input(1120,9,menus::Up,1);
  assert(t::editor.metres==-0.5 && !sources.streaming());
  t::input(1620,0,menus::None,1);
  assert(t::editor.metres==0.5);
  t::input(1630,8,menus::Center,16);
  assert(request.kind==StationMslMenu::Set && request.metres==0.5 && request.revision[0]==77);
  auto changed=request;
  changed.kind=StationMslMenu::Changed;
  deliver(changed,1640);
  assert(t::editor.changed && t::editor.page==t::Page::Failed);
  t::input(1650,0,menus::Left,4);
  assert(!t::editing());
  t::input(1660,10,menus::Down,2);
  stored.sequence=request.sequence;
  stored.metres=0;
  deliver(stored,1670);
  assert(t::editor.wasSet && t::editor.metres==0);
  t::input(1671,6,menus::Left,4);
  assert(t::editor.metres==-1);
  t::input(1672,2,menus::Right,8);
  assert(t::editor.metres==0);
  t::input(1673,2,menus::Right,8);
  t::input(1680,6,menus::Center,16);
  assert(request.kind==StationMslMenu::Set && request.metres==1);
  auto applied=request;
  applied.kind=StationMslMenu::Applied;
  deliver(applied,1690);
  assert(t::editor.page==t::Page::Saved);
  t::input(3690,0,menus::None,0);
  assert(!t::editing());
  // Disconnect during a write. No resend, even when a late Applied arrives.
  assert(t::input(3691,10,menus::Down,2));
  stored.sequence=request.sequence;
  deliver(stored,3692);
  t::input(3693,0,menus::Right,8);
  t::input(3694,0,menus::Center,16);
  assert(request.kind==StationMslMenu::Set);
  applied=request;
  applied.kind=StationMslMenu::Applied;
  peerAckAt.store(3694);
  sources.setStreaming(true);
  request={};
  deliver(applied,4602);
  assert(t::editor.page==t::Page::Failed && t::editor.writeUnverified);
  assert(!peerAckAt.load() && !sources.streaming() && !t::fields.current(4602));
  assert(t::input(4602,0,menus::Center,16) && !request.kind);
  t::input(4602,0,menus::Up,1);
  assert(t::draw(rgb,4602,"RELAY"));
  t::input(4602,9,menus::Up,1);
  assert(!sources.streaming());
  assert(!t::report.current(4602));
  t::poll(4603);
  response=request;
  response.kind=response.kind==11?12:9;
  deliver(response,4604);
  t::poll(4605);
  assert(starts==1 && t::report.current(4605));
  assert(request.kind==13 && t::draw(rgb,4605,"RELAY"));
  deliver(layout,4606);
  assert(!t::fields.current(4606));
  layout.sequence=request.sequence;
  deliver(layout,4607);
  assert(t::fields.current(4607));
  menus::Controls controls;
  auto dispatch=[&](unsigned now,unsigned action,menus::Key key) {
    return t::MenuSession(controls).dispatch(now,action,key,0,"NORMAL");
  };
  for(auto key:{menus::Down,menus::Center}) {
    assert(!dispatch(4610,6,menus::Up) && t::browsing);
    assert(dispatch(4611,11,key) && !t::browsing);
    assert(controls.page==menus::Idle);
    assert(!dispatch(4612,0,menus::None));
  }
  assert(!dispatch(4613,6,menus::Up));
  t::lastScroll=uint32_t(4614-8000);
  assert(dispatch(4614,0,menus::None) && !t::browsing);
  assert(!dispatch(4615,10,menus::Right) && t::editing());
  assert(dispatch(4616,6,menus::Left) && !t::editing() && !t::browsing);
  assert(!dispatch(4617,6,menus::Up) && t::browsing);
  assert(dispatch(8110,2,menus::Left) && !t::browsing);
  assert(controls.page==menus::Idle);
  assert(!dispatch(8111,3,menus::Left) && controls.page==menus::Mode);
  t::MenuSession beforeTimeout(controls);
  controls.tick(28111);
  assert(beforeTimeout.dispatch(28111,11,menus::Up,1,"NORMAL"));
  assert(controls.page==menus::Idle);
  assert(!t::input(8111,2,menus::Left,4));

  // A quick Tracker restart must not resurrect an elevation from the old session.
  const uint8_t owned[]={6,5,4,7};
  t::displayLines.select(owned);
  auto statusReply=[&](unsigned now,bool reporting) {
    t::report.poll(now,stationRequestId,sendStationRequest);
    auto r=request;
    assert(r.kind==8 || r.kind==11);
    r.kind=reporting ? (r.kind==11?12:9) : 10;
    deliver(r,now+1);
    assert(t::current(now+1)==reporting);
  };
  auto snapshot=[&](unsigned now) {
    t::displayLines.poll(now,stationRequestId,sendStationRequest);
    auto r=request;
    assert(r.kind==17);
    r.kind=18;
    r.revision[4]=3;
    r.revision[5]=8;
    r.metres=215;
    return r;
  };
  auto check=[&](unsigned now,const char *msl,const char *mcs) {
    DisplayLines::Labels labels{};
    t::displayLines.format(labels,now,"NORMAL",t::current(now),true,false,0,false);
    assert(!strcmp(labels[1],mcs) && !memcmp(t::displayLines.layout(),owned,4));
    assert(!strcmp(labels[0],msl));
  };
  statusReply(30000,true);
  deliver(snapshot(30002),30003);
  check(30004,"MSL 215","MCS 8");
  statusReply(31000,false);
  check(31002,"MSL -","MCS 8");
  auto delayed=snapshot(32002);
  statusReply(32003,true);
  check(32005,"MSL -","MCS 8");
  delayed.revision[5]=9;
  deliver(delayed,32006);
  check(32007,"MSL -","MCS 9");
  deliver(snapshot(34003),34004);
  check(34005,"MSL 215","MCS 8");
}
