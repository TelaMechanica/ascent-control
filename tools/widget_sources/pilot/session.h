/* Single-threaded host for the pilot input simulation. This library has no
 * transport. Only the owner can bind sources or supply an accepted frame. */
#ifndef ASCENT_PILOT_SESSION_H
#define ASCENT_PILOT_SESSION_H

#include "pilot.h"

enum ac_feed { AC_NO_FEED, AC_SIDE_CRSF };
enum ac_signal { AC_UNKNOWN, AC_HEALTHY, AC_LOST, AC_CANCELLED };

/* Trusted host configuration. Every bind, including a restart or a settings
 * change, needs a fresh nonzero instance. The worker cannot choose these
 * values. The channel order is roll, pitch, throttle, yaw (one-based). */
struct ac_binding {
  uint64_t instance, source;
  uint32_t generation, revision;
  uint8_t feed, map[4];
};

/* Delivered by the simulator's input owner, never by the worker.
 * Times are monotonic microseconds. Sequence counts all accepted deliveries
 * including standalone link status. One delivery is either one frame or
 * one verified complete read, consistently for the lifetime of a binding.
 * A healthy link requires separate fresh evidence. */
struct ac_delivery {
  uint64_t instance, source, sequence, captured, signal_checked;
  uint32_t generation;
  uint8_t signal;
};

/* Current state of the independent simulator input owner. Take a new
 * reading for each call. The owner must verify framing, health, identity
 * and the active settings outside the observation channel. */
struct ac_acceptance {
  struct ac_binding binding;
  struct ac_delivery delivery;
  uint64_t worker;
  uint8_t channel, axes, weight, single;
};

/* The owner independently verifies both read boundaries and identifies
 * one accepted packet. Other records in that same delivery may be link
 * statistics only. Neither a length nor a checksum proves alignment. */
enum { AC_READ_LIMIT = 64 };
struct ac_read_acceptance {
  struct ac_acceptance selected;
  uint8_t complete, length, offset;
};

/* Optional read-only framing check for a simulated owner. Positions
 * come from an independent source. They count every nonempty read and
 * every byte, including fragments. The epoch changes with the stream. */
struct ac_read_position {
  uint64_t epoch, reads, through;
};

struct ac_read_cursor {
  struct ac_read_position position;
  uint8_t used, length, crc;
  /* Explicit support only for a fixed, non-authorizing discovery record. */
  uint8_t discovery;
};

enum ac_layout {
  AC_NO_BOUNDARY,
  AC_MANUAL_READ,
  AC_STATUS_READ,
  AC_CHANNEL_READ
};

struct ac_extent {
  enum ac_layout kind;
  uint8_t length, offset;
};

/* Anchor only at an independently known packet boundary. Never seek a
 * marker inside data. A missing boundary is terminal until re-anchored.
 * This check does not verify the input source, signal or authorization.
 * Even after completion, no part of a split packet is eligible. */
int ac_cursor_anchor(struct ac_read_cursor *cursor,
                     const struct ac_read_position *boundary);
struct ac_extent ac_cursor_advance(struct ac_read_cursor *cursor,
                                   const struct ac_read_position *end,
                                   const uint8_t *bytes, size_t size);

/* Optional bounded case: complete channels, a single status split at
 * its typed payload, then a second complete channel packet. Preserve
 * only the prefix arrival bound. The cursor owns the running CRC. */
struct ac_report_pair {
  uint64_t start;
  uint8_t enabled;
  /* The comparison uses only a preceding complete original. No fragment
   * is saved, treated as current pilot input or forwarded a second time. */
  uint8_t repeat, known, pending, reference[22];
};
enum ac_report_part {
  AC_WHOLE, AC_REPORT_HEAD, AC_REPORT_END, AC_REPEAT_HEAD, AC_REPEAT_END
};
struct ac_report_read {
  struct ac_extent extent;
  enum ac_report_part part;
  uint64_t report;
};
struct ac_report_read ac_report_advance(struct ac_read_cursor *cursor,
                                        struct ac_report_pair *pair,
                                        const struct ac_read_position *end,
                                        uint64_t received, const uint8_t *bytes,
                                        size_t size);

/* For the immediate owner decision only. No shared memory or queue.
 * An extent of zero identifies the original single-packet API. */
struct ac_pending {
  uint8_t original[AC_READ_LIMIT], trial[26];
  uint8_t valid, extent, offset;
};

/* The host issues an (instance, request) pair upon a valid high transition.
 * No picture captured before the request is eligible. */
struct ac_report {
  uint64_t instance, request;
  struct ac_observation_sample sample;
};

/* Host-owned state. Initialize to zero before the first open.
 * Do not serialize or share this structure with a worker.
 * A nonzero request means the worker may report observations. It does not
 * mean that an adjustment has been authorized. */
struct ac_session {
  struct ac_binding binding;
  struct ac_pilot pilot;
  struct ac_observation_sample picture;
  uint64_t clock, sequence, captured, signal_checked, request;
  /* Last withdrawal in the owner clock. Both the next qualifying low
   * and independent link evidence must be strictly newer. */
  uint64_t released;
  struct ac_pending pending;
};

int ac_session_open(struct ac_session *s, const struct ac_binding *binding,
                    const struct ac_policy *policy);
void ac_session_close(struct ac_session *s);

/* Use on signal loss, cancellation, passage and target loss even if no
 * further input arrives. Close on worker exit or a new source identity.
 * The plain form uses the current event time already set by the caller.
 * Use cancel_at between events, including before consuming a queued input. */
void ac_session_cancel(struct ac_session *s);
void ac_session_cancel_at(struct ac_session *s, uint64_t now);
void ac_session_tick(struct ac_session *s, uint64_t now);

/* One event from the bound worker. This function takes no pilot bytes.
 * A bad report ends an active request. It cannot start a request. */
int ac_session_observe(struct ac_session *s, uint64_t now,
                       const struct ac_report *report);

/* One complete accepted packet. No assembly, scan or sender. The original
 * is left intact for every result except AC_ADJUSTED. A dropped request
 * always passes the original data through the caller. */
enum ac_decision ac_session_frame(struct ac_session *s, uint64_t now,
                                  const struct ac_delivery *delivery,
                                  uint8_t *packet, size_t size);

/* Alternative for an owner that rechecks its input after calculation.
 * Stage leaves all bytes intact. Only AC_PENDING permits a confirm call.
 * Confirm consumes this opportunity, including on failure. Every other
 * session event, even a timer tick, also discards the proposed change.
 * The host must serialize the final check and use of the original buffer.
 * It must never wait on a worker, defer a packet, or retry a decision. */
enum ac_decision ac_session_stage(struct ac_session *s, uint64_t now,
                                  const struct ac_acceptance *current,
                                  const uint8_t *packet, size_t size);
enum ac_decision ac_session_confirm(struct ac_session *s, uint64_t now,
                                    const struct ac_acceptance *current,
                                    uint8_t *packet, size_t size);
/* Optional complete-read API. Each independently accepted delivery has
 * one sequence number. Adjacent status records cannot refresh input or
 * establish signal health. Never combine distinct deliveries or convert
 * an incomplete read into a complete one. Use the same API at both steps. */
enum ac_decision ac_session_stage_read(struct ac_session *s, uint64_t now,
                                       const struct ac_read_acceptance *current,
                                       const uint8_t *bytes, size_t size);
enum ac_decision
ac_session_confirm_read(struct ac_session *s, uint64_t now,
                        const struct ac_read_acceptance *current,
                        uint8_t *bytes, size_t size);
#endif
