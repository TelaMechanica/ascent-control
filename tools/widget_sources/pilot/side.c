#include "side.h"
#include <string.h>

void ac_side_detach(struct ac_side *side) {
  if (!side)
    return;
  ac_session_close(side->session);
  *side = (struct ac_side){0};
}

int ac_side_attach(struct ac_side *side, struct ac_session *fresh,
                   const struct ac_read_position *boundary, uint32_t status_age,
                   ac_side_inspect inspect, void *host) {
  if (!side)
    return 0;
  if (side->session || !fresh || !fresh->binding.instance ||
      !fresh->pilot.enabled || fresh->clock || fresh->request ||
      fresh->pilot.seen_low || fresh->pending.valid || !inspect ||
      status_age > fresh->pilot.policy.max_hold ||
      !ac_cursor_anchor(&side->cursor, boundary)) {
    ac_side_detach(side);
    return 0;
  }
  side->session = fresh;
  side->instance = fresh->binding.instance;
  side->inspect = inspect;
  side->host = host;
  side->busy = 0;
  side->revision = 0;
  side->last_status = 0;
  side->pair = (struct ac_report_pair){0};
  side->last_origin = side->high_origin = 0;
  side->status_age = status_age;
  return 1;
}

static int recent(uint64_t now, uint64_t stamp, uint32_t limit) {
  return stamp && now >= stamp && now - stamp <= limit;
}

void ac_side_tick(struct ac_side *side, uint64_t now) {
  if (!side || !side->session)
    return;
  struct ac_session *session = side->session;
  ac_session_tick(session, now);
  if ((session->pilot.seen_low || session->request) &&
      !recent(now, side->last_origin, session->pilot.policy.max_input_age))
    ac_session_cancel(session);
  if (side->last_status && !recent(now, side->last_status, side->status_age)) {
    side->last_status = 0;
    ac_session_cancel(side->session);
  }
  if (!session->request)
    side->high_origin = 0;
}

static enum ac_decision stop(struct ac_side *side) {
  ac_side_detach(side);
  return AC_DROPPED;
}

static int sample(struct ac_side *side, struct ac_side_sample *state) {
  struct ac_session *session = side->session;
  return side->inspect(side->host, state) == 1 && side->busy &&
         side->session == session &&
         side->instance == session->binding.instance && state->revision &&
         state->revision >= side->revision && state->now &&
         state->now >= session->clock &&
         state->position.reads == state->current.delivery.sequence;
}

static int same_read(struct ac_read_position a, struct ac_read_position b) {
  return a.epoch == b.epoch && a.reads == b.reads && a.through == b.through;
}

enum ac_decision ac_side_read(struct ac_side *side, uint8_t *bytes,
                              size_t size) {
  if (!side || !side->session)
    return AC_DISABLED;
  if (!bytes || !size || size > AC_READ_LIMIT || side->busy)
    return stop(side);
  side->busy = 1;
  struct ac_side_sample a = {0}, b = {0};
  if (!sample(side, &a))
    return stop(side);
  side->revision = a.revision;
  struct ac_report_read r =
      ac_report_advance(&side->cursor, &side->pair, &a.position,
                        a.current.delivery.captured, bytes, size);
  struct ac_extent e = r.extent;
  if (e.kind == AC_NO_BOUNDARY)
    return stop(side);

  struct ac_session *session = side->session;
  ac_side_tick(side, a.now);
  /* A completed pair uses the EARLIER read. No partial report renews
   * the deadline. The preceding tick expires a stale request first. */
  uint64_t stamp = r.report ? r.report : side->last_status;
  if (r.part == AC_REPORT_END && a.current.delivery.signal_checked != r.report)
    return stop(side);
  uint64_t previous = session->request;
  uint32_t age = session->pilot.policy.max_input_age;
  if (side->status_age && !recent(a.now, stamp, side->status_age))
    a.current.delivery.signal = AC_UNKNOWN;
  int prior = e.kind == AC_CHANNEL_READ && a.origin <= session->released;
  if (e.kind == AC_CHANNEL_READ &&
      (!recent(a.now, a.origin, age) ||
       a.origin > a.current.delivery.captured || a.origin < side->last_origin ||
       (prior && (session->pilot.seen_low || previous))))
    a.current.delivery.signal = AC_UNKNOWN;
  struct ac_read_acceptance accepted = {.selected = a.current,
                                        .complete = e.kind == AC_CHANNEL_READ ||
                                                    e.kind == AC_STATUS_READ,
                                        .length = e.length,
                                        .offset = e.offset};
  uint8_t suffix[14];
  enum ac_decision decision;
  if (r.part == AC_WHOLE) {
    decision = ac_session_stage_read(session, a.now, &accepted, bytes, size);
  } else {
    /* No control bytes cross a read. Process LOW, MID and manual override
     * on the first vector immediately. Until the report has a valid CRC
     * the original read is unconditionally manual. */
    if (r.part == AC_REPORT_END)
      memcpy(suffix, bytes, e.offset);
    decision =
        ac_session_stage(session, a.now, &a.current, bytes + e.offset, e.length);
    if (r.part != AC_REPORT_END && decision == AC_PENDING) {
      ac_session_tick(session, a.now);
      decision = AC_UNCHANGED;
    }
  }
  if (!session->binding.instance)
    return stop(side);
  /* A valid delivery whose earliest possible update precedes release
   * is manual. It cannot contribute LOW. Preserve the original release
   * instant rather than moving it forward on every delayed delivery.
   * Only independently verified status survives this check. */
  if (prior && decision != AC_DROPPED) {
    if (decision == AC_PENDING || session->request)
      return stop(side);
    ac_pilot_cancel(&session->pilot);
    if (side->status_age)
      side->last_status = stamp;
    side->last_origin = a.origin;
    side->high_origin = 0;
    side->busy = 0;
    return AC_DROPPED;
  }
  if (e.kind == AC_CHANNEL_READ && decision != AC_DROPPED) {
    if (!previous && session->request) {
      if (a.origin <= side->last_origin) {
        ac_session_cancel(session);
        decision = AC_DROPPED;
      } else {
        side->high_origin = a.origin;
      }
    }
    side->last_origin = a.origin;
  }
  if (decision == AC_PENDING) {
    /* Observe a concurrent veto before the only write. No status or input
     * from the caller is carried over to a subsequent delivery. */
    if (!sample(side, &b) || !same_read(a.position, b.position) ||
        !same_read(side->cursor.position, b.position))
      return stop(side);
    if (b.revision != a.revision || b.origin != a.origin ||
        !side->high_origin || b.origin <= side->high_origin ||
        !recent(b.now, b.origin, age) ||
        (side->status_age && !recent(b.now, stamp, side->status_age))) {
      ac_session_cancel_at(session, b.now);
      decision = AC_DROPPED;
    } else if (r.part == AC_REPORT_END) {
      if (memcmp(suffix, bytes, e.offset) ||
          b.current.delivery.signal_checked != r.report)
        return stop(side);
      decision =
          ac_session_confirm(session, b.now, &b.current, bytes + e.offset, 26);
    } else {
      accepted.selected = b.current;
      decision =
          ac_session_confirm_read(session, b.now, &accepted, bytes, size);
    }
  }
  if (side->status_age)
    side->last_status = decision == AC_DROPPED ? 0 : stamp;
  if (!session->request)
    side->high_origin = 0;
  if (!session->binding.instance || session->pending.valid ||
      decision == AC_PENDING)
    return stop(side);
  side->busy = 0;
  return decision;
}
