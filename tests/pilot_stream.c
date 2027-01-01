/* Synthetic local reads. No serial endpoints, device clocks or worker I/O. */
#include "exchange.h"
#include "stream.h"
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

enum { RC = 26, STATUS = 14, LOW = 192, MID = 992, HIGH = 1792, AUX = 11 };
static const struct ac_binding binding = {.instance = 17,
                                          .source = 11,
                                          .generation = 9,
                                          .revision = 2,
                                          .feed = AC_SIDE_CRSF,
                                          .map = {1, 2, 3, 4}};
static const struct ac_read_position boundary = {43, 7, 120};
static const struct ac_policy limits = {.worker = 33,
                                        .channel_mask = 0x1ffe0,
                                        .max_input_age = 12000,
                                        .max_frame_age = 15000,
                                        .max_hold = 130000,
                                        .max_start_wait = 8000,
                                        .roll_cap = 120,
                                        .yaw_cap = 96,
                                        .manual_override = 400,
                                        .low_us = 1300,
                                        .high_us = 1700,
                                        .roll_deadband_us = 25,
                                        .yaw_deadband_us = 25,
                                        .channel = AUX,
                                        .axes = AC_ROLL | AC_YAW,
                                        .weight = 50,
                                        .max_signal_age = 45000};

static void checksum(uint8_t *p, size_t n) {
  uint16_t value = 0;
  for (size_t i = 2; i + 1 < n; ++i) {
    value ^= p[i];
    for (unsigned j = 0; j < 8; ++j) {
      value <<= 1;
      if (value & 256)
        value ^= 0x1d5;
    }
  }
  p[n - 1] = (uint8_t)value;
}

static void status(uint8_t *p, unsigned quality) {
  for (unsigned i = 0; i < STATUS; ++i)
    p[i] = (uint8_t)(i * 3);
  p[0] = 0xc8;
  p[1] = 12;
  p[2] = 0x14;
  p[5] = (uint8_t)quality;
  checksum(p, STATUS);
}

static void channels(uint8_t *p, unsigned roll, unsigned yaw, unsigned mode) {
  memset(p, 0, RC);
  p[0] = 0xc8;
  p[1] = 24;
  p[2] = 0x16;
  for (unsigned i = 0; i < 16; ++i) {
    unsigned value = i == 0         ? roll
                     : i == 3       ? yaw
                     : i == AUX - 1 ? mode
                                    : 271 + i * 83;
    for (unsigned j = 0; j < 11; ++j) {
      unsigned k = i * 11 + j;
      p[3 + k / 8] |= (uint8_t)(((value >> j) & 1u) << (k % 8));
    }
  }
  checksum(p, RC);
}

static void flip(uint8_t *p, unsigned channel, unsigned bit) {
  unsigned k = (channel - 1) * 11 + bit;
  p[3 + k / 8] ^= (uint8_t)(1u << (k % 8));
  checksum(p, RC);
}

static struct ac_read_position next(struct ac_read_position p, size_t size) {
  ++p.reads;
  p.through += size;
  return p;
}

static void record(struct ac_stream *s, uint64_t stamp, const uint8_t *p,
                   size_t n) {
  struct ac_read_position end = next(s->parser.position, n);
  CHECK(ac_stream_record(s, &end, stamp, p, n));
  CHECK(s->delivery.captured == stamp && s->delivery.sequence == end.reads);
  CHECK(s->delivery.source == binding.source);
  CHECK(s->delivery.generation == binding.generation);
  CHECK(s->delivery.instance == binding.instance);
}

static void unknown(const struct ac_stream *s) {
  CHECK(s->delivery.signal == AC_UNKNOWN && !s->delivery.signal_checked);
  CHECK(!s->origin && !s->seen);
  for (unsigned i = 0; i < sizeof s->last; ++i)
    CHECK(!s->last[i]);
}

static void unhealthy(void) {
  uint8_t bytes[STATUS + RC];
  struct ac_stream s = {0};
  for (unsigned quality = 0; quality <= 255; ++quality) {
    for (unsigned order = 0; order < 3; ++order) {
      CHECK(ac_stream_open(&s, &binding, &boundary));
      status(bytes, 50);
      record(&s, 1, bytes, STATUS);
      CHECK(s.delivery.signal_checked == 1);
      channels(bytes + (order == 1 ? STATUS : 0), MID, MID, HIGH);
      status(bytes + (order == 2 ? RC : 0), quality);
      record(&s, 2, bytes, order ? sizeof bytes : STATUS);
      if (quality && quality <= 100) {
        CHECK(s.delivery.signal == AC_HEALTHY && s.delivery.signal_checked == 2);
        CHECK(s.origin == (order ? 2u : 0u));
      } else {
        unknown(&s);
      }
    }
  }
}

