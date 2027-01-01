/* Receiver SDK for an owner of a video surface or separate transparent layer.
 * There is no display discovery, UI interception or video output in this API.
 * The caller owns presentation and reports success only after submitting it. */
#ifndef ASCENT_VISION_H
#define ASCENT_VISION_H
#include <stddef.h>
#include <stdint.h>

#define VISION_W 320
#define VISION_H 180
#define VISION_FRESH_MS 80
typedef struct {
  uint32_t pixels[VISION_W * VISION_H];
  uint64_t instance, sequence, sample_ms;
  int pending, outlined;
  /* After visibility loss, never redisplay the last accepted publication. */
  int withdrawn;
} ascent_vision;

/* One zero-initialized context per surface. Call for every new display tick,
 * including a tick with no mark. 1 means blended, 0 transparent, -1 invalid. */
int ascent_vision_compose(ascent_vision *ctx, uint32_t *base, size_t bytes,
                          unsigned width, unsigned height, unsigned stride,
                          int video_visible);
/* Dedicated straight ARGB layer for an existing renderer. The entire active
 * region is replaced on each valid call, even on loss of source or lease.
 * Caller owns the output buffer, which must not overlap the context. A zero
 * return requires presenting the clear layer or hiding the prior one. */
int ascent_vision_layer(ascent_vision *ctx, uint32_t *output, size_t bytes,
                        unsigned width, unsigned height, unsigned stride,
                        int video_visible);
/* Commit or cancel the preceding composition. Acknowledges submission to
 * the owning renderer only. It cannot attest to a particular video output. */
int ascent_vision_present(ascent_vision *ctx, int submitted);
#endif
