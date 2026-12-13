#pragma once
#include <string.h>
#include "Decoder.h"
#include "Rest.h"
#include "ClipIndex.h"
#include "VideoData.h"

namespace media {
constexpr uint8_t costume=1;
static uint8_t clipScratch[clipScratchBytes];
inline unsigned length(unsigned id) { return clipFrames[id]; }
inline void begin(unsigned id) {
  const Clip &clip = clips[id];
  if (clip.count == 1) {
    const Segment &part = segments[clip.first];
    openClip(videoData + part.offset, part.size);
    return;
  }
  size_t size = 0;
  for (unsigned i = 0; i < clip.count; ++i) {
    const Segment &part = segments[clip.first + i];
    memcpy(clipScratch + size, videoData + part.offset, part.size);
    size += part.size;
  }
  openClip(clipScratch, size);
}

inline bool render(unsigned id,int frame,uint8_t *out) {
  if(!nextPicture(out)) return false;
  if(out) rest::apply(out,id,frame);
  return true;
}
}
