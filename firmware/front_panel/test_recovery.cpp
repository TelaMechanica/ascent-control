#include <cassert>
#include "max_idle/FactoryRequest.h"
#include <cstring>
#include "max_idle/BootGate.h"

int main() {
  FactoryRequest gate;
  uint8_t data[] = {1,2,3,4,1,5,'F','A','C','T'};
  assert(!gate.consume(data,1,5,0));
  gate.observe(data,1);
  assert(!gate.consume(data,2,5,2));
  gate.observe(data,1);
  assert(!gate.consume(data,1,4,2));
  gate.observe(data,1);
  assert(!gate.consume(data,1,5,5001));
  gate.observe(data,1);
  data[0] ^= 1;
  assert(!gate.consume(data,1,5,2));
  data[0] ^= 1;
  gate.observe(data,1);
  assert(gate.consume(data,1,5,2));
  assert(!gate.consume(data,1,5,3));
  boot::FrameReader reader;
  boot::Reply reply{};
  uint8_t query[] = {0xfe, 0xef, 0xf4, 0, 4, 255, 1, 2, 3, 1, 5, 13, 10};
  int replies = 0;
  for (int attempt = 0; attempt < 2; ++attempt) {
    for (auto byte : query) {
      if (!reader.feed(byte, 1, reply)) continue;
      assert(reply.opcode == 0xf4 && reply.length == 4);
      assert(!memcmp(reply.nonce, query + 5, 4));
      ++replies;
    }
    assert(replies == 1);
    query[10] ^= 1;
  }
  const uint8_t action[] = {254,239,245,0,10,1,2,3,4,1,5,'F','A','C','T',1,46,13,10};
  bool valid = false;
  for (auto byte : action) valid = reader.feed(byte, 2, reply);
  assert(valid && reply.opcode == 0xf5 && reply.length == 10 && !memcmp(reply.nonce,data,10));
  uint8_t normal[] = {0xfe, 0xef, 0x83, 0, 1, 3, 0, 3, 13, 10};
  for (auto byte : normal) if (reader.feed(byte, 2, reply)) ++replies;
  assert(replies == 2 && reply.opcode == 0x83 && reply.first == 3);
}
