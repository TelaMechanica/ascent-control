/* Trusted Linux display application, one thread, no desktop dependency.
 * All callbacks are synchronous, non-reentrant and owned by the platform.
 * Only the platform may start reviewed producers or submit a surface.
 * The overlay is straight-alpha ARGB below the stock UI. */
#pragma once
#include "graphics.h"
#include <cerrno>
#include <climits>
#include <poll.h>
#include <time.h>

namespace ascent {
struct GraphicsSource {
  virtual ~GraphicsSource() = default;
  virtual bool start() = 0; // rollback partially started resources on failure
  virtual void stop() = 0;
  // Zero means unavailable. The platform keeps the previous buffers alive
  // until the registry retires its lease. A replacement needs a fresh ID.
  virtual uint64_t generation() = 0;
  virtual int read(ac_graphics &g, unsigned id, uint64_t generation,
                   uint64_t now) = 0;
};

struct GraphicsOutput {
  virtual ~GraphicsOutput() = default;
  virtual bool submit(const uint32_t *pixels, unsigned w, unsigned h) = 0;
  virtual void clear() = 0;
  virtual uint64_t now() const {
    timespec t{};
    if (clock_gettime(CLOCK_MONOTONIC, &t))
      return 0;
    return uint64_t(t.tv_sec) * 1000 + t.tv_nsec / 1000000;
  }
};

class GraphicsHost final {
  struct Entry {
    GraphicsSource *source = nullptr;
    ac_graphics_config layout{};
    uint64_t generation = 0, floor = 0;
    unsigned lease = 0;
    bool shown = true, suspended = false;
  };
  Entry entries[AC_GRAPHICS_CAPACITY]{};
  ac_graphics registry{};
  GraphicsOutput &out;
  uint32_t *canvas;
  unsigned width, height, serial = 0;
  int interval;
  bool visible = false, painted = false, clockFault = false;
  uint64_t lastPoll = 0;

  Entry *find(unsigned key) {
    for (auto &e : entries)
      if (e.source && e.layout.id == key)
        return &e;
    return nullptr;
  }
  void retire(Entry &e) {
    if (e.lease)
      ac_graphics_unregister(&registry, e.lease);
    e.lease = 0;
    e.generation = 0;
  }
  void suspend(Entry &e) {
    e.suspended = true;
    retire(e);
  }
  void blank() {
    if (painted)
      out.clear();
    painted = false;
  }
  int badClock() {
    ac_graphics_clear(&registry);
    blank();
    registry.dirty = 0;
    registry.covered = 1;
    clockFault = true;
    return AC_GRAPHICS_CLOCK_RETRY_MS;
  }
  bool refresh(Entry &e) {
    uint64_t gen = e.source->generation();
    if (!gen) {
      if (e.generation)
        suspend(e);
      return true;
    }
    if (gen != e.generation) {
      retire(e);
      if (serial == UINT_MAX)
        return true;
      if (e.suspended) {
        if (!ac_graphics_tick(&registry, out.now()))
          return false;
        e.floor = registry.clock_ms;
        e.suspended = false;
      }
      auto cfg = e.layout;
      cfg.id = ++serial;
      if (!ac_graphics_register_ordered(&registry, cfg, e.layout.id))
        return true;
      auto *layer = ac_graphics_find(&registry, cfg.id);
      if (layer->retired < e.floor)
        layer->retired = e.floor;
      e.lease = cfg.id;
      e.generation = gen;
      ac_graphics_visible(&registry, e.lease, e.shown);
    }
    if (!e.lease || !e.shown)
      return true;
    uint64_t now = out.now();
    if (!ac_graphics_tick(&registry, now))
      return false;
    int rc = e.source->read(registry, e.lease, gen, now);
    if (rc < 0)
      ac_graphics_withdraw(&registry, e.lease);
    return true;
  }

  void revalidate() {
    for (auto &e : entries) {
      if (e.source && e.lease && e.shown &&
          e.source->generation() != e.generation)
        suspend(e);
    }
  }

  // One composition at a time. A deadline can pass during the copy.
  // Recompose surviving layers before falling back to a clean surface.
  int repaint() {
    for (int attempt = 0; attempt < 2; ++attempt) {
      uint64_t now = out.now();
      if (!ac_graphics_tick(&registry, now))
        return badClock();
      if (!registry.dirty)
        return ac_graphics_expiry_delay_ms(&registry, now);
      memset(canvas, 0, size_t(width) * height * sizeof(*canvas));
      int ink = ac_graphics_draw(&registry, canvas, width, height, width,
                                 visible, now);
      if (ink <= 0) {
        blank();
      } else {
        revalidate();
        if (!ac_graphics_tick(&registry, out.now()))
          return badClock();
        if (!registry.ready) {
          registry.dirty = 1;
          continue;
        }
        if (!out.submit(canvas, width, height)) {
          out.clear();
          painted = false;
          registry.dirty = 1;
          return interval;
        }
        painted = true;
      }
      now = out.now();
      if (!ac_graphics_tick(&registry, now))
        return badClock();
      if (!registry.dirty)
        return ac_graphics_expiry_delay_ms(&registry, now);
    }
    blank();
    return 1;
  }

