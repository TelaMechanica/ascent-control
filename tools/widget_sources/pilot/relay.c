#include "relay.h"

static int fail(struct ac_relay *r) {
  if (r)
    *r = (struct ac_relay){.parent.fd = -1, .child.fd = -1};
  return 0;
}

int ac_relay_start(struct ac_relay *r, int parent_fd,
                   const struct ac_managed_launch *v) {
  if (!r || !v || parent_fd < 3 || v->fd < 3 || v->fd == parent_fd ||
      !v->generation || !v->revision || !v->instance || v->channel < 5 ||
      v->channel > 16 || v->pid <= 1)
    return fail(r);
  fail(r);
  if (!ac_observer_child(&r->parent, parent_fd) ||
      !ac_observer_owner(&r->child, v->fd, v->pid) ||
      ac_observer_poll(&r->parent) != AC_EMPTY ||
      ac_observer_poll(&r->child) != AC_EMPTY)
    return fail(r);
  r->instance = v->instance;
  return 1;
}

int ac_relay_step(struct ac_relay *r) {
  if (!r || !r->instance)
    return fail(r);
  struct ac_observer *a = &r->parent, *b = &r->child;
  if (a->retiring.request) {
    /* Never let the input owner reuse a worker that still has old state.
     * The child may have sent one observation just before withdrawal. */
    if (ac_observer_poll(a) != AC_EMPTY)
      return fail(r);
    enum ac_io result = ac_observer_drain(b);
    if (result == AC_EMPTY || result == AC_DISCARDED)
      return 1;
    if (result != AC_READY || ac_observer_ack(a) != AC_READY)
      return fail(r);
    r->ended = 0;
    return 1;
  }

  struct ac_ticket t;
  enum ac_io next = ac_observer_next(a, &t);
  if (next == AC_RESET)
    return ac_observer_revoke(b) == AC_READY ? 1 : fail(r);
  if (next == AC_READY) {
    if (!t.request || t.instance != r->instance ||
        t.worker != (uint64_t)b->peer || ac_observer_poll(b) != AC_EMPTY ||
        ac_observer_issue(b, &t) != AC_READY)
      return fail(r);
    return 1;
  }
  if (next != AC_EMPTY)
    return fail(r);

  struct ac_interval row;
  enum ac_io result = ac_observer_take(b, &row);
  if (result == AC_EMPTY)
    return 1;
  if (result != AC_READY || r->ended || ac_observer_poll(b) != AC_EMPTY ||
      ac_observer_publish(a, &row) != AC_READY)
    return fail(r);
  r->ended = row.kind == AC_ENDED;
  return 1;
}
