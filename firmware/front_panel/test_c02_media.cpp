#include <initializer_list>
#include <cassert>
#include <cstdio>
#include <cstring>
#include "max_idle/C02Media.h"

int main() {
  uint8_t rgb[160*80*3], reference[sizeof rgb], title[sizeof rgb];
  media::begin(0);
  for(int i=0;i<90;++i) {
    assert(media::render(0,i,rgb));
    fwrite(rgb,1,sizeof rgb,stdout);
  }
  memcpy(title,rgb,sizeof title);
  // Skip the last title draws. The first wait must still use frame 89.
  media::begin(0);
  assert(media::render(0,70,rgb));
  for(unsigned id : {25u,25u,26u}) {
    media::begin(id);
    for(unsigned f=0;f<media::length(id);++f) {
      assert(media::render(id,f,rgb));
      memcpy(reference,title,sizeof title);
      if(id==25) trackerPortraitWait(reference,f*40);
      else trackerPortraitFade(reference,f*40);
      assert(!memcmp(reference,rgb,sizeof rgb));
    }
  }
  assert(media::length(1)==208);
  for(unsigned f=0;f<208;++f) {
    assert(media::render(1,f,rgb));
    for(int y=0;y<80;++y) {
      uint16_t row[160];
      max_panel_idle::renderArtRow(f*40,y,row);
      for(int x=0;x<160;++x) {
        auto p=rgb+3*(y*160+x);
        assert(((p[0]>>3)<<11 | (p[1]>>2)<<5 | p[2]>>3)==row[x]);
      }
    }
  }
}
