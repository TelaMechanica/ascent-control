#include "session.h"
#include <string.h>

static int fresh(uint64_t now, uint64_t stamp, uint32_t limit) {
  return stamp && stamp <= now && now - stamp <= limit;
}

static uint32_t signal_window(const struct ac_policy *p) {
  return p->max_signal_age ? p->max_signal_age : p->max_input_age;
}

int ac_session_open(struct ac_session *s, const struct ac_binding *binding,
                    const struct ac_policy *policy) {
  if (!s)
    return 0;
  /* The arguments may refer to this session during reconfiguration. */
  struct ac_binding b = binding ? *binding : (struct ac_binding){0};
  struct ac_policy p = policy ? *policy : (struct ac_policy){0};
  uint64_t previous = s->binding.instance;
  ac_session_close(s);
  if (!b.instance || b.instance == previous || !b.source || !b.generation ||
      !b.revision || b.feed != AC_SIDE_CRSF || b.map[0] != 1 || b.map[1] != 2 ||
      b.map[2] != 3 || b.map[3] != 4 || p.soften_opposition ||
      (p.weight && p.axes && !p.max_start_wait) ||
      !ac_pilot_init(&s->pilot, &p))
    return 0;
  s->binding = b;
  return 1;
}

void ac_session_close(struct ac_session *s) {
  if (s)
    *s = (struct ac_session){0};
}

void ac_session_cancel(struct ac_session *s) {
  if (!s)
    return;
  s->pending = (struct ac_pending){0};
  s->released = s->clock;
  ac_pilot_cancel(&s->pilot);
  s->picture = (struct ac_observation_sample){0};
  s->request = 0;
}

static enum ac_decision reject(struct ac_session *s) {
  ac_session_cancel(s);
  return AC_DROPPED;
}

void ac_session_tick(struct ac_session *s, uint64_t now) {
  if (!s || !s->binding.instance)
    return;
  if (!now || now < s->clock) {
    ac_session_close(s);
    return;
  }
  s->pending = (struct ac_pending){0};
  s->clock = now;
  /* Idle polls are not new withdrawals. Advancing the release time
   * every poll could prevent even a fresh low from ever qualifying. */
  if (!s->pilot.seen_low && !s->request)
    return;
  const struct ac_policy *p = &s->pilot.policy;
  if (!fresh(now, s->pilot.last_rc, p->max_input_age) ||
      !fresh(now, s->signal_checked, signal_window(p)) ||
      (s->request && !fresh(now, s->pilot.high, p->max_hold)) ||
      (s->pilot.starting && !fresh(now, s->pilot.high, p->max_start_wait)) ||
      (s->picture.frame && !fresh(now, s->picture.stamp, p->max_frame_age)))
    ac_session_cancel(s);
}

void ac_session_cancel_at(struct ac_session *s, uint64_t now) {
  ac_session_tick(s, now);
  ac_session_cancel(s);
}

static int measurement(const struct ac_observation_sample *v) {
  if (v->kind == AC_WAIT)
    return !v->target && !v->axes && !v->roll && !v->yaw;
  return v->kind == AC_TRACK && v->target && v->axes &&
         !(v->axes & ~(AC_ROLL | AC_YAW)) && v->roll >= -1000 &&
         v->roll <= 1000 && v->yaw >= -1000 && v->yaw <= 1000 &&
         ((v->axes & AC_ROLL) || !v->roll) && ((v->axes & AC_YAW) || !v->yaw);
}

