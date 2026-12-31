#include "pilot.h"

#define ALL_AXES (AC_ROLL | AC_YAW)
#define AUX_MASK 0x1ffe0u

static int valid_policy(const struct ac_policy *p) {
  return p && p->worker && p->channel >= 5 && p->channel <= 16 &&
         !(p->channel_mask & ~AUX_MASK) &&
         (p->channel_mask & (1u << p->channel)) && p->weight <= 100 &&
         !(p->axes & ~ALL_AXES) && p->soften_opposition <= 1 &&
         (p->scale == AC_PACKED_TICKS ||
          (p->scale == AC_AFTER_DEADBAND && !p->soften_opposition)) &&
         p->manual_override && p->manual_override <= 819 &&
         p->roll_cap < p->manual_override && p->yaw_cap < p->manual_override &&
         (!(p->axes & AC_ROLL) || p->roll_cap) &&
         (!(p->axes & AC_YAW) || p->yaw_cap) && p->low_us >= 880 &&
         p->low_us < 1500 && p->high_us > 1500 && p->high_us <= 2120 &&
         p->roll_deadband_us < (p->manual_override * 5u) / 8u &&
         p->yaw_deadband_us < (p->manual_override * 5u) / 8u &&
         p->max_signal_age <= 125000 && p->max_signal_age <= p->max_hold &&
         p->max_input_age && p->max_frame_age && p->max_hold &&
         p->max_start_wait <= p->max_input_age &&
         p->max_input_age <= p->max_hold && p->max_frame_age <= p->max_hold;
}

int ac_pilot_init(struct ac_pilot *s, const struct ac_policy *policy) {
  if (!s)
    return 0;
  struct ac_policy copy = policy ? *policy : (struct ac_policy){0};
  *s = (struct ac_pilot){0};
  if (!valid_policy(&copy))
    return 0;
  s->policy = copy;
  s->enabled = 1;
  return 1;
}

void ac_pilot_cancel(struct ac_pilot *s) {
  if (!s)
    return;
  s->last = (struct ac_observation_sample){0};
  s->seen_low = 0;
  s->confirmed = 0;
  s->manual_axes = 0;
  s->high = 0;
  s->starting = 0;
}

static enum ac_decision drop(struct ac_pilot *s, enum ac_decision why) {
  ac_pilot_cancel(s);
  return why;
}

/* TBS CRSF full packed channels. The host has to identify its protocol
 * independently. A valid checksum alone cannot identify a source. */
static uint8_t checksum(const uint8_t *data, size_t size) {
  unsigned value = 0;
  for (size_t i = 0; i < size; i++) {
    value ^= data[i];
    for (unsigned j = 0; j < 8; j++)
      value = ((value * 2) & 255u) ^ ((value & 128u) ? 0xd5u : 0);
  }
  return (uint8_t)value;
}

static int channel(const uint8_t *payload, unsigned number) {
  unsigned out = 0;
  for (unsigned i = 0; i < 11; i++) {
    unsigned bit = (number - 1) * 11 + i;
    out |= ((payload[bit >> 3] >> (bit & 7)) & 1u) << i;
  }
  return (int)out;
}

static int pwm(int ticks) { return 880 + ticks * 5 / 8; }

/* The weighted tick cap still sets the absolute endpoint. Scale only
 * the usable interval between the pilot and that endpoint. The first
 * representable tick at the requested output minimizes the raw edit. */
static int outside(int value, int units, int limit, int deadband) {
  int stick = pwm(value);
  int low = 1500 - deadband, high = 1500 + deadband;
  if (!units || !limit || (units < 0 && stick > high) ||
      (units > 0 && stick < low))
    return value;
  if (units > 0) {
    int end = value + limit;
    int start = stick > high ? stick : high;
    int room = pwm(end < 1811 ? end : 1811) - start;
    if (room <= 0)
      return value;
    int step = room * units / 1000;
    return step ? ((start + step - 880) * 8 + 4) / 5 : value;
  }
  int end = value - limit;
  int start = stick < low ? stick : low;
  int room = start - pwm(end > 172 ? end : 172);
  if (room <= 0)
    return value;
  int step = room * -units / 1000;
  return step ? ((start - step - 880 + 1) * 8 - 1) / 5 : value;
}

