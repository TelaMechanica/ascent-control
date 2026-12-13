#include <cassert>
#include <cstring>
#include "max_idle/PanelMenus.h"
static unsigned char snapshot[160*80*3];
static unsigned char a[sizeof(snapshot)],b[sizeof(snapshot)];
void capture(menus::Controls &controls, const char *mode) {
  if (controls.page == menus::Wifi && controls.password)
    memset(snapshot,0,sizeof(snapshot));
  else
    menus::draw(snapshot,controls,mode);
}
int main() {
  menus::Controls c;
  c.page=menus::Mode;
  capture(c,"NORMAL"); memcpy(a,snapshot,sizeof(a));
  capture(c,"RELAY"); memcpy(b,snapshot,sizeof(b));
  assert(memcmp(a,b,sizeof(a)));
  c.page=menus::Wifi; c.password=true;
  capture(c,"NORMAL");
  for(auto value:snapshot) assert(value==0);
  c.page=menus::Nics; c.interfaces.fresh=false;
  capture(c,"NORMAL"); memcpy(a,snapshot,sizeof(a));
  c.interfaces.fresh=true;
  capture(c,"NORMAL"); assert(memcmp(a,snapshot,sizeof(a)));
}
