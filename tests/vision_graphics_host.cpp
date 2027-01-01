// Exercise the application loop without a desktop, decoder or hardware.
#include "graphics_host.h"
#include <cassert>
#include <unistd.h>

using namespace ascent;

struct Sink : GraphicsOutput {
  mutable uint64_t time = 100;
  mutable int faultAfter = -1;
  unsigned cost = 0;
  bool fail = false;
  unsigned draws = 0, clears = 0;
  uint32_t left = 0, right = 0;
  uint64_t now() const override {
    if (faultAfter >= 0 && faultAfter-- == 0)
      return 0;
    return time;
  }
  bool submit(const uint32_t *p, unsigned w, unsigned h) override {
    assert(w == 2 && h == 1);
    ++draws;
    time += cost;
    left = p[0];
    right = p[1];
    return !fail;
  }
  void clear() override {
    ++clears;
    left = right = 0;
  }
};

struct Feed final : GraphicsSource {
  uint32_t ink = 0xff123456;
  uint64_t gen = 17, stamp = 0, seq = 0;
  unsigned starts = 0, stops = 0, reads = 0, id = 0;
  bool allowed = true;
  bool start() override { ++starts; return allowed; }
  void stop() override { ++stops; }
  uint64_t generation() override { return gen; }
  int read(ac_graphics &g, unsigned key, uint64_t instance, uint64_t now) override {
    assert(instance == gen);
    ++reads;
    id = key;
    if (!stamp)
      return 0;
    uint64_t captured = stamp;
    stamp = 0;
    return ac_graphics_publish(&g, key, &ink, 1, 1, 1, ++seq, captured, now);
  }
};

static void independent() {
  Feed a, b;
  Sink s;
  uint32_t canvas[2];
  GraphicsHost host(s, canvas, 2, 2, 1, 10);
  ac_graphics_config left{31,0,0,1,1,0,50,500}, right{32,1,0,1,1,1,50,100};
  assert(host.load(left, a));
  b.allowed = false;
  assert(!host.load(right, b));
  assert(!host.load(right, a));
  b.allowed = true;
  assert(host.load(right, b));
  assert(!host.load(left, b));
  assert(host.step() == -1 && !a.reads);
  host.surface(true);
  s.time = a.stamp = b.stamp = 101;
  assert(host.step() == 10 && s.left && s.right);
  unsigned first = a.id;
  // Both reads return zero. Only the right layer expires.
  s.time = 201;
  assert(host.step() == 10 && s.left && !s.right);
  assert(s.draws == 2);
  s.time = 211;
  b.stamp = 211;
  assert(host.step() == 10 && s.right);
  assert(host.show(31, false) && !s.left && s.right);
  assert(host.show(31, true));
  a.stamp = 210;
  host.step();
  assert(!s.left && s.right);
  s.time = 225;
  a.stamp = 225;
  host.step();
  assert(s.left && s.right);
  a.gen = 0;
  s.time = 240;
  host.step();
  assert(!s.left && s.right);
  a.gen = 18;
  a.seq = 0;
  s.time = a.stamp = 255;
  host.step();
  assert(!s.left && s.right && a.id != first);
  s.time = a.stamp = 265;
  host.step();
  assert(s.left && s.right);
  host.surface(false);
  assert(!s.left && !s.right);
  s.time = 266;
  host.surface(true);
  a.stamp = b.stamp = 265;
  host.step();
  assert(!s.left && !s.right);
  s.time = a.stamp = b.stamp = 276;
  host.step();
  assert(s.left && s.right);
  s.time = 0;
  assert(host.step() == AC_GRAPHICS_CLOCK_RETRY_MS && !s.left && !s.right);
  unsigned clears = s.clears;
  for (int n = 0; n < 5; ++n)
    assert(host.step() == AC_GRAPHICS_CLOCK_RETRY_MS && s.clears == clears);
  s.time = 270;
  assert(host.step() == AC_GRAPHICS_CLOCK_RETRY_MS);
  s.time = 280;
  a.stamp = 279;
  host.step();
  assert(!s.left);
  s.time = a.stamp = b.stamp = 300;
  s.fail = true;
  assert(host.step() > 0 && !s.left && !s.right);
  s.fail = false;
  s.time = 310;
  host.step();
  assert(s.left && s.right);
  assert(host.unload(31) && !s.left && s.right && a.stops == 1 && !b.stops);
  assert(!host.unload(31));
  assert(host.load(left, a));
  s.time = a.stamp = 320;
  host.step();
  assert(s.left && s.right);
  assert(host.unload(32) && s.left && !s.right);
  host.shutdown();
  assert(!s.left && !s.right && b.stops == 1 && a.stops == 2);
  assert(host.step() == -1);
}

