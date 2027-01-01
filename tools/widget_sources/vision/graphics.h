/* Application-owned, single-threaded graphics registry. Only a trusted
 * application assigns IDs, geometry, leases and immutable pixel buffers.
 * No registration by filename, hardware discovery or implicit presentation. */
#ifndef ASCENT_GRAPHICS_H
#define ASCENT_GRAPHICS_H
#include <stdint.h>
#include <string.h>

#define AC_GRAPHICS_VERSION 2
#define AC_GRAPHICS_CLOCK_RETRY_MS 100
#define AC_GRAPHICS_CAPACITY 8

typedef struct {
  unsigned id;
  int x, y;
  unsigned width, height;
  int z;
  unsigned hz, ttl_ms;
} ac_graphics_config;

typedef struct {
  ac_graphics_config config;
  const uint32_t *pixels;
  unsigned width, height, stride, order;
  uint64_t seen, sequence, captured, last_update, retired;
  int phase;
  int visible;
} ac_graphics_layer;

typedef struct {
  ac_graphics_layer items[AC_GRAPHICS_CAPACITY];
  unsigned count;
  uint64_t clock_ms, retired;
  int covered, ready, dirty;
} ac_graphics;

static inline ac_graphics_layer *ac_graphics_find(ac_graphics *g, unsigned id) {
  if (g && id)
    for (unsigned i = 0; i < g->count; ++i)
      if (g->items[i].config.id == id)
        return g->items + i;
  return NULL;
}

static inline void ac_graphics_withdraw(ac_graphics *g, unsigned id) {
  ac_graphics_layer *p = ac_graphics_find(g, id);
  if (p) {
    if (p->pixels)
      g->dirty = 1;
    g->ready = 0;
    p->pixels = NULL;
    p->last_update = 0;
    p->retired = g->clock_ms;
  }
}

static inline void ac_graphics_clear(ac_graphics *g) {
  if (!g)
    return;
  g->ready = 0;
  g->retired = g->clock_ms;
  for (unsigned i = 0; i < g->count; ++i) {
    if (g->items[i].pixels)
      g->dirty = 1;
    g->items[i].pixels = NULL;
    g->items[i].last_update = 0;
    g->items[i].retired = g->clock_ms;
  }
}

/* Stable order is independent of the transient lease ID. */
static inline int ac_graphics_register_ordered(ac_graphics *g,
                                               ac_graphics_config c,
                                               unsigned order) {
  if (!g || !c.id || g->count >= AC_GRAPHICS_CAPACITY ||
      ac_graphics_find(g, c.id) || c.x < -1920 || c.x >= 1920 || c.y < -1080 ||
      c.y >= 1080 || !c.width || c.width > 1920 || !c.height ||
      c.height > 1080 || !c.hz || c.hz > 240 || !c.ttl_ms || c.ttl_ms > 5000)
    return 0;
  g->ready = 0;
  unsigned i = g->count++;
  while (i) {
    ac_graphics_config prev = g->items[i - 1].config;
    unsigned prior = g->items[i - 1].order;
    if (prev.z > c.z || (prev.z == c.z &&
        (prior < order || (prior == order && prev.id < c.id))))
      break;
    g->items[i] = g->items[i - 1];
    --i;
  }
  memset(g->items + i, 0, sizeof(g->items[i]));
  g->items[i].config = c;
  g->items[i].order = order;
  g->items[i].retired = g->retired;
  g->items[i].visible = 1;
  return 1;
}

static inline int ac_graphics_register(ac_graphics *g, ac_graphics_config c) {
  return ac_graphics_register_ordered(g, c, c.id);
}

static inline int ac_graphics_unregister(ac_graphics *g, unsigned id) {
  ac_graphics_layer *p = ac_graphics_find(g, id);
  if (!p)
    return 0;
  g->ready = 0;
  if (p->pixels)
    g->dirty = 1;
  --g->count;
  memmove(p, p + 1, (size_t)(g->items + g->count - p) * sizeof(*p));
  memset(g->items + g->count, 0, sizeof(*p));
  return 1;
}

