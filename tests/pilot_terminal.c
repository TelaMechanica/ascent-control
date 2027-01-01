/* Drive the actual supervisor at a fixed instant on either side of reset.
 * There is no input transport, wall clock or public socket. */
#define _GNU_SOURCE
#include "host.h"
#include <stdio.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>

#define CHECK(x)                                                               \
  do {                                                                         \
    if (!(x)) {                                                                \
      fprintf(stderr, "%d: %s\n", __LINE__, #x);                               \
      _exit(1);                                                                \
    }                                                                          \
  } while (0)

enum pattern {
  SEARCH_END,
  IMAGE_END,
  IMAGE,
  END,
  TWO_IMAGES,
  TWO_ENDS,
  REVERSED,
  TRAILING,
  INVALID_END,
  PATTERNS
};

static void release(int fd) { CHECK(write(fd, "x", 1) == 1); }
static void await(int fd) {
  char c;
  CHECK(read(fd, &c, 1) == 1 && c == 'x');
}

static void sender(int fd, int read_end, int write_end, enum pattern test) {
  struct ac_observer child;
  struct ac_ticket t;
  CHECK(ac_observer_child(&child, fd));
  await(read_end);
  CHECK(ac_observer_next(&child, &t) == AC_READY && t.request == 5);
  struct ac_interval picture = {.kind = AC_MEASURED,
                                .frame = 2,
                                .stamp = 103,
                                .target = 6,
                                .left = 15,
                                .right = 100,
                                .ticket = t};
  if (test == SEARCH_END)
    picture = (struct ac_interval){
        .kind = AC_SEARCHING, .frame = 2, .stamp = 103, .ticket = t};
  struct ac_interval end = {.kind = AC_ENDED, .ticket = t};
  int first_end = test == END || test == TWO_ENDS || test == REVERSED;
  CHECK(ac_observer_publish(&child, first_end ? &end : &picture) == AC_READY);
  if (test == INVALID_END) {
    CHECK(send(fd, "?", 1, 0) == 1);
  } else if (test != IMAGE && test != END) {
    CHECK(ac_observer_publish(&child, test == TWO_IMAGES || test == REVERSED
                                          ? &picture
                                          : &end) == AC_READY);
  }
  if (test == TRAILING)
    CHECK(ac_observer_publish(&child, &end) == AC_READY);
  release(write_end);
  await(read_end);
  if (test <= END) {
    CHECK(ac_observer_next(&child, &t) == AC_RESET && !t.request);
    CHECK(ac_observer_ack(&child) == AC_READY);
    release(write_end);
    await(read_end);
    CHECK(ac_observer_next(&child, &t) == AC_READY && t.request == 8);
    release(write_end);
    await(read_end);
  }
  _exit(0);
}

static void run(enum pattern test) {
  int pair[2], go[2], done[2];
  CHECK(!pipe(go) && !pipe(done) && ac_observer_pair(pair));
  pid_t pid = fork();
  CHECK(pid >= 0);
  if (!pid) {
    close(go[1]);
    close(done[0]);
    close(pair[0]);
    sender(pair[1], go[0], done[1], test);
  }
  close(go[0]);
  close(done[1]);
  close(pair[1]);
  struct ac_host host = {0};
  struct ac_exchange shared = {0};
  struct ac_managed_launch launch = {.generation = 1,
                                     .instance = 12,
                                     .revision = 2,
                                     .channel = 11,
                                     .fd = pair[0],
                                     .pid = pid,
                                     .nonce = 27,
                                     .axes = 3,
                                     .weight = 53};
  CHECK(ac_host_start(&host, &shared, &launch, 100));
  struct ac_ticket t = {.instance = 12,
                        .request = 5,
                        .worker = (uint64_t)pid,
                        .opened = 101,
                        .stream = 11};
  CHECK(ac_exchange_select(&shared, &t) && ac_host_step(&host, 102));
  release(go[1]);
  await(done[0]);
  int active = ac_host_step(&host, 104);
  if (test <= END) {
    CHECK(active && host.shared == &shared);
    struct ac_window w;
    CHECK(ac_exchange_load(&shared, &w) && w.count == 1);
    const struct ac_interval *v = ac_exchange_at(&w, 1);
    CHECK(v && v->ticket.request == 5 && w.received[0] == 104);
    if (test == IMAGE)
      CHECK(!host.ended && v->kind == AC_MEASURED && v->frame == 2);
    else
      CHECK(host.ended && v->kind == AC_ENDED && !v->frame && !v->stamp &&
            !v->left && !v->right && !v->target);
    CHECK(ac_exchange_select(&shared, NULL) && ac_host_step(&host, 105));
    CHECK(host.resetting == 105);
    release(go[1]);
    await(done[0]);
    CHECK(ac_host_step(&host, 106) && !host.resetting && !host.ended);
    t.request = 8;
    t.opened = 107;
    CHECK(ac_exchange_select(&shared, &t) && ac_host_step(&host, 108));
    release(go[1]);
    await(done[0]);
    CHECK(ac_exchange_load(&shared, &w) && w.count == 1);
    ac_host_stop(&host);
  } else
    CHECK(!active);
  CHECK(!host.shared && !shared.instance && !shared.count && !shared.pulse);
  release(go[1]);
  int status;
  CHECK(waitpid(pid, &status, 0) == pid && WIFEXITED(status) &&
        WEXITSTATUS(status) == 0);
  close(pair[0]);
  close(go[1]);
  close(done[0]);
}
int main(void) {
  for (int k = 0; k < PATTERNS; k++)
    run((enum pattern)k);
  printf("%d terminal orderings passed\n", PATTERNS);
  return 0;
}
