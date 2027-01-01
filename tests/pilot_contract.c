/* Synthetic channel vectors and independent reference packing. */
#include "pilot.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(e)                                                               \
  do {                                                                         \
    if (!(e)) {                                                                \
      fprintf(stderr, "check at line %d failed\n", __LINE__);                  \
      exit(1);                                                                 \
    }                                                                          \
  } while (0)

static uint32_t seed = 7;
static unsigned rnd(void) {
  seed = seed * 1664525u + 1013904223u;
  return seed >> 21;
}
static unsigned crc(const uint8_t *bytes, size_t n) {
  uint8_t value = 0;
  for (size_t k = 0; k < n; k++) {
    value ^= bytes[k];
    for (unsigned i = 0; i < 8; i++)
      value = (uint8_t)((value << 1) ^ ((value & 0x80) ? 0xd5 : 0));
  }
  return value;
}
static void pack(uint8_t *buf, const unsigned *ch) {
  buf[0] = 200;
  buf[1] = 24;
  buf[2] = 22;
  unsigned shift = 0, v = 0, off = 3;
  for (unsigned i = 0; i < 16; i++) {
    v |= (ch[i] & 2047) << shift;
    shift += 11;
    while (shift >= 8) {
      buf[off++] = (uint8_t)v;
      v >>= 8;
      shift -= 8;
    }
  }
  CHECK(off == 25 && !shift);
  buf[25] = (uint8_t)crc(buf + 2, 23);
}
static void unpack(unsigned *out, const uint8_t *buf) {
  unsigned v = 0, count = 0, k = 0;
  for (unsigned i = 3; i <= 24; i++) {
    v |= (unsigned)buf[i] << count;
    count += 8;
    if (count >= 11) {
      out[k++] = v & 2047;
      v >>= 11;
      count -= 11;
    }
  }
  CHECK(k == 16);
}

static struct ac_policy policy(void) {
  return (struct ac_policy){.worker = 3,
                            .channel_mask = 0x1ffe0u,
                            .max_input_age = 30000,
                            .max_frame_age = 32000,
                            .max_hold = 500000,
                            .roll_cap = 116,
                            .yaw_cap = 108,
                            .manual_override = 400,
                            .low_us = 1200,
                            .high_us = 1800,
                            .roll_deadband_us = 22,
                            .yaw_deadband_us = 18,
                            .channel = 10,
                            .axes = 3,
                            .weight = 100};
}

struct fixture {
  struct ac_pilot s;
  struct ac_input in;
  struct ac_observation_sample obs;
  unsigned ch[16], out[16];
};

static void init(struct fixture *f, struct ac_policy p) {
  *f = (struct fixture){0};
  CHECK(ac_pilot_init(&f->s, &p));
  f->in = (struct ac_input){.sequence = 1,
                            .stamp = 1000,
                            .generation = 7,
                            .source_verified = 1,
                            .framed = 1,
                            .worker_verified = 1};
  f->obs = (struct ac_observation_sample){.target = 5,
                                          .worker = p.worker,
                                          .roll = -1000,
                                          .yaw = 1000,
                                          .kind = AC_TRACK,
                                          .axes = 3};
  f->ch[0] = f->ch[3] = 992;
}

static void advance(struct fixture *f) {
  f->in.sequence++;
  f->in.stamp += 8000;
  f->obs.stamp = f->in.stamp;
  f->obs.frame++;
}

static int pwm(unsigned t) { return 880 + (int)(5 * t / 8); }
static int effective(unsigned t, unsigned dz) {
  int d = pwm(t) - 1500;
  if (abs(d) <= (int)dz)
    return 0;
  return d < 0 ? d + (int)dz : d - (int)dz;
}