static void continuity(void) {
  struct ac_stream s;
  uint8_t bytes[RC * 2];
  channels(bytes, MID, MID, LOW);
  channels(bytes + RC, MID, MID, HIGH);
  CHECK(ac_stream_open(&s, &binding, &boundary));
  record(&s, 1, bytes, RC);
  CHECK(s.delivery.signal == AC_UNKNOWN && !s.delivery.signal_checked);
  CHECK(s.origin == 1 && s.seen);
  status(bytes + RC, 100);
  record(&s, 2, bytes + RC, STATUS);
  CHECK(s.delivery.signal_checked == 2 && s.origin == 1);
  record(&s, 3, bytes, RC);
  CHECK(s.origin == 1 && s.delivery.signal_checked == 2);
  record(&s, 4, bytes, RC + STATUS);
  CHECK(s.origin == 1 && s.delivery.signal_checked == 4);
  flip(bytes, 16, 10);
  record(&s, 5, bytes, RC);
  CHECK(s.origin == 5 && s.delivery.signal_checked == 4);
  channels(bytes + RC, MID, MID, HIGH);
  record(&s, 6, bytes, sizeof bytes);
  unknown(&s);
  record(&s, 7, bytes, RC);
  CHECK(s.origin == 7 && !s.delivery.signal_checked);
  ac_stream_clear(&s);
  unknown(&s);
  CHECK(!s.parser.position.epoch && !s.delivery.instance);
}

static void fragments(void) {
  uint8_t bytes[RC + STATUS * 2], link[STATUS];
  status(link, 95);
  channels(bytes, MID, MID, HIGH);
  struct ac_stream s;
  for (size_t n = STATUS; n <= RC; n += RC - STATUS) {
    const uint8_t *raw = n == RC ? bytes : link;
    for (size_t split = 1; split < n; ++split) {
      CHECK(ac_stream_open(&s, &binding, &boundary));
      record(&s, 1, link, STATUS);
      record(&s, 2, bytes, RC);
      CHECK(s.seen && s.delivery.signal == AC_HEALTHY);
      record(&s, 3, raw, split);
      unknown(&s);
      CHECK(s.parser.used == split);
      record(&s, 4, raw + split, n - split);
      unknown(&s);
      CHECK(!s.parser.used);
      record(&s, 5, bytes, RC);
      CHECK(s.origin == 5 && !s.delivery.signal_checked);
      record(&s, 6, link, STATUS);
      CHECK(s.origin == 5 && s.delivery.signal_checked == 6);
    }
  }

  /* A whole channel record followed by a split status cannot refresh either
   * clock. The next read containing the tail plus a good record stays manual. */
  memcpy(bytes + RC, link, STATUS);
  memcpy(bytes + RC + STATUS, link, STATUS);
  CHECK(ac_stream_open(&s, &binding, &boundary));
  record(&s, 1, link, STATUS);
  record(&s, 2, bytes, RC + 3);
  unknown(&s);
  record(&s, 3, bytes + RC + 3, STATUS * 2 - 3);
  unknown(&s);
}

static void discontinuity(void) {
  struct ac_stream s;
  uint8_t bytes[STATUS + RC + STATUS];
  status(bytes, 37);
  channels(bytes + STATUS, MID, MID, HIGH);
  status(bytes + STATUS + RC, 67);
  for (unsigned k = 0; k < sizeof bytes * 8 + 7; ++k) {
    CHECK(ac_stream_open(&s, &binding, &boundary));
    record(&s, 8, bytes, sizeof bytes);
    struct ac_read_position end = next(s.parser.position, sizeof bytes);
    uint64_t stamp = 9;
    uint8_t buffer[sizeof bytes];
    memcpy(buffer, bytes, sizeof bytes);
    if (k < sizeof bytes * 8)
      buffer[k / 8] ^= (uint8_t)(1u << (k % 8));
    else {
      switch (k - sizeof bytes * 8) {
      case 0: ++end.epoch; break;
      case 1: --end.reads; break;
      case 2: ++end.reads; break;
      case 3: --end.through; break;
      case 4: ++end.through; break;
      case 5: stamp = 8; break;
      case 6: stamp = 7; break;
      }
    }
    CHECK(!ac_stream_record(&s, &end, stamp, buffer, sizeof buffer));
    unknown(&s);
    CHECK(!s.delivery.instance && !s.parser.position.epoch);
    end = next(end, sizeof bytes);
    CHECK(!ac_stream_record(&s, &end, 10, bytes, sizeof bytes));
  }
}

static void tracking(void) {
  struct ac_stream s;
  uint8_t p[RC];
  channels(p, MID, MID, HIGH);
  for (unsigned aux = 5; aux <= 16; ++aux) {
    for (unsigned axes = 0; axes <= (AC_ROLL | AC_YAW); ++axes) {
      CHECK(ac_stream_open(&s, &binding, &boundary));
      CHECK(ac_stream_track(&s, (uint8_t)aux, (uint8_t)axes));
      uint64_t t = 1;
      record(&s, t, p, RC);
      for (unsigned ch = 1; ch <= 16; ++ch) {
        int chosen = ch == aux || (ch == 1 && (axes & AC_ROLL)) ||
                     (ch == 4 && (axes & AC_YAW));
        for (unsigned bit = 0; bit < 11; ++bit) {
          uint64_t previous = s.origin;
          flip(p, ch, bit);
          record(&s, ++t, p, RC);
          CHECK(s.origin == (chosen ? t : previous));
          flip(p, ch, bit);
          record(&s, ++t, p, RC);
          CHECK(s.origin == (chosen ? t : previous));
          CHECK(!s.delivery.signal_checked);
        }
      }
    }
  }
  CHECK(!ac_stream_track(&s, AUX, AC_YAW) && !s.delivery.instance);
  CHECK(ac_stream_open(&s, &binding, &boundary));
  CHECK(!ac_stream_track(&s, 4, AC_YAW) && !s.delivery.instance);
  CHECK(ac_stream_open(&s, &binding, &boundary));
  CHECK(!ac_stream_track(&s, 17, AC_ROLL) && !s.delivery.instance);
  CHECK(ac_stream_open(&s, &binding, &boundary));
  CHECK(!ac_stream_track(&s, AUX, 4) && !s.delivery.instance);
  CHECK(ac_stream_open(&s, &binding, &boundary));
  CHECK(ac_stream_track(&s, AUX, AC_YAW));
  CHECK(!ac_stream_track(&s, AUX, AC_ROLL) && !s.delivery.instance);
  CHECK(ac_stream_open(&s, &binding, &boundary));
  record(&s, 1, p, 1);
  CHECK(!ac_stream_track(&s, AUX, AC_ROLL) && !s.delivery.instance);
}