int ac_session_observe(struct ac_session *s, uint64_t now,
                       const struct ac_report *report) {
  ac_session_tick(s, now);
  if (!s || !s->request)
    return 0;
  const struct ac_observation_sample *last = &s->picture;
  const struct ac_observation_sample *v = report ? &report->sample : NULL;
  if (!v || report->instance != s->binding.instance ||
      report->request != s->request || v->worker != s->pilot.policy.worker ||
      !v->frame || v->stamp < s->pilot.high ||
      !fresh(now, v->stamp, s->pilot.policy.max_frame_age) || !measurement(v) ||
      (last->frame &&
       (v->frame != last->frame + 1 || v->stamp <= last->stamp)) ||
      (last->target && v->target != last->target)) {
    ac_session_cancel(s);
    return 0;
  }
  /* Before selection, remember the latest eligible picture. Replacing a
   * pending observation cannot count as confirmation. Only the input owner
   * can make the first selection during a pilot frame. */
  if (s->pilot.last.target &&
      !ac_pilot_observe(&s->pilot, now, s->binding.generation, 1, v)) {
    ac_session_cancel(s);
    return 0;
  }
  /* Receipt ends the first-picture wait on this clock. The next pilot
   * packet may arrive after that deadline. Input, link, picture and
   * hold limits still apply, and only a pilot packet may select. */
  s->pilot.starting = 0;
  s->picture = *v;
  return 1;
}

static uint8_t next_crc(uint8_t crc, uint8_t byte) {
  crc ^= byte;
  for (unsigned j = 0; j < 8; ++j)
    crc = (uint8_t)((crc << 1) ^ ((crc & 128) ? 0xd5 : 0));
  return crc;
}

static int position_ok(struct ac_read_position p) {
  /* The quotient test avoids overflow near the end of the counter. */
  return p.epoch && p.through >= p.reads &&
         (!p.through || (p.through - 1) / AC_READ_LIMIT < p.reads);
}

int ac_cursor_anchor(struct ac_read_cursor *c,
                     const struct ac_read_position *b) {
  if (!c)
    return 0;
  struct ac_read_position p = b ? *b : (struct ac_read_position){0};
  *c = (struct ac_read_cursor){0};
  if (!position_ok(p))
    return 0;
  c->position = p;
  return 1;
}

static struct ac_extent lost(struct ac_read_cursor *c) {
  if (c)
    *c = (struct ac_read_cursor){0};
  return (struct ac_extent){.kind = AC_NO_BOUNDARY};
}

struct ac_extent ac_cursor_advance(struct ac_read_cursor *c,
                                   const struct ac_read_position *end,
                                   const uint8_t *bytes, size_t size) {
  if (!c || !end || !bytes || !size || size > AC_READ_LIMIT ||
      !position_ok(c->position) || end->epoch != c->position.epoch ||
      end->reads <= c->position.reads || end->reads - c->position.reads != 1 ||
      end->through <= c->position.through ||
      end->through - c->position.through != size)
    return lost(c);
  if (c->discovery > 1 || c->used > c->position.through ||
      (c->used < 2
           ? c->length != 0
           : ((c->length != 14 && c->length != 26 &&
               !(c->discovery && c->length == 6)) || c->used >= c->length)) ||
      (c->used <= 2 && c->crc))
    return lost(c);

  unsigned manual = c->used != 0, channels = 0;
  uint8_t offset = 0;
  for (size_t i = 0; i < size; ++i) {
    uint8_t byte = bytes[i];
    if (!c->used) {
      if (byte != 0xc8)
        return lost(c);
    } else if (c->used == 1) {
      if (byte != 12 && byte != 24 && !(c->discovery && byte == 4))
        return lost(c);
      c->length = (uint8_t)(byte + 2);
    } else if (c->used == c->length - 1) {
      if (byte != c->crc)
        return lost(c);
      if (c->length == 26) {
        ++channels;
        if (!manual)
          offset = (uint8_t)(i + 1 - c->length);
      }
      c->used = c->length = c->crc = 0;
      continue;
    } else {
      if (c->length == 6) {
        /* Device ping from the radio to the broadcast address.
         * Validate at the exact cursor only. Always withdraw even if
         * there is a complete channel packet in the same read. */
        static const uint8_t ping[] = {0x28, 0, 0xea};
        if (byte != ping[c->used - 2])
          return lost(c);
        manual = 1;
      } else if (c->used == 2 && byte != (c->length == 26 ? 0x16 : 0x14))
        return lost(c);
      if (c->length == 14 && c->used == 5 && (!byte || byte > 100))
        manual = 1;
      c->crc = next_crc(c->crc, byte);
    }
    ++c->used;
  }
  c->position = *end;
  /* The saved state contains no payload. Carry length and CRC only
   * to find the next boundary, never to complete an earlier decision. */
  if (manual || c->used || channels > 1 || (!channels && size != 14))
    return (struct ac_extent){.kind = AC_MANUAL_READ};
  return (struct ac_extent){.kind = channels ? AC_CHANNEL_READ : AC_STATUS_READ,
                            .length = (uint8_t)size,
                            .offset = offset};
}