static enum ac_decision checked(struct fixture *f, unsigned sw) {
  uint8_t buf[28], expected[26], orig[26];
  buf[0] = 0x66;
  buf[27] = 0x33;
  advance(f);
  for (unsigned i = 0; i < 16; i++)
    if (i != 0 && i != 3)
      f->ch[i] = rnd();
  const struct ac_policy *p = &f->s.policy;
  f->ch[p->channel - 1] = sw;
  pack(orig, f->ch);
  memcpy(buf + 1, orig, 26);
  enum ac_decision r =
      ac_pilot_read(&f->s, f->in.stamp, &f->in, &f->obs, buf + 1, 26);
  CHECK(buf[0] == 0x66 && buf[27] == 0x33);
  CHECK((memcmp(orig, buf + 1, 26) != 0) == (r == AC_ADJUSTED));
  unpack(f->out, buf + 1);
  for (unsigned i = 0; i < 16; i++) {
    if (i == 0 || i == 3) {
      unsigned b = i == 0 ? AC_ROLL : AC_YAW;
      unsigned dz = i == 0 ? p->roll_deadband_us : p->yaw_deadband_us;
      int cap = i == 0 ? p->roll_cap : p->yaw_cap;
      int units = i == 0 ? f->obs.roll : f->obs.yaw;
      int delta = (int)f->out[i] - (int)f->ch[i];
      CHECK(abs(delta) <= (cap * p->weight + 50) / 100);
      if (delta) {
        CHECK(sw == 1811 && p->weight && (p->axes & f->obs.axes & b));
        CHECK(!(f->s.manual_axes & b));
        CHECK(delta * units > 0);
      }
      int before = effective(f->ch[i], dz), after = effective(f->out[i], dz);
      CHECK(!before || (before * after > 0 && 2 * abs(after) >= abs(before)));
      if (!p->soften_opposition && before * units < 0)
        CHECK(!delta);
    } else {
      CHECK(f->ch[i] == f->out[i]);
    }
  }
  pack(expected, f->out);
  CHECK(!memcmp(expected, buf + 1, 26));
  return r;
}

static void ready(struct fixture *f, struct ac_policy p) {
  init(f, p);
  CHECK(checked(f, 1811) == AC_NEED_LOW);
  CHECK(checked(f, 172) == AC_OFF);
  CHECK(checked(f, 992) == AC_TRAIN);
  CHECK(checked(f, 1811) == AC_SELECTED);
  CHECK(checked(f, 1811) == AC_ADJUSTED);
}

static void all_choices(void) {
  struct ac_policy p = policy();
  unsigned cases = 0;
  for (unsigned ch = 5; ch <= 16; ch++)
    for (unsigned mask = 0; mask <= 3; mask++)
      for (unsigned w = 0; w <= 100; w++) {
        struct fixture f;
        p.channel = ch;
        p.axes = mask;
        p.weight = w;
        if (!mask || !w) {
          init(&f, p);
          CHECK(checked(&f, 172) == AC_DISABLED &&
                checked(&f, 1811) == AC_DISABLED);
        } else {
          ready(&f, p);
          CHECK(f.out[0] ==
                992 - ((mask & AC_ROLL) ? (p.roll_cap * w + 50) / 100 : 0));
          CHECK(f.out[3] ==
                992 + ((mask & AC_YAW) ? (p.yaw_cap * w + 50) / 100 : 0));
          CHECK(checked(&f, 172) == AC_OFF);
          CHECK(!f.s.last.frame && !f.s.high && !f.s.manual_axes);
        }
        cases++;
      }
  CHECK(cases == 4848);
}

