#pragma once
#include <stdint.h>

// The AC+ image builder personalizes these five bytes before export.
// Values select a MAX key (2..4) or widget action (6 or 10 through 13), or 0 for no action.
namespace joystick_profile {
struct Record { char tag[16]; uint8_t keys[5]; };
static const volatile Record profile = {"NW5D-SHARED-V1", {0,2,3,4,0}};
inline unsigned logical(unsigned physical) {
  if (physical < 1 || physical > 5) return 0;
  unsigned key = profile.keys[physical - 1];
  return ((key>=2 && key<=4) || key==6 || key==10 || key==11 || key==12 || key==13) ? key : 0;
}
}
