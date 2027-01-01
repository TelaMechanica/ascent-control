/* Fault injection on owned test socket pairs. The two pipes schedule
 * opposite orderings deterministically. Neither participant ever sleeps. */
#define _GNU_SOURCE
#include "observer.h"
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>

#define CHECK(x)                                                               \
  do {                                                                         \
    if (!(x)) {                                                                \
      fprintf(stderr, "%s at %d\n", #x, __LINE__);                             \
      _exit(1);                                                                \
    }                                                                          \
  } while (0)

enum scenario {
  CLEAN,
  CROSSING,
  END,
  TWO,
  IMAGE_END,
  SEARCH_END,
  TWICE_END,
  AFTER_END,
  THIRD_END,
  BAD_END,
  SEEN_END,
  BAD_ID,
  RESERVED,
  SHORT,
  TRAILING,
  REUSE,
  EARLY_ISSUE,
  EARLY_TAKE,
  DOUBLE_REVOKE,
  CHILD_REPEAT,
  CHILD_REPORT,
  CHILD_NEXT,
  MISSING,
  CORRUPT,
  WRONG_RESET,
  NO_REVOKE,
  CASES
};
static const struct ac_ticket first = {7, 8, 9, 10, 11};
static const struct ac_ticket second = {7, 9, 9, 12, 11};

static void barrier(int fd) {
  uint8_t c;
  CHECK(read(fd, &c, 1) == 1 && c == 1);
}
static void advance(int fd) { CHECK(write(fd, "\1", 1) == 1); }

static int ending(enum scenario s) {
  return s == IMAGE_END || s == SEARCH_END || s == THIRD_END;
}

static void child(int fd, int read_end, int write_end, enum scenario s) {
  struct ac_observer peer;
  struct ac_ticket t;
  CHECK(ac_observer_child(&peer, fd));
  barrier(read_end);
  CHECK(ac_observer_next(&peer, &t) == AC_READY && t.request == first.request);
  struct ac_interval r = {.ticket = t,
                          .frame = 1,
                          .stamp = 21,
                          .target = 17,
                          .left = 101,
                          .right = 201,
                          .kind = AC_MEASURED};
  struct ac_interval end = {.ticket = t, .kind = AC_ENDED};
  if (s == SEARCH_END)
    r = (struct ac_interval){
        .ticket = t, .frame = 1, .stamp = 21, .kind = AC_SEARCHING};
  if (s == END || s == TWICE_END || s == AFTER_END || s == SEEN_END)
    CHECK(ac_observer_publish(&peer, &end) == AC_READY);
  if (s == CROSSING || s == TWO || s == AFTER_END || s == BAD_END || ending(s))
    CHECK(ac_observer_publish(&peer, &r) == AC_READY);
  if (s == TWO)
    CHECK(ac_observer_publish(&peer, &r) == AC_READY);
  if (s == SEEN_END) {
    advance(write_end);
    barrier(read_end);
  }
  if (s == TWICE_END || s == SEEN_END || ending(s))
    CHECK(ac_observer_publish(&peer, &end) == AC_READY);
  if (s == THIRD_END)
    CHECK(ac_observer_publish(&peer, &end) == AC_READY);
  if (s == BAD_END) {
    uint8_t wrong[72] = {'A',      'V',      'R',       '1',       [4] = 7,
                         [12] = 9, [20] = 9, [28] = 10, [36] = 11, [68] = AC_ENDED};
    CHECK(send(fd, wrong, sizeof wrong, 0) == sizeof wrong);
  }
  if (s == CORRUPT) {
    uint8_t malformed[72] = {
        'A',      'V',      'R',       '1',       [4] = 7,
        [12] = 8, [20] = 9, [28] = 10, [36] = 11, [68] = AC_ENDED,
        [69] = 1};
    CHECK(send(fd, malformed, 72, 0) == 72);
  }
  if (s == NO_REVOKE) {
    CHECK(ac_observer_ack(&peer) == AC_FAULT);
  } else if (s == WRONG_RESET) {
    CHECK(ac_observer_next(&peer, &t) == AC_FAULT);
  } else {
    CHECK(ac_observer_next(&peer, &t) == AC_RESET && !t.request &&
          !peer.active.request && peer.retiring.request == first.request);
    if (s == CHILD_REPORT) {
      CHECK(ac_observer_publish(&peer, &r) == AC_FAULT);
    } else if (s == CHILD_NEXT) {
      CHECK(ac_observer_next(&peer, &t) == AC_FAULT);
    } else if (s == BAD_ID || s == RESERVED || s == SHORT) {
      uint8_t ack[72] = {'A',      'V',      'A',       '2',      [4] = 7,
                         [12] = 8, [20] = 9, [28] = 10, [36] = 11};
      if (s == BAD_ID)
        ++ack[12];
      if (s == RESERVED)
        ack[71] = 1;
      int size = s == SHORT ? 71 : 72;
      CHECK(send(fd, ack, (size_t)size, 0) == size);
    } else if (s != MISSING) {
      CHECK(ac_observer_ack(&peer) == AC_READY);
      CHECK(!peer.retiring.request && peer.retired == first.request);
      if (s == CHILD_REPEAT)
        CHECK(ac_observer_ack(&peer) == AC_FAULT);
      if (s == TRAILING)
        CHECK(send(fd, "?", 1, 0) == 1);
    }
  }
  advance(write_end);
  barrier(read_end);
  if (s == CLEAN || s == END || s == CROSSING || s == IMAGE_END ||
      s == SEARCH_END) {
    CHECK(ac_observer_next(&peer, &t) == AC_READY &&
          t.request == second.request);
    r = (struct ac_interval){
        .ticket = t, .kind = AC_SEARCHING, .frame = 1, .stamp = 13};
    CHECK(ac_observer_publish(&peer, &r) == AC_READY);
    advance(write_end);
    barrier(read_end);
  }
  _exit(0);
}

static void check(enum scenario s) {
  int ends[2], step[2], done[2];
  CHECK(!pipe(step) && !pipe(done) && ac_observer_pair(ends));
  pid_t pid = fork();
  CHECK(pid >= 0);
  if (!pid) {
    close(ends[0]);
    close(step[1]);
    close(done[0]);
    child(ends[1], step[0], done[1], s);
  }
  close(ends[1]);
  close(step[0]);
  close(done[1]);
  struct ac_observer o;
  struct ac_interval r = {.frame = 23};
  CHECK(ac_observer_owner(&o, ends[0], pid));
  CHECK(ac_observer_issue(&o, &first) == AC_READY);
  if (s == SEEN_END) {
    advance(step[1]);
    barrier(done[0]);
    CHECK(ac_observer_take(&o, &r) == AC_READY && r.kind == AC_ENDED);
  }
  if (s == WRONG_RESET) {
    uint8_t wrong[40] = {'A',      'V',      'Q',       '2',      [4] = 7,
                         [12] = 9, [20] = 9, [28] = 10, [36] = 11};
    CHECK(send(ends[0], wrong, sizeof wrong, 0) == sizeof wrong);
  } else if (s != NO_REVOKE) {
    CHECK(ac_observer_revoke(&o) == AC_READY && !o.active.request);
    CHECK(ac_observer_drain(&o) == AC_EMPTY &&
          o.retiring.request == first.request);
  }
  advance(step[1]);
  barrier(done[0]);
  if (s == EARLY_TAKE) {
    CHECK(ac_observer_take(&o, &r) == AC_FAULT && !r.frame);
  } else if (s == EARLY_ISSUE) {
    CHECK(ac_observer_issue(&o, &second) == AC_FAULT);
  } else if (s == DOUBLE_REVOKE) {
    CHECK(ac_observer_revoke(&o) == AC_FAULT);
  } else if (s == MISSING || s == CHILD_REPORT || s == CHILD_NEXT) {
    CHECK(ac_observer_drain(&o) == AC_EMPTY && o.retiring.request);
  } else if (s == NO_REVOKE || s == WRONG_RESET) {
    CHECK(ac_observer_drain(&o) == AC_FAULT);
  } else {
    if (s == CROSSING || s == TWO || s == END || s == TWICE_END ||
        s == BAD_END || s == AFTER_END || ending(s))
      CHECK(ac_observer_drain(&o) == AC_DISCARDED && o.discarded);
    if (ending(s))
      CHECK(ac_observer_drain(&o) == AC_DISCARDED && o.discarded &&
            !o.active.request && o.retiring.request == first.request);
    if (s == CLEAN || s == CROSSING || s == END || s == REUSE ||
        s == CHILD_REPEAT || s == IMAGE_END || s == SEARCH_END) {
      CHECK(ac_observer_drain(&o) == AC_READY && !o.active.request &&
            !o.retiring.request && !o.discarded && o.retired == first.request);
      if (s == REUSE) {
        CHECK(ac_observer_issue(&o, &first) == AC_FAULT);
      } else if (s == CHILD_REPEAT) {
        CHECK(ac_observer_drain(&o) == AC_FAULT);
      } else {
        CHECK(ac_observer_issue(&o, &second) == AC_READY);
        advance(step[1]);
        barrier(done[0]);
        CHECK(ac_observer_take(&o, &r) == AC_READY &&
              r.ticket.request == second.request && r.kind == AC_SEARCHING &&
              !r.target && !r.left && !r.right);
      }
    } else {
      CHECK(ac_observer_drain(&o) == AC_FAULT && !o.retiring.request &&
            ac_observer_poll(&o) == AC_FAULT);
    }
  }
  advance(step[1]);
  int status;
  CHECK(waitpid(pid, &status, 0) == pid && WIFEXITED(status) &&
        WEXITSTATUS(status) == 0);
  close(step[1]);
  close(done[0]);
  close(ends[0]);
}
int main(void) {
  for (int i = 0; i < CASES; ++i)
    check((enum scenario)i);
  printf("%d reset cases passed\n", CASES);
  return 0;
}