/* Both parsers see the original delivery. The second inspection can be
 * delayed independently, without refreshing the captured input or link. */
struct owner {
  struct ac_stream stream;
  struct ac_session session;
  struct ac_side side;
  unsigned calls, delay;
  uint8_t *change;
};

enum { BASE = 1000000 };

static int inspect(void *context, struct ac_side_sample *state) {
  struct owner *o = context;
  const struct ac_stream *s = &o->stream;
  const struct ac_policy *p = &o->session.pilot.policy;
  *state = (struct ac_side_sample){.current = {.binding = binding,
                                               .delivery = s->delivery,
                                               .worker = p->worker,
                                               .channel = p->channel,
                                               .axes = p->axes,
                                               .weight = p->weight,
                                               .single = 1},
                                   .position = s->parser.position,
                                   .now = s->delivery.captured +
                                          (o->calls ? o->delay : 0),
                                   .origin = s->origin,
                                   .revision = 1};
  if (++o->calls == 2 && o->change)
    *o->change ^= 1;
  return 1;
}

static void setup(struct owner *o, uint32_t signal_age) {
  *o = (struct owner){0};
  struct ac_policy p = limits;
  p.max_signal_age = signal_age;
  CHECK(ac_session_open(&o->session, &binding, &p));
  CHECK(ac_stream_open(&o->stream, &binding, &boundary));
  CHECK(ac_stream_track(&o->stream, p.channel, p.axes));
  CHECK(ac_side_attach(&o->side, &o->session, &boundary, 0, inspect, o));
}

static void deliver(struct owner *o, unsigned t, uint8_t *raw, size_t n,
                    enum ac_decision expected) {
  uint8_t original[AC_READ_LIMIT];
  CHECK(n <= sizeof original);
  memcpy(original, raw, n);
  record(&o->stream, BASE + t, raw, n);
  CHECK(!memcmp(original, raw, n));
  o->calls = 0;
  enum ac_decision result = ac_side_read(&o->side, raw, n);
  if (result != expected)
    fprintf(stderr, "at +%u us, got %d, expected %d\n", t, result, expected);
  CHECK(result == expected);
  CHECK(o->side.session && !o->session.pending.valid);
  if (expected == AC_ADJUSTED)
    CHECK(o->calls == 2 && memcmp(original, raw, n));
  else
    CHECK(!memcmp(original, raw, n));
}

static void link_at(struct owner *o, unsigned t) {
  uint8_t bytes[STATUS];
  status(bytes, 71);
  deliver(o, t, bytes, STATUS, AC_BYPASS);
}

static void rc_at(struct owner *o, unsigned t, unsigned roll, unsigned sw,
                  enum ac_decision expected) {
  uint8_t raw[RC];
  channels(raw, roll, MID, sw);
  deliver(o, t, raw, RC, expected);
  if (expected == AC_ADJUSTED) {
    uint8_t want[RC];
    channels(want, roll - 60, MID + 48, sw);
    CHECK(!memcmp(raw, want, RC));
  }
}

static void view(struct owner *o, unsigned t) {
  struct ac_report r = {.instance = binding.instance,
                        .request = o->session.request,
                        .sample = {.worker = limits.worker,
                                   .target = 5,
                                   .frame = o->session.picture.frame + 1,
                                   .stamp = BASE + t,
                                   .roll = -1000,
                                   .yaw = 1000,
                                   .axes = AC_ROLL | AC_YAW,
                                   .kind = AC_TRACK}};
  CHECK(ac_session_observe(&o->session, BASE + t, &r));
}

static void select_existing(struct owner *o) {
  link_at(o, 0);
  rc_at(o, 1000, MID, LOW, AC_OFF);
  rc_at(o, 1500, MID, MID, AC_TRAIN);
  rc_at(o, 2000, MID, HIGH, AC_WAITING);
  CHECK(o->session.request && o->side.high_origin == BASE + 2000);
  view(o, 3000);
  rc_at(o, 4000, MID, HIGH, AC_SELECTED);
  view(o, 5000);
  CHECK(o->session.pilot.confirmed);
}

static void selected(struct owner *o, unsigned signal_age) {
  setup(o, signal_age);
  select_existing(o);
}