static void disagreement(void) {
  for (unsigned i = 0; i < 4096; i++) {
    struct ac_policy p = policy();
    p.soften_opposition = i / 2048;
    struct fixture f;
    ready(&f, p);
    f.ch[0] = i % 2048;
    f.ch[3] = 2047 - f.ch[0];
    checked(&f, 1811);
  }
  for (unsigned i = 0; i < 2; i++) {
    struct ac_policy p = policy();
    p.soften_opposition = i;
    struct fixture f;
    ready(&f, p);
    f.ch[0] = 1112;
    f.ch[3] = 872;
    CHECK(checked(&f, 1811) == (i ? AC_ADJUSTED : AC_UNCHANGED));
    if (i)
      CHECK(f.out[0] < 1112 && f.out[3] > 872);
  }
  struct fixture f;
  ready(&f, policy());
  f.ch[3] = 592;
  CHECK(checked(&f, 1811) == AC_ADJUSTED);
  CHECK(f.out[0] == 876 && f.out[3] == 592);
  f.ch[3] = 992;
  CHECK(checked(&f, 1811) == AC_ADJUSTED && f.out[3] == 992);
  CHECK(checked(&f, 992) == AC_TRAIN);
  CHECK(checked(&f, 1811) == AC_NEED_LOW);
  CHECK(checked(&f, 172) == AC_OFF);
  CHECK(checked(&f, 1811) == AC_SELECTED);
  CHECK(checked(&f, 1811) == AC_ADJUSTED && f.out[3] == 1100);
}

static void failures(void) {
  for (unsigned reason = 0; reason < 26; reason++) {
    struct fixture f;
    ready(&f, policy());
    advance(&f);
    uint8_t data[26], ref[26];
    pack(data, f.ch);
    struct ac_input original = f.in;
    switch (reason) {
    case 0:
      f.obs.worker++;
      break;
    case 1:
      f.obs.target++;
      break;
    case 2:
      f.obs.frame--;
      break;
    case 3:
      f.obs.stamp++;
      break;
    case 4:
      f.obs.kind = AC_RELEASE;
      break;
    case 5:
      f.obs.kind = AC_WAIT;
      break;
    case 6:
      f.in.worker_verified = 0;
      break;
    case 7:
      f.in.source_verified = 0;
      break;
    case 8:
      f.in.generation++;
      break;
    case 9:
      f.in.sequence += 2;
      break;
    case 10:
      f.in.cancel = 1;
      break;
    case 11:
      f.in.stamp--;
      f.in.sequence--;
      break;
    case 12:
      f.in.stamp++;
      break;
    case 13:
      f.obs.roll = 1001;
      break;
    case 14:
      f.obs.yaw = -1001;
      break;
    case 15:
      f.obs.axes = 4;
      break;
    case 16:
      f.obs.axes = 1;
      break;
    case 17:
      f.obs.stamp = 1;
      break;
    case 18:
      data[25] ^= 0x40;
      break;
    case 19:
      f.in.stamp += 40000;
      original.stamp = f.in.stamp;
      f.obs.stamp = f.in.stamp;
      break;
    case 20:
      f.obs.frame--;
      f.obs.stamp = f.s.last.stamp;
      f.obs.roll++;
      break;
    case 21:
      f.in.framed = 0;
      break;
    case 22:
      f.obs.frame++;
      break;
    case 23:
      original.stamp = f.s.clock - 1;
      f.in.stamp = original.stamp;
      break;
    case 24:
      f.obs.kind = AC_WAIT;
      f.obs.axes = f.obs.roll = f.obs.yaw = f.obs.target = 0;
      break;
    case 25:
      f.obs.frame = 0;
      break;
    }
    memcpy(ref, data, 26);
    CHECK(ac_pilot_read(&f.s, original.stamp, &f.in, &f.obs, data, 26) !=
          AC_ADJUSTED);
    CHECK(!memcmp(data, ref, 26) && !f.s.last.target && !f.s.seen_low);
    f.in = original;
    CHECK(checked(&f, 1811) != AC_ADJUSTED);
  }
}

