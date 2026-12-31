#include "stream.h"
#include <string.h>

void ac_stream_clear(struct ac_stream *s) {
  if (s)
    *s = (struct ac_stream){0};
}

int ac_stream_open(struct ac_stream *s, const struct ac_binding *b,
                   const struct ac_read_position *boundary) {
  if (!s)
    return 0;
  ac_stream_clear(s);
  if (!b || !b->source || !b->instance || !b->generation ||
      b->feed != AC_SIDE_CRSF || !ac_cursor_anchor(&s->parser, boundary))
    return 0;
  s->delivery = (struct ac_delivery){.instance = b->instance,
                                     .source = b->source,
                                     .generation = b->generation,
                                     .sequence = boundary->reads};
  return 1;
}

int ac_stream_track(struct ac_stream *s, uint8_t channel, uint8_t axes) {
  if (!s || !s->delivery.instance || s->channel || s->started ||
      channel < 5 || channel > 16 || axes > (AC_ROLL | AC_YAW)) {
    ac_stream_clear(s);
    return 0;
  }
  s->channel = channel;
  s->axes = axes;
  return 1;
}

int ac_stream_pair_reports(struct ac_stream *s, struct ac_side *owner) {
  if (!s || !owner || !owner->session || !owner->instance || s->started ||
      !s->channel || s->pair.enabled || owner->pair.enabled || owner->busy ||
      owner->revision || owner->session->sequence || s->parser.used ||
      owner->cursor.used ||
      s->parser.position.epoch != owner->cursor.position.epoch ||
      s->parser.position.through != owner->cursor.position.through ||
      s->parser.position.reads != owner->cursor.position.reads ||
      s->delivery.instance != owner->instance ||
      s->delivery.source != owner->session->binding.source ||
      s->delivery.generation != owner->session->binding.generation ||
      s->channel != owner->session->pilot.policy.channel ||
      s->axes != owner->session->pilot.policy.axes)
    return 0;
  s->pair = owner->pair = (struct ac_report_pair){.enabled = 1};
  return 1;
}

int ac_stream_guard_repeats(struct ac_stream *s, struct ac_side *owner) {
  if (!ac_stream_pair_reports(s, owner))
    return 0;
  s->pair.repeat = owner->pair.repeat = 1;
  s->parser.discovery = owner->cursor.discovery = 1;
  return 1;
}

static int different(const uint8_t *a, const uint8_t *b, unsigned channel) {
  unsigned start = 11 * (channel - 1);
  for (unsigned i = start; i < start + 11; ++i)
    if ((a[i / 8] ^ b[i / 8]) & (1u << (i % 8)))
      return 1;
  return 0;
}

static int changed(const struct ac_stream *s, const uint8_t *v) {
  if (!s->channel)
    return memcmp(v, s->last, sizeof s->last) != 0;
  return different(v, s->last, s->channel) ||
         ((s->axes & AC_ROLL) && different(v, s->last, 1)) ||
         ((s->axes & AC_YAW) && different(v, s->last, 4));
}

int ac_stream_record(struct ac_stream *s, const struct ac_read_position *p,
                     uint64_t bound, const uint8_t *bytes, size_t n) {
  if (!s || !s->delivery.instance || !bound || bound <= s->delivery.captured) {
    ac_stream_clear(s);
    return 0;
  }
  struct ac_report_read r =
      ac_report_advance(&s->parser, &s->pair, p, bound, bytes, n);
  struct ac_extent e = r.extent;
  if (e.kind == AC_NO_BOUNDARY) {
    ac_stream_clear(s);
    return 0;
  }
  s->started = 1;
  struct ac_delivery *d = &s->delivery;
  d->captured = bound;
  d->sequence = p->reads;
  if (e.kind == AC_MANUAL_READ) {
    d->signal = AC_UNKNOWN;
    d->signal_checked = s->origin = s->seen = 0;
    memset(s->last, 0, sizeof s->last);
    return 1;
  }
  /* The cursor checks complete records, checksums and positive uplink
   * quality. It rejects zero quality even beside a good channel packet. */
  if (r.report) {
    d->signal = AC_HEALTHY;
    d->signal_checked = r.report;
  }
  if (e.kind == AC_CHANNEL_READ) {
    const uint8_t *payload = bytes + e.offset + 3;
    if (!s->seen || changed(s, payload)) {
      memcpy(s->last, payload, sizeof s->last);
      s->origin = bound;
      s->seen = 1;
    }
  }
  return 1;
}
