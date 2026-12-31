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
 * Times are monotonic microseconds. Sequence counts all accepted frames,
 * including link status. A healthy link requires separate fresh evidence. */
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

/* For the immediate owner decision only. No shared memory or queue. */
struct ac_pending {
  uint8_t original[26], trial[26];
  uint8_t valid;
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
#endif