static void released(const struct owner *o) {
  CHECK(!o->session.request && !o->session.picture.frame &&
        !o->session.picture.target && !o->session.pilot.high &&
        !o->session.pilot.confirmed && !o->side.high_origin &&
        !o->session.pending.valid);
}

static void paired_owner(struct owner *o) {
  setup(o, limits.max_signal_age);
  o->side.status_age = limits.max_signal_age;
  CHECK(ac_stream_pair_reports(&o->stream, &o->side));
  CHECK(!ac_stream_pair_reports(&o->stream, &o->side));
  select_existing(o);
  CHECK(!ac_stream_pair_reports(&o->stream, &o->side));
}

static void paired_reports(void) {
  struct owner o;
  uint8_t data[2 * RC + STATUS], want[sizeof data];
  for (unsigned cut = 3; cut < STATUS; ++cut) {
    size_t n = RC + cut;
    for (unsigned q = 0; q <= 255; ++q) {
      paired_owner(&o);
      channels(data, MID + 1, MID, HIGH);
      status(data + RC, q);
      channels(data + RC + STATUS, MID + 2, MID, HIGH);
      memcpy(want, data, sizeof data);
      int healthy = q && q <= 100;
      int early = !healthy && cut > 5;
      deliver(&o, 6000, data, n, early ? AC_DROPPED : AC_UNCHANGED);
      CHECK(o.calls == 1);
      CHECK(!memcmp(want, data, sizeof data));
      if (!early) {
        CHECK(o.stream.delivery.signal_checked == BASE);
        CHECK(o.side.last_status == BASE && o.session.signal_checked == BASE);
        CHECK(o.side.pair.start == BASE + 6000);
      } else {
        released(&o);
        unknown(&o.stream);
      }
      deliver(&o, 7000, data + n, sizeof data - n,
              healthy ? AC_ADJUSTED : AC_DROPPED);
      CHECK(!o.stream.pair.start && !o.side.pair.start);
      if (healthy) {
        channels(want + RC + STATUS, MID + 2 - 60, MID + 48, HIGH);
        CHECK(o.session.signal_checked == BASE + 6000);
        CHECK(o.side.last_status == BASE + 6000 &&
              o.stream.delivery.signal_checked == BASE + 6000);
      } else {
        unknown(&o.stream);
        released(&o);
      }
      CHECK(!memcmp(want, data, sizeof data));
    }

    for (unsigned at = 0; at < 2; ++at) {
      for (unsigned mode = 0; mode < 2; ++mode) {
        paired_owner(&o);
        unsigned sw = mode ? MID : LOW;
        enum ac_decision d = mode ? AC_TRAIN : AC_OFF;
        channels(data, MID + 1, MID, at ? HIGH : sw);
        status(data + RC, 33);
        channels(data + RC + STATUS, MID + 2, MID, at ? sw : HIGH);
        deliver(&o, 6000, data, n, at ? AC_UNCHANGED : d);
        if (!at)
          released(&o);
        deliver(&o, 7000, data + n, sizeof data - n,
                at ? d : (mode ? AC_NEED_LOW : AC_WAITING));
        if (at || mode)
          released(&o);
      }
    }

    /* Absence of a tail cannot renew the last checked report. */
    paired_owner(&o);
    channels(data, MID + 1, MID, HIGH);
    status(data + RC, 33);
    channels(data + RC + STATUS, MID + 2, MID, HIGH);
    o.side.status_age = 6000;
    deliver(&o, 6000, data, n, AC_UNCHANGED);
    ac_side_tick(&o.side, BASE + 6001);
    released(&o);
    deliver(&o, 7000, data + n, sizeof data - n, AC_NEED_LOW);
    released(&o);

    /* An independent owner changing even one suffix byte on the second
     * inspection vetoes the commit. */
    paired_owner(&o);
    deliver(&o, 6000, data, n, AC_UNCHANGED);
    o.change = data + n;
    record(&o.stream, BASE + 7000, data + n, sizeof data - n);
    o.calls = 0;
    memcpy(want, data, sizeof data);
    want[n] ^= 1;
    CHECK(ac_side_read(&o.side, data + n, sizeof data - n) == AC_DROPPED);
    CHECK(!memcmp(want, data, sizeof data) && !o.side.session);
    released(&o);

    /* All single-bit corruptions in either half of the link record
     * invalidate the cursor. No prefix is ever eligible for an edit. */
    for (unsigned bit = 0; bit < STATUS * 8; ++bit) {
      paired_owner(&o);
      status(data + RC, 33);
      data[RC + bit / 8] ^= (uint8_t)(1u << (bit % 8));
      struct ac_read_position end = next(o.stream.parser.position, n);
      if (ac_stream_record(&o.stream, &end, BASE + 6000, data, n)) {
        enum ac_decision d = ac_side_read(&o.side, data, n);
        CHECK(d == AC_UNCHANGED || d == AC_DROPPED);
        end = next(end, sizeof data - n);
        CHECK(!ac_stream_record(&o.stream, &end, BASE + 7000, data + n,
                                sizeof data - n));
      }
      CHECK(!o.stream.delivery.instance && !o.stream.pair.start);
    }
  }

  /* A split pilot packet remains ineligible at every possible cut. */
  for (size_t cut = 1; cut < RC; ++cut) {
    paired_owner(&o);
    channels(data, MID + 1, MID, HIGH);
    channels(data + RC, MID + 2, MID, HIGH);
    deliver(&o, 6000, data, RC + cut, AC_DROPPED);
    released(&o);
    deliver(&o, 7000, data + RC + cut, RC - cut, AC_DROPPED);
    released(&o);
    unknown(&o.stream);
  }
}

