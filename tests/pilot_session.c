/* Isolated owner events. Each expected packet is independently repacked.
 * The test transport consists entirely of local memory. */
#include "session.h"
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

int main(void) {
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
