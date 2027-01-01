/* Consumer for the 320x180 straight ARGB subset of ASCENT frame-v3.
 * Fixed-size pread snapshots avoid mappings that survive inode replacement
 * or fault on truncation. No file can select a path or an allocation size. */
#define _POSIX_C_SOURCE 200809L
#include "paths.h"
#include "vision.h"
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
  uint32_t magic, version, header_size, width, height, stride, count, flags;
  uint64_t size, total, instance, sequence, time_ms, frames;
  uint32_t active, reserved[9];
} frame_header;

_Static_assert(sizeof(frame_header) == 120, "frame-v3 layout");
_Static_assert(offsetof(frame_header, sequence) == 56,
               "frame-v3 sequence offset");

static int fresh(uint64_t stamp, uint64_t now) {
  return stamp && stamp <= now && now - stamp <= VISION_FRESH_MS;
}

static uint64_t lease(void) {
  uint64_t id = 0;
  int fd = private_file(VISION_LEASE, sizeof id);
  if (fd < 0)
    return 0;
  if (read(fd, &id, sizeof id) != sizeof id)
    id = 0;
  close(fd);
  return id;
}

static int snapshot(ascent_vision *v) {
  if (!private_directory(VISION_BASE) || !private_directory(VISION_RUNTIME))
    return 0;
  uint64_t owner = lease();
  if (!owner)
    return 0;
  const size_t plane = sizeof(v->pixels),
               length = sizeof(frame_header) + 3 * plane;
  int fd = private_file(VISION_FRAME, (off_t)length);
  if (fd < 0)
    return 0;
  frame_header h, end;
  struct stat a, b;
  int valid =
      !fstat(fd, &a) && a.st_size == (off_t)length &&
      pread(fd, &h, sizeof h, 0) == sizeof h && h.magic == 0x32414d41 &&
      h.version == 3 && h.header_size == sizeof h && h.width == VISION_W &&
      h.height == VISION_H && h.stride == 4 * VISION_W && h.count == 3 &&
      h.flags == 1 && h.size == plane && h.total == length && h.instance &&
      h.sequence && h.frames == h.sequence &&
      h.active == (h.sequence - 1) % 3 && fresh(h.time_ms, vision_ms()) &&
      pread(fd, v->pixels, plane, (off_t)(sizeof h + h.active * plane)) ==
          (ssize_t)plane &&
      pread(fd, &end, sizeof end, 0) == sizeof end &&
      !memcmp(&h, &end, sizeof h) && !lstat(VISION_FRAME, &b) &&
      a.st_ino == b.st_ino && a.st_dev == b.st_dev && b.st_size == a.st_size &&
      fresh(h.time_ms, vision_ms());
  close(fd);
  if (!valid || h.instance != owner || owner != lease() ||
      h.instance < v->instance ||
      (h.instance == v->instance &&
       (h.sequence < v->sequence || h.time_ms < v->sample_ms ||
        (h.sequence == v->sequence &&
         (v->withdrawn || h.time_ms != v->sample_ms)))))
    return 0;
  v->withdrawn = 0;
  v->sequence = h.sequence;
  v->instance = h.instance;
  v->sample_ms = h.time_ms;
  return 1;
}

static uint32_t over(uint32_t src, uint32_t dst) {
  unsigned alpha = src >> 24;
  uint32_t out = 0xff000000u;
  for (unsigned shift = 0; shift < 24; shift += 8) {
    unsigned s = (src >> shift) & 255, d = (dst >> shift) & 255;
    out |= ((s * alpha + d * (255 - alpha) + 127) / 255) << shift;
  }
  return out;
}

static int draw(ascent_vision *v, uint32_t *base, size_t bytes, unsigned w,
                unsigned h, unsigned stride, int video_visible, int layer) {
  if (!v)
    return -1;
  v->pending = v->outlined = 0;
  if (!base || ((uintptr_t)base % _Alignof(uint32_t)) || w < VISION_W ||
      w > 1920 || w % VISION_W || h != (w / VISION_W) * VISION_H ||
      stride < 4 * w || stride % 4 || stride > 16384 ||
      (size_t)h * stride > bytes)
    return -1;
  if (layer)
    for (unsigned y = 0; y < h; ++y)
      memset(base + y * (stride / 4), 0, w * 4);
  v->pending = 1;
  if (!video_visible || !snapshot(v)) {
    /* A short menu or source interruption can end inside one freshness
     * interval. A new publication is required even in that interval. */
    v->withdrawn = 1;
    return 0;
  }
  const unsigned scale = w / VISION_W;
  for (unsigned row = 0; row < VISION_H; ++row) {
    for (unsigned col = 0; col < VISION_W; ++col) {
      uint32_t value = v->pixels[row * VISION_W + col];
      if (!(value >> 24))
        continue;
      v->outlined = 1;
      for (unsigned i = 0; i < scale; ++i) {
        uint32_t *p = base + (row * scale + i) * (stride / 4) + col * scale;
        for (unsigned j = 0; j < scale; ++j)
          p[j] = layer ? value : over(value, p[j]);
      }
    }
  }
  return v->outlined;
}

int ascent_vision_compose(ascent_vision *v, uint32_t *base, size_t bytes,
                          unsigned w, unsigned h, unsigned stride,
                          int video_visible) {
  return draw(v, base, bytes, w, h, stride, video_visible, 0);
}

int ascent_vision_layer(ascent_vision *v, uint32_t *output, size_t bytes,
                        unsigned w, unsigned h, unsigned stride,
                        int video_visible) {
  return draw(v, output, bytes, w, h, stride, video_visible, 1);
}

int ascent_vision_present(ascent_vision *v, int submitted) {
  if (!v || !v->pending)
    return 0;
  v->pending = 0;
  if (!private_directory(VISION_BASE))
    return 0;
  uint64_t now = vision_ms();
  if (!submitted || !now) {
    unlink(VISION_ACK);
    return 0;
  }
  /* Frame validity and renderer liveness are independent. The caller
   * must clear a late or withdrawn frame. It does not invalidate the
   * renderer's last successful submission or extend its timestamp. */
  if (v->outlined && (!fresh(v->sample_ms, now) || lease() != v->instance))
    return 0;
  char temp[] = VISION_ACK ".XXXXXX";
  int fd = mkstemp(temp);
  if (fd < 0)
    return 0;
  char line[144];
  int length =
      snprintf(line, sizeof line,
               "present-v1 %" PRIu64 " %" PRIu64 " %" PRIu64 " %" PRIu64 "\n",
               now, v->outlined ? v->instance : 0,
               v->outlined ? v->sequence : 0, v->outlined ? v->sample_ms : 0);
  int ok = length > 0 && (size_t)length < sizeof line &&
           write(fd, line, (size_t)length) == length;
  if (close(fd) || !ok || rename(temp, VISION_ACK)) {
    unlink(temp);
    return 0;
  }
  return 1;
}