static void steady_owner(struct owner *o) {
  setup(o, limits.max_signal_age);
  CHECK(ac_stream_guard_repeats(&o->stream, &o->side));
  o->side.status_age = limits.max_signal_age;
  select_existing(o);
  rc_at(o, 5500, MID + 1, HIGH, AC_ADJUSTED);
}

static void repeat_guard(void) {
  struct owner o;
  uint8_t bytes[STATUS + 2 * RC], original[sizeof bytes];
  for (unsigned cut = 3; cut < RC; ++cut) {
    size_t first = STATUS + cut;
    status(bytes, 77);
    for (unsigned k = 0; k < 3; ++k) {
      unsigned sw = k == 0 ? HIGH : (k == 1 ? LOW : MID);
      steady_owner(&o);
      uint64_t request = o.session.request;
      channels(bytes + STATUS, MID + 1, MID, HIGH);
      channels(bytes + STATUS + RC, MID + 2, MID, sw);
      memcpy(original, bytes, sizeof bytes);
      deliver(&o, 6000, bytes, first, AC_BYPASS);
      CHECK(o.stream.pair.pending == cut && o.side.pair.pending == cut);
      CHECK(o.session.pilot.last_rc == BASE + 5500);
      CHECK(o.session.signal_checked == BASE + 6000);
      deliver(&o, 7000, bytes + first, sizeof bytes - first,
              k == 0 ? AC_UNCHANGED : (k == 1 ? AC_OFF : AC_TRAIN));
      CHECK(!o.stream.pair.pending && !o.side.pair.pending);
      CHECK(!memcmp(original, bytes, sizeof bytes));
      if (k == 0) {
        CHECK(o.session.request == request && o.session.pilot.high == BASE + 2000);
        rc_at(&o, 8000, MID + 3, HIGH, AC_ADJUSTED);
      } else {
        released(&o);
      }
    }

    /* Every differing payload bit is a veto, even with a valid checksum.
     * No change to a switch, any axis or an unrelated channel is hidden. */
    for (unsigned bit = 0; bit < 176; ++bit) {
      steady_owner(&o);
      channels(bytes + STATUS, MID + 1, MID, HIGH);
      channels(bytes + STATUS + RC, MID + 2, MID, HIGH);
      flip(bytes + STATUS, bit / 11 + 1, bit % 11);
      memcpy(original, bytes, sizeof bytes);
      int early = (3 + bit / 8) < cut;
      deliver(&o, 6000, bytes, first, early ? AC_DROPPED : AC_BYPASS);
      if (early)
        released(&o);
      deliver(&o, 7000, bytes + first, sizeof bytes - first, AC_DROPPED);
      released(&o);
      CHECK(!memcmp(original, bytes, sizeof bytes));
      link_at(&o, 8000);
      rc_at(&o, 9000, MID + 3, HIGH, AC_NEED_LOW);
      released(&o);
    }

    steady_owner(&o);
    channels(bytes + STATUS, MID + 1, MID, HIGH);
    deliver(&o, 6000, bytes, first, AC_BYPASS);
    /* Expiry while waiting for a tail must win over a later identical
     * vector. The half delivery never renews the original pilot stamp. */
    ac_side_tick(&o.side, BASE + 17501);
    released(&o);
    deliver(&o, 18000, bytes + first, sizeof bytes - first, AC_NEED_LOW);
    released(&o);

    steady_owner(&o);
    deliver(&o, 6000, bytes, first, AC_BYPASS);
    bytes[STATUS + RC - 1] ^= 1;
    o.stream.delivery.sequence += 1;
    o.stream.delivery.captured = BASE + 7000;
    o.stream.parser.position = next(o.stream.parser.position, sizeof bytes - first);
    CHECK(ac_side_read(&o.side, bytes + first, sizeof bytes - first) == AC_DROPPED);
    CHECK(!o.side.session);
    released(&o);
  }
}