static inline int ac_graphics_visible(ac_graphics *g, unsigned id,
                                      int visible) {
  ac_graphics_layer *p = ac_graphics_find(g, id);
  if (!p)
    return 0;
  if (p->visible != (visible == 1))
    ac_graphics_withdraw(g, id);
  p->visible = (visible == 1);
  return 1;
}

/* Read-only delay for the owner's one-shot repaint timer. A negative
 * result means no layer needs a timer. Zero requests a repaint now.
 * Compute ages by subtraction, just like tick, without expiring pixels. */
static inline int ac_graphics_expiry_delay_ms(const ac_graphics *g,
                                              uint64_t now) {
  if (!g)
    return -1;
  if (!now || now < g->clock_ms) {
    for (unsigned i = 0; i < g->count; ++i)
      if (g->items[i].pixels)
        return 0;
    return AC_GRAPHICS_CLOCK_RETRY_MS;
  }
  int delay = -1;
  for (unsigned i = 0; i < g->count; ++i) {
    const ac_graphics_layer *p = g->items + i;
    if (!p->pixels)
      continue;
    uint64_t age = now - p->captured;
    if (age >= p->config.ttl_ms)
      return 0;
    int remaining = (int)(p->config.ttl_ms - age);
    if (delay < 0 || remaining < delay)
      delay = remaining;
  }
  return delay;
}

static inline int ac_graphics_tick(ac_graphics *g, uint64_t now) {
  if (!g)
    return 0;
  if (!now || now < g->clock_ms) {
    ac_graphics_clear(g);
    return 0;
  }
  g->clock_ms = now;
  for (unsigned i = 0; i < g->count; ++i) {
    ac_graphics_layer *p = g->items + i;
    if (p->pixels && now - p->captured >= p->config.ttl_ms) {
      p->pixels = NULL;
      g->dirty = 1;
      g->ready = 0;
    }
  }
  return 1;
}

/* Report both transitions. During a menu or video loss no new
 * publication can be retained, including a delayed in-flight update. */
static inline int ac_graphics_surface(ac_graphics *g, int visible,
                                      uint64_t now) {
  if (!ac_graphics_tick(g, now))
    return 0;
  if (visible != 1 || g->covered)
    ac_graphics_clear(g);
  g->covered = visible != 1;
  return 1;
}

/* Call after tick. Pull readers can defer a copy until it can be accepted. */
static inline int ac_graphics_rate(const ac_graphics_layer *p, uint64_t now,
                                   int *next_phase) {
  /* Keep fractional credit in thousandths of a frame. Allow sub-ms
   * timestamp quantization but never bank catch-up bursts after a pause. */
  int hz = (int)p->config.hz;
  int phase = 0;
  if (p->last_update && now - p->last_update < 1000) {
    phase = p->phase + (int)(now - p->last_update) * hz - 1000;
    if (phase <= -hz)
      return 0;
    if (phase >= hz)
      phase = 0;
  }
  *next_phase = phase;
  return 1;
}

/* All strides are in pixels. The application validates buffer capacity
 * and retains accepted storage until replacement or withdrawal. A dropped
 * rate-limited update does not refresh the old publication's deadline. */
static inline int ac_graphics_publish(ac_graphics *g, unsigned id,
                                      const uint32_t *pixels, unsigned w,
                                      unsigned h, unsigned stride, uint64_t seq,
                                      uint64_t captured, uint64_t now) {
  ac_graphics_layer *p = ac_graphics_find(g, id);
  if (!ac_graphics_tick(g, now) || !p || !seq || seq <= p->seen)
    return 0;
  p->seen = seq;
  if (g->covered || !p->visible || (captured && captured <= p->retired))
    return 0;
  if (!pixels || !w || !h || w > 1920 || h > 1080 || stride < w ||
      stride > 16384 || !captured || captured > now || captured < p->captured ||
      now - captured >= p->config.ttl_ms) {
    ac_graphics_withdraw(g, id);
    return 0;
  }
  int phase;
  if (!ac_graphics_rate(p, now, &phase))
    return 0;
  p->phase = phase;
  p->sequence = seq;
  g->ready = 0;
  g->dirty = 1;
  p->pixels = pixels;
  p->width = w;
  p->height = h;
  p->stride = stride;
  p->captured = captured;
  p->last_update = now;
  return 1;
}

