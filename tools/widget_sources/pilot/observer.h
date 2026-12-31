
/* Linux simulation only. One supervised child reports measured horizontal
 * intervals. No endpoint accepts packet bytes, channel settings or commands.
 * The owner still has to approve the executable and its own input source. */
#ifndef ASCENT_PILOT_OBSERVER_H
#define ASCENT_PILOT_OBSERVER_H

#include <stdint.h>
#include <sys/types.h>

enum ac_io { AC_FAULT = -1, AC_EMPTY, AC_READY, AC_RESET, AC_DISCARDED };

struct ac_ticket {
  uint64_t instance, request, worker, opened;
  uint32_t stream;
};

enum ac_visibility { AC_SEARCHING = 1, AC_MEASURED, AC_ENDED };
struct ac_interval {
  struct ac_ticket ticket;
  uint64_t frame, stamp, target;
  uint16_t left, right;
  uint8_t kind;
};

/* Process-local. The caller owns both descriptors, all process management
 * and reaping. Close the other end in each process. Do not reap the child
 * or accept a new identity until the input session has been closed. */
struct ac_observer {
  int fd, owner;
  pid_t local, peer;
  uid_t uid;
  gid_t gid;
  ino_t inode;
  struct ac_ticket active, retiring;
  uint64_t retired;
  int discarded, ended;
};

/* Pair before fork. Each process binds its own end once. A worker launched
 * with exec must explicitly inherit only its end of this private pair. */
int ac_observer_pair(int ends[2]);
int ac_observer_owner(struct ac_observer *o, int fd, pid_t child);
int ac_observer_child(struct ac_observer *o, int fd);

/* No waiting or retries. AC_EMPTY means a healthy, idle channel. AC_READY
 * means one or more pending records. AC_FAULT is terminal. Never modify
 * an input with an unread record. Multiple pending reports are terminal. */
enum ac_io ac_observer_poll(struct ac_observer *o);

/* Owner only. A zero ticket clears the previous request. Each report must
 * refer to the most recently issued, nonzero ticket. */
enum ac_io ac_observer_issue(struct ac_observer *o, const struct ac_ticket *t);
enum ac_io ac_observer_take(struct ac_observer *o, struct ac_interval *out);

/* Optional ordered cancellation. Cancel the owner session FIRST.
 * On AC_RESET the child must clear all history, then acknowledge once.
 * The owner calls drain at most once per tick until AC_READY. Discard
 * at most one crossing picture and one matching final end marker, in
 * that order. Neither can authorize a change or extend a deadline.
 * Any fault or missed deadline requires closing the connection. */
enum ac_io ac_observer_revoke(struct ac_observer *o);
enum ac_io ac_observer_ack(struct ac_observer *o);
enum ac_io ac_observer_drain(struct ac_observer *o);

/* Child only. Clear local history on every new ticket, including zero. */
enum ac_io ac_observer_next(struct ac_observer *o, struct ac_ticket *out);
enum ac_io ac_observer_publish(struct ac_observer *o,
                               const struct ac_interval *report);

#endif
