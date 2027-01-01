// Linked by each widget's SDK check with its own v3 producer and reader.
#include "graphics_v3_source.h"
#include <cassert>
#include <unistd.h>
using namespace ascent;
struct Channel final : GraphicsChannel {
  const char *path;
  uint64_t instance = 0;
  bool allowed = true;
  a_frame_producer producer{};
  explicit Channel(const char *file) : path(file) {}
  bool start() override {
    return a_frame_producer_open_sz(&producer, path, ++instance, 320, 180);
  }
  void stop() override {
    a_frame_producer_close(&producer);
    assert(!unlink(path));
  }
  uint64_t verifiedInstance() override { return allowed ? instance : 0; }
  void publish(unsigned now) {
    au32 *p = a_frame_producer_begin(&producer);
    assert(p);
    memset(p, 0, producer.buf_bytes);
    p[0] = 0xffaabbcc;
    a_frame_producer_publish(&producer, now);
  }
};
struct Output final : GraphicsOutput {
  uint64_t time = 10;
  uint32_t first = 0;
  uint64_t now() const override { return time; }
  void clear() override { first = 0; }
  bool submit(const uint32_t *p, unsigned, unsigned) override {
    first = p[0];
    return true;
  }
};
int main(int argc, char **argv) {
  assert(argc == 2);
  Output output;
  Channel channel(argv[1]);
  GraphicsV3Source source(channel, argv[1], AC_TEST_READER, 640 * 360);
  uint32_t scratch[4];
  GraphicsHost host(output, scratch, 4, 2, 2, 5);
  host.surface(true);
  assert(host.load({1, 0, 0, 2, 2, 1, 60, 100}, source));
  channel.publish(20);
  output.time = 21;
  host.step();
  assert(output.first == 0xffaabbcc);
  assert(host.show(1, false) && !output.first);
  // Replace the mapped file with a resized generation while hidden.
  a_frame_producer next{};
  assert(a_frame_producer_open_sz(&next, argv[1], ++channel.instance, 640, 360));
  a_frame_producer_close(&channel.producer);
  channel.producer = next;
  channel.publish(22);
  output.time = 25;
  assert(host.show(1, true));
  host.step();
  assert(!output.first);
  output.time = 30;
  host.step();
  assert(!output.first);
  channel.publish(31);
  output.time = 36;
  host.step();
  assert(output.first == 0xffaabbcc);
  channel.allowed = false;
  output.time = 42;
  host.step();
  assert(!output.first);
  // A temporary grant loss resets the transport cursor. The previously
  // displayed frame must stay retired even if the file is unchanged.
  channel.allowed = true;
  output.time = 50;
  host.step();
  assert(!output.first);
  channel.publish(51);
  output.time = 55;
  host.step();
  assert(output.first == 0xffaabbcc);
  // Same generation number, different file, still live old mapping.
  a_frame_producer old = channel.producer;
  assert(a_frame_producer_open_sz(&channel.producer, argv[1], channel.instance, 320, 180));
  output.time = 60;
  host.step();
  assert(!output.first);
  output.time = 65;
  host.step();
  assert(!output.first);
  channel.publish(66);
  output.time = 70;
  host.step();
  assert(output.first == 0xffaabbcc);
  a_frame_producer_close(&old);
  assert(host.unload(1));
  assert(!host.unload(1));
}