static void boundaries(void) {
  struct fixture f;
  struct ac_policy p = policy();
  uint8_t buf[66] = {0}, ref[66], stats[14] = {200, 12, 20};
  stats[13] = (uint8_t)crc(stats + 2, 11);
  for (unsigned n = 0; n <= 65; n++) {
    if (n == 26)
      continue;
    ready(&f, p);
    pack(buf, f.ch);
    pack(buf + 26, f.ch);
    memcpy(ref, buf, sizeof buf);
    advance(&f);
    CHECK(ac_pilot_read(&f.s, f.in.stamp, &f.in, &f.obs, buf, n) == AC_DROPPED);
    CHECK(!memcmp(buf, ref, sizeof buf));
    if (n && n < 26) {
      advance(&f);
      CHECK(ac_pilot_read(&f.s, f.in.stamp, &f.in, &f.obs, buf + n, 26 - n) !=
            AC_ADJUSTED);
      CHECK(!memcmp(buf, ref, sizeof buf));
    }
    CHECK(checked(&f, 1811) == AC_NEED_LOW);
  }
  for (unsigned first = 0; first <= 1; first++) {
    ready(&f, p);
    uint8_t *link = first ? buf : buf + 26;
    pack(first ? buf + 14 : buf, f.ch);
    memcpy(link, stats, 14);
    advance(&f);
    CHECK(ac_pilot_read(&f.s, f.in.stamp, &f.in, &f.obs, buf, 40) ==
          AC_ADJUSTED);
    CHECK(!memcmp(link, stats, 14));
  }
  ready(&f, p);
  for (int i = 0; i < 6; i++) {
    advance(&f);
    CHECK(ac_pilot_read(&f.s, f.in.stamp, &f.in, &f.obs, stats, 14) ==
          AC_BYPASS);
  }
  CHECK(checked(&f, 1811) == AC_NEED_LOW);
}

static void expiry(void) {
  struct fixture f;
  struct ac_policy p = policy();
  p.max_hold = 32000;
  ready(&f, p);
  for (int k = 0; k < 3; ++k)
    CHECK(checked(&f, 1811) == AC_ADJUSTED);
  CHECK(checked(&f, 1811) == AC_DROPPED);
  CHECK(checked(&f, 1811) == AC_NEED_LOW);
  CHECK(checked(&f, 172) == AC_OFF);
  struct ac_observation_sample saved = f.obs;
  f.obs = (struct ac_observation_sample){.kind = AC_WAIT, .worker = p.worker};
  CHECK(checked(&f, 1811) == AC_WAITING);
  f.obs = saved;
  CHECK(checked(&f, 1811) == AC_SELECTED);
  /* A repeated frame may be consumed while it remains fresh, but cannot
   * count twice toward the two distinct confirmations. */
  uint8_t data[26], orig[26];
  pack(data, f.ch);
  memcpy(orig, data, 26);
  saved = f.obs;
  advance(&f);
  CHECK(ac_pilot_read(&f.s, f.in.stamp, &f.in, &saved, data, 26) ==
        AC_SELECTED);
  CHECK(!memcmp(data, orig, 26));
  f.obs = saved;
  CHECK(checked(&f, 1811) == AC_ADJUSTED);
  ac_pilot_cancel(&f.s);
  CHECK(checked(&f, 1811) == AC_NEED_LOW);
  ready(&f, p);
  CHECK(ac_pilot_init(&f.s, &f.s.policy));
  CHECK(checked(&f, 1811) == AC_NEED_LOW);
}

static enum ac_decision
pending(struct fixture *f, struct ac_observation_sample message, unsigned sw) {
  uint8_t data[26], original[26];
  advance(f);
  f->ch[f->s.policy.channel - 1] = sw;
  pack(data, f->ch);
  memcpy(original, data, sizeof data);
  enum ac_decision result =
      ac_pilot_read(&f->s, f->in.stamp, &f->in, &message, data, sizeof data);
  CHECK(!memcmp(data, original, sizeof data));
  return result;
}

