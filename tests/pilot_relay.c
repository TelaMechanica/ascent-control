/* The test-only control sockets schedule three real processes. No test
 * command, pilot packet or percentage travels over the observer pairs. */
#define _GNU_SOURCE
#include "relay.h"
#include <signal.h>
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

static int call(int fd, int command) {
  int result;
  CHECK(write(fd, &command, sizeof command) == sizeof command);
  CHECK(read(fd, &result, sizeof result) == sizeof result);
  return result;
}

static void reply(int fd, int result) {
  CHECK(write(fd, &result, sizeof result) == sizeof result);
}

static void wait_for(pid_t pid, unsigned mask) {
  siginfo_t change = {0};
  CHECK(!waitid(P_PID, (id_t)pid, &change, (int)mask | WNOWAIT));
  CHECK(change.si_pid == pid);
}

static void worker(int fd, int cmd) {
  struct ac_observer a;
  struct ac_ticket t;
  CHECK(ac_observer_child(&a, fd));
  int op;
  reply(cmd, 1);
  while (read(cmd, &op, sizeof op) == sizeof op) {
    struct ac_interval r = {.ticket = a.active};
    switch (op) {
    case 'r':
      reply(cmd, ac_observer_next(&a, &t));
      break;
    case 'm':
    case 'e':
    case 's':
      r.kind = op == 'e' ? AC_ENDED : op == 'm' ? AC_MEASURED : AC_SEARCHING;
      if (op != 'e') {
        r.frame = 1;
        r.stamp = 302;
        if (op == 'm') {
          r.target = 300;
          r.left = 4;
          r.right = 22;
        }
      }
      reply(cmd, ac_observer_publish(&a, &r));
      break;
    case 'a':
      reply(cmd, ac_observer_ack(&a));
      break;
    case 'b':
      CHECK(send(fd, "bad", 3, MSG_NOSIGNAL) == 3);
      reply(cmd, 1);
      break;
    default:
      CHECK(0);
    }
  }
  _exit(0);
}

enum scenario {
  GOOD,
  CROSS,
  STALE,
  OTHER_WORKER,
  TWO_REPORTS,
  BAD_CHILD,
  BAD_PARENT,
  STOP_CHILD,
  KILL_CHILD,
  STOP_MANAGER,
  PREMATURE,
  ZERO,
  AFTER_END,
  DUPLICATE,
  MISSING_INSTANCE,
  BAD_CHANNEL,
  SEARCH,
  BAD_RESET,
  TWO_CROSS,
  STOP_BUFFERED,
  OWNER_CLOSED,
  CASES
};

static void manager(int fd, int cmd, enum scenario s) {
  int down[2], pair[2];
  CHECK(ac_observer_pair(down));
  CHECK(!socketpair(AF_UNIX, SOCK_SEQPACKET, 0, pair));
  pid_t pid = fork();
  CHECK(pid >= 0);
  if (!pid) {
    close(down[0]);
    close(fd);
    close(cmd);
    close(pair[0]);
    worker(down[1], pair[1]);
  }
  close(down[1]);
  close(pair[1]);
  int op;
  CHECK(read(pair[0], &op, sizeof op) == sizeof op && op == 1);
  struct ac_lab_launch a = {.generation = 3,
                            .instance = 55,
                            .revision = 4,
                            .channel = 7,
                            .fd = down[0],
                            .pid = pid};
  if (s == MISSING_INSTANCE)
    a.instance = 0;
  if (s == BAD_CHANNEL)
    a.channel = 4;
  struct ac_relay r;
  int running = ac_relay_start(&r, fd, &a);
  reply(cmd, running ? pid : 0);
  while (read(cmd, &op, sizeof op) == sizeof op) {
    switch (op) {
    case 'p':
      running = ac_relay_step(&r);
      if (!running) {
        CHECK(!ac_relay_step(&r));
        close(fd);
        fd = -1;
      }
      reply(cmd, running);
      break;
    case 'k':
    case 'f':
      CHECK(!kill(pid, op == 'k' ? SIGKILL : SIGSTOP));
      wait_for(pid, op == 'k' ? WEXITED : WSTOPPED);
      reply(cmd, 1);
      break;
    default:
      reply(cmd, call(pair[0], op));
      break;
    }
  }
  close(pair[0]);
  if (fd >= 0)
    close(fd);
  close(down[0]);
  CHECK(!kill(pid, SIGKILL));
  CHECK(waitpid(pid, NULL, 0) == pid);
  _exit(0);
}