// The only wake after the single publication is the owner's deadline.
struct TimedSink final : Sink {
  int notify = -1;
  uint64_t now() const override { return GraphicsOutput::now(); }
  void clear() override {
    Sink::clear();
    assert(write(notify, "x", 1) == 1);
  }
};

static void silent() {
  int pipefd[2];
  assert(pipe(pipefd) == 0);
  Feed a;
  TimedSink s;
  s.notify = pipefd[1];
  uint32_t canvas[2];
  GraphicsHost host(s, canvas, 2, 2, 1, 1000);
  assert(host.load({1,0,0,1,1,0,10,100}, a));
  host.surface(true);
  // Avoid publishing on the visibility transition itself.
  uint64_t start = s.now();
  while ((a.stamp = s.now()) == start)
    usleep(1000);
  assert(host.run(pipefd[0], [](GraphicsHost &, int) { return false; }));
  assert(s.draws == 1 && s.clears == 1 && a.reads == 1 && a.stops == 1);
  assert(s.now() - start >= 100);
  close(pipefd[0]);
  close(pipefd[1]);
}

static void transitions() {
  Feed a, b;
  Sink s;
  uint32_t canvas[2];
  GraphicsHost host(s, canvas, 2, 2, 1, 10);
  assert(host.load({1,0,0,1,1,0,100,100}, a));
  assert(host.load({2,0,0,1,1,0,100,500}, b));
  b.ink = 0xff777777;
  host.surface(true);
  host.show(1, false);
  a.stamp = 105;
  s.time = b.stamp = 110;
  host.step();
  s.time = 115;
  host.show(1, true);
  host.step();
  assert(s.left == b.ink);
  s.time = a.stamp = 125;
  host.step();
  assert(s.left == a.ink);
  host.show(1, false);
  a.gen++;
  a.seq = 0;
  a.stamp = 130;
  s.time = 140;
  host.show(1, true);
  host.step();
  assert(s.left == b.ink);
  s.time = a.stamp = 150;
  host.step();
  assert(s.left == a.ink);
  s.time = 0;
  host.surface(false);
  s.time = 160;
  host.step();
  a.stamp = 170;
  s.time = 180;
  host.surface(true);
  host.step();
  assert(!s.left);
  s.time = a.stamp = 190;
  s.faultAfter = 4; // fail immediately before submission
  assert(host.step() == AC_GRAPHICS_CLOCK_RETRY_MS && !s.left);
  a.stamp = 195;
  s.time = 200;
  host.step();
  assert(!s.left);
  s.time = a.stamp = b.stamp = 210;
  s.cost = 8;
  assert(host.step() == 2 && s.left == a.ink);
  s.time = 215;
  assert(host.step() == AC_GRAPHICS_CLOCK_RETRY_MS && !s.left);
  s.time = 230;
  host.step();
  s.time = a.stamp = b.stamp = 245;
  s.cost = 100;
  host.step();
  assert(s.left == b.ink);
  assert(!host.run(-1, [](GraphicsHost &, int){return false;}));
  assert(!s.left && a.stops && b.stops);
}

int main() {
  transitions();
  independent();
  silent();
}