static void first_frame(void) {
  struct ac_policy p = policy();
  struct fixture f;
  struct ac_observation_sample start = {.worker = p.worker,
                                        .kind = AC_STARTING};
  init(&f, p);
  CHECK(checked(&f, 172) == AC_OFF);
  CHECK(pending(&f, start, 1811) == AC_DROPPED);
  CHECK(checked(&f, 1811) == AC_NEED_LOW);
  p.max_start_wait = 24000;
  init(&f, p);
  CHECK(pending(&f, start, 1811) == AC_NEED_LOW);
  CHECK(checked(&f, 172) == AC_OFF);
  for (unsigned i = 0; i < 3; ++i) {
    CHECK(pending(&f, start, 1811) == AC_WAITING);
    CHECK(!f.s.confirmed && !f.s.last.target);
  }
  /* The first picture arrives exactly at the deadline. Two distinct
   * confirmations are still needed. Waiting never counted as a picture. */
  CHECK(checked(&f, 1811) == AC_SELECTED);
  CHECK(checked(&f, 1811) == AC_ADJUSTED);
  CHECK(pending(&f, start, 1811) == AC_DROPPED);
  CHECK(checked(&f, 1811) == AC_NEED_LOW);
  CHECK(checked(&f, 172) == AC_OFF);
  for (unsigned i = 0; i < 4; ++i)
    CHECK(pending(&f, start, 1811) == AC_WAITING);
  CHECK(checked(&f, 1811) == AC_DROPPED);
  CHECK(checked(&f, 1811) == AC_NEED_LOW);
  CHECK(checked(&f, 172) == AC_OFF);
  CHECK(pending(&f, start, 1811) == AC_WAITING);
  CHECK(pending(&f, start, 992) == AC_TRAIN);
  CHECK(checked(&f, 1811) == AC_NEED_LOW);
  CHECK(checked(&f, 172) == AC_OFF);
  CHECK(pending(&f, start, 1811) == AC_WAITING);
  CHECK(pending(&f, start, 172) == AC_OFF);
  CHECK(checked(&f, 1811) == AC_SELECTED);
  CHECK(pending(&f, start, 1811) == AC_DROPPED);
  CHECK(checked(&f, 172) == AC_OFF);
  f.obs = (struct ac_observation_sample){.worker = p.worker, .kind = AC_WAIT};
  CHECK(checked(&f, 1811) == AC_WAITING);
  CHECK(pending(&f, start, 1811) == AC_DROPPED);
  for (int i = 0; i < 10; i++) {
    init(&f, p);
    CHECK(checked(&f, 172) == AC_OFF);
    struct ac_observation_sample bad = start;
    switch (i) {
    case 0:
      bad.worker++;
      break;
    case 1:
      bad.target++;
      break;
    case 2:
      bad.frame++;
      break;
    case 3:
      bad.stamp++;
      break;
    case 4:
      bad.axes = 1;
      break;
    case 5:
      bad.roll = 1;
      break;
    case 6:
      bad.yaw = -1;
      break;
    case 7:
      f.in.worker_verified = 0;
      break;
    case 8:
      f.in.cancel = 1;
      break;
    case 9:
      bad.kind = AC_WAIT;
      break;
    }
    CHECK(pending(&f, bad, 1811) == AC_DROPPED);
    f.in.worker_verified = 1;
    f.in.cancel = 0;
    CHECK(checked(&f, 1811) == AC_NEED_LOW);
  }
  init(&f, p);
  CHECK(checked(&f, 172) == AC_OFF);
  f.ch[0] = 1500;
  CHECK(pending(&f, start, 1811) == AC_WAITING);
  f.ch[0] = 992;
  CHECK(checked(&f, 1811) == AC_SELECTED);
  CHECK(checked(&f, 1811) == AC_ADJUSTED);
  CHECK(f.out[0] == 992 && f.out[3] != 992);
  init(&f, p);
  CHECK(checked(&f, 172) == AC_OFF);
  CHECK(pending(&f, start, 1811) == AC_WAITING);
  f.in.generation++;
  CHECK(checked(&f, 1811) == AC_NEED_LOW);
  p.max_start_wait = p.max_input_age + 1;
  CHECK(!ac_pilot_init(&f.s, &p));
}

