/* Independent enumeration of reachable PWM plateaus. No radio endpoint. */
#include "session.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(x)                                                               \
  do {                                                                         \
    if (!(x)) {                                                                \
      fprintf(stderr, "failed line %d\n", __LINE__);                           \
      exit(1);                                                                 \
    }                                                                          \
  } while (0)
static const struct ac_binding binding = {.instance = 3,
                                          .source = 1,
                                          .generation = 2,
                                          .revision = 7,
                                          .feed = AC_SIDE_CRSF,
                                          .map = {1, 2, 3, 4}};

static const struct ac_policy example = {.worker = 6,
                                         .channel_mask = 1u << 10,
                                         .max_input_age = 25000,
                                         .max_frame_age = 26000,
                                         .max_hold = 200000,
                                         .max_start_wait = 20000,
                                         .roll_cap = 141,
                                         .yaw_cap = 87,
                                         .manual_override = 819,
                                         .low_us = 1280,
                                         .high_us = 1720,
                                         .roll_deadband_us = 21,
                                         .yaw_deadband_us = 16,
                                         .channel = 10,
                                         .axes = 3,
                                         .weight = 50,
                                         .scale = AC_AFTER_DEADBAND};

static int effective(int ticks, int zone) {
  int v = 5 * ticks / 8 - 620;
  return v > zone ? v - zone : v < -zone ? v + zone : 0;
}

static int expected(int input, int units, int weight, int cap, int zone,
                    int override) {
  int sign = units < 0 ? -1 : 1;
  int initial = effective(input, zone);
  if (!units || initial * sign < 0 || abs(input - 992) >= override)
    return input;
  int limit = (cap * weight + 50) / 100;
  int stop = input;
  for (int k = 0; k < limit; ++k) {
    if (stop + sign < 172 || stop + sign > 1811)
      break;
    stop += sign;
  }
  int room = abs(effective(stop, zone) - initial);
  int target = room * abs(units) / 1000;
  for (int t = input;; t += sign) {
    if (abs(effective(t, zone) - initial) == target)
      return t;
    CHECK(t != stop);
  }
}

static void encode(uint8_t *dst, const int *in) {
  *dst++ = 0xc8;
  *dst++ = 24;
  uint8_t *start = dst;
  *dst++ = 22;
  unsigned bits = 0, used = 0;
  for (int j = 0; j < 16; ++j) {
    bits |= (unsigned)in[j] << used;
    used += 11;
    while (used >= 8) {
      *dst++ = (uint8_t)bits;
      bits >>= 8;
      used -= 8;
    }
  }
  unsigned rem = 0;
  for (; start < dst; ++start) {
    rem ^= *start;
    for (int j = 0; j < 8; ++j) {
      rem <<= 1;
      if (rem & 256)
        rem ^= 0x1d5;
    }
  }
  *dst = (uint8_t)rem;
}

static enum ac_decision apply(struct ac_session *s, unsigned seq, const int *in,
                              int roll, int yaw) {
  uint64_t now = 100000 + seq * 5000;
  struct ac_delivery d = {.instance = 3,
                          .source = 1,
                          .generation = 2,
                          .sequence = seq,
                          .signal = AC_HEALTHY,
                          .captured = now - 70,
                          .signal_checked = now - 150};
  int out[16];
  memcpy(out, in, sizeof(out));
  out[0] = roll;
  out[3] = yaw;
  uint8_t bytes[26], reference[26];
  encode(bytes, in);
  encode(reference, out);
  enum ac_decision result = ac_session_frame(s, now, &d, bytes, sizeof(bytes));
  CHECK(!memcmp(bytes, reference, sizeof(bytes)));
  return result;
}

