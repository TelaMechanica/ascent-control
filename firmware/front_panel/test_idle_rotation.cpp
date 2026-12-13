#include <cassert>
#include <random>
#include "max_idle/Timeline.h"
int main() {
  for(unsigned seed=0;seed<128;++seed) {
    timeline::Rotation rotation;
    std::mt19937 rng(seed);
    unsigned prev=0, older=0;
    for(unsigned round=0;round<100;++round) {
      unsigned mask=0;
      for(unsigned i=0;i<10;++i) {
        unsigned id=rotation.next([&](){return rng();});
        assert(id<=13 && id!=prev && id!=older);
        mask |= 1u<<id;
        older=prev; prev=id;
      }
      assert(mask==((1<<1)|(1<<2)|(1<<3)|(1<<4)|(1<<5)|(1<<6)|(1<<7)|(1<<9)|(1<<12)|(1<<13)));
    }
  }
}
