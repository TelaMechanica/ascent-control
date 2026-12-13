// Compile with the build's generated ClipIndex.h and run with its video.bin.
#include <cassert>
#include <cstdio>
#include <fstream>
#include <iterator>
#include <vector>
#include "ClipIndex.h"
#include "max_idle/Decoder.h"
#include "max_idle/Rest.h"
#include "max_idle/C01Media.h"

int main(int argc,char **argv) {
  assert(argc==2);
  std::ifstream file(argv[1],std::ios::binary);
  std::vector<uint8_t> pool((std::istreambuf_iterator<char>(file)),{});
  std::vector<uint8_t> rgb(160*80*3), restFrame;
  std::vector<bool> covered(pool.size());
  for(unsigned id : {1,2,3,4,5,6,7,9,12,13,0,25,26}) {
    std::vector<uint8_t> stream;
    auto clip=clips[id];
    for(unsigned i=0;i<clip.count;++i) {
      auto part=segments[clip.first+i];
      assert(part.offset+part.size<=pool.size());
      auto start=pool.begin()+part.offset;
      stream.insert(stream.end(),start,start+part.size);
      for(unsigned j=0;j<part.size;++j) covered[part.offset+j]=true;
    }
    assert(clip.count==1 || stream.size()<=clipScratchBytes);
    openClip(stream.data(),stream.size());
    unsigned count=clipFrames[id];
    assert(count==(id==0?90u:id==25?80u:id==26?47u:150u));
    for(unsigned i=0;i<count;++i) {
      assert(nextPicture(rgb.data()));
      rest::apply(rgb.data(),id,i);
      if(restFrame.empty()) restFrame=rgb;
      if((count==150 && i==0) || ((count==150 || id==26) && i+1==count))
        assert(rgb==restFrame);
    }
    assert(!nextPicture(nullptr));
    printf("%u %u frames OK\n",id,count);
  }
  for(bool used : covered) assert(used);
  // A menu may interrupt decoding before the current action reaches rest.
  // Exercise the actual flash and scratch-buffer paths for every ordered pair.
  constexpr unsigned idle[]={1,2,3,4,5,6,7,9,12,13};
  for(auto before:idle) for(auto after:idle) {
    media::begin(before);
    for(int frame=0;frame<=49;++frame)
      assert(media::render(before,frame,frame==49?rgb.data():nullptr));
    media::begin(after);
    assert(media::render(after,0,rgb.data()));
    assert(rgb==restFrame);
  }
}