static void validation(void) {
  struct ac_pilot s = {0};
  struct ac_policy p = policy();
  CHECK(!ac_pilot_init(NULL, &p));
  CHECK(!ac_pilot_init(&s, NULL));
  CHECK(ac_pilot_init(&s, &p));
  p.channel = 4;
  CHECK(!ac_pilot_init(&s, &p) && !s.enabled);
  p = policy();
  p.channel_mask = 0x20;
  CHECK(!ac_pilot_init(&s, &p));
  p = policy();
  p.axes = 4;
  CHECK(!ac_pilot_init(&s, &p));
  p = policy();
  p.weight = 101;
  CHECK(!ac_pilot_init(&s, &p));
  p = policy();
  p.manual_override = p.roll_cap;
  CHECK(!ac_pilot_init(&s, &p));
  p = policy();
  p.roll_deadband_us = 400;
  CHECK(!ac_pilot_init(&s, &p));
  p = policy();
  p.max_hold = 0;
  CHECK(!ac_pilot_init(&s, &p));
  p = policy();
  p.soften_opposition = 2;
  CHECK(!ac_pilot_init(&s, &p));
}
/* All times below use the owner's clock. The prior image reaches its
 * limit between two input reads. The new one can be accepted only when
 * its actual arrival is observed before that limit. */
static int held_read(struct fixture *f, uint64_t now, unsigned sw,
                     const struct ac_observation_sample *image) {
  uint8_t bytes[26], before[26];
  f->ch[f->s.policy.channel - 1] = sw;
  f->in.sequence++;
  f->in.stamp = now;
  pack(bytes, f->ch);
  memcpy(before, bytes, 26);
  enum ac_decision r = ac_pilot_read(&f->s, now, &f->in, image, bytes, 26);
  CHECK((r == AC_ADJUSTED) == !!memcmp(bytes, before, 26));
  unpack(f->out, bytes);
  for (unsigned i = 0; i < 16; ++i)
    if (i != 0 && i != 3)
      CHECK(f->out[i] == f->ch[i]);
  return r;
}

