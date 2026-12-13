#pragma once
#include <stdint.h>
#include <string.h>

// Separate from 0xf4 so a read-only build check never arms factory return.
namespace build_receipt {
constexpr unsigned payloadSize=39, frameSize=payloadSize+9;
inline bool encode(uint8_t (&frame)[frameSize],uint8_t costume,uint8_t stockPatch,
                   const uint8_t *nonce,const uint8_t *digest) {
  if ((costume!=1 && costume!=2) || (stockPatch!=4 && stockPatch!=5)) return false;
  const uint8_t header[]={0xfe,0xef,0x76,0,payloadSize,1,costume,stockPatch};
  memcpy(frame,header,sizeof header);
  memcpy(frame+8,nonce,4);
  memcpy(frame+12,digest,32);
  unsigned sum=0;
  for(unsigned i=5;i<5+payloadSize;++i) sum+=frame[i];
  frame[44]=sum>>8;
  frame[45]=sum;
  frame[46]=13;
  frame[47]=10;
  return true;
}
}
