#pragma once
#include <stdint.h>
#include <initializer_list>
#include <stdio.h>
#include <string.h>
#include "NicWire.h"
#include "PanelActions.h"
#include "MenuFont.h"

namespace menus {
struct Row { char name[16]{}, addr[46]{}; };
inline int hex(char c) {
  return c>='0'&&c<='9'?c-'0':c>='A'&&c<='F'?10+c-'A':-1;
}
class Interfaces {
  Row next[64]{};
  unsigned received=0, generation=0, total=0, pos=0;
  char buf[96]{};
 public:
  Row rows[64]{};
  unsigned count=0;
  bool fresh=false;
  uint32_t last=0;
  void resetLine() { pos=0; }
  void tick(uint32_t now) { if(now-last>=8000) fresh=false; }
  void feed(char c,uint32_t now) {
    if(c=='~') pos=0;
    else if(!pos) return;
    if(pos+1>=sizeof(buf)) { pos=0; return; }
    if(c!='\n') { buf[pos++]=c; return; }
    unsigned n=pos;
    pos=0;
    if(n<17 || buf[0]!='~' || buf[1]!='N' || buf[6]!=',' || buf[9]!=',' || buf[12]!=',' || buf[n-3]!='*') return;
    for(unsigned i : {2u,3u,4u,5u,7u,8u,10u,11u,n-2,n-1}) if(hex(buf[i])<0) return;
    if(nic_crc(buf,n-3)!=(hex(buf[n-2])*16+hex(buf[n-1]))) return;
    unsigned epoch=(((hex(buf[2])*16+hex(buf[3]))*16+hex(buf[4]))*16+hex(buf[5]));
    unsigned idx=hex(buf[7])*16+hex(buf[8]), size=hex(buf[10])*16+hex(buf[11]);
    if(size>64 || idx>=(size?size:1)) return;
    buf[n-3]=0;
    char *name=buf+13, *split=strchr(name,',');
    if(!split) return;
    *split++=0;
    if(strlen(name)>=sizeof(Row::name) || strlen(split)>=sizeof(Row::addr) || (!*name && size)) return;
    if(idx==0) { generation=epoch; received=0; total=size; }
    if(epoch!=generation || received!=idx || total!=size) return;
    strcpy(next[idx].name,name); strcpy(next[idx].addr,split);
    if(++received==(size?size:1)) {
      memcpy(rows,next,size*sizeof(Row)); count=size; last=now; fresh=true;
    }
  }
};
enum Key { None, Up, Down, Left, Right, Center };
// A field owns the stick until closed. Center-opened fields use the Left layout.
struct FieldKeys {
  Key entry=Left;
  void open(Key k) { entry=(k>=Up && k<=Right)?k:Left; }
  Key back() const { return entry==Up?Down:entry==Down?Up:entry==Left?Right:Left; }
  Key previous() const { return entry<=Down?Left:Up; }
  Key next() const { return entry<=Down?Right:Down; }
  const char *hint() const {
    return entry==Up?"Left/right   Down back":entry==Down?"Left/right   Up back":
           entry==Left?"Up/down    Right back":"Up/down     Left back";
  }
};
enum Page { Idle, Mode, Nics, Wifi, NetRunnerIp, Mapster, Picker };
class Controls {
 public:
  FieldKeys field;
  Action action;
  void openWidget(Key key,unsigned id,uint32_t now) {
    close(); field.open(key); touched=now;
    page=id==12?Mapster:Picker;
    action.open(id);
  }
  Page page=Idle;
  unsigned item=0;
  bool password=false, wifiPending=false, wifiValid=false, wifiRequested=false, passwordRead=false, ssidHex=false;
  bool statusOnly=false;
  char wifiState='?', wifiLine[210]{};
  unsigned wifiPos=0;
  uint32_t wifiLast=0, revealedAt=0;
  char ssid[65]{}, pass[65]{};
  const char *notice=nullptr;
  Interfaces interfaces;
  uint32_t touched=0, requested=0;
  void openIp(Key physical,uint32_t now) {
    field.open(physical);
    page=NetRunnerIp; touched=now; item=0;
  }
  unsigned addressCount() const {
    if(!interfaces.fresh) return 0;
    if(page==Nics) return interfaces.count;
    unsigned count=0;
    for(unsigned i=0;i<interfaces.count;++i)
      if(!strcmp(interfaces.rows[i].name,"wlan0") && *interfaces.rows[i].addr) ++count;
    return count;
  }
  const Row &address(unsigned index) const {
    if(page==Nics) return interfaces.rows[index];
    for(unsigned i=0;i<interfaces.count;++i) {
      const auto &r=interfaces.rows[i];
      if(!strcmp(r.name,"wlan0") && *r.addr && !index--) return r;
    }
    static const Row empty{};
    return empty;
  }
  void close() {
    action.clear(); page=Idle; notice=nullptr; item=0; password=wifiPending=wifiValid=wifiRequested=passwordRead=ssidHex=false;
    wifiState='?'; wifiPos=0; memset(wifiLine,0,sizeof(wifiLine));
    memset(ssid,0,sizeof(ssid)); memset(pass,0,sizeof(pass));
  }
  void key(Key key,const char *current,uint32_t now,Key physical=None) {
    if(key==None) return;
    touched=now;
    if(page==Idle) {
      field.open(physical==None?key:physical);
      if(key==Left) { page=Mode; item=!strcmp(current,"RELAY"); action.open(3,item); }
      if(key==Right) { page=Nics; item=0; }
      if(key==Down) { page=Wifi; }
    } else if(key==field.back()) close();
    else if(key==field.previous() || key==field.next()) {
      if(page==Mode) { if(!action.applying) { item^=1; action.open(3,item); notice=nullptr; } }
      else if(page==Mapster || page==Picker) action.move(key==field.previous()?-1:1);
      else if(page==Nics || page==NetRunnerIp) {
        const unsigned count=addressCount();
        if(count) item=(item%count + (key==field.previous()?count-1:1))%count;
      }
      else if(page==Wifi) {
        resetWifiLine();
        password=!password; wifiRequested=password && !statusOnly && wifiState=='A'; wifiPending=passwordRead=false;
        memset(pass,0,sizeof(pass));
      }
    } else if(action.kind && key==Center) {
      action.press(now);
      notice=action.review?"IN again to reboot":action.state==Action::Selected?"Already active":"Checking receiver";
    }
  }
  bool requestWifi(uint32_t now) {
    if(!wifiRequested || page!=Wifi) return false;
    wifiRequested=false; requested=now; wifiPending=true; return true;
  }
  void resetWifiLine() { if(wifiPos) memset(wifiLine,0,sizeof(wifiLine)); wifiPos=0; }
  void wifiFeed(char c,uint32_t now) {
    if(page!=Wifi) return;
    if(c=='~') resetWifiLine();
    else if(!wifiPos) return;
    if(wifiPos+1>=sizeof(wifiLine)) {resetWifiLine();return;}
    if(c!='\n') {wifiLine[wifiPos++]=c;return;}
    parseWifiLine(now);
    resetWifiLine();
  }
  void parseWifiLine(uint32_t now) {
    unsigned n=wifiPos;
    if(n<9 || wifiLine[1]!='W' || wifiLine[4]!=',' || wifiLine[n-3]!='*' ||
       !strchr("ACTOSJI?",wifiLine[2]) || (wifiLine[3]!='1' && wifiLine[3]!='0' && wifiLine[3]!='2') ||
       hex(wifiLine[n-2])<0 || hex(wifiLine[n-1])<0 ||
       nic_crc(wifiLine,n-3)!=16*hex(wifiLine[n-2])+hex(wifiLine[n-1])) return;
    char *name=wifiLine+5;wifiLine[n-3]=0;
    char *encodedPass=strchr(name,',');if(!encodedPass)return;
    *encodedPass++=0;
    size_t a=strlen(name), b=strlen(encodedPass);
    const bool limited=wifiLine[3]=='2';
    if(limited && b) return;
    if(a>64 || b>128 || (a%2) || (b%2))return;
    for(unsigned k=0;k<a;++k) if(hex(name[k])<0)return;
    for(unsigned k=0;k<b;++k) if(hex(encodedPass[k])<0)return;
    char current[65]{};bool encoded=false;
    for(unsigned k=0;k<a/2;++k) {
      unsigned v=hex(name[2*k])*16+hex(name[2*k+1]);
      if(v<32 || v>126) encoded=true;
      current[k]=(char)v;
    }
    if(encoded) strcpy(current,name);
    if(statusOnly!=limited || wifiState!=wifiLine[2] || encoded!=ssidHex || strcmp(current,ssid)) {
      memset(pass,0,sizeof(pass));passwordRead=wifiPending=false;
      wifiRequested=false;
    }
    statusOnly=limited;
    wifiState=wifiLine[2];strcpy(ssid,current);ssidHex=encoded;wifiValid=true;wifiLast=now;
    if(wifiLine[3]=='1' && wifiState=='A' && password && wifiPending && now-requested<4000) {
      memset(pass,0,sizeof(pass));
      for(unsigned k=0;k<b/2;++k) pass[k]=(char)(16*hex(encodedPass[2*k])+hex(encodedPass[2*k+1]));
      passwordRead=true;wifiPending=false;revealedAt=now;
    }
  }
  const char *wifiValue() const {
    if(!wifiValid) return "Awaiting NetRunner";
    if(wifiState=='O')return "Wi-Fi off";
    if(wifiState=='I')return "No NetRunner profile";
    if(wifiState=='T')return "Connecting...";
    if(wifiState=='?')return "Unavailable";
    if(!password)return *ssid?ssid:"Unavailable";
    if(statusOnly)return "Unavailable";
    if(wifiState!='A')return "Not stored";
    if(wifiPending || wifiRequested)return "Reading...";
    if(!passwordRead)return "Unavailable";
    return *pass?pass:"Not stored";
  }
  void tick(uint32_t now) {
    interfaces.tick(now);
    action.tick(now);
    if(action.applying) touched=now;
    if(page!=Idle && now-touched>=20000) close();
    if(wifiPending && now-requested>=4000) { wifiPending=false; resetWifiLine(); }
    // SSID heartbeats must never extend the lifetime of a previously read AP password.
    if(passwordRead && now-revealedAt>=10000) {
      memset(pass,0,sizeof(pass));
      passwordRead=false;
      password=false;
    }
    if(page==Wifi && wifiValid && now-wifiLast>=4500) {
      resetWifiLine();
      wifiState='?';wifiValid=wifiRequested=wifiPending=passwordRead=false;
      memset(pass,0,sizeof(pass));memset(ssid,0,sizeof(ssid));
    }
  }
};
inline void text(uint8_t *rgb,int x,int y,const char *value,uint32_t ink,unsigned limit=25) {
  for(unsigned k=0;value[k] && k<limit;++k) {
    unsigned c=(uint8_t)value[k];
    if(c<32 || c>126) c='?';
    for(int row=0;row<10;++row) for(int col=0;col<6;++col)
      if(menuGlyphs[c-32][row] & (1<<col)) {
        unsigned at=3*(160*(y+row)+x+6*k+col);
        rgb[at]=ink>>16; rgb[at+1]=ink>>8; rgb[at+2]=ink;
      }
  }
}
// Four rows of uppercase telemetry. Use the seven ink rows of the 6x10
// terminal font and reserve one scanline between fields.
inline void idleLines(uint8_t *rgb,const char *const (&lines)[4],bool radioLinked=false) {
  for(unsigned row=0;row<4;++row) {
    const char *s=lines[row];
    unsigned n=0;
    while(n<11 && s[n]) ++n;
    for(unsigned i=0;i<n;++i) {
      unsigned c=uint8_t(s[i]);
      if(c>='a' && c<='z') c-='a'-'A';
      if(c<32 || c>126) c='?';
      for(unsigned y=0;y<7;++y) for(unsigned x=0;x<6;++x) {
        if(!(menuGlyphs[c-32][y+1] & (1u<<x))) continue;
        unsigned at=3*((1+8*row+y)*160+159-6*(n-i)+x);
        if(!strcmp(s,"NORMAL") || !strcmp(s,"RELAY")) {
          rgb[at]=radioLinked?0x6c:0xff;
          rgb[at+1]=radioLinked?0xd3:0xff;
          rgb[at+2]=radioLinked?0x92:0xff;
          continue;
        }
        rgb[at]=row?0xec:0xd9;
        rgb[at+1]=row?0xe3:0x9f;
        rgb[at+2]=row?0xdb:0x74;
      }
    }
  }
}
inline void wrap(uint8_t *rgb,int y,const char *value) {
  size_t len=strlen(value);
  for(unsigned i=0;i<3 && 24*i<len;++i) text(rgb,5,y+10*i,value+24*i,0xece3db,24);
}
inline void draw(uint8_t *rgb,const Controls &c,const char *mode) {
  memset(rgb,0,160*80*3);
  const uint32_t copper=0xd99f74, dim=0xa99e97;
  if(c.page==Mode) {
    text(rgb,5,3,"Receiver mode",copper);
    text(rgb,5,20,c.item?"  NORMAL":"> NORMAL",c.item?dim:0xffffff);
    text(rgb,5,31,c.item?"> RELAY":"  RELAY",c.item?0xffffff:dim);
    char active[24]; snprintf(active,sizeof(active),"Active  %s",mode);
    const auto &a=c.action;
    text(rgb,5,44,active,dim);
    text(rgb,5,55,a.review?"IN again to reboot":a.applying?"Applying mode...":
         *a.detail?a.detail:c.notice?c.notice:"Checking receiver",a.review?copper:dim);
    text(rgb,5,67,c.field.hint(),dim);
  } else if(c.page==Mapster || c.page==Picker) {
    const auto &a=c.action;
    char title[26];
    snprintf(title,sizeof title,"%s  %u/%u",c.page==Picker?"Picker":"Mapster",a.count?a.index+1:0,a.count);
    text(rgb,5,2,title,copper);
    text(rgb,5,14,c.page==Picker?"Last selection":"Active map",dim);
    text(rgb,5,24,*a.active?a.active:"-",0xffffff);
    text(rgb,5,37,*a.choice?a.choice:a.state==Action::Loading?"Reading...":"-",copper);
    text(rgb,5,51,a.review?(c.page==Picker?"Powered on? IN to switch":"IN again to load map"):
         a.applying?"Waiting for readback":a.detail,a.review?0xffffff:dim);
    text(rgb,5,67,c.field.hint(),dim);
  } else if(c.page==Nics || c.page==NetRunnerIp) {
    text(rgb,5,3,c.page==Nics?"IP addresses":"NetRunner IP",copper);
    const unsigned count=c.addressCount();
    if(count) {
      unsigned i=c.item%count;
      const Row &r=c.address(i); char title[40];
      snprintf(title,sizeof(title),"%s  %u/%u",r.name,i+1,count);
      text(rgb,5,19,title,dim); wrap(rgb,32,*r.addr?r.addr:"No address");
    } else text(rgb,5,28,c.interfaces.fresh?(c.page==Nics?"No interfaces":"No Wi-Fi address"):"Awaiting receiver",dim);
    text(rgb,5,67,c.field.hint(),dim);
  } else {
    text(rgb,5,2,c.password?"NetRunner password":c.ssidHex?"NetRunner SSID (hex)":"NetRunner SSID",copper);
    const char *label=c.wifiState=='A'?"Active hotspot":c.wifiState=='C'?"Connected client":
        c.wifiState=='S'?"Saved hotspot":c.wifiState=='J'?"Saved client":"";
    text(rgb,5,14,label,dim);
    wrap(rgb,28,c.wifiValue());
    text(rgb,5,67,c.field.hint(),dim);
  }
}
}
