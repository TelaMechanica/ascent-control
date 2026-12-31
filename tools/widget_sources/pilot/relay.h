/* Linux simulation only. The input owner is the parent of the manager,
 * which in turn is the parent of one approved observation worker. */
#ifndef ASCENT_SUPERVISED_RELAY_H
#define ASCENT_SUPERVISED_RELAY_H

#include "managed.h"
#include "observer.h"

struct ac_relay {
  struct ac_observer parent, child;
  uint64_t instance;
  int ended;
};

/* Bind once per launch before making the owner eligible to issue requests.
 * Both private descriptors are borrowed. The manager must keep exclusive
 * use of the pair and its unreaped child until the relay has stopped. */
int ac_relay_start(struct ac_relay *r, int parent_fd,
                   const struct ac_managed_launch *launch);

/* Do at most one bounded operation. Returns one while healthy, zero on a
 * terminal fault or withdrawal. No waiting for a response. On failure,
 * stop or replacement, the caller must close the parent connection first
 * and release the child before the supervisor reaps it. Never reuse the
 * parent connection. No information here can confirm pilot authority. */
int ac_relay_step(struct ac_relay *r);
#endif