static struct ac_report_read report_read(struct ac_read_cursor *c,
                                        struct ac_report_pair *pair,
                                        const struct ac_read_position *end,
                                        uint64_t received, const uint8_t *bytes,
                                        size_t size) {
  unsigned prior = c && c->length == 14 ? c->used : 0;
  int aligned = c && !c->used;
  struct ac_report_read result = {.extent =
                                      ac_cursor_advance(c, end, bytes, size)};
  struct ac_extent *e = &result.extent;
  uint64_t first = pair ? pair->start : 0;
  if (pair)
    pair->start = 0;
  if (e->kind == AC_STATUS_READ || (e->kind == AC_CHANNEL_READ && size > 26))
    result.report = received;
  if (!pair || pair->enabled != 1 || !received || e->kind != AC_MANUAL_READ)
    return result;

  /* The cursor has already validated the entire original read, including
   * all available header bytes and every completed CRC. No sync search.
   * A split control is always manual, even if a valid frame follows it. */
  if (aligned && !first && size >= 29 && size <= 39 && bytes[1] == 24 &&
      c->length == 14 && c->used == size - 26) {
    if (c->used > 5 && (!bytes[31] || bytes[31] > 100))
      return result;
    pair->start = received;
    result.part = AC_REPORT_HEAD;
    *e = (struct ac_extent){AC_CHANNEL_READ, 26, 0};
  } else if (first && first < received && prior >= 3 && prior < 14 &&
             size == 14 - prior + 26 && !c->used &&
             bytes[14 - prior + 1] == 24) {
    if (prior <= 5 && (!bytes[5 - prior] || bytes[5 - prior] > 100))
      return result;
    result.report = first;
    result.part = AC_REPORT_END;
    *e = (struct ac_extent){AC_CHANNEL_READ, 26, (uint8_t)(14 - prior)};
  }
  return result;
}

struct ac_report_read ac_report_advance(struct ac_read_cursor *c,
                                        struct ac_report_pair *pair,
                                        const struct ac_read_position *end,
                                        uint64_t received, const uint8_t *bytes,
                                        size_t size) {
  unsigned old = c ? c->used : 0;
  int control = c && c->length == 26;
  struct ac_report_read r = report_read(c, pair, end, received, bytes, size);
  if (!pair || pair->enabled != 1 || pair->repeat != 1)
    return r;
  unsigned pending = pair->pending;
  pair->pending = 0;
  if (r.extent.kind == AC_MANUAL_READ && pair->known && received) {
    /* Only a valid complete status, then a typed control prefix, can
     * begin a comparison. Header and CRC checks belong to the cursor.
     * No new pilot stamp, approval or LOW can come from a fragment. */
    if (!pending && !old && size >= 17 && size <= 39 && bytes[1] == 12 &&
        bytes[5] && bytes[5] <= 100 && c->length == 26 &&
        c->used == size - 14 &&
        !memcmp(pair->reference, bytes + 17, size - 17)) {
      pair->pending = c->used;
      r.extent = (struct ac_extent){AC_STATUS_READ, 14, 0};
      r.report = received;
      r.part = AC_REPEAT_HEAD;
    } else if (control && pending == old && old >= 3 && old <= 25 &&
               size == 52 - old && !c->used && bytes[26 - old + 1] == 24 &&
               !memcmp(pair->reference + old - 3, bytes, 25 - old)) {
      /* The repeat is now proven. Only the separate whole packet is
       * interpreted. Its original bytes still pass through unchanged. */
      r.extent = (struct ac_extent){AC_CHANNEL_READ, 26, (uint8_t)(26 - old)};
      r.part = AC_REPEAT_END;
    }
  }
  if (r.extent.kind == AC_CHANNEL_READ) {
    memcpy(pair->reference, bytes + r.extent.offset + 3, sizeof pair->reference);
    pair->known = 1;
  } else if (r.extent.kind != AC_STATUS_READ) {
    memset(pair->reference, 0, sizeof pair->reference);
    pair->known = 0;
  }
  return r;
}

