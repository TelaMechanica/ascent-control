/* Evidence from an already accepted, sole, locally timed serial feed.
 * No transport, protocol selection, resynchronization or clock source. */
#ifndef ASCENT_INPUT_STREAM_H
#define ASCENT_INPUT_STREAM_H
#include "side.h"

struct ac_stream {
  struct ac_read_cursor parser;
  struct ac_report_pair pair;
  struct ac_delivery delivery;
  uint64_t origin;
  /* Change detection only. Never sent, replayed or used as pilot input. */
  uint8_t last[22], seen, channel, axes, started;
};

int ac_stream_open(struct ac_stream *s, const struct ac_binding *binding,
                   const struct ac_read_position *boundary);
/* Restrict change detection to the switch and selected axes. Configure
 * once before the first delivery. Without a selection this is only a
 * whole-payload change detector, insufficient to infer pilot freshness. */
int ac_stream_track(struct ac_stream *s, uint8_t channel, uint8_t axes);
/* Bind the two independent parsers at their common, unused boundary.
 * Never extends the signal deadline with a partial report. */
int ac_stream_pair_reports(struct ac_stream *s, struct ac_side *owner);
/* Alternative opt-in. Also qualify a split, bit-identical repeat between
 * a valid status and the next full control. Both reads stay manual.
 * Treat a verified radio discovery ping as immediate withdrawal. */
int ac_stream_guard_repeats(struct ac_stream *s, struct ac_side *owner);
/* Record exactly one read of an authorized source. Bound is the earliest
 * possible local receipt of any of its bytes. Signal evidence comes only
 * from independently validated link statistics. No claim of a remote
 * sampling or delivery time. The caller checks these times again at use. */
int ac_stream_record(struct ac_stream *s,
                     const struct ac_read_position *position, uint64_t bound,
                     const uint8_t *original, size_t size);
void ac_stream_clear(struct ac_stream *s);
#endif
