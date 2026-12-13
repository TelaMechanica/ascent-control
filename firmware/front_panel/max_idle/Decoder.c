// pl_mpeg c871f2be022ece7ef4f64230b4fb8e1fb9eb6023, MIT license in pl_mpeg.h.
#include "Decoder.h"
#include <stdlib.h>
#include <string.h>

// Only the fixed-memory buffer, video state, and three YCbCr pictures are used.
// Reset the arena when opening an independent six-second shot.
static union { uint64_t alignment; uint8_t bytes[65536]; } arena;
static size_t used;
static void *reserve(size_t size) {
    size_t start = (used + 7) & ~(size_t)7;
    if (size > sizeof(arena.bytes) - start) abort();
    used = start + size;
    return arena.bytes + start;
}
#define PLM_MALLOC reserve
#define PLM_FREE(p) ((void)(p))
#define PLM_REALLOC(p,n) (abort(), (void *)0)
#define PLM_NO_STDIO
#define PL_MPEG_IMPLEMENTATION
#include "pl_mpeg.h"
static plm_video_t *video;
void openClip(const uint8_t *data, size_t size) {
    used = 0;
    plm_buffer_t *buffer = plm_buffer_create_with_memory((uint8_t *)data, size, 0);
    video = plm_video_create_with_buffer(buffer, 1);
    plm_video_set_no_delay(video, 1);
}
int nextPicture(uint8_t *rgb) {
    plm_frame_t *frame = plm_video_decode(video);
    if (!frame || frame->width != 160 || frame->height != 80) return 0;
    if (rgb) plm_frame_to_rgb(frame, rgb, 160 * 3);
    return 1;
}