static int trim(int value, int units, int cap, int weight, int deadband,
                int soften, int scale) {
  if (scale == AC_AFTER_DEADBAND)
    return outside(value, units, (cap * weight + 50) / 100, deadband);
  int magnitude = units < 0 ? -units : units;
  int step = (magnitude * cap * weight + 50000) / 100000;
  int result = value + (units < 0 ? -step : step);
  /* Outside the calibrated neutral band retain at least half the pilot's
   * effective input in its original direction. Round toward the pilot
   * when converting the retained PWM value back into packed ticks. */
  int low = 1500 - deadband, high = 1500 + deadband;
  int stick = pwm(value);
  if (units < 0 && stick > high) {
    if (!soften)
      return value;
    int floor = high + (stick - high + 1) / 2;
    if (pwm(result) < floor)
      result = ((floor - 880) * 8 + 4) / 5;
  } else if (units > 0 && stick < low) {
    if (!soften)
      return value;
    int ceiling = low - (low - stick + 1) / 2;
    if (pwm(result) > ceiling)
      result = ((ceiling - 880 + 1) * 8 - 1) / 5;
  }
  return result < 172 ? 172 : result > 1811 ? 1811 : result;
}

static int fresh(uint64_t now, uint64_t stamp, uint32_t limit) {
  return stamp && stamp <= now && now - stamp <= limit;
}

static int moved(int x, unsigned limit) {
  return (unsigned)(x >= 992 ? x - 992 : 992 - x) >= limit;
}

static int same(const struct ac_observation_sample *a,
                const struct ac_observation_sample *b) {
  return a->frame == b->frame && a->stamp == b->stamp && a->roll == b->roll &&
         a->yaw == b->yaw && a->axes == b->axes;
}

static int tracking(const struct ac_observation_sample *v) {
  return v->target && v->axes && !(v->axes & ~ALL_AXES) && v->roll >= -1000 &&
         v->roll <= 1000 && v->yaw >= -1000 && v->yaw <= 1000 &&
         ((v->axes & AC_ROLL) || !v->roll) && ((v->axes & AC_YAW) || !v->yaw);
}

int ac_pilot_observe(struct ac_pilot *s, uint64_t now, uint32_t generation,
                     int worker_verified,
                     const struct ac_observation_sample *sample) {
  /* Only the input path can start, select or authorize an adjustment.
   * A sender cannot claim when the owner actually received a picture. */
  if (!s || !s->last.target)
    return 0;
  const struct ac_policy *p = &s->policy;
  if (s->enabled != 1 || !valid_policy(p) || !p->axes || !p->weight ||
      !s->seen_low || !s->high || s->starting || !generation ||
      generation != s->generation || worker_verified != 1 || !now ||
      now < s->clock || !fresh(now, s->high, p->max_hold) ||
      !fresh(now, s->last_rc, p->max_input_age) ||
      !fresh(now, s->last.stamp, p->max_frame_age) || !sample ||
      sample->worker != p->worker || sample->kind != AC_TRACK ||
      !tracking(sample) || sample->target != s->last.target || !sample->frame ||
      sample->frame != s->last.frame + 1 || sample->stamp <= s->last.stamp ||
      !fresh(now, sample->stamp, p->max_frame_age)) {
    ac_pilot_cancel(s);
    return 0;
  }
  s->last = *sample;
  s->confirmed = 1;
  s->clock = now;
  return 1;
}

