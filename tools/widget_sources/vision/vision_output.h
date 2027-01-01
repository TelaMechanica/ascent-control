/* Synchronous adapter for a dedicated, application-owned ARGB layer.
 * The application supplies both callbacks on its display thread. replace
 * must copy the active rectangle before returning. Both return 1 on success.
 * clear removes only this layer, including when the screen size has changed.
 * Caller retains the context and the non-overlapping scratch buffer. */
#ifndef ASCENT_VISION_OUTPUT_H
#define ASCENT_VISION_OUTPUT_H
#ifdef __cplusplus
extern "C" {
#endif
#include "vision.h"

typedef struct {
  void *owner;
  int (*replace)(void *, const uint32_t *, unsigned, unsigned, unsigned);
  int (*clear)(void *);
} ascent_vision_output;

/* Return 1 for accepted ink, 0 for an accepted blank and -1 on failure.
 * On failure the owner must suppress the layer until a successful tick.
 * No display capability is inferred from reading the worker frame. */
static inline int ascent_vision_tick(ascent_vision *ctx,
                                     const ascent_vision_output *output,
                                     uint32_t *scratch, size_t bytes,
                                     unsigned w, unsigned h, unsigned stride,
                                     int video_visible) {
  if (!output || !output->clear)
    return -1;
  if (!ctx || !output->replace) {
    output->clear(output->owner);
    return -1;
  }
  int ink = ascent_vision_layer(ctx, scratch, bytes, w, h, stride,
                                video_visible == 1);
  if (ink < 0) {
    output->clear(output->owner);
    return -1;
  }
  int done = ink ? output->replace(output->owner, scratch, w, h, stride)
                 : output->clear(output->owner);
  /* A menu, a revoked lease or a delayed submission must not leave the
   * last outline on screen. Never acknowledge a failed presentation. */
  if (!ascent_vision_present(ctx, done == 1)) {
    if (ink)
      output->clear(output->owner);
    return -1;
  }
  return ink;
}

#ifdef __cplusplus
}
#endif
#endif
