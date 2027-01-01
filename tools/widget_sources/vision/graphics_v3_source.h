/* Trusted adapter between the headless host and a supervised v3 producer.
 * Never accept a channel, path, reader or identity from a widget manifest. */
#pragma once
#include "graphics_host.h"
#include "graphics_v3.h"
#include <memory>
#include <new>
#include <sys/stat.h>

namespace ascent {
struct GraphicsChannel {
  virtual ~GraphicsChannel() = default;
  virtual bool start() = 0;
  virtual void stop() = 0;
  // Verify a live, approved process AND its current private regular file
  // on every poll. Return zero while absent, revoked or being replaced.
  virtual uint64_t verifiedInstance() = 0;
};

class GraphicsV3Source final : public GraphicsSource {
  GraphicsChannel &channel;
  ac_graphics_reader reader;
  a_frame_consumer view{};
  size_t limit, allocated = 0;
  std::unique_ptr<au32[]> pixels;
  bool running = false;
  struct stat file{};

  bool inspect(struct stat &st) const {
    return !lstat(view.path, &st) && S_ISREG(st.st_mode) && st.st_size > 0 &&
           uint64_t(st.st_size) <= A_FRAME_HDR_BYTES + 3 * limit * sizeof(au32);
  }
  static bool same(const struct stat &a, const struct stat &b) {
    return a.st_dev == b.st_dev && a.st_ino == b.st_ino &&
           a.st_size == b.st_size;
  }

 public:
  GraphicsV3Source(GraphicsChannel &owner, const char *trustedPath,
                   ac_graphics_reader take, size_t maxPixels)
      : channel(owner), reader(take), limit(maxPixels) {
    if (trustedPath && *trustedPath && strlen(trustedPath) < sizeof view.path)
      a_frame_consumer_init(&view, trustedPath);
  }
  GraphicsV3Source(const GraphicsV3Source &) = delete;
  GraphicsV3Source &operator=(const GraphicsV3Source &) = delete;
  ~GraphicsV3Source() override { stop(); }

  bool start() override {
    if (running || !view.path[0] || !reader || !limit || limit > 1920u * 1080u)
      return false;
    running = channel.start();
    return running;
  }
  void stop() override {
    if (!running)
      return;
    running = false;
    a_frame_consumer_detach(&view);
    allocated = 0;
    pixels.reset();
    channel.stop();
  }
  uint64_t generation() override {
    if (!running)
      return 0;
    uint64_t gen = channel.verifiedInstance();
    struct stat current{};
    if (!gen || !inspect(current)) {
      a_frame_consumer_detach(&view);
      return 0;
    }
    // A rapid resize can reuse a millisecond-based instance ID. Force
    // a lease break on a replaced inode even in that case.
    if (view.map && (!same(file, current) || view.instance_id != gen ||
                     !ac_v3_live(&view, gen))) {
      a_frame_consumer_detach(&view);
      return 0;
    }
    if (!view.map) {
      if (!a_frame_consumer_attach(&view))
        return 0;
      if (!inspect(file) || !same(file, current) ||
          uint64_t(file.st_size) != view.map_bytes ||
          !ac_v3_live(&view, gen) || size_t(view.w) * view.h > limit) {
        a_frame_consumer_detach(&view);
        return 0;
      }
    }
    return gen;
  }
  int read(ac_graphics &g, unsigned id, uint64_t gen, uint64_t now) override {
    const auto *layer = ac_graphics_find(&g, id);
    if (!running || !layer || !ac_v3_live(&view, gen))
      return -1;
    size_t count = size_t(view.w) * view.h;
    if (!count || count > limit)
      return -1;
    // The host unregisters the old generation before the next read.
    if (allocated != count) {
      if (layer->pixels)
        return -1;
      pixels.reset(new (std::nothrow) au32[2 * count]);
      allocated = pixels ? count : 0;
      if (!pixels)
        return -1;
    }
    au32 *back = pixels.get();
    if (layer->pixels == back)
      back += count;
    return reader(&g, id, gen, &view, back, count, now);
  }
};
} // namespace ascent