/* Independent packet checks on the one-frame boundary. Never look for sync
 * inside a read. A status frame cannot supply proof of a healthy link. */
static int packet_ok(const uint8_t *p, size_t size) {
  if (!p || (size != 26 && size != 14) || p[0] != 0xc8 || p[1] != size - 2 ||
      (size == 26 ? p[2] != 0x16 : p[2] != 0x14))
    return 0;
  uint8_t crc = 0;
  for (size_t i = 2; i < size - 1; ++i)
    crc = next_crc(crc, p[i]);
  return crc == p[size - 1];
}

static unsigned raw(const uint8_t *packet, unsigned channel) {
  unsigned bit = 11 * (channel - 1);
  const uint8_t *p = packet + 3 + bit / 8;
  /* Channel 16 begins at bit 165. Never read beyond the packed payload. */
  unsigned word = p[0] | ((unsigned)p[1] << 8);
  if ((bit & 7) > 5)
    word |= (unsigned)p[2] << 16;
  return (word >> (bit & 7)) & 2047;
}

static int allowed(const struct ac_pilot *s, const uint8_t *original,
                   const uint8_t *trial) {
  /* Compare every field, including bits sharing the roll and yaw octets,
   * before committing anything to the owner's buffer. */
  if (!packet_ok(trial, 26))
    return 0;
  unsigned axes = s->policy.axes & s->last.axes & ~s->manual_axes;
  unsigned changed = 0;
  for (unsigned i = 1; i <= 16; ++i) {
    unsigned a = raw(original, i), b = raw(trial, i);
    if (a == b)
      continue;
    unsigned axis = i == 1 ? AC_ROLL : i == 4 ? AC_YAW : 0;
    unsigned cap = i == 1 ? s->policy.roll_cap : s->policy.yaw_cap;
    unsigned limit = (cap * s->policy.weight + 50) / 100;
    if (!(axes & axis) || b < 172 || b > 1811 ||
        (a > b ? a - b : b - a) > limit)
      return 0;
    changed |= axis;
  }
  return changed != 0;
}

