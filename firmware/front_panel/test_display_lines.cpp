#include <cassert>
#include <cstring>
#include "max_idle/DisplayLines.h"

int main(int argc,char **argv) {
  DisplayLines fields;
  DisplayLines::Labels out{};
  auto check=[&](unsigned now,const char *first,const char *second,const char *third,const char *fourth,bool tracker=true) {
    fields.format(out,now,"NORMAL",tracker,true,true,7,true);
    assert(!strcmp(out[0],first) && !strcmp(out[1],second));
    assert(!strcmp(out[2],third) && !strcmp(out[3],fourth));
  };
  check(0,"NORMAL","FREQ -","POWER -","MCS -");
  StationMslMenu::Message m{};
  auto poll=[&](unsigned now) {
    fields.poll(now,[&](){return now;},[&](const StationMslMenu::Message &q){m=q;});
    assert(m.kind==15 && m.sequence==now && m.crc==StationMslMenu::checksum(m));
    m.kind=16;
  };
  auto accept=[&](unsigned now){
    m.crc=StationMslMenu::checksum(m);
    return fields.reply(now,reinterpret_cast<uint8_t*>(&m),sizeof m);
  };
  if(argc>1 && !strcmp(argv[1],"persistent")) {
    uint8_t layout[]={5,6,8,7};
    fields.select(layout);
    for(unsigned i=0;i<3;i++) {
      unsigned at=10+i*2100;
      fields.poll(at,[&](){return at;},[&](const StationMslMenu::Message &q){m=q;});
      assert(m.kind==17 && m.sequence==at && !memcmp(m.revision,layout,4));
      assert(fwrite(&m,1,sizeof m,stdout)==sizeof m);
      fflush(stdout);
      assert(fread(&m,1,sizeof m,stdin)==sizeof m && m.kind==18);
      assert(fields.reply(at+20,reinterpret_cast<uint8_t*>(&m),sizeof m));
      if(i==1) check(at+21,"MCS -","MSL -","POWER -","FREQ -",false);
      else {
        check(at+21,"MCS 9","MSL -","POWER -","5800 MHZ",false);
        check(at+22,"MCS 9","MSL -125","POWER -","5800 MHZ");
      }
    }
    check(7730,"MCS -","MSL -","POWER -","FREQ -",false);
    return 0;
  }
  poll(10);
  if(argc>1) {
    m.kind=15;
    assert(fwrite(&m,1,sizeof m,stdout)==sizeof m);
    fflush(stdout);
    assert(fread(&m,1,sizeof m,stdin)==sizeof m);
    assert(fields.reply(30,reinterpret_cast<uint8_t*>(&m),sizeof m));
    check(31,"NORMAL","5800 MHZ","POWER -","MCS 0",false);
    return 0;
  }
  uint8_t sample[]={4,7,8,5,15,0,0xa8,0x16,100,0};
  memcpy(m.revision,sample,sizeof sample);
  m.sequence++;
  assert(!accept(11));
  m.sequence--;
  m.revision[31]=1;
  assert(!accept(12));
  m.revision[31]=0;
  m.revision[0]=10;
  assert(!accept(13));
  m.revision[0]=4;
  assert(accept(14) && !accept(15));
  check(15,"NORMAL","5800 MHZ","0.100 W","MCS 0",false);
  check(3514,"NORMAL","FREQ -","POWER -","MCS -");
  poll(4000);
  m.revision[0]=6; m.revision[1]=2; m.revision[2]=3; m.revision[3]=1;
  m.revision[4]=2; m.metres=-150;
  assert(accept(4020));
  check(4021,"MSL -150","SRC 7","STREAM 1","AAT OK");
  check(4022,"MSL -","SRC -","STREAM -","AAT -",false);
  poll(6500);
  assert(!accept(7500));
  check(7600,"MSL -","SRC 7","STREAM 1","AAT OK");
  // Provider reappears after the old reading expires. Restore only fresh values.
  check(8000,"MSL -","SRC -","STREAM -","AAT -",false);
  poll(8600);
  m.revision[0]=6; m.revision[1]=2; m.revision[2]=3; m.revision[3]=1;
  m.revision[4]=2; m.metres=235;
  assert(accept(8620));
  check(8621,"MSL 235","SRC 7","STREAM 1","AAT OK");

  // A local layout must revoke outstanding legacy requests and cached readings.
  poll(11000);
  uint8_t rows[]={5,2,4,7};
  fields.select(rows);
  assert(!accept(11001));
  check(11002,"MCS -","SRC -","NORMAL","FREQ -",false);
  auto localPoll=[&](unsigned now) {
    fields.poll(now,[&](){return now;},[&](const StationMslMenu::Message &q){m=q;});
    assert(m.kind==17 && m.sequence==now && m.crc==StationMslMenu::checksum(m));
    assert(!m.metres && !memcmp(m.revision,rows,4));
    for(unsigned i=4;i<32;++i) assert(!m.revision[i]);
  };
  localPoll(11003);
  m.kind=16;
  assert(!accept(11004));
  m.kind=18;
  m.revision[1]=1;
  assert(!accept(11005));
  m.revision[1]=2;
  m.revision[4]=5; m.revision[5]=9;
  m.revision[6]=0xa8; m.revision[7]=0x16;
  assert(accept(11006));
  check(11007,"MCS 9","SRC -","NORMAL","5800 MHZ",false);
  localPoll(13100);
  m.kind=18;
  assert(!accept(14100));
  check(14506,"MCS -","SRC -","NORMAL","FREQ -",false);
  localPoll(15200);
  rows[0]=8;
  fields.select(rows);
  m.kind=18;
  assert(!accept(15201));
  check(15202,"POWER -","SRC 7","NORMAL","FREQ -");
  rows[1]=9;
  fields.select(rows);
  localPoll(16000);
  uint8_t extra[14]{};
  memcpy(extra,&m.sequence,8);
  extra[8]=2; extra[9]=20;
  uint32_t crc=menus::panelCrc(extra,10);
  memcpy(extra+10,&crc,4);
  extra[9]++;
  assert(!fields.measurement(16001,extra,14));
  extra[9]--;
  assert(fields.measurement(16001,extra,14) && !fields.serviceReady(16001));
  m.kind=18;
  memcpy(m.revision+10,"MARS 2",6);
  m.revision[17]='X';
  assert(!accept(16002));
  m.revision[17]=0;
  assert(accept(16003) && fields.serviceReady(16003));
  check(16004,"0.10 W","MARS 2","NORMAL","FREQ -",false);
  assert(!fields.serviceReady(19503));
  check(19503,"POWER -","VTX -","NORMAL","FREQ -",false);
}
