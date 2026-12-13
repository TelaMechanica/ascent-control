#pragma once
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
void openClip(const uint8_t *data, size_t size);
int nextPicture(uint8_t *rgb);
#ifdef __cplusplus
}
#endif
