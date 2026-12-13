#include "max_idle/BuildReceipt.h"
#include "max_idle/BootGate.h"
#include <cassert>
int main() {
  uint8_t nonce[]={0xfe,0xef,13,10},digest[32],frame[build_receipt::frameSize];
  for(unsigned i=0;i<32;++i) digest[i]=255-i;
  for(unsigned costume=1;costume<=2;++costume) for(unsigned patch=4;patch<=5;++patch) {
    assert(build_receipt::encode(frame,costume,patch,nonce,digest));
    boot::FrameReader reader;
    boot::Reply reply;
    unsigned received=0;
    for(uint8_t b:frame) received+=reader.feed(b,0,reply);
    assert(received==1 && reply.opcode==0x76 && reply.length==39);
    assert(reply.first==1 && reply.nonce[1]==costume && reply.nonce[2]==patch);
    assert(!memcmp(reply.nonce+3,nonce,4) && !memcmp(reply.nonce+7,digest,32));
  }
  assert(!build_receipt::encode(frame,3,5,nonce,digest));
  assert(!build_receipt::encode(frame,1,0,nonce,digest));
}
