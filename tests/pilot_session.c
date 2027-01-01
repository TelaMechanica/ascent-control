/* Isolated owner events. Each expected packet is independently repacked.
 * The test transport consists entirely of local memory. */
#include "reader.h"
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(x)                                                               \
  do {                                                                         \
    if (!(x)) {                                                                \
      fprintf(stderr, "%s:%d: %s\n", __func__, __LINE__, #x);                  \
      exit(1);                                                                 \
    }                                                                          \
  } while (0)
enum { LO = 192, MID = 992, HI = 1792 };
static const struct ac_binding route = {.instance = 13,
                                        .source = 14,
                                        .generation = 3,
                                        .revision = 1,
                                        .feed = AC_SIDE_CRSF,
                                        .map = {1, 2, 3, 4}};
static const struct ac_policy limits = {.worker = 29,
                                        .channel_mask = 0x1ffe0,
                                        .max_input_age = 40000,
                                        .max_frame_age = 30000,
                                        .max_hold = 200000,
                                        .max_start_wait = 22000,
                                        .roll_cap = 120,
                                        .yaw_cap = 96,
                                        .manual_override = 400,
                                        .low_us = 1300,
                                        .high_us = 1700,
                                        .roll_deadband_us = 25,
                                        .yaw_deadband_us = 25,
                                        .channel = 11,
                                        .axes = AC_ROLL | AC_YAW,
                                        .weight = 50};

struct example {
  struct ac_session s;
  struct ac_delivery d;
  uint64_t now;
  uint16_t sticks[16];
  uint8_t packet[26];
};

static uint8_t checksum(const uint8_t *buf, size_t n) {
  uint16_t reg = 0;
  for (size_t i = 0; i < n; ++i) {
    reg ^= buf[i];
    for (unsigned j = 0; j < 8; ++j) {
      reg <<= 1;
      if (reg & 256)
        reg ^= 0x1d5;
    }
  }
  return (uint8_t)reg;
}

static void pack(uint8_t *out, const uint16_t *ch) {
  memset(out, 0, 26);
  out[0] = 0xc8;
  out[1] = 24;
  out[2] = 0x16;
  for (unsigned i = 0; i < 16 * 11; ++i)
    if (ch[i / 11] & (1u << (i % 11)))
      out[3 + i / 8] |= 1u << (i % 8);
  out[25] = checksum(out + 2, 23);
}

static void prepare(struct example *x, const struct ac_policy *p) {
  *x = (struct example){.now = 1000000};
  CHECK(ac_session_open(&x->s, &route, p));
  for (unsigned i = 0; i < 16; ++i)
    x->sticks[i] = (uint16_t)((i * 137 + 179) % 2048);
  x->sticks[0] = x->sticks[3] = MID;
  x->sticks[2] = x->sticks[4] = LO;
}

static void delivery(struct example *x) {
  x->now += 8000;
  x->d = (struct ac_delivery){.instance = route.instance,
                              .source = route.source,
                              .generation = route.generation,
                              .sequence = x->d.sequence + 1,
                              .captured = x->now - 100,
                              .signal_checked = x->now - 500,
                              .signal = AC_HEALTHY};
}

static void send(struct example *x, unsigned sw, enum ac_decision decision,
                 int dr, int dy) {
  delivery(x);
  x->sticks[x->s.pilot.policy.channel - 1] = (uint16_t)sw;
  pack(x->packet, x->sticks);
  uint16_t expected[16];
  memcpy(expected, x->sticks, sizeof expected);
  expected[0] = (uint16_t)(expected[0] + dr);
  expected[3] = (uint16_t)(expected[3] + dy);
  uint8_t want[26];
  pack(want, expected);
  CHECK(ac_session_frame(&x->s, x->now, &x->d, x->packet, 26) == decision);
  CHECK(memcmp(want, x->packet, 26) == 0);
}

static struct ac_report report(const struct example *x, unsigned frame) {
  return (struct ac_report){.instance = route.instance,
                            .request = x->s.request,
                            .sample = {.worker = limits.worker,
                                       .target = 19,
                                       .frame = frame,
                                       .stamp = x->now + 100,
                                       .roll = -1000,
                                       .yaw = 1000,
                                       .axes = AC_ROLL | AC_YAW,
                                       .kind = AC_TRACK}};
}

static void picture(struct example *x, unsigned frame) {
  struct ac_report v = report(x, frame);
  x->now += 150;
  CHECK(ac_session_observe(&x->s, x->now, &v));
}

static void start(struct example *x) {
  send(x, LO, AC_OFF, 0, 0);
  send(x, MID, AC_TRAIN, 0, 0);
  send(x, HI, AC_WAITING, 0, 0);
  CHECK(x->s.request == x->d.sequence);
}

static void selected(struct example *x) {
  start(x);
  picture(x, 25);
  send(x, HI, AC_SELECTED, 0, 0);
  picture(x, 26);
}

static void active(struct example *x) {
  prepare(x, &limits);
  selected(x);
  send(x, HI, AC_ADJUSTED, -60, 48);
}

static void released(const struct ac_session *s) {
  CHECK(!s->request && !s->picture.frame && !s->picture.target);
  CHECK(!s->pilot.high && !s->pilot.last.frame && !s->pilot.last.target);
  CHECK(!s->pilot.last.roll && !s->pilot.last.yaw && !s->pilot.confirmed);
}

static struct ac_acceptance stage(struct example *x, const struct ac_policy *p,
                                  unsigned sw, enum ac_decision expected) {
  delivery(x);
  x->sticks[p->channel - 1] = (uint16_t)sw;
  pack(x->packet, x->sticks);
  uint8_t original[26];
  memcpy(original, x->packet, 26);
  struct ac_acceptance a = {.binding = route,
                            .delivery = x->d,
                            .worker = p->worker,
                            .channel = p->channel,
                            .axes = p->axes,
                            .weight = p->weight,
                            .single = 1};
  CHECK(ac_session_stage(&x->s, x->now, &a, x->packet, 26) == expected);
  CHECK(!memcmp(original, x->packet, 26));
  CHECK(x->s.pending.valid == (expected == AC_PENDING));
  return a;
}

static void confirm_changes(struct example *x, const struct ac_policy *p) {
  uint8_t want[26];
  memcpy(want, x->packet, 26);
  struct ac_acceptance a = stage(x, p, HI, AC_PENDING);
  a.delivery.signal_checked = ++x->now;
  CHECK(ac_session_confirm(&x->s, x->now, &a, x->packet, 26) == AC_ADJUSTED);
  CHECK(!x->s.pending.valid && !memcmp(want, x->packet, 26));
  /* A repeated call cannot reuse even an identical pilot vector. */
  pack(x->packet, x->sticks);
  uint8_t saved[26];
  memcpy(saved, x->packet, 26);
  CHECK(ac_session_confirm(&x->s, x->now, &a, x->packet, 26) == AC_DROPPED);
  CHECK(!memcmp(saved, x->packet, 26));
}

static void stage_cases(void) {
  struct example x;
  prepare(&x, &limits);
  stage(&x, &limits, HI, AC_NEED_LOW);
  stage(&x, &limits, LO, AC_OFF);
  stage(&x, &limits, MID, AC_TRAIN);
  stage(&x, &limits, HI, AC_WAITING);
  picture(&x, 25);
  stage(&x, &limits, HI, AC_SELECTED);
  picture(&x, 26);
  stage(&x, &limits, HI, AC_PENDING);
  stage(&x, &limits, LO, AC_OFF);
  released(&x.s);

  for (unsigned i = 0; i < 8; ++i) {
    active(&x);
    struct ac_acceptance a = stage(&x, &limits, HI, AC_PENDING);
    delivery(&x);
    a.delivery = x.d;
    struct ac_acceptance *current = &a;
    uint8_t *input = x.packet;
    size_t size = 26;
    switch (i) {
    case 0:
      current = NULL;
      break;
    case 1:
      ++a.binding.revision;
      break;
    case 2:
      a.single = 0;
      break;
    case 3:
      input = NULL;
      break;
    case 4:
      size = 25;
      break;
    case 5:
      size = 52;
      break;
    case 6:
      a.delivery.signal = AC_LOST;
      break;
    case 7:
      x.packet[25] ^= 1;
      break;
    }
    uint8_t original[26];
    memcpy(original, x.packet, 26);
    CHECK(ac_session_stage(&x.s, x.now, current, input, size) == AC_DROPPED);
    CHECK(!memcmp(original, x.packet, 26) && !x.s.pending.valid);
    released(&x.s);
  }
  CHECK(ac_session_stage(NULL, 0, NULL, NULL, 0) == AC_DISABLED);
  CHECK(ac_session_confirm(NULL, 0, NULL, NULL, 0) == AC_DISABLED);
}

static void confirmation_failures(void) {
  for (unsigned fault = 0; fault < 37; ++fault) {
    struct example x;
    prepare(&x, &limits);
    selected(&x);
    struct ac_acceptance a = stage(&x, &limits, HI, AC_PENDING);
    uint8_t *packet = x.packet;
    size_t size = 26;
    struct ac_acceptance *r = &a;
    ++x.now;
    switch (fault) {
    case 0:
      ++a.binding.instance;
      break;
    case 1:
      ++a.binding.source;
      break;
    case 2:
      ++a.binding.generation;
      break;
    case 3:
      ++a.binding.revision;
      break;
    case 4:
      a.binding.feed = AC_NO_FEED;
      break;
    case 5:
      a.binding.map[2] = 4;
      break;
    case 6:
      ++a.worker;
      break;
    case 7:
      ++a.channel;
      break;
    case 8:
      a.axes = AC_ROLL;
      break;
    case 9:
      a.weight = 0;
      break;
    case 10:
      a.single = 0;
      break;
    case 11:
      a.single = 2;
      break;
    case 12:
      ++a.delivery.instance;
      break;
    case 13:
      ++a.delivery.source;
      break;
    case 14:
      ++a.delivery.generation;
      break;
    case 15:
      ++a.delivery.sequence;
      break;
    case 16:
      --a.delivery.sequence;
      break;
    case 17:
      ++a.delivery.captured;
      break;
    case 18:
      --a.delivery.signal_checked;
      break;
    case 19:
      a.delivery.signal_checked = x.now + 1;
      break;
    case 20:
      a.delivery.signal = AC_UNKNOWN;
      break;
    case 21:
      a.delivery.signal = AC_LOST;
      break;
    case 22:
      a.delivery.signal = AC_CANCELLED;
      break;
    case 23:
      x.now = x.s.picture.stamp + limits.max_frame_age + 1;
      break;
    case 24:
      x.now = x.s.clock - 1;
      break;
    case 25:
      x.sticks[10] = LO;
      pack(packet, x.sticks);
      break;
    case 26:
      ++x.sticks[2];
      pack(packet, x.sticks);
      break;
    case 27:
      ++packet[25];
      break;
    case 28:
      size = 25;
      break;
    case 29:
      packet = NULL;
      break;
    case 30:
      r = NULL;
      break;
    case 31:
      ac_session_cancel_at(&x.s, x.now);
      break;
    case 32:
      ac_session_close(&x.s);
      break;
    case 33:
      ac_session_tick(&x.s, x.now);
      break;
    case 34:
      picture(&x, 27);
      break;
    case 35:
      send(&x, LO, AC_OFF, 0, 0);
      break;
    case 36:
      send(&x, MID, AC_TRAIN, 0, 0);
      break;
    }
    uint8_t saved[26];
    memcpy(saved, x.packet, 26);
    enum ac_decision decision =
        ac_session_confirm(&x.s, x.now, r, packet, size);
    CHECK(decision == AC_DISABLED || decision == AC_DROPPED);
    CHECK(!memcmp(saved, x.packet, 26));
    struct ac_pending zero = {0};
    CHECK(!memcmp(&zero, &x.s.pending, sizeof zero));
    if (fault != 33 && fault != 34)
      released(&x.s);
    CHECK(ac_session_confirm(&x.s, x.now, &a, x.packet, 26) != AC_ADJUSTED);
    CHECK(!memcmp(saved, x.packet, 26));
  }
}

static void matrix(void) {
  for (unsigned c = 5; c <= 16; ++c) {
    for (unsigned axes = 0; axes <= 3; ++axes) {
      for (unsigned w = 0; w <= 100; ++w) {
        struct example x;
        struct ac_policy p = limits;
        p.channel = (uint8_t)c;
        p.axes = (uint8_t)axes;
        p.weight = (uint8_t)w;
        prepare(&x, &p);
        if (axes && w) {
          send(&x, HI, AC_NEED_LOW, 0, 0);
          selected(&x);
          int roll = (axes & AC_ROLL) ? -(int)((w * 120 + 50) / 100) : 0;
          int yaw = (axes & AC_YAW) ? (int)((w * 96 + 50) / 100) : 0;
          send(&x, HI, AC_ADJUSTED, roll, yaw);
          if (c == 11 && w == 50 && axes == 3) {
            for (unsigned k = 0; k < 26; ++k)
              printf("%02x", x.packet[k]);
            puts("");
          }
          confirm_changes(&x, &p);
        } else {
          send(&x, LO, AC_OFF, 0, 0);
          send(&x, MID, AC_TRAIN, 0, 0);
          send(&x, HI, AC_DISABLED, 0, 0);
          released(&x.s);
        }
        send(&x, LO, AC_OFF, 0, 0);
        released(&x.s);
      }
    }
  }
}

static void conflicting_input(void) {
  struct example x;
  active(&x);
  x.sticks[0] = 1060;
  x.sticks[3] = 910;
  send(&x, HI, AC_UNCHANGED, 0, 0);
  x.sticks[0] = 1392;
  x.sticks[3] = MID;
  send(&x, HI, AC_ADJUSTED, 0, 48);
  x.sticks[0] = MID;
  picture(&x, 27);
  send(&x, HI, AC_ADJUSTED, 0, 48);
  x.sticks[3] = 592;
  send(&x, HI, AC_DROPPED, 0, 0);
  released(&x.s);
  x.sticks[3] = MID;
  send(&x, HI, AC_NEED_LOW, 0, 0);
  selected(&x);
  send(&x, HI, AC_ADJUSTED, -60, 48);
  send(&x, MID, AC_TRAIN, 0, 0);
  released(&x.s);
  send(&x, HI, AC_NEED_LOW, 0, 0);
}

static void observations(void) {
  for (unsigned failure = 0; failure < 16; ++failure) {
    struct example x;
    active(&x);
    struct ac_report m = report(&x, 27);
    const struct ac_report *arg = &m;
    switch (failure) {
    case 0:
      m.instance++;
      break;
    case 1:
      m.request--;
      break;
    case 2:
      m.sample.worker++;
      break;
    case 3:
      m.sample.frame++;
      break;
    case 4:
      m.sample.target++;
      break;
    case 5:
      m.sample.kind = AC_RELEASE;
      break;
    case 6:
      m.sample.kind = AC_STARTING;
      break;
    case 7:
      m.sample.roll = 1001;
      break;
    case 8:
      m.sample.axes = AC_YAW;
      break;
    case 9:
      m.sample.stamp -= 31000;
      break;
    case 10:
      m.sample.stamp += 1000;
      break;
    case 11:
      m.sample = x.s.picture;
      break;
    case 12:
      m.sample.frame = 0;
      break;
    case 13:
      m.sample.kind = AC_WAIT;
      m.sample.target = 0;
      m.sample.axes = 0;
      m.sample.yaw = m.sample.roll = 0;
      break;
    case 14:
      m.sample.stamp = x.s.picture.stamp;
      break;
    default:
      arg = NULL;
      break;
    }
    CHECK(!ac_session_observe(&x.s, x.now + 500, arg));
    released(&x.s);
    CHECK(!x.s.pilot.seen_low);
    send(&x, HI, AC_NEED_LOW, 0, 0);
  }

  struct example x;
  prepare(&x, &limits);
  start(&x);
  struct ac_report wait = {.instance = route.instance,
                           .request = x.s.request,
                           .sample = {.worker = limits.worker,
                                      .kind = AC_WAIT,
                                      .frame = 1,
                                      .stamp = x.now + 1}};
  CHECK(ac_session_observe(&x.s, x.now + 2, &wait));
  send(&x, HI, AC_WAITING, 0, 0);
  picture(&x, 2);
  picture(&x, 3);
  send(&x, HI, AC_SELECTED, 0, 0);
  send(&x, HI, AC_SELECTED, 0, 0);
  picture(&x, 4);
  send(&x, HI, AC_ADJUSTED, -60, 48);
  uint64_t old = x.s.request;
  send(&x, LO, AC_OFF, 0, 0);
  released(&x.s);
  send(&x, HI, AC_WAITING, 0, 0);
  wait = report(&x, 5);
  wait.request = old;
  CHECK(!ac_session_observe(&x.s, x.now + 500, &wait));
  released(&x.s);
  send(&x, HI, AC_NEED_LOW, 0, 0);
  start(&x);
  picture(&x, 14);
  struct ac_report changed = report(&x, 15);
  changed.sample.target++;
  CHECK(!ac_session_observe(&x.s, x.now + 500, &changed));
  released(&x.s);
}

static void bad_inputs(void) {
  for (unsigned failure = 0; failure < 13; ++failure) {
    struct example x;
    active(&x);
    delivery(&x);
    pack(x.packet, x.sticks);
    uint8_t original[26];
    memcpy(original, x.packet, sizeof original);
    const struct ac_delivery *arg = &x.d;
    switch (failure) {
    case 0:
      x.d.instance++;
      break;
    case 1:
      x.d.source++;
      break;
    case 2:
      x.d.generation++;
      break;
    case 3:
      arg = NULL;
      break;
    case 4:
      x.d.signal = AC_LOST;
      break;
    case 5:
      x.d.signal = AC_CANCELLED;
      break;
    case 6:
      x.d.signal = AC_UNKNOWN;
      break;
    case 7:
      x.d.sequence--;
      break;
    case 8:
      x.d.captured = x.now + 1;
      break;
    case 9:
      x.d.captured -= 41000;
      break;
    case 10:
      x.d.signal_checked -= 41000;
      break;
    case 11:
      x.d.signal_checked = x.now + 1;
      break;
    default:
      x.d.signal_checked = x.s.signal_checked - 1;
      break;
    }
    CHECK(ac_session_frame(&x.s, x.now, arg, x.packet, 26) == AC_DROPPED);
    CHECK(!memcmp(x.packet, original, 26));
    released(&x.s);
    CHECK(!x.s.pilot.seen_low);
    CHECK((x.s.binding.instance == 0) == (failure < 4));
    if (failure >= 4)
      send(&x, HI, AC_NEED_LOW, 0, 0);
  }
  struct example x;
  active(&x);
  ++x.d.sequence;
  send(&x, HI, AC_NEED_LOW, 0, 0);
  released(&x.s);
  selected(&x);
  ac_session_cancel(&x.s);
  released(&x.s);
  send(&x, HI, AC_NEED_LOW, 0, 0);
}

static void invalid_packets(void) {
  struct example base;
  active(&base);
  delivery(&base);
  uint8_t pristine[78] = {0};
  pack(pristine, base.sticks);
  pack(pristine + 26, base.sticks);
  for (unsigned k = 0; k < 26 * 8; ++k) {
    struct ac_session s = base.s;
    uint8_t corrupt[26], copy[26];
    memcpy(corrupt, pristine, 26);
    corrupt[k / 8] ^= 1u << (k % 8);
    memcpy(copy, corrupt, 26);
    CHECK(ac_session_frame(&s, base.now, &base.d, corrupt, 26) == AC_DROPPED);
    CHECK(!memcmp(copy, corrupt, 26));
    released(&s);
  }
  for (unsigned n = 0; n <= sizeof pristine; ++n) {
    if (n == 26)
      continue;
    struct ac_session s = base.s;
    uint8_t copy[sizeof pristine];
    memcpy(copy, pristine, sizeof copy);
    CHECK(ac_session_frame(&s, base.now, &base.d, copy, n) == AC_DROPPED);
    CHECK(!memcmp(copy, pristine, sizeof copy));
    released(&s);
  }
  CHECK(ac_session_frame(&base.s, base.now, &base.d, NULL, 26) == AC_DROPPED);
  released(&base.s);
}

static void link(struct example *x, unsigned quality,
                 enum ac_decision decision) {
  uint8_t stats[14] = {0xc8, 12, 0x14, 71, 72, (uint8_t)quality};
  stats[13] = checksum(stats + 2, 11);
  uint8_t before[14];
  memcpy(before, stats, 14);
  delivery(x);
  CHECK(ac_session_frame(&x->s, x->now, &x->d, stats, 14) == decision);
  CHECK(!memcmp(stats, before, 14));
}

static void time_and_signal(void) {
  struct example x;
  active(&x);
  link(&x, 95, AC_BYPASS);
  send(&x, HI, AC_ADJUSTED, -60, 48);
  link(&x, 0, AC_DROPPED);
  released(&x.s);
  send(&x, HI, AC_NEED_LOW, 0, 0);
  selected(&x);
  link(&x, 101, AC_DROPPED);
  released(&x.s);

  /* No input comes in. Timers and shutdown still revoke authority. */
  active(&x);
  uint64_t until = x.s.picture.stamp + limits.max_frame_age;
  ac_session_tick(&x.s, until);
  CHECK(x.s.request);
  ac_session_tick(&x.s, until + 1);
  released(&x.s);

  prepare(&x, &limits);
  start(&x);
  until = x.now + limits.max_start_wait;
  ac_session_tick(&x.s, until);
  CHECK(x.s.request);
  ac_session_tick(&x.s, until + 1);
  released(&x.s);

  /* Link statistics alone cannot keep the pilot alive. */
  prepare(&x, &limits);
  send(&x, LO, AC_OFF, 0, 0);
  for (int i = 0; i < 5; ++i)
    link(&x, 100, AC_BYPASS);
  CHECK(!x.s.pilot.seen_low);
  send(&x, HI, AC_NEED_LOW, 0, 0);

  active(&x);
  for (unsigned f = 27; f <= 48; ++f) {
    picture(&x, f);
    send(&x, HI, AC_ADJUSTED, -60, 48);
  }
  ac_session_tick(&x.s, x.s.pilot.high + limits.max_hold + 1);
  released(&x.s);
  active(&x);
  ac_session_tick(&x.s, x.now - 1);
  CHECK(!x.s.binding.instance);
  released(&x.s);
}

/* Pilot packets and image receipt use independent schedules. */
static void first_arrival(void) {
  for (int search = 0; search <= 1; ++search) {
    for (unsigned t = 0; t <= limits.max_start_wait + 1; ++t) {
      struct example x;
      prepare(&x, &limits);
      start(&x);
      uint64_t started = x.now;
      struct ac_report v = report(&x, 1);
      v.sample.stamp = started + t;
      if (search)
        v.sample = (struct ac_observation_sample){.kind = AC_WAIT,
                                                  .frame = 1,
                                                  .worker = limits.worker,
                                                  .stamp = started + t};
      int accepted = ac_session_observe(&x.s, started + t, &v);
      if (t > limits.max_start_wait) {
        CHECK(!accepted);
        released(&x.s);
        continue;
      }
      CHECK(accepted);
      /* The next input arrives after the startup limit. The image is
       * still fresh. The first report cannot select or adjust by itself. */
      x.now = started + limits.max_start_wait - 1000;
      send(&x, HI, search ? AC_WAITING : AC_SELECTED, 0, 0);
      CHECK(x.s.pilot.high == started && !x.s.pilot.starting);
      picture(&x, 2);
      send(&x, HI, search ? AC_SELECTED : AC_ADJUSTED, search ? 0 : -60,
           search ? 0 : 48);
    }
  }
  struct example x;
  prepare(&x, &limits);
  start(&x);
  picture(&x, 1);
  ac_session_tick(&x.s, x.s.picture.stamp + limits.max_frame_age + 1);
  released(&x.s);
  prepare(&x, &limits);
  start(&x);
  struct ac_report late = report(&x, 1);
  CHECK(!ac_session_observe(&x.s, x.now + limits.max_start_wait + 1, &late));
  released(&x.s);
}

/* A queued low can be younger than the ordinary freshness limit and
 * still predate the event that retired the previous selection. */
static void queued_switch(void) {
  for (unsigned cause = 0; cause < 7; ++cause) {
    for (int rc = -1; rc <= 1; ++rc) {
      for (int signal = -1; signal <= 1; ++signal) {
        struct example x;
        active(&x);
        uint64_t cut = x.now + 12000;
        switch (cause) {
        case 6:
          ac_session_cancel_at(&x.s, cut);
          break;
        case 0:
          ac_session_tick(&x.s, cut);
          ac_session_cancel(&x.s);
          break;
        case 1:
          CHECK(!ac_session_observe(&x.s, cut, NULL));
          break;
        case 2:
          cut = x.s.picture.stamp + limits.max_frame_age + 1;
          ac_session_tick(&x.s, cut);
          break;
        case 3:
          delivery(&x);
          x.d.signal = AC_LOST;
          pack(x.packet, x.sticks);
          CHECK(ac_session_frame(&x.s, cut, &x.d, x.packet, 26) == AC_DROPPED);
          break;
        case 4:
          delivery(&x);
          x.sticks[limits.channel - 1] = MID;
          pack(x.packet, x.sticks);
          CHECK(ac_session_frame(&x.s, cut, &x.d, x.packet, 26) == AC_TRAIN);
          break;
        default:
          delivery(&x);
          x.sticks[0] = x.sticks[3] = HI;
          pack(x.packet, x.sticks);
          CHECK(ac_session_frame(&x.s, cut, &x.d, x.packet, 26) == AC_DROPPED);
          x.sticks[0] = x.sticks[3] = MID;
        }
        released(&x.s);
        x.now = cut + 2000;
        ac_session_tick(&x.s, cut + 500);
        ac_session_tick(&x.s, cut + 1000);
        x.d.sequence++;
        x.d.captured = cut + rc;
        x.d.signal_checked = cut + signal;
        x.d.signal = AC_HEALTHY;
        x.sticks[limits.channel - 1] = LO;
        pack(x.packet, x.sticks);
        uint8_t before[26];
        memcpy(before, x.packet, 26);
        CHECK(ac_session_frame(&x.s, x.now, &x.d, x.packet, 26) == AC_OFF);
        CHECK(!memcmp(before, x.packet, 26));
        int after = rc > 0 && signal > 0;
        CHECK(!!x.s.pilot.seen_low == after);
        send(&x, HI, after ? AC_WAITING : AC_NEED_LOW, 0, 0);
        CHECK(!!x.s.request == after);
        if (!after)
          released(&x.s);
        /* A real, later low remains sufficient in every case. */
        selected(&x);
        send(&x, HI, AC_ADJUSTED, -60, 48);
      }
    }
  }
}

static void idle_release(void) {
  struct example x;
  prepare(&x, &limits);
  /* Establish a lower bound at activation, even before the first input. */
  ac_session_cancel_at(&x.s, x.now + 7900);
  send(&x, LO, AC_OFF, 0, 0);
  CHECK(!x.s.pilot.seen_low);
  send(&x, HI, AC_NEED_LOW, 0, 0);
  selected(&x);
  send(&x, HI, AC_ADJUSTED, -60, 48);
  ac_session_cancel_at(&x.s, x.now - 1);
  CHECK(!x.s.binding.instance);
  released(&x.s);

  active(&x);
  ac_session_cancel_at(&x.s, 0);
  CHECK(!x.s.binding.instance);
  released(&x.s);
  ac_session_cancel_at(NULL, 0);

  active(&x);
  ++x.d.sequence;
  send(&x, LO, AC_OFF, 0, 0);
  CHECK(!x.s.pilot.seen_low);
  send(&x, HI, AC_NEED_LOW, 0, 0);
  selected(&x);
  send(&x, HI, AC_ADJUSTED, -60, 48);
}

static void lifecycle(void) {
  struct example x;
  active(&x);
  CHECK(!ac_session_open(&x.s, &route, &limits));
  released(&x.s);
  CHECK(!x.s.binding.instance);
  struct ac_binding b = route;
  b.instance++;
  b.revision++;
  CHECK(ac_session_open(&x.s, &b, &limits));
  delivery(&x);
  x.d.instance = b.instance;
  pack(x.packet, x.sticks);
  CHECK(ac_session_frame(&x.s, x.now, &x.d, x.packet, 26) == AC_NEED_LOW);
  b.instance++;
  CHECK(ac_session_open(&x.s, &b, &x.s.pilot.policy));
  ac_session_close(&x.s);
  CHECK(ac_session_frame(&x.s, x.now, &x.d, x.packet, 26) == AC_DISABLED);
  released(&x.s);

  for (unsigned k = 0; k < 10; ++k) {
    b = route;
    struct ac_policy p = limits;
    switch (k) {
    case 0:
      b.instance = 0;
      break;
    case 1:
      b.source = 0;
      break;
    case 2:
      b.generation = 0;
      break;
    case 3:
      b.revision = 0;
      break;
    case 4:
      b.feed = AC_NO_FEED;
      break;
    case 5:
      b.map[0] = 2;
      break;
    case 6:
      b.map[3] = 3;
      break;
    case 7:
      p.soften_opposition = 1;
      break;
    case 8:
      p.max_start_wait = 0;
      break;
    default:
      p.channel_mask = 0;
      break;
    }
    CHECK(!ac_session_open(&x.s, &b, &p));
    CHECK(!x.s.binding.instance);
  }
  CHECK(!ac_session_open(NULL, &route, &limits));
  CHECK(!ac_session_open(&x.s, NULL, &limits));
  CHECK(!ac_session_open(&x.s, &route, NULL));
  CHECK(!ac_session_observe(&x.s, x.now, NULL));
  CHECK(!ac_session_observe(NULL, 0, NULL));
  CHECK(ac_session_frame(NULL, 0, NULL, NULL, 0) == AC_DISABLED);
  ac_session_cancel(NULL);
  ac_session_close(NULL);
}

/* The bundled messages and the owner's description are constructed
 * independently. Test the whole buffer, including guard bytes. */
static void link_record(uint8_t *v, uint8_t quality) {
  memset(v, 0, 14);
  v[0] = 0xc8;
  v[1] = 12;
  v[2] = 0x14;
  v[5] = quality;
  v[13] = checksum(v + 2, 11);
}

struct batch {
  struct example x;
  struct ac_read_acceptance proof;
  uint8_t bytes[80];
};

static void grouped(struct batch *b, unsigned left, unsigned right,
                    unsigned sw) {
  struct example *x = &b->x;
  prepare(x, &limits);
  selected(x);
  delivery(x);
  x->sticks[limits.channel - 1] = (uint16_t)sw;
  memset(b->bytes, 0x55, sizeof b->bytes);
  size_t offset = 14 * left;
  for (unsigned i = 0; i < left; i++)
    link_record(b->bytes + 14 * i, 96);
  pack(b->bytes + offset, x->sticks);
  for (unsigned i = 0; i < right; i++)
    link_record(b->bytes + offset + 26 + 14 * i, 97);
  b->proof =
      (struct ac_read_acceptance){.selected = {.binding = route,
                                               .delivery = x->d,
                                               .worker = limits.worker,
                                               .channel = limits.channel,
                                               .axes = limits.axes,
                                               .weight = limits.weight,
                                               .single = 1},
                                  .complete = 1,
                                  .length = (uint8_t)(offset + 26 + 14 * right),
                                  .offset = (uint8_t)offset};
}

static void stage_read(struct batch *b, enum ac_decision expected) {
  uint8_t before[sizeof b->bytes];
  memcpy(before, b->bytes, sizeof before);
  CHECK(ac_session_stage_read(&b->x.s, b->x.now, &b->proof, b->bytes,
                              b->proof.length) == expected);
  CHECK(!memcmp(before, b->bytes, sizeof before));
  CHECK(b->x.s.pending.valid == (expected == AC_PENDING));
  if (expected == AC_DROPPED)
    released(&b->x.s);
}

static void refuse_change(struct batch *b) {
  uint8_t before[sizeof b->bytes];
  memcpy(before, b->bytes, sizeof before);
  CHECK(ac_session_confirm_read(&b->x.s, b->x.now + 5, &b->proof, b->bytes,
                                b->proof.length) != AC_ADJUSTED);
  CHECK(!b->x.s.pending.valid && !memcmp(before, b->bytes, sizeof before));
  CHECK(ac_session_confirm_read(&b->x.s, b->x.now + 6, &b->proof, b->bytes,
                                b->proof.length) != AC_ADJUSTED);
  CHECK(!memcmp(before, b->bytes, sizeof before));
}

static void read_cases(void) {
  for (unsigned left = 0; left <= 2; left++)
    for (unsigned right = 0; right <= 2 - left; right++) {
      struct batch b;
      grouped(&b, left, right, HI);
      stage_read(&b, AC_PENDING);
      uint8_t want[sizeof b.bytes];
      memcpy(want, b.bytes, sizeof want);
      b.x.sticks[0] -= 60;
      b.x.sticks[3] += 48;
      pack(want + b.proof.offset, b.x.sticks);
      b.proof.selected.delivery.signal_checked = ++b.x.now;
      CHECK(ac_session_confirm_read(&b.x.s, b.x.now, &b.proof, b.bytes,
                                    b.proof.length) == AC_ADJUSTED);
      CHECK(!memcmp(b.bytes, want, sizeof want) && !b.x.s.pending.valid);
      refuse_change(&b);

      grouped(&b, left, right, LO);
      stage_read(&b, AC_OFF);
      released(&b.x.s);
      grouped(&b, left, right, MID);
      stage_read(&b, AC_TRAIN);
      released(&b.x.s);

      /* A grouped read must respect override on each individual axis. */
      for (unsigned mask = 1; mask <= 3; mask++) {
        grouped(&b, left, right, HI);
        if (mask & AC_ROLL)
          b.x.sticks[0] = HI;
        if (mask & AC_YAW)
          b.x.sticks[3] = LO;
        pack(b.bytes + b.proof.offset, b.x.sticks);
        stage_read(&b, mask == 3 ? AC_DROPPED : AC_PENDING);
        if (mask == 3)
          continue;
        memcpy(want, b.bytes, sizeof want);
        if (!(mask & AC_ROLL))
          b.x.sticks[0] -= 60;
        if (!(mask & AC_YAW))
          b.x.sticks[3] += 48;
        pack(want + b.proof.offset, b.x.sticks);
        CHECK(ac_session_confirm_read(&b.x.s, b.x.now, &b.proof, b.bytes,
                                      b.proof.length) == AC_ADJUSTED);
        CHECK(!memcmp(b.bytes, want, sizeof want));
      }

      grouped(&b, left, right, HI);
      stage_read(&b, AC_PENDING);
      CHECK(ac_session_confirm(&b.x.s, b.x.now + 1, &b.proof.selected,
                               b.bytes + b.proof.offset, 26) == AC_DROPPED);
      released(&b.x.s);

      grouped(&b, left, right, HI);
      CHECK(ac_session_stage(&b.x.s, b.x.now, &b.proof.selected,
                             b.bytes + b.proof.offset, 26) == AC_PENDING);
      refuse_change(&b);

      grouped(&b, left, right, HI);
      const size_t n = b.proof.length;
      for (size_t i = 0; i < n; i++) {
        struct batch bad = b;
        bad.bytes[i] ^= 1;
        stage_read(&bad, AC_DROPPED);
        bad = b;
        stage_read(&bad, AC_PENDING);
        bad.bytes[i] ^= 1;
        refuse_change(&bad);
      }
      for (unsigned i = 0; i <= 255; i++)
        if (i != b.proof.offset) {
          struct batch bad = b;
          bad.proof.offset = (uint8_t)i;
          stage_read(&bad, AC_DROPPED);
        }
    }
  struct batch b;
  grouped(&b, 1, 0, HI);
  b.proof.length = 14;
  b.proof.offset = 0;
  stage_read(&b, AC_BYPASS);
  CHECK(b.x.s.request && b.x.s.pilot.last_rc < b.x.d.captured);
  for (unsigned i = 0; i < 256; i++) {
    grouped(&b, 1, 0, HI);
    link_record(b.bytes, (uint8_t)i);
    stage_read(&b, i && i <= 100 ? AC_PENDING : AC_DROPPED);
  }
  for (unsigned i = 0; i < 12; i++) {
    grouped(&b, 1, 1, HI);
    stage_read(&b, AC_PENDING);
    switch (i) {
    case 0:
      link_record(b.bytes, 90);
      break;
    case 1:
      link_record(b.bytes + 40, 91);
      break;
    case 2:
      b.proof.offset = 0;
      break;
    case 3:
      b.proof.complete = 0;
      break;
    case 4:
      b.proof.length = 40;
      break;
    case 5:
      b.proof.selected.single = 0;
      break;
    case 6:
      b.proof.selected.delivery.signal = AC_LOST;
      break;
    case 7:
      ++b.proof.selected.binding.generation;
      break;
    case 8:
      ac_session_cancel(&b.x.s);
      break;
    case 9:
      ac_session_tick(&b.x.s, b.x.now + 1);
      break;
    case 10:
      b.x.now += limits.max_frame_age;
      break;
    case 11:
      b.proof.selected.weight--;
      break;
    }
    refuse_change(&b);
  }
  grouped(&b, 0, 0, HI);
  pack(b.bytes + 26, b.x.sticks);
  b.proof.length = 52;
  stage_read(&b, AC_DROPPED);
  grouped(&b, 1, 2, HI);
  stage_read(&b, AC_DROPPED);
  grouped(&b, 0, 1, HI);
  link_record(b.bytes + 26, 0);
  stage_read(&b, AC_DROPPED);
  grouped(&b, 1, 1, HI);
  b.proof.selected.delivery.signal = AC_UNKNOWN;
  stage_read(&b, AC_DROPPED);
  grouped(&b, 1, 1, HI);
  b.proof.selected.delivery.signal_checked -= limits.max_input_age;
  stage_read(&b, AC_DROPPED);
  /* Losing alignment retires the old request. A later complete high
   * must never revive it, even if it contains another valid status. */
  for (unsigned split = 1; split < 26; ++split) {
    grouped(&b, 0, 0, HI);
    b.proof.complete = 0;
    b.proof.length = (uint8_t)split;
    stage_read(&b, AC_DROPPED);
    memmove(b.bytes, b.bytes + split, 26 - split);
    b.proof.length = (uint8_t)(26 - split);
    stage_read(&b, AC_DROPPED);
    delivery(&b.x);
    b.proof.selected.delivery = b.x.d;
    b.proof.complete = 1;
    b.proof.length = 40;
    pack(b.bytes, b.x.sticks);
    link_record(b.bytes + 26, 100);
    stage_read(&b, AC_NEED_LOW);
    released(&b.x.s);
  }
  for (unsigned i = 0; i < 66; i++) {
    grouped(&b, 0, 0, HI);
    if (i != 26) {
      b.proof.length = (uint8_t)i;
      stage_read(&b, AC_DROPPED);
    }
  }
  grouped(&b, 1, 0, HI);
  b.proof.complete = 0;
  stage_read(&b, AC_DROPPED);
  grouped(&b, 1, 0, HI);
  b.proof.selected.single = 0;
  stage_read(&b, AC_DROPPED);
  grouped(&b, 1, 0, HI);
  b.proof.length = 26;
  CHECK(ac_session_stage_read(&b.x.s, b.x.now, &b.proof, b.bytes, 40) ==
        AC_DROPPED);
  CHECK(ac_session_stage_read(NULL, 0, NULL, NULL, 0) == AC_DISABLED);
  CHECK(ac_session_confirm_read(NULL, 0, NULL, NULL, 0) == AC_DISABLED);
}

static const struct ac_read_position origin = {.epoch = 43};

static struct ac_extent advance(struct ac_read_cursor *c, const uint8_t *data,
                                size_t n) {
  struct ac_read_position end = c->position;
  ++end.reads;
  end.through += n;
  return ac_cursor_advance(c, &end, data, n);
}

static void boundaries(void) {
  /* The oracle knows only the lengths and positions of generated
   * records. It never interprets the test bytes. */
  static const unsigned lengths[] = {14, 14, 26, 14, 14, 26, 26, 14};
  uint8_t stream[148], copy[sizeof stream];
  unsigned start[sizeof lengths / sizeof *lengths + 1] = {0};
  struct batch b;
  grouped(&b, 0, 0, HI);
  unsigned packets = sizeof lengths / sizeof *lengths;
  for (unsigned i = 0; i < packets; i++) {
    start[i + 1] = start[i] + lengths[i];
    if (lengths[i] == 14)
      link_record(stream + start[i], 80);
    else
      memcpy(stream + start[i], b.bytes, 26);
  }
  CHECK(start[packets] == sizeof stream);
  /* A perfectly valid nested packet still belongs to the payload. */
  link_record(stream + start[2] + 5, 91);
  stream[start[2] + 25] = checksum(stream + start[2] + 2, 23);
  memcpy(copy, stream, sizeof copy);
  unsigned windows = 0;
  for (unsigned begin = 0; begin < sizeof stream; begin++) {
    struct ac_read_cursor prefix;
    CHECK(ac_cursor_anchor(&prefix, &origin));
    for (unsigned i = 0; i < begin; i++)
      CHECK(advance(&prefix, stream + i, 1).kind == AC_MANUAL_READ);
    for (unsigned n = 1; n <= AC_READ_LIMIT && begin + n <= sizeof stream;
         n++) {
      struct ac_read_cursor c = prefix;
      struct ac_extent got = advance(&c, stream + begin, n);
      unsigned a = 0, z = 0, controls = 0, offset = 0;
      while (start[a] < begin)
        ++a;
      while (start[z] < begin + n)
        ++z;
      for (unsigned i = a; i < z; i++)
        if (lengths[i] == 26) {
          ++controls;
          offset = start[i] - begin;
        }
      enum ac_layout want = AC_MANUAL_READ;
      if (start[a] == begin && start[z] == begin + n) {
        if (controls == 1)
          want = AC_CHANNEL_READ;
        else if (!controls && z == a + 1)
          want = AC_STATUS_READ;
      }
      CHECK(got.kind == want);
      CHECK(got.length == (want == AC_MANUAL_READ ? 0 : n));
      CHECK(got.offset == (want == AC_CHANNEL_READ ? offset : 0));
      CHECK(c.position.through == begin + n && c.position.reads == begin + 1);
      for (unsigned j = begin + n; j < sizeof stream; j++)
        CHECK(advance(&c, stream + j, 1).kind == AC_MANUAL_READ);
      CHECK(!c.used && !c.length && !c.crc);
      CHECK(advance(&c, b.bytes, 26).kind == AC_CHANNEL_READ);
      ++windows;
    }
  }
  CHECK(windows == 7456 && !memcmp(stream, copy, sizeof stream));
}

static void cursor_faults(void) {
  struct ac_read_cursor c = {0};
  struct batch b;
  grouped(&b, 1, 1, HI);
  const struct ac_read_position end = {43, 1, 54};
  CHECK(!ac_cursor_anchor(NULL, &origin));
  CHECK(!ac_cursor_anchor(&c, NULL));
  CHECK(!ac_cursor_anchor(&c, &(struct ac_read_position){0, 1, 15}));
  CHECK(!ac_cursor_anchor(&c, &(struct ac_read_position){1, 0, 1}));
  CHECK(!ac_cursor_anchor(&c, &(struct ac_read_position){1, 2, 1}));
  CHECK(!ac_cursor_anchor(&c, &(struct ac_read_position){1, 1, 65}));
  CHECK(ac_cursor_advance(NULL, &end, b.bytes, 54).kind == AC_NO_BOUNDARY);
  CHECK(ac_cursor_advance(&c, &end, b.bytes, 54).kind == AC_NO_BOUNDARY);
  for (unsigned n = 0; n < 12; n++) {
    CHECK(ac_cursor_anchor(&c, &origin));
    struct ac_read_position changed = end;
    switch (n) {
    case 0:
      changed.epoch++;
      break;
    case 1:
      changed.reads++;
      break;
    case 2:
      changed.reads = 0;
      break;
    case 3:
      changed.through++;
      break;
    case 4:
      changed.through--;
      break;
    case 5:
      c.used = 1;
      break;
    case 6:
      c.length = 25;
      break;
    case 7:
      c.crc = 1;
      break;
    case 8:
      changed.through = 65;
      break;
    }
    CHECK(ac_cursor_advance(&c, n == 9 ? NULL : &changed,
                            n == 10 ? NULL : b.bytes,
                            n == 11  ? 0
                            : n == 8 ? 65
                                     : 54)
              .kind == AC_NO_BOUNDARY);
    CHECK(!c.position.epoch && !c.used && !c.crc);
    CHECK(ac_cursor_advance(&c, &end, b.bytes, 54).kind == AC_NO_BOUNDARY);
  }
  CHECK(ac_cursor_anchor(
      &c, &(struct ac_read_position){43, UINT64_MAX, UINT64_MAX}));
  CHECK(advance(&c, b.bytes, 54).kind == AC_NO_BOUNDARY);

  for (unsigned i = 0; i < 54; i++)
    for (unsigned bit = 0; bit < 8; bit++) {
      CHECK(ac_cursor_anchor(&c, &origin));
      b.bytes[i] ^= (uint8_t)(1u << bit);
      CHECK(advance(&c, b.bytes, 54).kind == AC_NO_BOUNDARY);
      b.bytes[i] ^= (uint8_t)(1u << bit);
      CHECK(!c.position.epoch);
    }
  for (unsigned split = 1; split < 26; split++) {
    CHECK(ac_cursor_anchor(&c, &origin));
    uint8_t *p = b.bytes + 14;
    CHECK(advance(&c, p, split).kind == AC_MANUAL_READ);
    p[25] ^= 1;
    CHECK(advance(&c, p + split, 26 - split).kind == AC_NO_BOUNDARY);
    p[25] ^= 1;
    CHECK(advance(&c, p, 26).kind == AC_NO_BOUNDARY);
  }
  CHECK(ac_cursor_anchor(&c, &origin));
  link_record(b.bytes, 0);
  CHECK(advance(&c, b.bytes, 54).kind == AC_MANUAL_READ);
  link_record(b.bytes, 101);
  CHECK(advance(&c, b.bytes, 54).kind == AC_MANUAL_READ);
  link_record(b.bytes, 100);
  struct ac_extent extent = advance(&c, b.bytes, 54);
  CHECK(extent.kind == AC_CHANNEL_READ && extent.length == 54 &&
        extent.offset == 14);
  b.proof.length = extent.length;
  b.proof.offset = extent.offset;
  stage_read(&b, AC_PENDING);
  /* The next boundary cannot validate the previous pending change. */
  struct ac_read_position prior = c.position;
  CHECK(ac_cursor_advance(&c, &prior, b.bytes, 54).kind == AC_NO_BOUNDARY);
  b.proof.complete = 0;
  refuse_change(&b);
  released(&b.x.s);
}

/* The host supplies only its current evidence and a single, bounded read.
 * No offsets or expected corrections are visible to the input owner. */
struct side_test {
  struct example x;
  struct ac_side side;
  struct ac_read_position position;
  uint64_t origin;
  unsigned calls, fault;
  uint8_t packet[64];
};

static int inspect_side(void *host, struct ac_side_sample *state) {
  struct side_test *t = host;
  const struct ac_policy *p = &limits;
  state->now = t->x.now;
  state->origin = t->origin ? t->origin : t->x.d.captured;
  state->position = t->position;
  state->revision = 1;
  state->current = (struct ac_acceptance){.binding = route,
                                          .delivery = t->x.d,
                                          .worker = p->worker,
                                          .channel = p->channel,
                                          .axes = p->axes,
                                          .weight = p->weight,
                                          .single = 1};
  if (++t->calls == 1)
    return 1;
  CHECK(t->calls == 2 && t->x.s.pending.valid);
  switch (t->fault) {
  case 0:
    break;
  case 1:
    return 0;
  case 2:
    ++state->revision;
    break;
  case 3:
    ++state->position.epoch;
    break;
  case 4:
    ++state->position.through;
    break;
  case 5:
    ++state->position.reads;
    break;
  case 6:
    ++state->current.binding.revision;
    break;
  case 7:
    state->current.delivery.signal = AC_LOST;
    break;
  case 8:
    state->current.single = 0;
    break;
  case 9:
    state->current.delivery.signal_checked = 0;
    break;
  case 10:
    state->now += limits.max_frame_age + 1;
    break;
  case 11:
    --state->now;
    break;
  case 12:
    ++state->current.worker;
    break;
  case 13:
    ++state->current.weight;
    break;
  case 14:
    state->current.axes = AC_YAW;
    break;
  case 15:
    state->current.binding.feed = AC_NO_FEED;
    break;
  case 16:
    ++state->current.delivery.captured;
    break;
  case 17:
    ++state->current.channel;
    break;
  case 18:
    ++state->current.delivery.source;
    break;
  case 19:
    ++state->current.binding.generation;
    break;
  case 20:
    CHECK(ac_side_read(&t->side, t->packet, 26) == AC_DROPPED);
    break;
  case 21:
    state->revision = 0;
    break;
  case 22:
    ++state->now;
    break;
  case 23:
    --state->origin;
    break;
  default:
    CHECK(0);
  }
  return 1;
}

struct read_fixture {
  struct side_test *owner;
  ptrdiff_t length;
  int error, calls;
};

static ptrdiff_t read_once(void *source, void *buffer, size_t capacity) {
  struct read_fixture *f = source;
  CHECK(++f->calls == 1 && !f->owner->calls);
  CHECK(buffer == f->owner->packet && capacity == sizeof f->owner->packet);
  errno = f->error;
  return f->length;
}

static enum ac_decision side_delivery(struct side_test *t, size_t n) {
  delivery(&t->x);
  ++t->position.reads;
  t->position.through += n;
  t->calls = 0;
  struct read_fixture read = {t, (ptrdiff_t)n, EDOM, 0};
  enum ac_decision result = AC_PENDING;
  CHECK(ac_reader_receive(read_once, &read, &t->side, t->packet,
                          sizeof t->packet, &result) == (ptrdiff_t)n);
  CHECK(read.calls == 1 && errno == EDOM);
  CHECK(!t->x.s.pending.valid && result != AC_PENDING && !t->side.busy);
  return result;
}

static enum ac_decision side_switch(struct side_test *t, unsigned sw,
                                    unsigned left, unsigned right,
                                    int adjusted) {
  uint8_t expected[64];
  memset(t->packet, 0xab, sizeof t->packet);
  size_t n = 26 + 14 * (left + right);
  CHECK(n <= sizeof t->packet);
  for (unsigned j = 0; j < left; ++j)
    link_record(t->packet + 14 * j, 90);
  t->x.sticks[limits.channel - 1] = (uint16_t)sw;
  pack(t->packet + 14 * left, t->x.sticks);
  for (unsigned j = 0; j < right; ++j)
    link_record(t->packet + 26 + 14 * (j + left), 100);
  memcpy(expected, t->packet, sizeof expected);
  if (adjusted) {
    uint16_t channels[16];
    memcpy(channels, t->x.sticks, sizeof channels);
    channels[0] -= 60;
    channels[3] += 48;
    pack(expected + 14 * left, channels);
  }
  enum ac_decision result = side_delivery(t, n);
  CHECK((result == AC_ADJUSTED) == adjusted);
  CHECK(!memcmp(expected, t->packet, sizeof expected));
  return result;
}

static void ready_side(struct side_test *t) {
  *t = (struct side_test){.position.epoch = 23};
  prepare(&t->x, &limits);
  CHECK(ac_side_attach(&t->side, &t->x.s, &t->position, 0, inspect_side, t));
  CHECK(side_switch(t, HI, 0, 0, 0) == AC_NEED_LOW);
  CHECK(side_switch(t, LO, 0, 0, 0) == AC_OFF);
  CHECK(side_switch(t, MID, 1, 0, 0) == AC_TRAIN);
  CHECK(side_switch(t, HI, 0, 1, 0) == AC_WAITING);
  picture(&t->x, 1);
  CHECK(side_switch(t, HI, 1, 1, 0) == AC_SELECTED);
  picture(&t->x, 2);
}

static void owner_cases(void) {
  struct side_test t;
  for (unsigned left = 0; left <= 2; ++left) {
    for (unsigned right = 0; left + right <= 2; ++right) {
      for (unsigned fault = 0; fault <= 21; ++fault) {
        ready_side(&t);
        t.fault = fault;
        side_switch(&t, HI, left, right, !fault);
        CHECK(t.calls == 2);
        if (!fault) {
          CHECK(side_switch(&t, LO, 0, 0, 0) == AC_OFF);
          CHECK(t.calls == 1);
        } else {
          CHECK(!t.x.s.pilot.seen_low);
        }
        released(&t.x.s);
        ac_side_detach(&t.side);
        CHECK(ac_side_read(&t.side, t.packet, 26) == AC_DISABLED);
      }
    }
  }
  for (unsigned split = 1; split < 26; ++split) {
    ready_side(&t);
    uint8_t raw[26];
    pack(raw, t.x.sticks);
    memcpy(t.packet, raw, 26);
    CHECK(side_delivery(&t, split) == AC_DROPPED);
    CHECK(!memcmp(t.packet, raw, 26));
    memcpy(t.packet, raw + split, 26 - split);
    CHECK(side_delivery(&t, 26 - split) == AC_DROPPED);
    CHECK(!memcmp(t.packet, raw + split, 26 - split));
    CHECK(side_switch(&t, HI, 0, 0, 0) == AC_NEED_LOW);
    released(&t.x.s);
  }
  ready_side(&t);
  ++t.position.through;
  CHECK(side_switch(&t, HI, 0, 0, 0) == AC_DROPPED && !t.side.session);
  ready_side(&t);
  link_record(t.packet, 0);
  CHECK(side_delivery(&t, 14) == AC_DROPPED && !t.x.s.pilot.seen_low);
  released(&t.x.s);
  ready_side(&t);
  CHECK(!ac_side_attach(&t.side, &t.x.s, &t.position, 0, inspect_side, &t));
  CHECK(!t.side.session && !t.x.s.binding.instance);
}

static void watched(struct side_test *t, uint32_t age) {
  *t = (struct side_test){.position.epoch = 23};
  prepare(&t->x, &limits);
  CHECK(ac_side_attach(&t->side, &t->x.s, &t->position, age, inspect_side, t));
  CHECK(side_switch(t, LO, 0, 0, 0) == AC_DROPPED);
  CHECK(!t->x.s.pilot.seen_low);
  CHECK(side_switch(t, LO, 1, 0, 0) == AC_OFF);
  CHECK(t->side.last_status == t->x.d.captured);
  CHECK(side_switch(t, HI, 0, 0, 0) == AC_WAITING);
  picture(&t->x, 1);
  CHECK(side_switch(t, HI, 0, 0, 0) == AC_SELECTED);
  picture(&t->x, 2);
}

static void status_deadlines(void) {
  struct side_test t;
  watched(&t, 24400);
  CHECK(side_switch(&t, HI, 0, 0, 1) == AC_ADJUSTED);
  uint64_t at = t.side.last_status;
  CHECK(t.x.now == at + 24400);
  ac_side_tick(&t.side, t.x.now);
  CHECK(t.x.s.request && t.side.last_status == at);
  ac_side_tick(&t.side, t.x.now + 1);
  CHECK(!t.side.last_status && !t.x.s.pilot.seen_low);
  released(&t.x.s);
  CHECK(side_switch(&t, HI, 0, 1, 0) == AC_NEED_LOW);
  watched(&t, 24399);
  CHECK(side_switch(&t, HI, 0, 0, 0) == AC_DROPPED);
  released(&t.x.s);
  watched(&t, 24399);
  CHECK(side_switch(&t, HI, 1, 0, 0) == AC_DROPPED);
  released(&t.x.s);
  watched(&t, 24400);
  t.fault = 22;
  CHECK(side_switch(&t, HI, 0, 0, 0) == AC_DROPPED && t.calls == 2);
  released(&t.x.s);

  /* Slow reports never buy more time for pilot input, immediate loss,
   * or worker freshness. No recent channel may stand in for a report. */
  for (unsigned i = 0; i < 4; ++i) {
    watched(&t, 125000);
    CHECK(side_switch(&t, HI, 0, 0, 1) == AC_ADJUSTED);
    if (i == 0) {
      t.fault = 7;
      CHECK(side_switch(&t, HI, 1, 0, 0) == AC_DROPPED);
    } else if (i == 1) {
      link_record(t.packet, 0);
      CHECK(side_delivery(&t, 14) == AC_DROPPED);
    } else if (i == 2) {
      t.x.now += limits.max_input_age;
      CHECK(side_switch(&t, HI, 1, 0, 0) == AC_DROPPED);
    } else {
      t.fault = 9;
      CHECK(side_switch(&t, HI, 1, 0, 0) == AC_DROPPED);
    }
    released(&t.x.s);
  }
  t = (struct side_test){.position.epoch = 23};
  prepare(&t.x, &limits);
  CHECK(!ac_side_attach(&t.side, &t.x.s, &t.position, limits.max_hold + 1,
                        inspect_side, &t));
  CHECK(!ac_side_attach(&t.side, &t.x.s, NULL, 1, inspect_side, &t));
  CHECK(!ac_side_attach(&t.side, &t.x.s, &t.position, 1, NULL, &t));
}

static void source_time(void) {
  struct side_test t;
  ready_side(&t);
  t.fault = 23;
  CHECK(side_switch(&t, HI, 0, 0, 0) == AC_DROPPED);
  released(&t.x.s);
  ready_side(&t);
  t.origin = t.side.last_origin;
  CHECK(side_switch(&t, HI, 0, 0, 1) == AC_ADJUSTED);
  CHECK(t.side.last_origin == t.origin);
  ac_side_tick(&t.side, t.origin + limits.max_input_age + 1);
  released(&t.x.s);
  ready_side(&t);
  t.origin = t.x.now + 9000;
  CHECK(side_switch(&t, HI, 0, 0, 0) == AC_DROPPED);
  released(&t.x.s);
  ready_side(&t);
  t.origin = t.side.last_origin - 1;
  CHECK(side_switch(&t, HI, 0, 0, 0) == AC_DROPPED);
  released(&t.x.s);

  t = (struct side_test){.position.epoch = 23};
  prepare(&t.x, &limits);
  CHECK(ac_side_attach(&t.side, &t.x.s, &t.position, 0, inspect_side, &t));
  CHECK(side_switch(&t, LO, 0, 0, 0) == AC_OFF);
  CHECK(side_switch(&t, HI, 0, 0, 0) == AC_WAITING);
  t.origin = t.side.last_origin;
  picture(&t.x, 1);
  CHECK(side_switch(&t, HI, 0, 0, 0) == AC_SELECTED);
  picture(&t.x, 2);
  /* Repeated copies of one HIGH do not confirm another pilot update. */
  CHECK(side_switch(&t, HI, 0, 0, 0) == AC_DROPPED);
  released(&t.x.s);
  CHECK(side_switch(&t, LO, 0, 0, 0) == AC_DROPPED);
  CHECK(!t.x.s.pilot.seen_low);
}

static void reader_failures(void) {
  struct side_test t;
  const int errors[] = {EAGAIN, EWOULDBLOCK, EINTR, EIO, EBADF, 0, 0};
  for (unsigned i = 0; i < sizeof errors / sizeof *errors; ++i) {
    ready_side(&t);
    t.calls = 0;
    uint8_t before[64];
    memcpy(before, t.packet, sizeof before);
    ptrdiff_t size = i < 5 ? -1 : (i == 5 ? 0 : 65);
    struct read_fixture read = {&t, size, errors[i], 0};
    enum ac_decision result = AC_PENDING;
    CHECK(ac_reader_receive(read_once, &read, &t.side, t.packet,
                            sizeof t.packet, &result) == size);
    CHECK(read.calls == 1 && errno == errors[i] && !t.calls);
    CHECK(!memcmp(t.packet, before, sizeof before));
    if (i < 3) {
      CHECK(result == AC_BYPASS && t.side.session && t.x.s.request);
      ac_side_tick(&t.side, t.x.now + limits.max_hold + 1);
      CHECK(!t.x.s.request);
    } else {
      CHECK(result == AC_DROPPED && !t.side.session && !t.x.s.request);
      read.calls = 0;
      CHECK(ac_reader_receive(read_once, &read, &t.side, t.packet,
                              sizeof t.packet, &result) == size);
      CHECK(result == AC_DISABLED && read.calls == 1 && errno == errors[i]);
    }
  }
  ready_side(&t);
  CHECK(ac_reader_receive(NULL, NULL, &t.side, NULL, 0, NULL) < 0);
  CHECK(errno == EINVAL && !t.side.session && !t.x.s.request);
}

int main(void) {
  reader_failures();
  source_time();
  status_deadlines();
  owner_cases();
  boundaries();
  cursor_faults();
  read_cases();
  stage_cases();
  confirmation_failures();
  matrix();
  conflicting_input();
  observations();
  bad_inputs();
  invalid_packets();
  time_and_signal();
  first_arrival();
  queued_switch();
  idle_release();
  lifecycle();
  puts("input session checks passed");
  return 0;
}
