#include <cassert>
#include <string>
#include "max_idle/PanelMenus.h"
using namespace menus;
static std::string line(std::string payload) {
  char suffix[5]; snprintf(suffix,sizeof(suffix),"*%02X\n",nic_crc(payload.data(),payload.size()));
  return payload+suffix;
}
static void feed(Interfaces &net,const std::string &s,uint32_t now) { for(char c:s) net.feed(c,now); }
int main() {
  uint8_t display[160*80*3]{};
  const char *fields[4]={"NORMAL","MCS 4","SRC 12","MSL -1234 M"};
  idleLines(display,fields);
  unsigned ink[4]{};
  for(unsigned y=0;y<80;++y) for(unsigned x=0;x<160;++x)
    if(display[3*(160*y+x)]) {
      assert(y<32 && y%8 && x>=93 && x<159);
      ++ink[y/8];
    }
  for(unsigned pixels:ink) assert(pixels>0);
  for(auto entry:{Up,Down,Left,Right,Center}) {
    Controls c;
    c.openIp(entry,1);
    feed(c.interfaces,line("~N0001,00,03,eth0,192.0.2.1"),2);
    feed(c.interfaces,line("~N0001,01,03,wlan0,192.0.2.2"),2);
    feed(c.interfaces,line("~N0001,02,03,wlan0,2001:db8::1"),2);
    assert(c.addressCount()==2 && !strcmp(c.address(0).addr,"192.0.2.2"));
    c.key(c.field.next(),"",3);
    assert(c.item==1 && !strcmp(c.address(c.item).addr,"2001:db8::1"));
    c.key(c.field.back(),"",4);
    assert(c.page==Idle);
  }
  Controls m;
  m.key(Left,"RELAY",10); assert(m.page==Mode && m.item==1);
  m.key(Down,"RELAY",12); m.key(Center,"RELAY",16); assert(m.notice && m.item==0);
  m.key(Right,"RELAY",20); assert(m.page==Idle);
  m.key(Right,"NORMAL",40); assert(m.page==Nics && !m.interfaces.fresh);
  feed(m.interfaces,line("~N0004,00,02,eth0,192.0.2.1"),45);
  assert(!m.interfaces.fresh);
  feed(m.interfaces,line("~N0003,01,02,wlan0,2001:db8::1"),49);
  assert(!m.interfaces.fresh);
  feed(m.interfaces,line("~N0004,01,02,wlan0,2001:db8::1"),50);
  assert(m.interfaces.fresh && m.interfaces.count==2 && !strcmp(m.interfaces.rows[1].addr,"2001:db8::1"));
  m.key(Down,"NORMAL",55); m.key(Center,"NORMAL",60); assert(m.item==1 && m.page==Nics);
  m.key(Up,"NORMAL",65); assert(m.item==0);
  feed(m.interfaces,line("~N0005,00,00,,"),70); assert(m.interfaces.fresh && m.interfaces.count==0);
  m.tick(8070); assert(!m.interfaces.fresh);
  m.key(Left,"NORMAL",8080); m.key(Down,"NORMAL",8100);
  auto wifi=[&](std::string text,uint32_t at){for(char v:line(text))m.wifiFeed(v,at);};
  assert(!m.requestWifi(8100));
  wifi("~WO0,,",8110); assert(!strcmp(m.wifiValue(),"Wi-Fi off"));
  wifi("~WA0,6142,",8120); assert(!strcmp(m.wifiValue(),"aB"));
  m.key(Right,"NORMAL",8140); assert(m.requestWifi(8140));
  wifi("~WA1,6142,43617321",8200);
  assert(!strcmp(m.wifiValue(),"Cas!"));
  m.key(Left,"NORMAL",8210); assert(!*m.pass);
  m.key(Right,"NORMAL",8220); assert(m.requestWifi(8220));
  wifi("~WA1,6142,",8240); assert(!strcmp(m.wifiValue(),"Not stored"));
  wifi("~WS0,6142,",8250); assert(!strcmp(m.wifiValue(),"Not stored") && !*m.pass);
  wifi("~WO0,,",8300); assert(!strcmp(m.wifiValue(),"Wi-Fi off"));
  m.tick(12800); assert(!strcmp(m.wifiValue(),"Awaiting NetRunner"));
  m.tick(28221); assert(m.page==Idle && !*m.pass && !*m.ssid);
  wifi("~WA1,6142,43617321",29000); assert(!m.wifiValid && !*m.pass);
  m.key(Down,"NORMAL",30000);
  wifi("~WC0,C3A9,",30001); assert(m.ssidHex && !strcmp(m.ssid,"C3A9"));
  wifi("~WA0,6142,",30002);
  m.key(Right,"NORMAL",30003); assert(m.requestWifi(30003));
  for(char c:std::string("~WA1,6142,4142*ZZ\n"))m.wifiFeed(c,30004);
  for(char c:m.wifiLine)assert(!c);
  wifi("~WA1,6142,4142",30005);
  assert(m.passwordRead);
  for(unsigned now=31005;now<=40005;now+=1000) {
    wifi("~WA0,6142,",now);
    m.tick(now);
  }
  assert(!m.passwordRead && !m.password && !*m.pass && !strcmp(m.wifiValue(),"aB"));
  wifi("~WT0,,",40006); assert(!strcmp(m.wifiValue(),"Connecting..."));
  struct Bus {
    uint8_t packet[29]{};
    unsigned sent=0;
    void write(uint8_t *p,size_t n) { assert(n==29); memcpy(packet,p,n); ++sent; }
  } bus;
  for(uint8_t page:{3,12,13}) {
    Action a;
    a.open(page); a.send(bus,10);
    assert(bus.packet[7]==0 && checksummed(bus.packet+5,20));
    auto answer=[&](uint8_t state,uint32_t now) {
      uint8_t reply[93]={1,page,state,0};
      memcpy(reply+4,&a.pending,4); reply[8]=42; reply[16]=2;
      uint32_t sum=panelCrc(reply,89);
      memcpy(reply+89,&sum,4);
      reply[18]='X';
      assert(!a.reply(reply,93,now));
      reply[18]=0;
      assert(a.reply(reply,93,now));
    };
    answer(Action::Ready,20);
    a.press(21); assert(a.review);
    a.tick(5021); assert(!a.review);
    a.press(5022); a.press(5023); a.send(bus,5024);
    assert(bus.packet[7]==1);
    unsigned sends=bus.sent;
    a.press(5025); a.send(bus,5026); assert(bus.sent==sends);
    answer(Action::Working,5030);
    a.send(bus,5530); assert(bus.packet[7]==2);
    answer(Action::Verified,5550); assert(!a.applying);
    a.move(-1); assert(a.index==1 && !a.token);
    a.clear(); assert(!a.kind && !a.dirty);
  }
}
