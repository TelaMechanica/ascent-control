#pragma once
namespace timeline {
constexpr unsigned frameMs=40, waitClip=25, releaseClip=26, waitFrames=80;
inline bool neutralTitle(unsigned frame) { return frame<=9 || frame>=39; }

// Each round uses every compatible action once. Keep the two most
// recent actions out of the first two positions of the next round.
class Rotation {
  static constexpr unsigned count=10;
  unsigned ids[count]={1,4,12,5,2,6,7,9,3,13};
  unsigned position=count;
public:
  template<class Random> unsigned next(Random random) {
    if (position==count) {
      const unsigned a=ids[count-2], b=ids[count-1];
      for(unsigned i=0;i+1<count;++i) {
        unsigned j=i+random()%(count-i);
        if(i<2) while(ids[j]==a || ids[j]==b) j=i+(j-i+1)%(count-i);
        unsigned t=ids[i]; ids[i]=ids[j]; ids[j]=t;
      }
      position=0;
    }
    return ids[position++];
  }
};
}
