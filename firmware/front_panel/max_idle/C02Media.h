#pragma once
#include <string.h>
#include "Decoder.h"
#include "Timeline.h"
#include "TrackerIntro.h"
#include "TrackerTitle.h"
#include "TrackerPortrait.h"
#include "MaxPanelIdle.h"

namespace media {
constexpr uint8_t costume=2;
static uint8_t portrait[160*80*3];
static int last=-1;
inline unsigned length(unsigned id) {
  if (!id) return 90;
  if (id==timeline::waitClip) return timeline::waitFrames;
  if (id==timeline::releaseClip) return trackerPortraitFadeMs/timeline::frameMs;
  return max_panel_idle::cycleMs/timeline::frameMs;
}
inline void begin(unsigned id) {
  if (!id) {
    openClip(trackerIntro,sizeof trackerIntro);
    last=-1;
  }
}
inline bool render(unsigned id,int frame,uint8_t *out) {
  if (!out) return true;
  const unsigned ms=frame*timeline::frameMs;
  if (!id || id==timeline::waitClip || id==timeline::releaseClip) {
    // Catch up to the final portrait even if the last opening draw was missed.
    const int target=id ? 89 : frame;
    while (last<target) {
      if (!nextPicture(last+1==target ? portrait : nullptr)) return false;
      ++last;
      if(last==target) trackerSubtitle(portrait);
    }
    memcpy(out,portrait,sizeof portrait);
    if(id==timeline::waitClip) trackerPortraitWait(out,ms);
    if(id==timeline::releaseClip) trackerPortraitFade(out,ms);
  } else {
    uint16_t row[160];
    for(int y=0;y<80;++y) {
      max_panel_idle::renderArtRow(ms,y,row);
      for(auto pixel:row) {
        *out++=(pixel>>11)<<3;
        *out++=((pixel>>5)&63)<<2;
        *out++=(pixel&31)<<3;
      }
    }
  }
  return true;
}
}