 public:
  // Output, scratch and every loaded source must outlive their registration.
  // The caller retains ownership of a disjoint canvas and stable layout keys.
  GraphicsHost(GraphicsOutput &sink, uint32_t *scratch, size_t capacityPixels,
               unsigned w, unsigned h, int pollMs = 16)
      : out(sink), canvas(scratch), width(w), height(h), interval(pollMs) {
    if (!w || !h || w > 1920 || h > 1080 || capacityPixels < size_t(w) * h ||
        pollMs < 1 || pollMs > 1000)
      canvas = nullptr;
    registry.covered = 1;
  }
  GraphicsHost(const GraphicsHost &) = delete;
  GraphicsHost &operator=(const GraphicsHost &) = delete;
  ~GraphicsHost() { shutdown(); }

  bool load(ac_graphics_config layout, GraphicsSource &source) {
    ac_graphics check{};
    if (!canvas || find(layout.id) || !ac_graphics_register(&check, layout))
      return false;
    for (const auto &e : entries)
      if (e.source == &source)
        return false;
    for (auto &e : entries) {
      if (e.source)
        continue;
      uint64_t floor = out.now();
      if (!floor || floor < registry.clock_ms) {
        badClock();
        return false;
      }
      if (!source.start())
        return false;
      e = Entry{&source, layout};
      e.floor = floor;
      lastPoll = 0;
      return true;
    }
    return false;
  }
  bool unload(unsigned key) {
    Entry *e = find(key);
    if (!e)
      return false;
    auto *source = e->source;
    retire(*e);
    *e = Entry{};
    repaint();
    source->stop();
    return true;
  }
  bool show(unsigned key, bool enabled) {
    Entry *e = find(key);
    if (!e)
      return false;
    if (e->shown != enabled) {
      e->shown = enabled;
      uint64_t now = out.now();
      if (!ac_graphics_tick(&registry, now))
        badClock();
      e->floor = registry.clock_ms;
      if (e->lease)
        ac_graphics_visible(&registry, e->lease, enabled);
      lastPoll = 0;
      repaint();
    }
    return true;
  }
  // Send both transitions from the actual video/menu owner.
  void surface(bool unobscured) {
    visible = unobscured;
    lastPoll = 0;
    if (!ac_graphics_surface(&registry, visible, out.now())) {
      badClock();
      return;
    }
    repaint();
  }
  void shutdown() {
    visible = false;
    blank();
    for (auto &e : entries) {
      if (e.source) {
        retire(e);
        e.source->stop();
        e = Entry{};
      }
    }
    registry.covered = 1;
    lastPoll = 0;
  }

  // Process lifecycle events before calling step. Its return value is the
  // next wait in ms, or -1 when only an external event can change the UI.
  int step() {
    if (!canvas)
      return -1;
    uint64_t now = out.now();
    if (!ac_graphics_tick(&registry, now))
      return badClock();
    if (clockFault) {
      ac_graphics_clear(&registry);
      clockFault = false;
      lastPoll = 0;
    }
    if (!visible)
      return -1;
    if (registry.covered)
      ac_graphics_surface(&registry, 1, now);
    bool active = false;
    bool due = !lastPoll || now - lastPoll >= unsigned(interval);
    for (auto &e : entries) {
      if (!e.source || !e.shown)
        continue;
      active = true;
      if (due && !refresh(e))
        return badClock();
    }
    if (due)
      lastPoll = now;
    int delay = repaint();
    if (!active || clockFault)
      return delay;
    uint64_t elapsed = registry.clock_ms - lastPoll;
    int next = elapsed >= unsigned(interval) ? 1 : interval - int(elapsed);
    return delay < 0 || next < delay ? next : delay;
  }

  // poll on a trusted local control descriptor. Events drive load/unload,
  // menu and video transitions. Returning false requests orderly shutdown.
  template<class Dispatch>
  bool run(int fd, Dispatch dispatch) {
    if (fd < 0 || !canvas) {
      shutdown();
      return false;
    }
    bool ok = true;
    int wait = 0;
    for (;;) {
      pollfd p{fd, POLLIN, 0};
      int rc = poll(&p, 1, wait);
      if (rc < 0 && errno == EINTR) {
        wait = 0;
        continue;
      }
      if (rc < 0 || (p.revents & (POLLERR | POLLNVAL))) {
        ok = false;
        break;
      }
      if ((p.revents & POLLIN) && !dispatch(*this, fd))
        break;
      if (p.revents & POLLHUP)
        break;
      wait = step();
    }
    shutdown();
    return ok;
  }
};
} // namespace ascent