static void discovery(void) {
  uint8_t ping[] = {0xc8, 4, 0x28, 0, 0xea, 0};
  checksum(ping, sizeof ping);
  struct ac_read_cursor strict;
  CHECK(ac_cursor_anchor(&strict, &boundary));
  struct ac_read_position stop = next(boundary, sizeof ping);
  CHECK(ac_cursor_advance(&strict, &stop, ping, sizeof ping).kind ==
        AC_NO_BOUNDARY);
  struct owner o;
  for (unsigned prior = 0; prior < 2; ++prior) {
    for (unsigned tail = 0; tail < 2; ++tail) {
      steady_owner(&o);
      uint8_t mixed[STATUS + sizeof ping + RC];
      size_t n = prior * STATUS;
      if (prior)
        status(mixed, 60);
      memcpy(mixed + n, ping, sizeof ping);
      n += sizeof ping;
      if (tail) {
        channels(mixed + n, MID + 1, MID, HIGH);
        n += RC;
      }
      deliver(&o, 6000, mixed, n, AC_DROPPED);
      unknown(&o.stream);
      released(&o);
      link_at(&o, 7000);
      rc_at(&o, 8000, MID, HIGH, AC_NEED_LOW);
      /* A missing accepted sequence forces a second cancellation on
       * its successor. Evidence from the cancellation instant cannot
       * prime another HIGH. Require a newer report and a fresh LOW. */
      rc_at(&o, 9000, MID, LOW, AC_OFF);
      rc_at(&o, 10000, MID, HIGH, AC_NEED_LOW);
      link_at(&o, 11000);
      rc_at(&o, 12000, MID, LOW, AC_OFF);
      rc_at(&o, 13000, MID, HIGH, AC_WAITING);
    }
  }
  for (size_t cut = 1; cut < sizeof ping; ++cut) {
    steady_owner(&o);
    deliver(&o, 6000, ping, cut, AC_DROPPED);
    released(&o);
    deliver(&o, 7000, ping + cut, sizeof ping - cut, AC_DROPPED);
    released(&o);
    CHECK(!o.side.cursor.used);
  }
  for (unsigned bit = 0; bit < sizeof ping * 8; ++bit) {
    uint8_t damaged[sizeof ping];
    memcpy(damaged, ping, sizeof ping);
    damaged[bit / 8] ^= (uint8_t)(1u << (bit % 8));
    if (bit >= 16 && bit < 40)
      checksum(damaged, sizeof damaged);
    CHECK(ac_cursor_anchor(&strict, &boundary));
    strict.discovery = 1;
    /* Even if a length change forms the prefix of another layout it
     * must not be considered complete or suitable for a decision. */
    enum ac_layout kind = ac_cursor_advance(&strict, &stop, damaged,
                                            sizeof damaged).kind;
    CHECK(kind == AC_NO_BOUNDARY || (kind == AC_MANUAL_READ && strict.used));
  }
}

static void grouped(void) {
  for (unsigned before = 0; before <= 2; ++before) {
    for (unsigned after = 0; before + after <= 2; ++after) {
      struct owner o;
      selected(&o, limits.max_signal_age);
      size_t offset = before * STATUS, n = offset + RC + after * STATUS;
      uint8_t bytes[AC_READ_LIMIT], expected[AC_READ_LIMIT];
      memset(bytes, 0xa5, sizeof bytes);
      for (unsigned i = 0; i < before; ++i)
        status(bytes + i * STATUS, 13 + i);
      channels(bytes + offset, MID + 1, MID, HIGH);
      for (unsigned i = 0; i < after; ++i)
        status(bytes + offset + RC + i * STATUS, 70 + i);
      memcpy(expected, bytes, sizeof bytes);
      channels(expected + offset, MID + 1 - 60, MID + 48, HIGH);
      deliver(&o, 6000, bytes, n, AC_ADJUSTED);
      CHECK(!memcmp(bytes, expected, sizeof bytes));
      CHECK(o.stream.origin == BASE + 6000);
      CHECK(o.session.signal_checked == BASE + (before || after ? 6000 : 0));
      if (before == 1 && after == 1) {
        for (size_t i = 0; i < n; ++i)
          printf("%02x", bytes[i]);
        putchar('\n');
      }
      rc_at(&o, 7000, MID, LOW, AC_OFF);
      released(&o);
    }
  }
}

static void stale_input(void) {
  struct owner o;
  selected(&o, limits.max_signal_age);
  /* A different unrelated channel and brand-new link evidence cannot
   * establish a second pilot update after HIGH. */
  uint8_t bytes[RC + STATUS];
  channels(bytes, MID, MID, HIGH);
  flip(bytes, 16, 8);
  status(bytes + RC, 94);
  deliver(&o, 6000, bytes, sizeof bytes, AC_DROPPED);
  CHECK(o.stream.origin == BASE + 2000 && o.calls == 2);
  released(&o);

  selected(&o, limits.max_signal_age);
  rc_at(&o, 6000, MID + 1, HIGH, AC_ADJUSTED);
  for (unsigned t = 10000; t <= 18000; t += 4000) {
    link_at(&o, t - 100);
    rc_at(&o, t, MID + 1, HIGH, AC_ADJUSTED);
    CHECK(o.stream.origin == BASE + 6000);
  }
  ac_side_tick(&o.side, BASE + 18001);
  released(&o);
  CHECK(o.session.signal_checked == BASE + 17900);
  link_at(&o, 19000);
  rc_at(&o, 20000, MID + 2, HIGH, AC_NEED_LOW);
  rc_at(&o, 21000, MID, LOW, AC_OFF);
  rc_at(&o, 22000, MID, HIGH, AC_WAITING);
  CHECK(o.session.request);
}

