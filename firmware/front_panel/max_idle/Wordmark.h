#pragma once
#include <stdint.h>
namespace wordmark {
// Five-pixel-high ink, right aligned on the native 160 by 80 display.
constexpr const char *rows[] = {
 "010 011 011 111 1001 111   011 010 1001 111 110 010 100 000",
 "101 100 100 100 1101 010   100 101 1101 010 101 101 100 010",
 "111 010 100 110 1101 010   100 101 1101 010 110 101 100 111",
 "101 001 100 100 1011 010   100 101 1011 010 101 101 100 010",
 "101 110 011 111 1001 010   011 010 1001 010 101 010 111 000"
};

inline void pixel(uint8_t *rgb,int x,int y,uint32_t color) {
  uint8_t *p=rgb+3*(160*y+x);
  p[0]=color>>16; p[1]=color>>8; p[2]=color;
}
constexpr uint16_t glyph(unsigned a,unsigned b,unsigned c,unsigned d,unsigned e) {
  return (a<<12)|(b<<9)|(c<<6)|(d<<3)|e;
}
inline uint16_t letter(char c) {
  switch(c) {
    case 'O': return glyph(2,5,5,5,2);
    case 'R': return glyph(6,5,6,5,5);
    case 'A': return glyph(2,5,7,5,5);
    case 'L': return glyph(4,4,4,4,7);
    case 'E': return glyph(7,4,6,4,7);
    case 'Y': return glyph(5,5,2,2,2);
    default:  return glyph(6,1,2,0,2);
  }
}
inline void signalBars(uint8_t *rgb,int right,int baseline,int level) {
  if(level<0 || level>4) {
    for(int i=0;i<4;++i) pixel(rgb,right-i,baseline-2,0x999d9e);
    return;
  }
  for(int bar=0;bar<4;++bar) {
    const int height=2+bar;
    const uint32_t color=bar<level ? 0x6cd392 : 0x777c80;
    for(int y=0;y<height;++y) for(int dx=0;dx<2;++dx)
      pixel(rgb,right-10+3*bar+dx,baseline-y,color);
  }
}
inline void draw(uint8_t *rgb,const char *mode,int level) {
  constexpr int right=157;
  for(int y=0;y<5;++y) for(int x=0;x<59;++x)
    if(rows[y][x]=='1') pixel(rgb,right-58+x,3+y,0xca9d7b);
  int end=0;
  while(mode[end]) ++end;
  int x=right+1;
  while(end) {
    char c=mode[--end];
    if(c=='M' || c=='N') {
      const uint8_t m[5]={17,27,21,17,17}, n[5]={9,13,13,11,9};
      int width=c=='M'?5:4;
      x-=width;
      for(int y=0;y<5;++y) for(int i=0;i<width;++i)
        if((c=='M'?m[y]:n[y]) & (1<<(width-1-i))) pixel(rgb,x+i,10+y,0xbeb2a8);
    } else {
      x-=3;
      uint16_t bits=letter(c);
      for(int i=0;i<15;++i)
        if(bits & (1<<(14-i))) pixel(rgb,x+i%3,10+i/3,0xbeb2a8);
    }
    --x;
  }
  signalBars(rgb,right,21,level);
}
}