static unsigned tested;
static void trial(struct ac_policy p, int r, int y, int u, int v) {
  struct ac_session state = {0};
  CHECK(ac_session_open(&state, &binding, &p));
  int in[16] = {0};
  for (int i = 0; i < 16; ++i)
    in[i] = (tested * 23u + i * 183u) % 2048;
  in[0] = in[3] = 992;
  in[2] = in[4] = in[9] = 172;
  CHECK(apply(&state, 1, in, 992, 992) == AC_OFF);
  in[9] = 992;
  CHECK(apply(&state, 2, in, 992, 992) == AC_TRAIN);
  in[9] = 1811;
  tested++;
  if (!p.weight || !p.axes) {
    CHECK(apply(&state, 3, in, 992, 992) == AC_DISABLED);
    CHECK(!state.request);
    return;
  }
  CHECK(apply(&state, 3, in, 992, 992) == AC_WAITING);
  struct ac_report report = {.instance = 3,
                             .request = state.request,
                             .sample = {.worker = 6,
                                        .target = 11,
                                        .frame = 1,
                                        .stamp = 116000,
                                        .roll = (int16_t)u,
                                        .yaw = (int16_t)v,
                                        .axes = 3,
                                        .kind = AC_TRACK}};
  CHECK(ac_session_observe(&state, 117000, &report));
  CHECK(apply(&state, 4, in, 992, 992) == AC_SELECTED);
  report.sample.frame = 2;
  report.sample.stamp = 121000;
  CHECK(ac_session_observe(&state, 122000, &report));
  in[0] = r;
  in[3] = y;
  int a = (p.axes & AC_ROLL) ? expected(r, u, p.weight, p.roll_cap,
                                        p.roll_deadband_us, p.manual_override)
                             : r;
  int b = (p.axes & AC_YAW) ? expected(y, v, p.weight, p.yaw_cap,
                                       p.yaw_deadband_us, p.manual_override)
                            : y;
  enum ac_decision result = apply(&state, 5, in, a, b);
  unsigned manual = (abs(r - 992) >= p.manual_override ? AC_ROLL : 0) |
                    (abs(y - 992) >= p.manual_override ? AC_YAW : 0);
  if ((manual & p.axes) == p.axes)
    CHECK(result == AC_DROPPED);
  else
    CHECK(result == (a != r || b != y ? AC_ADJUSTED : AC_UNCHANGED));
  in[9] = 172;
  CHECK(apply(&state, 6, in, r, y) == AC_OFF);
  CHECK(!state.request && !state.pilot.last.target);
}

int main(void) {
  struct ac_session s = {0};
  struct ac_policy p = example;
  p.scale = 2;
  CHECK(!ac_session_open(&s, &binding, &p));
  p = example;
  p.soften_opposition = 1;
  CHECK(!ac_pilot_init(&s.pilot, &p));
  for (unsigned weight = 0; weight <= 100; ++weight) {
    p = example;
    p.weight = (uint8_t)weight;
    for (int z = 172; z <= 1811; z++) {
      trial(p, z, 1983 - z, 743, -603);
      trial(p, z, 1983 - z, -997, 991);
    }
  }
  const int boundary[] = {172, 173, 174, 368,  900,  949,  958,  959, 990,
                          991, 992, 993, 1019, 1027, 1400, 1810, 1811};
  const int widths[] = {0, 1, 21, 37, 80};
  for (unsigned j = 0; j < sizeof(boundary) / sizeof(boundary[0]); j++) {
    for (unsigned k = 0; k < sizeof(widths) / sizeof(widths[0]); k++) {
      p = example;
      p.roll_deadband_us = (uint16_t)widths[k];
      p.yaw_deadband_us = (uint16_t)widths[4 - k];
      p.weight = (uint8_t)(k * 23 + 8);
      p.axes = (uint8_t)(j % 3 + 1);
      for (int n = -1000; n <= 1000; n++)
        trial(p, boundary[j], boundary[16 - j], n, -n);
    }
  }
  for (int n = 0; n <= 1000; n++) {
    p = example;
    p.weight = (uint8_t)(n % 101);
    p.roll_cap = 818;
    p.yaw_cap = 1;
    trial(p, 992, 992, -n, n);
    trial(p, 992, 992, n, -n);
  }
  printf("%u interval checks passed\n", tested);
  return 0;
}