static void run(enum scenario s) {
  int fd[2], control[2];
  CHECK(ac_observer_pair(fd));
  CHECK(!socketpair(AF_UNIX, SOCK_SEQPACKET, 0, control));
  pid_t child = fork();
  CHECK(child >= 0);
  if (!child) {
    close(fd[0]);
    close(control[0]);
    manager(fd[1], control[1], s);
  }
  int cmd = control[0];
  close(fd[1]);
  close(control[1]);
  struct ac_observer a;
  int pid;
  CHECK(ac_observer_owner(&a, fd[0], child));
  CHECK(read(cmd, &pid, sizeof pid) == sizeof pid);
  if (s == MISSING_INSTANCE || s == BAD_CHANNEL) {
    CHECK(!pid);
    goto done;
  }
  CHECK(pid > 1 && call(cmd, 'p') == 1);
  if (s == OWNER_CLOSED) {
    close(fd[0]);
    fd[0] = -1;
    CHECK(!call(cmd, 'p'));
    goto done;
  }
  struct ac_ticket t = {55, 1, (uint64_t)pid, 298, 8};
  if (s == STALE)
    t.instance++;
  if (s == OTHER_WORKER)
    t.worker++;
  if (s == BAD_PARENT)
    CHECK(send(fd[0], "?", 1, MSG_NOSIGNAL) == 1);
  else
    CHECK(ac_observer_issue(&a, &t) == AC_READY);
  if (s == STALE || s == OTHER_WORKER || s == BAD_PARENT)
    goto fail;
  CHECK(call(cmd, 'p') && call(cmd, 'r') == AC_READY);
  if (s == STOP_CHILD || s == KILL_CHILD) {
    CHECK(call(cmd, s == STOP_CHILD ? 'f' : 'k'));
    goto fail;
  }
  if (s == BAD_CHILD) {
    CHECK(call(cmd, 'b'));
    goto fail;
  }
  if (s == STOP_MANAGER) {
    CHECK(!kill(child, SIGSTOP));
    wait_for(child, WSTOPPED);
    CHECK(ac_observer_poll(&a) == AC_FAULT);
    CHECK(!kill(child, SIGCONT));
    goto done;
  }
  if (s == ZERO) {
    CHECK(ac_observer_issue(&a, &(struct ac_ticket){0}) == AC_READY);
    goto fail;
  }
  CHECK(call(cmd, s == AFTER_END ? 'e' : s == SEARCH ? 's' : 'm') == AC_READY);
  if (s == TWO_REPORTS || s == TWO_CROSS)
    CHECK(call(cmd, 'm') == AC_READY);
  if (s == STOP_BUFFERED) {
    CHECK(call(cmd, 'f'));
    goto fail;
  }
  if (s == TWO_REPORTS)
    goto fail;
  struct ac_interval x;
  if (s != CROSS && s != TWO_CROSS) {
    CHECK(call(cmd, 'p') && ac_observer_take(&a, &x) == AC_READY);
    CHECK(x.ticket.worker == t.worker && x.ticket.instance == t.instance);
    if (s == AFTER_END) {
      CHECK(x.kind == AC_ENDED);
      CHECK(call(cmd, 'm') == AC_READY);
      goto fail;
    }
    if (s == SEARCH)
      CHECK(x.kind == AC_SEARCHING && !x.left && !x.target);
    else
      CHECK(x.kind == AC_MEASURED && x.stamp == 302 && x.frame == 1 &&
            x.target == 300 && x.left == 4 && x.right == 22);
  }
  CHECK(ac_observer_revoke(&a) == AC_READY);
  CHECK(call(cmd, 'p') && call(cmd, 'r') == AC_RESET);
  CHECK(ac_observer_drain(&a) == AC_EMPTY);
  if (s == PREMATURE) {
    CHECK(send(fd[0], "?", 1, MSG_NOSIGNAL) == 1);
    goto fail;
  }
  if (s == BAD_RESET) {
    CHECK(call(cmd, 'b'));
    goto fail;
  }
  CHECK(call(cmd, 'a') == AC_READY);
  if (s == CROSS || s == TWO_CROSS) {
    CHECK(call(cmd, 'p') && ac_observer_drain(&a) == AC_EMPTY);
    if (s == TWO_CROSS)
      goto fail;
  }
  CHECK(call(cmd, 'p') && ac_observer_drain(&a) == AC_READY);
  if (s == DUPLICATE) {
    CHECK(ac_observer_issue(&a, &t) == AC_FAULT);
    goto done;
  }
  ++t.request;
  CHECK(ac_observer_issue(&a, &t) == AC_READY);
  CHECK(call(cmd, 'p') && call(cmd, 'r') == AC_READY);
  CHECK(call(cmd, 'm') == AC_READY && call(cmd, 'p'));
  CHECK(ac_observer_take(&a, &x) == AC_READY && x.ticket.request == 2);
  goto done;
fail:
  CHECK(!call(cmd, 'p'));
  CHECK(ac_observer_poll(&a) == AC_FAULT);
done:
  close(cmd);
  if (fd[0] >= 0)
    close(fd[0]);
  int status;
  CHECK(waitpid(child, &status, 0) == child && WIFEXITED(status) &&
        WEXITSTATUS(status) == 0);
}

int main(void) {
  CHECK(!ac_relay_step(NULL));
  for (int i = 0; i < CASES; ++i)
    run((enum scenario)i);
  printf("%d relay cases passed\n", CASES);
  return 0;
}