static void event_timing(void) {
  struct ac_policy p = policy();
  p.max_frame_age = 12000;
  struct fixture f;
  init(&f, p);
  CHECK(!ac_pilot_observe(NULL, 1, 1, 1, NULL));
  CHECK(!ac_pilot_observe(&f.s, 1000, 7, 1, &f.obs));
  CHECK(checked(&f, 172) == AC_OFF);
  CHECK(!ac_pilot_observe(&f.s, f.in.stamp, 7, 1, &f.obs));
  CHECK(checked(&f, 1811) == AC_SELECTED);
  CHECK(!f.s.confirmed);
  uint64_t t = f.in.stamp;
  struct ac_observation_sample next = f.obs;
  next.frame++;
  next.stamp = t + 8000;
  CHECK(held_read(&f, t + 8000, 1811, &f.obs) == AC_SELECTED);
  struct fixture saved = f;
  CHECK(held_read(&f, t + 16000, 1811, &next) == AC_DROPPED);
  for (unsigned dt = 8000; dt <= 16000; ++dt) {
    f = saved;
    int ok = ac_pilot_observe(&f.s, t + dt, 7, 1, &next);
    CHECK(ok == (dt <= 12000));
    CHECK(f.s.last_rc == t + 8000);
    CHECK(f.s.sequence == saved.s.sequence);
    CHECK(f.s.stamp == saved.s.stamp);
    CHECK(!memcmp(&saved.ch, &f.ch, sizeof f.ch));
    CHECK(!memcmp(&saved.out, &f.out, sizeof f.out));
    int status = held_read(&f, t + 16000, 1811, &next);
    CHECK(status == (ok ? AC_ADJUSTED : AC_NEED_LOW));
    if (ok)
      CHECK(f.out[0] == 876 && f.out[3] == 1100);
  }
  for (unsigned fault = 0; fault < 25; ++fault) {
    f = saved;
    struct ac_observation_sample bad = next;
    unsigned gen = 7, verified = 1;
    uint64_t when = t + 10000;
    switch (fault) {
    case 0:
      gen++;
      break;
    case 1:
      gen = 0;
      break;
    case 2:
      verified = 0;
      break;
    case 3:
      verified = 2;
      break;
    case 4:
      bad.worker++;
      break;
    case 5:
      bad.kind = AC_RELEASE;
      break;
    case 6:
      bad.kind = AC_WAIT;
      break;
    case 7:
      bad.kind = AC_STARTING;
      break;
    case 8:
      bad.target++;
      break;
    case 9:
      bad.axes = 0;
      break;
    case 10:
      bad.axes = 5;
      break;
    case 11:
      bad.roll = 1001;
      break;
    case 12:
      bad.yaw = -1001;
      break;
    case 13:
      bad.axes = AC_YAW;
      break;
    case 14:
      bad.axes = AC_ROLL;
      break;
    case 15:
      bad.frame = 0;
      break;
    case 16:
      bad.frame--;
      break;
    case 17:
      bad.frame++;
      break;
    case 18:
      bad.stamp = t;
      break;
    case 19:
      bad.stamp = when + 1;
      break;
    case 20:
      when = t + 7999;
      bad.stamp = t + 5000;
      break;
    case 21:
      f.s.policy.max_input_age = 1000;
      break;
    case 22:
      f.s.policy.weight = 0;
      break;
    case 23:
      f.s.high = 0;
      break;
    }
    CHECK(!ac_pilot_observe(&f.s, when, gen, verified,
                            fault == 24 ? NULL : &bad));
    CHECK(!f.s.confirmed && !f.s.seen_low && !f.s.last.target);
    CHECK(held_read(&f, t + 16000, 1811, &next) ==
          (fault == 22 ? AC_DISABLED : AC_NEED_LOW));
  }
  /* Refresh has no authority over a new read. Exercise low, mid, manual
   * override, changed same-frame content and expiration after the event. */
  for (unsigned fault = 0; fault < 6; ++fault) {
    f = saved;
    CHECK(ac_pilot_observe(&f.s, t + 10000, 7, 1, &next));
    struct ac_observation_sample changed = next;
    if (fault == 2)
      changed.roll++;
    if (fault == 3)
      f.in.cancel = 1;
    if (fault == 4)
      f.ch[0] = f.ch[3] = 1811;
    int status = held_read(&f, t + (fault == 5 ? 20001 : 16000),
                           fault == 0   ? 172
                           : fault == 1 ? 992
                                        : 1811,
                           &changed);
    CHECK(status == (fault == 0 ? AC_OFF : fault == 1 ? AC_TRAIN : AC_DROPPED));
    CHECK(!f.s.confirmed && !f.s.last.target);
  }
  f = saved;
  f.s.manual_axes = AC_ROLL;
  CHECK(ac_pilot_observe(&f.s, t + 10000, 7, 1, &next));
  CHECK(held_read(&f, t + 16000, 1811, &next) == AC_ADJUSTED);
  CHECK(f.out[0] == f.ch[0] && f.out[3] == 1100);

  /* Valid images can renew neither the input nor the request. */
  for (unsigned limited = 0; limited < 2; limited++) {
    struct ac_policy bounded = p;
    if (limited)
      bounded.max_hold = bounded.max_input_age = 24000;
    init(&f, bounded);
    CHECK(checked(&f, 172) == AC_OFF);
    CHECK(checked(&f, 1811) == AC_SELECTED);
    uint64_t begin = f.in.stamp;
    if (limited)
      CHECK(held_read(&f, begin + 8000, 1811, &f.obs) == AC_SELECTED);
    for (unsigned i = 1; i <= 4; ++i) {
      f.obs.stamp = begin + 8000 * i;
      f.obs.frame++;
      CHECK(ac_pilot_observe(&f.s, f.obs.stamp, 7, 1, &f.obs) == (i < 4));
    }
    CHECK(!f.s.seen_low && !f.s.last.target);
  }
}

int main(void) {
  validation();
  all_choices();
  disagreement();
  failures();
  boundaries();
  expiry();
  first_frame();
  event_timing();
  /* Fixed synthetic result for a second, independent packet decoder. */
  struct fixture demo;
  ready(&demo, policy());
  uint8_t data[26];
  pack(data, demo.out);
  for (unsigned k = 0; k < 26; k++)
    printf("%02x", data[k]);
  puts("");
  puts("pilot input checks passed");
  return 0;
}