static void signal_deadline(void) {
  struct ac_session s = {0};
  struct ac_policy p = limits;
  p.max_signal_age = 125000;
  CHECK(ac_session_open(&s, &binding, &p));
  ac_session_close(&s);
  ++p.max_signal_age;
  CHECK(!ac_session_open(&s, &binding, &p));
  p.max_signal_age = limits.max_signal_age;
  p.max_hold = p.max_signal_age - 1;
  CHECK(!ac_session_open(&s, &binding, &p));

  /* Exercise the zero fallback, a separate shorter limit and a slower
   * independent stream at the exact boundary and one microsecond later. */
  const unsigned ages[] = {0, 7000, 45000};
  for (unsigned i = 0; i < sizeof ages / sizeof *ages; ++i) {
    unsigned end = ages[i] ? ages[i] : limits.max_input_age;
    for (unsigned mode = 0; mode < 3; ++mode) {
      struct owner o;
      selected(&o, ages[i]);
      unsigned delta = 1;
      for (unsigned t = 6000; t < end; t += 10000) {
        view(&o, t - 1);
        rc_at(&o, t, MID + delta++, HIGH, AC_ADJUSTED);
        CHECK(o.session.signal_checked == BASE);
      }
      view(&o, end - 1);
      o.delay = mode == 1;
      rc_at(&o, end, MID + delta++, HIGH,
            o.delay ? AC_DROPPED : AC_ADJUSTED);
      if (mode == 0)
        ac_side_tick(&o.side, BASE + end + 1);
      if (mode == 2)
        rc_at(&o, end + 1, MID + delta, HIGH, AC_DROPPED);
      released(&o);
      CHECK(o.session.signal_checked == BASE);
    }
  }
}

static void interrupted_high(void) {
  uint8_t bytes[RC + STATUS];
  for (unsigned split = 1; split < RC; ++split) {
    struct owner o;
    selected(&o, limits.max_signal_age);
    channels(bytes, MID + 1, MID, HIGH);
    deliver(&o, 6000, bytes, split, AC_DROPPED);
    released(&o);
    deliver(&o, 7000, bytes + split, RC - split, AC_DROPPED);
    unknown(&o.stream);
    released(&o);
    link_at(&o, 8000);
    rc_at(&o, 9000, MID + 1, HIGH, AC_NEED_LOW);
    released(&o);
  }
  struct owner o;
  selected(&o, limits.max_signal_age);
  channels(bytes, MID + 1, MID, HIGH);
  status(bytes + RC, 0);
  deliver(&o, 6000, bytes, sizeof bytes, AC_DROPPED);
  unknown(&o.stream);
  released(&o);

  /* Even an otherwise valid new report arriving just after the deadline
   * cannot save the previous authorization. */
  selected(&o, 7000);
  status(bytes + RC, 100);
  deliver(&o, 7001, bytes, sizeof bytes, AC_DROPPED);
  CHECK(o.stream.delivery.signal_checked == BASE + 7001);
  CHECK(o.session.signal_checked == BASE + 7001);
  CHECK(o.session.released == BASE + 7001);
  released(&o);
  rc_at(&o, 8000, MID, LOW, AC_OFF);
  rc_at(&o, 9000, MID, HIGH, AC_NEED_LOW);
  link_at(&o, 10000);
  rc_at(&o, 11000, MID, LOW, AC_OFF);
  rc_at(&o, 12000, MID, HIGH, AC_WAITING);
  CHECK(o.session.request);
}

static const struct ac_assignment assignment = {.instance = 9,
                                               .worker = 27,
                                               .revision = 8,
                                               .channel = 16,
                                               .axes = AC_ROLL | AC_YAW,
                                               .weight = 31};
static const struct ac_ticket selection = {.instance = 9,
                                            .request = 19,
                                            .worker = 27,
                                            .opened = 20,
                                            .stream = 7};

static struct ac_interval interval(unsigned i) {
  return (struct ac_interval){.ticket = selection,
                             .frame = i,
                             .stamp = 40 + i,
                             .target = 4,
                             .left = (uint16_t)(60 - i),
                             .right = (uint16_t)(200 + i),
                             .kind = AC_MEASURED};
}

static void ticket_equal(struct ac_ticket a, struct ac_ticket b) {
  CHECK(a.instance == b.instance && a.request == b.request &&
        a.worker == b.worker && a.opened == b.opened && a.stream == b.stream);
}

static void history(void) {
  struct ac_exchange p = {0};
  struct ac_window w = {0};
  CHECK(!ac_exchange_load(&p, &w));
  CHECK(ac_exchange_begin(&p, &assignment, 10));
  CHECK(ac_exchange_load(&p, &w));
  CHECK(w.assignment.instance == assignment.instance &&
        w.assignment.worker == assignment.worker &&
        w.assignment.revision == assignment.revision &&
        w.assignment.channel == assignment.channel &&
        w.assignment.axes == assignment.axes &&
        w.assignment.weight == assignment.weight);
  CHECK(!w.count && !ac_exchange_at(&w, 1));
  CHECK(!ac_exchange_current(&p, w.version, 9, 25));
  CHECK(!ac_exchange_current(&p, w.version, 10, 0));
  CHECK(ac_exchange_current(&p, w.version, 35, 25));
  CHECK(!ac_exchange_current(&p, w.version, 36, 25));
  CHECK(ac_exchange_beat(&p, 30));
  CHECK(ac_exchange_current(&p, w.version, 55, 25));

  for (unsigned i = 1; i <= 2 * AC_HISTORY + 2; ++i) {
    struct ac_interval item = interval(i);
    uint64_t previous = w.version;
    CHECK(ac_exchange_post(&p, &item));
    CHECK(!ac_exchange_current(&p, previous, 35, 25));
    CHECK(ac_exchange_load(&p, &w));
    CHECK(w.version > previous && !(w.version & 1));
    CHECK(w.pulse == 30 && w.count == i);
    CHECK(!ac_exchange_at(&w, 0) && !ac_exchange_at(&w, i + 1));
    for (unsigned j = 1; j <= i; ++j) {
      const struct ac_interval *got = ac_exchange_at(&w, j);
      if (i - j >= AC_HISTORY) {
        CHECK(!got);
        continue;
      }
      struct ac_interval want = interval(j);
      CHECK(got);
      ticket_equal(got->ticket, want.ticket);
      CHECK(got->frame == want.frame && got->target == want.target &&
            got->stamp == want.stamp && got->kind == want.kind &&
            got->left == want.left && got->right == want.right);
    }
  }
  /* Posting observations never constitutes a supervisor heartbeat. */
  CHECK(!ac_exchange_current(&p, w.version, 56, 25));
  CHECK(ac_exchange_beat(&p, 57));
  CHECK(ac_exchange_current(&p, w.version, 57, 25));
  CHECK(!ac_exchange_beat(&p, 56));
  CHECK(!ac_exchange_current(&p, w.version, 57, 25));
  CHECK(!ac_exchange_load(&p, &w));
  CHECK(!w.assignment.instance && !w.count && !w.version && !w.pulse);
  CHECK(!ac_exchange_beat(&p, 58));
}

