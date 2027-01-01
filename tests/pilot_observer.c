
#define _GNU_SOURCE
#include "observer.h"
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>

#define VERIFY(x)                                                              \
  do {                                                                         \
    if (!(x)) {                                                                \
      fprintf(stderr, "%s:%d %s\n", __func__, __LINE__, #x);                   \
      _exit(1);                                                                \
    }                                                                          \
  } while (0)

static const struct ac_ticket start = {
    .instance = 17, .request = 18, .worker = 19, .opened = 20, .stream = 21};
static const struct ac_ticket clear = {0};

static uint8_t raw[72] = {
    'A',       'V',       'R',       '1',       [4] = 17,
    [12] = 18, [20] = 19, [28] = 20, [36] = 21, [40] = 22,
    [48] = 23, [56] = 24, [64] = 25, [66] = 26, [68] = AC_MEASURED,
};

static void barrier(int fd) {
  uint8_t b;
  VERIFY(read(fd, &b, 1) == 1 && b == 1);
}

static void complete(int fd) { VERIFY(write(fd, "\1", 1) == 1); }

static struct ac_interval measured(void) {
  return (struct ac_interval){.ticket = start,
                              .frame = 22,
                              .stamp = 23,
                              .target = 24,
                              .left = 25,
                              .right = 26,
                              .kind = AC_MEASURED};
}

static void descriptors(int fd, size_t count) {
  int items[16];
  for (size_t i = 0; i < count; i++)
    items[i] = fd;
  union {
    struct cmsghdr align;
    unsigned char bytes[CMSG_SPACE(sizeof items)];
  } extra = {0};
  struct iovec iov = {.iov_base = raw, .iov_len = sizeof raw};
  struct msghdr m = {.msg_iov = &iov,
                     .msg_iovlen = 1,
                     .msg_control = extra.bytes,
                     .msg_controllen = CMSG_SPACE(sizeof(int) * count)};
  struct cmsghdr *c = CMSG_FIRSTHDR(&m);
  VERIFY(c);
  c->cmsg_type = SCM_RIGHTS;
  c->cmsg_level = SOL_SOCKET;
  c->cmsg_len = CMSG_LEN(sizeof(int) * count);
  memcpy(CMSG_DATA(c), items, count * sizeof(int));
  VERIFY(sendmsg(fd, &m, MSG_NOSIGNAL) == sizeof raw);
}

static int free_slot(int fd) {
  int next = dup(fd);
  VERIFY(next >= 0);
  close(next);
  return next;
}

enum action {
  EXCHANGE,
  EXIT,
  STOP,
  KILL,
  CLOSE,
  STALE,
  OTHER,
  EXTRA,
  SHORT_RECORD,
  LONG_RECORD,
  WRONG_CREDENTIAL,
  OPEN_FILE,
  TRUNCATED_FILES,
  BAD_ISSUE,
  BAD_CHILD,
  FULL,
  REUSE,
  BAD_TAG,
  BAD_INSTANCE,
  BAD_REQUEST,
  BAD_WORKER,
  BAD_START,
  BAD_SOURCE,
  NO_FRAME,
  EARLY,
  NO_TARGET,
  REVERSED,
  WRONG_STATE,
  ENDED_WITH_DATA,
  WAIT_WITH_DATA,
  RESERVED,
  LAST
};

static void child(int fd, int gate, int done, enum action action) {
  struct ac_observer c;
  VERIFY(ac_observer_child(&c, fd));
  complete(done);
  barrier(gate);
  struct ac_ticket t;
  if (action == BAD_ISSUE) {
    VERIFY(ac_observer_next(&c, &t) == AC_FAULT);
    VERIFY(ac_observer_poll(&c) == AC_FAULT);
    complete(done);
    barrier(gate);
    _exit(0);
  }
  if (action == FULL)
    _exit(0);
  VERIFY(ac_observer_next(&c, &t) == AC_READY);
  VERIFY(t.instance == 17 && t.request == 18 && t.worker == 19 &&
         t.opened == 20 && t.stream == 21);
  struct ac_interval r = measured();
  switch (action) {
  case EXCHANGE:
    r = (struct ac_interval){
        .ticket = start, .frame = 21, .stamp = 22, .kind = AC_SEARCHING};
    VERIFY(ac_observer_publish(&c, &r) == AC_READY);
    complete(done);
    barrier(gate);
    r = measured();
    VERIFY(ac_observer_publish(&c, &r) == AC_READY);
    complete(done);
    barrier(gate);
    r = (struct ac_interval){.ticket = start, .kind = AC_ENDED};
    VERIFY(ac_observer_publish(&c, &r) == AC_READY);
    complete(done);
    barrier(gate);
    VERIFY(ac_observer_next(&c, &t) == AC_READY && !t.request &&
           !c.active.request);
    VERIFY(ac_observer_next(&c, &t) == AC_EMPTY);
    VERIFY(ac_observer_publish(&c, &r) == AC_FAULT);
    break;
  case BAD_CHILD:
    r.frame = 0;
    VERIFY(ac_observer_publish(&c, &r) == AC_FAULT);
    VERIFY(ac_observer_poll(&c) == AC_FAULT);
    break;
  case EXIT:
  case STOP:
  case KILL:
  case STALE:
    VERIFY(ac_observer_publish(&c, &r) == AC_READY);
    if (action == EXIT)
      _exit(0);
    break;
  case CLOSE:
    close(fd);
    break;
  case EXTRA:
    VERIFY(ac_observer_publish(&c, &r) == AC_READY);
    VERIFY(ac_observer_publish(&c, &r) == AC_READY);
    break;
  case OTHER:
    VERIFY(send(fd, raw, sizeof raw, 0) == sizeof raw);
    break;
  case WRONG_CREDENTIAL: {
    pid_t other = fork();
    VERIFY(other >= 0);
    if (!other) {
      VERIFY(send(fd, raw, sizeof raw, 0) == sizeof raw);
      _exit(0);
    }
    int status;
    VERIFY(waitpid(other, &status, 0) == other && WIFEXITED(status) &&
           WEXITSTATUS(status) == 0);
    break;
  }
  case OPEN_FILE:
    descriptors(fd, 1);
    break;
  case TRUNCATED_FILES:
    descriptors(fd, 16);
    break;
  case REUSE:
    break;
  case SHORT_RECORD:
    VERIFY(send(fd, raw, 71, 0) == 71);
    break;
  case LONG_RECORD: {
    uint8_t long_record[73] = {0};
    memcpy(long_record, raw, 72);
    VERIFY(send(fd, long_record, 73, 0) == 73);
    break;
  }
  default: {
    switch (action) {
    case BAD_TAG:
      raw[0]++;
      break;
    case BAD_INSTANCE:
      raw[4]++;
      break;
    case BAD_REQUEST:
      raw[12]++;
      break;
    case BAD_WORKER:
      raw[20]++;
      break;
    case BAD_START:
      raw[28]++;
      break;
    case BAD_SOURCE:
      raw[36]++;
      break;
    case NO_FRAME:
      raw[40] = 0;
      break;
    case EARLY:
      raw[48] = 19;
      break;
    case NO_TARGET:
      raw[56] = 0;
      break;
    case REVERSED:
      raw[64] = 27;
      break;
    case WRONG_STATE:
      raw[68] = 7;
      break;
    case ENDED_WITH_DATA:
      raw[68] = AC_ENDED;
      break;
    case WAIT_WITH_DATA:
      raw[68] = AC_SEARCHING;
      break;
    case RESERVED:
      raw[71] = 1;
      break;
    default:
      _exit(2);
    }
    VERIFY(send(fd, raw, sizeof raw, 0) == sizeof raw);
    break;
  }
  }
  complete(done);
  barrier(gate);
  _exit(0);
}

static void test(enum action a) {
  int ends[2], gate[2], done[2];
  VERIFY(ac_observer_pair(ends));
  VERIFY((fcntl(ends[0], F_GETFL) & O_NONBLOCK) &&
         (fcntl(ends[1], F_GETFD) & FD_CLOEXEC));
  VERIFY(pipe(gate) == 0 && pipe(done) == 0);
  pid_t pid = fork();
  VERIFY(pid >= 0);
  if (!pid) {
    close(ends[0]);
    close(gate[1]);
    close(done[0]);
    child(ends[1], gate[0], done[1], a);
  }
  close(gate[0]);
  close(done[1]);
  /* Keep a duplicate only to prove death detection independent of EOF. */
  int hold = (a == EXIT || a == KILL) ? dup(ends[1]) : -1;
  close(ends[1]);
  int fd = ends[0], send_gate = gate[1], ack = done[0];
  barrier(ack);
  struct ac_observer owner;
  VERIFY(ac_observer_owner(&owner, fd, pid));
  VERIFY(ac_observer_poll(&owner) == AC_EMPTY);
  struct ac_interval r = measured();
  VERIFY(ac_observer_take(&owner, &r) == AC_EMPTY && !r.frame);
  if (a == BAD_ISSUE)
    VERIFY(send(fd, raw, 40, 0) == 40);
  else
    VERIFY(ac_observer_issue(&owner, &start) == AC_READY);
  if (a == FULL) {
    int small = 1024;
    VERIFY(setsockopt(fd, SOL_SOCKET, SO_SNDBUF, &small, sizeof small) == 0);
    int j = 0;
    while (j < 1024 &&
           ac_observer_issue(&owner, (j & 1) ? &start : &clear) == AC_READY)
      j++;
    VERIFY(j < 1024 && ac_observer_poll(&owner) == AC_FAULT);
  }
  complete(send_gate);
  if (a != EXIT && a != FULL)
    barrier(ack);
  if (a == STOP || a == KILL || a == EXIT) {
    if (a != EXIT)
      VERIFY(kill(pid, a == STOP ? SIGSTOP : SIGKILL) == 0);
    siginfo_t info = {0};
    VERIFY(waitid(P_PID, (id_t)pid, &info,
                  WNOWAIT | (a == STOP ? WSTOPPED : WEXITED)) == 0);
    VERIFY(info.si_pid == pid);
    VERIFY(ac_observer_take(&owner, &r) == AC_FAULT && !r.frame);
    if (a == STOP)
      VERIFY(kill(pid, SIGCONT) == 0);
  } else if (a == EXCHANGE) {
    VERIFY(ac_observer_take(&owner, &r) == AC_READY && r.kind == AC_SEARCHING &&
           !r.target);
    complete(send_gate);
    barrier(ack);
    VERIFY(ac_observer_take(&owner, &r) == AC_READY && r.kind == AC_MEASURED &&
           r.left == 25 && r.right == 26 && r.frame == 22 && r.stamp == 23 &&
           r.target == 24);
    complete(send_gate);
    barrier(ack);
    VERIFY(ac_observer_take(&owner, &r) == AC_READY && r.kind == AC_ENDED);
    VERIFY(ac_observer_issue(&owner, &clear) == AC_READY);
    complete(send_gate);
    barrier(ack);
    VERIFY(ac_observer_poll(&owner) == AC_EMPTY && !owner.active.request);
  } else if (a == OTHER || a == EXTRA) {
    VERIFY(ac_observer_take(&owner, &r) == AC_READY && r.kind == AC_MEASURED);
    VERIFY(ac_observer_poll(&owner) == (a == OTHER ? AC_EMPTY : AC_READY));
  } else if (a != FULL && a != BAD_ISSUE && a != BAD_CHILD) {
    if (a == STALE)
      VERIFY(ac_observer_issue(&owner, &clear) == AC_READY);
    if (a == REUSE) {
      int new_ends[2];
      VERIFY(ac_observer_pair(new_ends));
      VERIFY(dup2(new_ends[0], fd) == fd);
      close(new_ends[0]);
      close(new_ends[1]);
    }
    int before = free_slot(fd);
    VERIFY(ac_observer_take(&owner, &r) == AC_FAULT && !r.frame);
    VERIFY(ac_observer_poll(&owner) == AC_FAULT && !owner.active.request);
    VERIFY(free_slot(fd) == before);
  }
  if (a != EXIT && a != KILL && a != FULL)
    complete(send_gate);
  int status;
  VERIFY(waitpid(pid, &status, 0) == pid);
  if (a == KILL)
    VERIFY(WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL);
  else
    VERIFY(WIFEXITED(status) && WEXITSTATUS(status) == 0);
  VERIFY(ac_observer_poll(&owner) == AC_FAULT);
  if (hold >= 0)
    close(hold);
  close(ack);
  close(send_gate);
  close(fd);
}

int main(void) {
  alarm(60);
  struct ac_observer observer = {0};
  VERIFY(!ac_observer_owner(&observer, STDIN_FILENO, getpid()));
  VERIFY(ac_observer_poll(NULL) == AC_FAULT);
  for (int n = 0; n < LAST; n++)
    test((enum action)n);
  printf("%d observation cases passed\n", LAST);
  return 0;
}