enum ac_decision ac_session_frame(struct ac_session *s, uint64_t now,
                                  const struct ac_delivery *d, uint8_t *packet,
                                  size_t size) {
  ac_session_tick(s, now);
  if (!s || !s->binding.instance)
    return AC_DISABLED;
  if (!d || d->instance != s->binding.instance ||
      d->source != s->binding.source ||
      d->generation != s->binding.generation) {
    ac_session_close(s);
    return AC_DROPPED;
  }
  const struct ac_policy *p = &s->pilot.policy;
  if (d->sequence <= s->sequence || d->captured <= s->captured ||
      !fresh(now, d->captured, p->max_input_age))
    return reject(s);
  if (s->sequence && d->sequence != s->sequence + 1)
    ac_session_cancel(s);
  s->sequence = d->sequence;
  s->captured = d->captured;
  if (d->signal != AC_HEALTHY || d->signal_checked < s->signal_checked ||
      !fresh(now, d->signal_checked, signal_window(p)) ||
      !packet_ok(packet, size) ||
      (size == 14 && (!packet[5] || packet[5] > 100)))
    return reject(s);
  s->signal_checked = d->signal_checked;

  if (!p->weight || !p->axes) {
    /* Training remains visible at zero weight. Never create a request. */
    if (size == 14)
      return AC_BYPASS;
    unsigned ticks = raw(packet, p->channel);
    if (!ticks || ticks > 1984)
      return reject(s);
    unsigned pwm = 880 + ticks * 5 / 8;
    return pwm <= p->low_us   ? AC_OFF
           : pwm < p->high_us ? AC_TRAIN
                              : AC_DISABLED;
  }

  const struct ac_input in = {.sequence = d->sequence,
                              .stamp = d->captured,
                              .generation = d->generation,
                              .source_verified = 1,
                              .worker_verified = 1,
                              .framed = 1};
  const struct ac_observation_sample start = {.worker = p->worker,
                                              .kind = AC_STARTING};
  const struct ac_observation_sample *v =
      s->picture.frame ? &s->picture : &start;
  uint8_t trial[26];
  memcpy(trial, packet, size);
  enum ac_decision result = ac_pilot_read(&s->pilot, now, &in, v, trial, size);
  if (!s->pilot.high) {
    /* Mid, override or an input rejection can retire the request inside
     * the mixer. A low always passes through and turns assistance off.
     * A buffered pre-release low cannot authorize another high. */
    if (s->request && result != AC_OFF)
      s->released = now;
    if (result == AC_OFF &&
        (d->captured <= s->released || d->signal_checked <= s->released))
      ac_pilot_cancel(&s->pilot);
    s->request = 0;
    s->picture = (struct ac_observation_sample){0};
  } else if (!s->request && result == AC_WAITING) {
    s->request = d->sequence;
  }
  if (result == AC_ADJUSTED) {
    if (!s->request || !s->pilot.confirmed || size != 26 ||
        !allowed(&s->pilot, packet, trial))
      return reject(s);
    memcpy(packet, trial, size);
  }
  return result;
}

static int same_owner(const struct ac_session *s,
                      const struct ac_acceptance *current) {
  if (!current)
    return 0;
  const struct ac_binding *b = &s->binding, *v = &current->binding;
  const struct ac_policy *p = &s->pilot.policy;
  return v->instance == b->instance && v->source == b->source &&
         v->generation == b->generation && v->revision == b->revision &&
         v->feed == b->feed && !memcmp(v->map, b->map, sizeof b->map) &&
         current->worker == p->worker && current->channel == p->channel &&
         current->axes == p->axes && current->weight == p->weight;
}

enum ac_decision ac_session_stage(struct ac_session *s, uint64_t now,
                                  const struct ac_acceptance *current,
                                  const uint8_t *packet, size_t size) {
  ac_session_tick(s, now);
  if (!s || !s->binding.instance)
    return AC_DISABLED;
  if (!same_owner(s, current)) {
    ac_session_close(s);
    return AC_DROPPED;
  }
  if (current->single != 1 || !packet || (size != 14 && size != 26))
    return reject(s);

  /* Always calculate from the actual accepted bytes. Never edit the
   * caller's only copy while the owner still has checks to make. */
  uint8_t trial[26];
  memcpy(trial, packet, size);
  enum ac_decision rc =
      ac_session_frame(s, now, &current->delivery, trial, size);
  if (rc != AC_ADJUSTED)
    return rc;
  if (size != 26)
    return reject(s);
  memcpy(s->pending.original, packet, 26);
  memcpy(s->pending.trial, trial, 26);
  s->pending.valid = 1;
  return AC_PENDING;
}

/* No search for sync or buffering. Start at the first owner-verified
 * boundary. Every additional packet must be valid link status and can
 * veto, but never independently authorize, the accepted channel input. */