static void revocations(void) {
  for (unsigned k = 0; k < 9; ++k) {
    struct ac_exchange p = {0};
    struct ac_window w;
    CHECK(ac_exchange_begin(&p, &assignment, 10));
    CHECK(ac_exchange_load(&p, &w));
    struct ac_interval item = interval(1);
    switch (k) {
    case 0: ++item.ticket.instance; break;
    case 1: ++item.ticket.worker; break;
    case 2: item.ticket.request = 0; break;
    case 3: item.ticket.stream = 0; break;
    case 4: item.ticket.opened = 0; break;
    case 5: item.kind = 0; break;
    case 6: p.count = UINT64_MAX - 1; break;
    case 7: p.publishing = UINT64_MAX - 1; break;
    case 8: ++p.publishing; break;
    }
    CHECK(!ac_exchange_post(&p, &item));
    CHECK(!ac_exchange_current(&p, w.version, 12, 25));
    CHECK(!ac_exchange_load(&p, &w) && !w.version && !w.count);
    CHECK(!ac_exchange_beat(&p, 12));
  }
  struct ac_exchange p = {0};
  struct ac_window w;
  CHECK(ac_exchange_begin(&p, &assignment, 1));
  CHECK(!ac_exchange_begin(&p, &assignment, 2));
  CHECK(!ac_exchange_load(&p, &w));
  CHECK(ac_exchange_begin(&p, &assignment, 3));
  struct ac_interval item = interval(1);
  CHECK(ac_exchange_post(&p, &item));
  CHECK(ac_exchange_load(&p, &w));
  ac_exchange_end(&p);
  CHECK(!ac_exchange_current(&p, w.version, 3, 10));
  CHECK(!p.pulse && !p.instance && !p.worker && !p.settings && !p.count);
  for (unsigned i = 0; i < AC_HISTORY; ++i)
    for (unsigned j = 0; j < AC_REPORT_WORDS; ++j)
      CHECK(!p.rows[i][j]);
}

static void tickets(void) {
  struct ac_exchange p = {0};
  struct ac_ticket ticket;
  uint64_t version = 0;
  CHECK(ac_exchange_next(&p, &version, &ticket) == AC_EMPTY);
  CHECK(ac_exchange_select(&p, &selection));
  CHECK(ac_exchange_next(&p, &version, &ticket) == AC_READY);
  ticket_equal(ticket, selection);
  CHECK(ac_exchange_next(&p, &version, &ticket) == AC_EMPTY);
  CHECK(!ticket.request);
  CHECK(ac_exchange_select(&p, NULL));
  CHECK(ac_exchange_next(&p, &version, &ticket) == AC_RESET);
  CHECK(!ticket.instance && !ticket.request);

  struct ac_ticket incomplete = selection;
  incomplete.worker = 0;
  CHECK(ac_exchange_select(&p, &selection));
  CHECK(!ac_exchange_select(&p, &incomplete));
  CHECK(ac_exchange_next(&p, &version, &ticket) == AC_RESET);
  CHECK(!ticket.request);
  uint64_t observed = version;
  p.requesting = observed + 1;
  CHECK(ac_exchange_next(&p, &version, &ticket) == AC_EMPTY);
  CHECK(version == observed && !ticket.request);
  p.requesting = observed - 2;
  CHECK(ac_exchange_next(&p, &version, &ticket) == AC_FAULT);
  p.requesting = UINT64_MAX - 1;
  CHECK(!ac_exchange_select(&p, &selection));
  CHECK(ac_exchange_next(&p, &version, &ticket) == AC_FAULT);
  CHECK(!ac_exchange_select(&p, NULL));
  CHECK(!ticket.request);
}

int main(void) {
  continuity();
  unhealthy();
  fragments();
  discontinuity();
  tracking();
  grouped();
  paired_reports();
  repeat_guard();
  discovery();
  stale_input();
  signal_deadline();
  interrupted_high();
  history();
  revocations();
  tickets();
  puts("stream and exchange checks passed");
  return 0;
}
