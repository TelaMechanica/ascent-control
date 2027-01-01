/* Optional host SDK for approved, attached ASCENT frame-v3 consumers.
 * Link one matching transport. The widget never supplies a pointer or path.
 * The caller provides separate back storage and a new ID per producer. */
#ifndef ASCENT_GRAPHICS_V3_H
#define ASCENT_GRAPHICS_V3_H
#include "graphics.h"
#ifdef __cplusplus
extern "C" {
#endif
#include "ascent_frame.h"
#ifdef __cplusplus
}
#endif
#if A_FRAME_VERSION != 3 || A_FRAME_BUFFERS != 3
#error "This adapter requires the reviewed v3 triple-buffer transport"
#endif

typedef int (*ac_graphics_reader)(ac_graphics *, unsigned, au64,
                                  a_frame_consumer *, au32 *, size_t, au64);

static inline int ac_v3_live(const a_frame_consumer *c, au64 instance) {
  const volatile a_frame_hdr *h = c->hdr;
  return h && instance && c->instance_id == instance &&
         h->instance_id == instance && h->flags == A_FF_PRODUCER_LIVE;
}

/* 1 accepted, 0 no update (including contention), -1 invalid input.
 * Always check registry invalidation even if this particular reader is idle.
 * The timestamp is the publication time of the widget's rendered pixels. */
static inline int ac_graphics_take_v3(ac_graphics *g, unsigned id, au64 instance,
                                     a_frame_consumer *c, au32 *back,
                                     size_t capacity_pixels, au64 now,
                                     unsigned max_height) {
  if (!ac_graphics_find(g, id) || !ac_graphics_tick(g, now))
    return -1;
  if (!c || !c->map || !ac_v3_live(c, instance) ||
      c->w < A_FRAME_MIN_W || c->w > A_FRAME_MAX_W ||
      c->h < A_FRAME_MIN_H || c->h > A_FRAME_MAX_H || c->h > max_height ||
      c->map_bytes != A_FRAME_FILE_BYTES_OF(c->w, c->h) ||
      c->buf_bytes != A_FRAME_BUF_BYTES_OF(c->w, c->h) ||
      !back || capacity_pixels < (size_t)c->w * c->h) {
    ac_graphics_withdraw(g, id);
    return -1;
  }
  for (unsigned i = 0; i < g->count; ++i) {
    const ac_graphics_layer *p = &g->items[i];
    if (!p->pixels)
      continue;
    uintptr_t dst = (uintptr_t)back, src = (uintptr_t)p->pixels;
    size_t used = ((size_t)(p->height - 1) * p->stride + p->width) * sizeof(*back);
    if (dst <= src ? src - dst < c->buf_bytes : dst - src < used)
      return -1;
  }

  int phase;
  if (!ac_graphics_rate(ac_graphics_find(g, id), now, &phase))
    return 0;
  const volatile a_frame_hdr *h = c->hdr;
  for (int attempt = 0; attempt < 2; ++attempt) {
    au64 seq = h->seq;
    if (!seq || seq == c->last_seq)
      return 0;
    __sync_synchronize();
    au64 stamp = h->publish_ms;
    /* The transport advances last_seq even when an overlapping write
     * changes the timestamp. Only commit a checked, matching snapshot. */
    a_frame_consumer trial = *c;
    int rc = a_frame_consumer_take(&trial, back, c->buf_bytes);
    __sync_synchronize();
    if (!ac_v3_live(c, instance) || rc == A_FRAME_TAKE_DETACHED) {
      ac_graphics_withdraw(g, id);
      return -1;
    }
    if (rc != A_FRAME_TAKE_OK || trial.last_seq != seq ||
        h->publish_ms != stamp || h->active != (seq - 1) % A_FRAME_BUFFERS ||
        h->seq != seq)
      continue;
    if (h->frames != seq) {
      /* A writer advances active and frames before the sequence commit. */
      if (h->active != (seq - 1) % A_FRAME_BUFFERS || h->seq != seq)
        continue;
      return -1;
    }
    if (stamp > now)
      return 0; /* A writer may have used the next clock tick. */
    c->last_seq = seq;
    c->frames_taken = trial.frames_taken;
    c->torn_retries = trial.torn_retries;
    return ac_graphics_publish(g, id, back, c->w, c->h, c->w, seq, stamp, now);
  }
  return 0;
}
#endif