static int complete_read(const struct ac_read_acceptance *r,
                         const uint8_t *bytes, size_t size) {
  if (!r || r->complete != 1 || !bytes || !size || size > AC_READ_LIMIT ||
      r->length != size)
    return 0;
  int found = 0;
  for (size_t i = 0; i < size;) {
    if (size - i < 2)
      return 0;
    size_t length = (size_t)bytes[i + 1] + 2;
    if (length > size - i || !packet_ok(bytes + i, length))
      return 0;
    if (length == 26) {
      if (found || i != r->offset)
        return 0;
      found = 1;
    } else if (!bytes[i + 5] || bytes[i + 5] > 100) {
      return 0;
    }
    i += length;
  }
  return found || (size == 14 && !r->offset);
}

enum ac_decision ac_session_stage_read(struct ac_session *s, uint64_t now,
                                       const struct ac_read_acceptance *current,
                                       const uint8_t *bytes, size_t size) {
  const struct ac_acceptance *a = current ? &current->selected : NULL;
  if (!complete_read(current, bytes, size))
    return ac_session_stage(s, now, a, NULL, 0);

  const size_t offset = current->offset;
  enum ac_decision rc =
      ac_session_stage(s, now, a, bytes + offset, size == 14 ? 14 : 26);
  if (rc == AC_PENDING) {
    memcpy(s->pending.original, bytes, size);
    s->pending.extent = (uint8_t)size;
    s->pending.offset = (uint8_t)offset;
  }
  return rc;
}

static enum ac_decision confirm(struct ac_session *s, uint64_t now,
                                const struct ac_acceptance *current,
                                const struct ac_read_acceptance *read,
                                uint8_t *packet, size_t size) {
  if (!s || !s->binding.instance)
    return AC_DISABLED;
  struct ac_pending pending = s->pending;
  ac_session_tick(s, now);
  if (!s->binding.instance)
    return AC_DISABLED;
  if (!pending.valid)
    return AC_DROPPED;
  if (!same_owner(s, current)) {
    ac_session_close(s);
    return AC_DROPPED;
  }
  const struct ac_delivery *d = &current->delivery;
  if (d->instance != s->binding.instance || d->source != s->binding.source ||
      d->generation != s->binding.generation) {
    ac_session_close(s);
    return AC_DROPPED;
  }
  /* A staged read cannot be confirmed by passing only the inner
   * packet, even when the original delivery was exactly 26 bytes. */
  if (read) {
    if (!pending.extent || pending.extent != size || size < 26 ||
        pending.offset != read->offset || !complete_read(read, packet, size))
      return reject(s);
  } else if (pending.extent || pending.offset || size != 26) {
    return reject(s);
  }
  if (current->single != 1 || d->sequence != s->sequence ||
      d->captured != s->captured || d->signal != AC_HEALTHY ||
      d->signal_checked < s->signal_checked ||
      !fresh(now, d->signal_checked, signal_window(&s->pilot.policy)) ||
      !s->request || !s->pilot.confirmed || !packet ||
      memcmp(packet, pending.original, size) ||
      !allowed(&s->pilot, packet + pending.offset, pending.trial))
    return reject(s);
  s->signal_checked = d->signal_checked;
  memcpy(packet + pending.offset, pending.trial, 26);
  return AC_ADJUSTED;
}

enum ac_decision ac_session_confirm(struct ac_session *s, uint64_t now,
                                    const struct ac_acceptance *current,
                                    uint8_t *packet, size_t size) {
  return confirm(s, now, current, NULL, packet, size);
}

enum ac_decision
ac_session_confirm_read(struct ac_session *s, uint64_t now,
                        const struct ac_read_acceptance *current,
                        uint8_t *bytes, size_t size) {
  return confirm(s, now, current ? &current->selected : NULL, current, bytes,
                 size);
}
