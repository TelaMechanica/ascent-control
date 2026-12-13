// Render the same RGB24 buffer sent to drawRGB with a synthetic idle HUD.
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <initializer_list>
#include "Timeline.h"
#include "SelectedMedia.h"
#include "Wordmark.h"

int main() {
  uint8_t pixels[160*80*3];
  for(unsigned id : {0,25,26,1,4,12,5,2,6,7,9,3,13}) {
    media::begin(id);
    fprintf(stderr,"%u %u\n",id,media::length(id));
    for(unsigned i=0;i<media::length(id);++i) {
      if(!media::render(id,i,pixels)) return 1;
      if(id && id<25) wordmark::draw(pixels,"NORMAL",3);
      if(fwrite(pixels,1,sizeof pixels,stdout)!=sizeof pixels) return 2;
    }
  }
}