static inline uint32_t ac_graphics_over(uint32_t top, uint32_t below) {
  unsigned a = top >> 24, b = below >> 24;
  if (!a)
    return below;
  if (a == 255 || !b)
    return top;
  unsigned x = a * 255, y = b * (255 - a), total = x + y;
  uint32_t out = ((total + 127) / 255) << 24;
  for (unsigned s = 0; s < 24; s += 8) {
    unsigned v = ((top >> s) & 255) * x + ((below >> s) & 255) * y;
    out |= ((v + total / 2) / total) << s;
  }
  return out;
}

/* Composite over transparent pixels of a fresh straight-alpha ARGB32 UI.
 * A covered or invalid tick retires publications, including offscreen ones.
 * Positive means ink written, zero means clean and -1 means discard. */
static inline int ac_graphics_draw(ac_graphics *g, uint32_t *dst, unsigned w,
                                   unsigned h, unsigned stride, int visible,
                                   uint64_t now) {
  if (!ac_graphics_surface(g, visible, now) || !dst || !w || !h || w > 1920 ||
      h > 1080 || stride < w || stride > 16384) {
    ac_graphics_clear(g);
    return -1;
  }
  if (visible != 1) {
    ac_graphics_clear(g);
    g->dirty = 0;
    return 0;
  }
  int ink = 0;
  for (unsigned i = 0; i < g->count; ++i) {
    const ac_graphics_layer *p = g->items + i;
    if (!p->pixels)
      continue;
    const ac_graphics_config c = p->config;
    /* Each source pixel covers a clipped rectangle. Skip transparent
     * source pixels before scaling, especially on sparse full-screen layers. */
    for (unsigned sy = 0; sy < p->height; ++sy) {
      int y0 = c.y + (int)((sy * c.height + p->height - 1) / p->height);
      int y1 = c.y + (int)(((sy + 1) * c.height + p->height - 1) / p->height);
      if (y0 < 0)
        y0 = 0;
      if (y1 > (int)h)
        y1 = (int)h;
      if (y1 <= y0)
        continue;
      const uint32_t *row = p->pixels + sy * p->stride;
      for (unsigned sx = 0; sx < p->width; ++sx) {
        const uint32_t top = row[sx];
        if (!(top >> 24))
          continue;
        int x0 = c.x + (int)((sx * c.width + p->width - 1) / p->width);
        int x1 = c.x + (int)(((sx + 1) * c.width + p->width - 1) / p->width);
        if (x0 < 0)
          x0 = 0;
        if (x1 > (int)w)
          x1 = (int)w;
        for (int y = y0; y < y1; ++y) {
          uint32_t *line = dst + (unsigned)y * stride;
          for (int x = x0; x < x1; ++x) {
            if (line[x] >> 24)
              continue;
            uint32_t color = top;
            for (unsigned j = i + 1; j < g->count && (color >> 24) != 255;
                 ++j) {
              const ac_graphics_layer *q = g->items + j;
              if (!q->pixels)
                continue;
              unsigned u = (unsigned)(x - q->config.x),
                       v = (unsigned)(y - q->config.y);
              if (u < q->config.width && v < q->config.height)
                color = ac_graphics_over(
                    color,
                    q->pixels[(v * q->height / q->config.height) * q->stride +
                              u * q->width / q->config.width]);
            }
            line[x] = color;
            ink = 1;
          }
        }
      }
    }
  }
  g->dirty = 0;
  g->ready = ink;
  return ink;
}
/* Check the last draw again immediately before submitting its private
 * copy. An intervening change or expiry invalidates that entire copy. */
static inline int ac_graphics_current(ac_graphics *g, uint64_t now) {
  return ac_graphics_tick(g, now) && g->ready;
}
#endif
