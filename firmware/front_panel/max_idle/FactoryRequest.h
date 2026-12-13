#pragma once
#include <stdint.h>
#include <string.h>

// Correlate one local UART request with the preceding panel query.
// The receiver service separately verifies the selected MAX and user intent.
class FactoryRequest {
  uint8_t id[4]{};
  uint32_t started = 0;
  bool pending = false;
 public:
  void observe(const uint8_t *nonce, uint32_t now) {
    memcpy(id, nonce, sizeof(id));
    started = now;
    pending = true;
  }
  bool consume(const uint8_t *data, uint8_t mode, uint8_t patch, uint32_t now) {
    const bool fresh = pending && now - started < 5000;
    pending = false;
    return fresh && (patch == 4 || patch == 5) && data[4] == mode &&
           data[5] == patch && !memcmp(id, data, sizeof(id)) &&
           !memcmp(data + 6, "FACT", 4);
  }
};