enum ac_decision ac_pilot_read(struct ac_pilot *s, uint64_t now,
                               const struct ac_input *input,
                               const struct ac_observation_sample *sample,
                               uint8_t *bytes, size_t count) {
  if (!s || s->enabled != 1 || !valid_policy(&s->policy) || !s->policy.axes ||
      !s->policy.weight)
    return drop(s, AC_DISABLED);
  const struct ac_policy *p = &s->policy;
  if (!input || !now || now < s->clock || !input->sequence ||
      !input->generation || input->source_verified != 1 ||
      input->worker_verified != 1 || input->framed != 1 || input->cancel ||
      !fresh(now, input->stamp, p->max_input_age))
    return drop(s, AC_DROPPED);

  if (s->generation == input->generation &&
      (input->sequence <= s->sequence || input->stamp <= s->stamp))
    return drop(s, AC_DROPPED);
  int reset = s->generation && (input->generation != s->generation ||
                                input->sequence != s->sequence + 1 ||
                                !fresh(now, s->stamp, p->max_input_age));
  s->sequence = input->sequence;
  s->stamp = input->stamp;
  s->generation = input->generation;
  s->clock = now;
  if (reset)
    ac_pilot_cancel(s);

  /* No scan for an embedded packet. Never delay, reassemble, split or
   * replay a read. A partial, ambiguous or corrupt read ends the session.
   * Only a single full vector qualifies. */
  if (!bytes || !count || count > 64)
    return drop(s, AC_DROPPED);
  uint8_t *frame = NULL;
  for (size_t i = 0; i < count;) {
    if (count - i < 4 || bytes[i] != 0xc8)
      return drop(s, AC_DROPPED);
    size_t n = bytes[i + 1] + 2u;
    if (n < 4 || n > count - i ||
        checksum(bytes + i + 2, n - 3) != bytes[i + n - 1])
      return drop(s, AC_DROPPED);
    switch (bytes[i + 2]) {
    case 0x16:
      if (n != 26 || frame)
        return drop(s, AC_DROPPED);
      frame = bytes + i;
      break;
    case 0x14: /* Link statistics do not extend the pilot deadline. */
      if (n != 14)
        return drop(s, AC_DROPPED);
      break;
    default:
      return drop(s, AC_DROPPED);
    }
    i += n;
  }
  if (!fresh(now, s->last_rc, p->max_input_age))
    ac_pilot_cancel(s);
  if (!frame)
    return AC_BYPASS;
  s->last_rc = input->stamp;

  uint8_t *v = frame + 3;
  int roll = channel(v, 1), yaw = channel(v, 4);
  int aux = channel(v, p->channel);
  if (!aux || aux > 1984)
    return drop(s, AC_DROPPED);
  int us = pwm(aux);
  if (us <= p->low_us) {
    ac_pilot_cancel(s);
    s->seen_low = 1;
    return AC_OFF;
  }
  if (us < p->high_us) {
    /* Moving from low through mid is allowed. Mid ends an existing high
     * request, and cannot grant a second one without a fresh low. */
    if (s->high)
      ac_pilot_cancel(s);
    return AC_TRAIN;
  }
  if (!s->seen_low)
    return AC_NEED_LOW;
  if (!s->high) {
    s->high = now;
    s->starting = p->max_start_wait != 0;
  }
  if (moved(roll, p->manual_override))
    s->manual_axes |= AC_ROLL;
  if (moved(yaw, p->manual_override))
    s->manual_axes |= AC_YAW;
  if ((s->manual_axes & p->axes) == p->axes)
    return drop(s, AC_DROPPED);
  if (!fresh(now, s->high, p->max_hold) ||
      (s->last.target && !fresh(now, s->last.stamp, p->max_frame_age)))
    return drop(s, AC_DROPPED);
  if (!sample || sample->worker != p->worker ||
      (s->starting && !fresh(now, s->high, p->max_start_wait)))
    return drop(s, AC_DROPPED);
  if (sample->kind == AC_STARTING) {
    /* A stopped camera may need time to supply its first picture. Only
     * the owner starts this deadline. The worker cannot renew it or
     * reopen it after any observation, including an empty search frame. */
    if (!s->starting || s->last.target || sample->target || sample->frame ||
        sample->stamp || sample->axes || sample->roll || sample->yaw)
      return drop(s, AC_DROPPED);
    return AC_WAITING;
  }
  s->starting = 0;
  if ((sample->kind != AC_TRACK && sample->kind != AC_WAIT) || !sample->frame ||
      !fresh(now, sample->stamp, p->max_frame_age))
    return drop(s, AC_DROPPED);
  if (sample->kind == AC_WAIT &&
      (sample->target || sample->axes || sample->roll || sample->yaw))
    return drop(s, AC_DROPPED);
  if (sample->kind == AC_WAIT || sample->stamp < s->high)
    return s->last.target ? drop(s, AC_DROPPED) : AC_WAITING;

  if (!tracking(sample))
    return drop(s, AC_DROPPED);
  if (!s->last.target) {
    s->last = *sample;
    return AC_SELECTED;
  }
  if (sample->target != s->last.target)
    return drop(s, AC_DROPPED);
  if (sample->frame == s->last.frame) {
    if (!same(sample, &s->last))
      return drop(s, AC_DROPPED);
    if (!s->confirmed)
      return AC_SELECTED;
  } else {
    /* A gap might conceal a release, loss or change of selection. */
    if (sample->frame != s->last.frame + 1 || sample->stamp <= s->last.stamp)
      return drop(s, AC_DROPPED);
    s->confirmed = 1;
  }
  s->last = *sample;
  unsigned axes = p->axes & sample->axes & ~s->manual_axes;
  int r = (axes & AC_ROLL)
              ? trim(roll, sample->roll, p->roll_cap, p->weight,
                     p->roll_deadband_us, p->soften_opposition, p->scale)
              : roll;
  int y = (axes & AC_YAW)
              ? trim(yaw, sample->yaw, p->yaw_cap, p->weight,
                     p->yaw_deadband_us, p->soften_opposition, p->scale)
              : yaw;
  if (r == roll && y == yaw)
    return AC_UNCHANGED;

  /* Packed bits 0..10 and 33..43. Both neighboring channels share
   * octets with these fields. Keep all neighboring bits intact. */
  if (r != roll) {
    v[0] = (uint8_t)r;
    v[1] = (uint8_t)((v[1] & 0xf8u) | (r >> 8));
  }
  if (y != yaw) {
    v[4] = (uint8_t)((v[4] & 1u) | ((unsigned)y << 1));
    v[5] = (uint8_t)((v[5] & 0xf0u) | (y >> 7));
  }
  frame[25] = checksum(frame + 2, 23);
  return AC_ADJUSTED;
}
