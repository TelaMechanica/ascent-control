/* The trusted input owner calls this at its existing delivery boundary.
 * No widget entry point, serial I/O, allocator or blocking handoff. */
#ifndef ASCENT_SIDE_H
#define ASCENT_SIDE_H
#include "session.h"

/* Local evidence, never supplied by an observer. The host must take a fresh
 * sample of its current accepted delivery, applied mode, worker, settings,
 * clock and link state on every call. 'single' means owner approval for
 * this delivery. Its shape is checked independently from the byte stream.
 * revision is the nonzero serial of processed observation events. A newer
 * event or pending withdrawal precludes committing an older decision. */
struct ac_side_sample {
  struct ac_acceptance current;
  struct ac_read_position position;
  /* Timestamp of the verified pilot update for the affected axes and
   * selector. Repeated deliveries keep the original timestamp. A status
   * alone has no pilot update. Never derive this field from equal values. */
  uint64_t now, revision, origin;
};

typedef int (*ac_side_inspect)(void *host, struct ac_side_sample *value);

/* Zero initialize. The session and the host context must outlive the side.
 * One owner thread serializes observations, withdrawal, read and dispatch.
 * inspect is a bounded local operation. Never call a worker from it. */
struct ac_side {
  struct ac_session *session;
  struct ac_read_cursor cursor;
  struct ac_report_pair pair;
  ac_side_inspect inspect;
  void *host;
  uint64_t instance, revision, last_status, last_origin, high_origin;
  uint32_t status_age;
  unsigned busy;
};

/* A positive status_age adds a separate deadline for valid link statistics.
 * Zero omits that extra veto. Independent current signal evidence is always
 * mandatory. A status report cannot supply or refresh that evidence. */
int ac_side_attach(struct ac_side *side, struct ac_session *fresh,
                   const struct ac_read_position *boundary, uint32_t status_age,
                   ac_side_inspect inspect, void *host);
void ac_side_tick(struct ac_side *side, uint64_t now);
void ac_side_detach(struct ac_side *side);

/* Invoke exactly once for a positive accepted read. Use the same buffer
 * and original byte count on every result, including failure. Only
 * AC_ADJUSTED changes bytes. Nothing is retained for a later read.
 * An owner with no input must tick or cancel the session independently. */
enum ac_decision ac_side_read(struct ac_side *side, uint8_t *bytes,
                              size_t size);
#endif
