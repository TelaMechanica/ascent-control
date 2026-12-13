#pragma once
#include <stdint.h>

namespace boot {
struct Reply {
  uint8_t opcode, first;
  uint16_t length;
  uint8_t nonce[129]{};
};

class FrameReader {
 public:
  bool active() const { return pos != 0; }
  void expire(uint32_t now) {
    if (now - lastByte > 100) pos = 0;
  }
  bool feed(uint8_t b, uint32_t now, Reply &reply) {
    expire(now);
    lastByte = now;
    if (pos == 0) { pos = (b == 0xfe); return false; }
    if (pos == 1 && b != 0xef) { pos = (b == 0xfe); return false; }
    if (pos == 2) { packet = {}; packet.opcode = b; sum = check = 0; }
    if (pos == 3) packet.length = uint16_t(b) << 8;
    if (pos == 4) {
      packet.length |= b;
      if (packet.length > 512) { pos = 0; return false; }
    }
    if (pos >= 5) {
      const unsigned index = pos - 5;
      if (index < packet.length) {
        if (index == 0) packet.first = b;
        if (index < sizeof(packet.nonce)) packet.nonce[index] = b;
        sum += b;
      } else {
        switch (index - packet.length) {
          case 0: check = uint16_t(b) << 8; break;
          case 1: check |= b; break;
          case 2: if (b != 13) { pos = (b == 0xfe); return false; } break;
          case 3:
            pos = (b == 0xfe);
            if (b != 10 || sum != check) return false;
            reply = packet;
            return true;
        }
      }
    }
    ++pos;
    return false;
  }
 private:
  unsigned pos = 0;
  uint32_t lastByte = 0;
  uint16_t sum = 0, check = 0;
  Reply packet{};
};

class Gate {
 public:
  uint8_t confirmations = 0, mask = 0;
  bool ready() const { return mask == 0xff; }

  uint8_t request(uint32_t now) {
    if (ready()) return 0;
    if (pending && now - sent >= timeout()) reset();
    if (pending || (confirmations < 2 && now - sent < 1000)) return 0;
    static constexpr uint8_t fields[] = {2,3,4,13,17,19,15,11};
    pending = confirmations < 2 ? 0x60 : fields[index];
    sent = now;
    return pending;
  }
  void receive(const Reply &r, uint32_t now) {
    if (!pending || r.opcode != (pending | 0x80)) return;
    if (now - sent >= timeout() || !r.length) { reset(); return; }
    if (pending == 0x60) {
      if (r.length != 1 || r.first != 1) { reset(); return; }
      ++confirmations;
    } else {
      mask |= 1u << index++;
    }
    pending = 0;
  }
 private:
  uint8_t pending = 0, index = 0;
  uint32_t sent = 0;
  unsigned timeout() const { return pending == 0x60 ? 100 : 500; }
  void reset() { pending = index = confirmations = mask = 0; }
};

constexpr unsigned holdMs = 89 * 40;
inline void holdTitle(uint32_t now, uint32_t &start, bool ready) {
  if (!ready && now - start > holdMs) start = now - holdMs;
}
}
