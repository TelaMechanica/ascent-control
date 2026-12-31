
#define _GNU_SOURCE
#include "observer.h"

#include <linux/magic.h>
#include <poll.h>
#include <stddef.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <sys/vfs.h>
#include <sys/wait.h>
#include <unistd.h>

enum { REQUEST_BYTES = 40, REPORT_BYTES = 72 };

static enum ac_io fault(struct ac_observer *o) {
  if (o)
    *o = (struct ac_observer){.fd = -1};
  return AC_FAULT;
}

int ac_observer_pair(int ends[2]) {
  if (!ends)
    return 0;
  ends[0] = ends[1] = -1;
  if (socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_NONBLOCK | SOCK_CLOEXEC, 0,
                 ends))
    return 0;
  const int on = 1;
  for (int n = 0; n < 2; n++) {
    if (setsockopt(ends[n], SOL_SOCKET, SO_PASSCRED, &on, sizeof on)) {
      close(ends[0]);
      close(ends[1]);
      ends[0] = ends[1] = -1;
      return 0;
    }
  }
  return 1;
}

static int live(const struct ac_observer *o) {
  /* An inherited endpoint must still be a local socket in Linux sockfs
   * with the original inode. A descriptor number is not an identity. */
  struct stat st;
  struct statfs volume;
  int family;
  socklen_t size = sizeof family;
  if (o->fd < 0 || o->local != getpid() || o->peer <= 0 || o->uid != getuid() ||
      o->gid != getgid() || o->uid != geteuid() || o->gid != getegid() ||
      fstat(o->fd, &st) || !S_ISSOCK(st.st_mode) || !st.st_ino ||
      o->inode != st.st_ino || fstatfs(o->fd, &volume) ||
      volume.f_type != SOCKFS_MAGIC ||
      getsockopt(o->fd, SOL_SOCKET, SO_DOMAIN, &family, &size) ||
      size != sizeof family || family != AF_UNIX)
    return 0;
  if (!o->owner)
    return o->peer == getppid();
  /* Inspect, never consume, a child state change. A stopped worker is
   * terminal even with buffered data or another open copy of its socket. */
  siginfo_t event = {0};
  return waitid(P_PID, (id_t)o->peer, &event,
                WNOHANG | WNOWAIT | WEXITED | WSTOPPED) == 0 &&
         event.si_pid == 0;
}

enum ac_io ac_observer_poll(struct ac_observer *o) {
  if (!o || !live(o))
    return fault(o);
  struct pollfd p = {.fd = o->fd, .events = POLLIN | POLLRDHUP};
  if (poll(&p, 1, 0) < 0 || (p.revents & ~POLLIN))
    return fault(o);
  return p.revents & POLLIN ? AC_READY : AC_EMPTY;
}

static int attach(struct ac_observer *o, int fd, pid_t peer, int owner) {
  if (!o)
    return 0;
  fault(o);
  struct sockaddr_un addr;
  struct stat st;
  struct ucred creator;
  int type, cred;
  socklen_t n = sizeof addr, size = sizeof type, length = sizeof cred;
  socklen_t bytes = sizeof creator;
  if (fd < 0 || peer <= 0 || peer == getpid() || fstat(fd, &st) ||
      getsockname(fd, (struct sockaddr *)&addr, &n) ||
      n != offsetof(struct sockaddr_un, sun_path) ||
      addr.sun_family != AF_UNIX ||
      getsockopt(fd, SOL_SOCKET, SO_TYPE, &type, &size) ||
      size != sizeof type || type != SOCK_SEQPACKET ||
      getsockopt(fd, SOL_SOCKET, SO_PASSCRED, &cred, &length) ||
      length != sizeof cred || !cred ||
      getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &creator, &bytes) ||
      bytes != sizeof creator || creator.uid != getuid() ||
      creator.gid != getgid() || creator.pid != (owner ? getpid() : peer))
    return 0;
  *o = (struct ac_observer){
      .fd = fd,
      .owner = owner,
      .local = getpid(),
      .peer = peer,
      .uid = getuid(),
      .gid = getgid(),
      .inode = st.st_ino,
  };
  return ac_observer_poll(o) != AC_FAULT;
}

int ac_observer_owner(struct ac_observer *o, int fd, pid_t child) {
  return attach(o, fd, child, 1);
}

int ac_observer_child(struct ac_observer *o, int fd) {
  return attach(o, fd, getppid(), 0);
}

/* Never let the radio owner block on a non-reading worker. */
static enum ac_io put(struct ac_observer *o, const uint8_t *data, size_t size) {
  if (ac_observer_poll(o) == AC_FAULT ||
      send(o->fd, data, size, MSG_DONTWAIT | MSG_NOSIGNAL) != (ssize_t)size)
    return fault(o);
  return AC_READY;
}

/* A single sequenced record with exactly one kernel credential. Close
 * unexpected ancillary descriptors even on rejection or truncation. */
static enum ac_io get(struct ac_observer *o, uint8_t *data, size_t size) {
  enum ac_io ready = ac_observer_poll(o);
  if (ready != AC_READY)
    return ready;
  union {
    struct cmsghdr align;
    uint8_t
        data[CMSG_SPACE(sizeof(struct ucred)) + CMSG_SPACE(sizeof(int) * 4)];
  } control;
  struct iovec v = {.iov_base = data, .iov_len = size};
  struct msghdr m = {.msg_iov = &v,
                     .msg_iovlen = 1,
                     .msg_control = control.data,
                     .msg_controllen = sizeof control.data};
  ssize_t n = recvmsg(o->fd, &m, MSG_DONTWAIT | MSG_CMSG_CLOEXEC);
  if (n < 0)
    return fault(o);
  int valid = n == (ssize_t)size && !(m.msg_flags & (MSG_TRUNC | MSG_CTRUNC));
  unsigned credentials = 0;
  /* Bound each aligned kernel record explicitly. Some Linux libc macros
   * mix signed offsets with unsigned sizes in the next-header helper. */
  if (m.msg_controllen > sizeof control.data)
    return fault(o);
  for (size_t at = 0; at + sizeof(struct cmsghdr) <= m.msg_controllen;) {
    struct cmsghdr *c = (struct cmsghdr *)(void *)(control.data + at);
    if (c->cmsg_len < CMSG_LEN(0) || c->cmsg_len > m.msg_controllen - at)
      return fault(o);
    at += CMSG_SPACE(c->cmsg_len - CMSG_LEN(0));
    if (c->cmsg_level == SOL_SOCKET && c->cmsg_type == SCM_CREDENTIALS &&
        c->cmsg_len == CMSG_LEN(sizeof(struct ucred))) {
      struct ucred sender;
      memcpy(&sender, CMSG_DATA(c), sizeof sender);
      credentials++;
      if (sender.pid != o->peer || sender.uid != o->uid || sender.gid != o->gid)
        valid = 0;
    } else {
      valid = 0;
      if (c->cmsg_level == SOL_SOCKET && c->cmsg_type == SCM_RIGHTS &&
          c->cmsg_len >= CMSG_LEN(0)) {
        size_t count = (c->cmsg_len - CMSG_LEN(0)) / sizeof(int);
        for (size_t i = 0; i < count; i++) {
          int received;
          memcpy(&received, (uint8_t *)CMSG_DATA(c) + i * sizeof received,
                 sizeof received);
          close(received);
        }
      }
    }
  }
  return valid && credentials == 1 && live(o) ? AC_READY : fault(o);
}

/* Canonical little-endian records, independent of native structure padding. */
static void store(uint8_t *p, uint64_t value, unsigned n) {
  for (unsigned j = 0; j < n; j++)
    p[j] = (uint8_t)(value >> (8 * j));
}

static uint64_t load(const uint8_t *p, unsigned n) {
  uint64_t val = 0;
  for (unsigned j = 0; j < n; j++)
    val |= (uint64_t)p[j] << (8 * j);
  return val;
}

static int ticket(const struct ac_ticket *t) {
  if (!t->request)
    return !t->instance && !t->worker && !t->opened && !t->stream;
  return t->instance && t->worker && t->opened && t->stream;
}

static int same(const struct ac_ticket *a, const struct ac_ticket *b) {
  return a->instance == b->instance && a->request == b->request &&
         a->worker == b->worker && a->opened == b->opened &&
         a->stream == b->stream;
}

static void header(uint8_t *p, const char *tag, const struct ac_ticket *t) {
  memcpy(p, tag, 4);
  store(p + 4, t->instance, 8);
  store(p + 12, t->request, 8);
  store(p + 20, t->worker, 8);
  store(p + 28, t->opened, 8);
  store(p + 36, t->stream, 4);
}

static struct ac_ticket decode(const uint8_t *p) {
  return (struct ac_ticket){.instance = load(p + 4, 8),
                            .request = load(p + 12, 8),
                            .worker = load(p + 20, 8),
                            .opened = load(p + 28, 8),
                            .stream = (uint32_t)load(p + 36, 4)};
}

static int interval(const struct ac_ticket *t, const struct ac_interval *r) {
  if (!t->request || !same(t, &r->ticket))
    return 0;
  if (r->kind == AC_ENDED)
    return !r->frame && !r->stamp && !r->target && !r->left && !r->right;
  if (!r->frame || r->stamp < t->opened)
    return 0;
  if (r->kind == AC_SEARCHING)
    return !r->target && !r->left && !r->right;
  return r->kind == AC_MEASURED && r->target && r->left < r->right;
}

enum ac_io ac_observer_issue(struct ac_observer *o, const struct ac_ticket *t) {
  if (!o || !o->owner || !t || !ticket(t) || o->retiring.request ||
      (t->request && (o->active.request || t->request <= o->retired)))
    return fault(o);
  uint8_t data[REQUEST_BYTES];
  header(data, "AVQ1", t);
  if (put(o, data, sizeof data) != AC_READY)
    return AC_FAULT;
  o->active = *t;
  o->ended = 0;
  return AC_READY;
}

enum ac_io ac_observer_next(struct ac_observer *o, struct ac_ticket *out) {
  if (out)
    *out = (struct ac_ticket){0};
  if (!out || !o || o->owner || o->retiring.request)
    return fault(o);
  uint8_t data[REQUEST_BYTES];
  enum ac_io rc = get(o, data, sizeof data);
  if (rc != AC_READY)
    return rc;
  struct ac_ticket t = decode(data);
  if (!memcmp(data, "AVQ2", 4)) {
    if (!t.request || !ticket(&t) || !same(&t, &o->active))
      return fault(o);
    o->retiring = t;
    o->active = (struct ac_ticket){0};
    return AC_RESET;
  }
  if (memcmp(data, "AVQ1", 4) || !ticket(&t) ||
      (t.request && (o->active.request || t.request <= o->retired)))
    return fault(o);
  *out = o->active = t;
  return AC_READY;
}

enum ac_io ac_observer_publish(struct ac_observer *o,
                               const struct ac_interval *r) {
  if (!o || o->owner || !r || !interval(&o->active, r))
    return fault(o);
  uint8_t data[REPORT_BYTES] = {0};
  header(data, "AVR1", &r->ticket);
  store(data + 40, r->frame, 8);
  store(data + 48, r->stamp, 8);
  store(data + 56, r->target, 8);
  store(data + 64, r->left, 2);
  store(data + 66, r->right, 2);
  data[68] = r->kind;
  return put(o, data, sizeof data);
}

static int parse(const uint8_t *data, const struct ac_ticket *ticket,
                 struct ac_interval *out) {
  struct ac_interval r = {
      .ticket = decode(data),
      .frame = load(data + 40, 8),
      .stamp = load(data + 48, 8),
      .target = load(data + 56, 8),
      .left = (uint16_t)load(data + 64, 2),
      .right = (uint16_t)load(data + 66, 2),
      .kind = data[68],
  };
  if (memcmp(data, "AVR1", 4) || data[69] || data[70] || data[71] ||
      !interval(ticket, &r))
    return 0;
  *out = r;
  return 1;
}

enum ac_io ac_observer_take(struct ac_observer *o, struct ac_interval *out) {
  if (out)
    *out = (struct ac_interval){0};
  if (!out || !o || !o->owner || o->retiring.request)
    return fault(o);
  uint8_t data[REPORT_BYTES];
  enum ac_io rc = get(o, data, sizeof data);
  if (rc != AC_READY)
    return rc;
  if (o->ended || !parse(data, &o->active, out))
    return fault(o);
  o->ended = out->kind == AC_ENDED;
  return AC_READY;
}

enum ac_io ac_observer_revoke(struct ac_observer *o) {
  if (!o || !o->owner || !o->active.request || o->retiring.request)
    return fault(o);
  uint8_t data[REQUEST_BYTES];
  header(data, "AVQ2", &o->active);
  o->retiring = o->active;
  o->active = (struct ac_ticket){0};
  o->discarded = 0;
  return put(o, data, sizeof data);
}

static enum ac_io retired(struct ac_observer *o) {
  o->retired = o->retiring.request;
  o->retiring = (struct ac_ticket){0};
  o->discarded = o->ended = 0;
  return AC_READY;
}

enum ac_io ac_observer_ack(struct ac_observer *o) {
  if (!o || o->owner || !o->retiring.request || o->active.request)
    return fault(o);
  uint8_t signal[REPORT_BYTES] = {0};
  header(signal, "AVA2", &o->retiring);
  return put(o, signal, sizeof signal) == AC_READY ? retired(o) : AC_FAULT;
}

enum ac_io ac_observer_drain(struct ac_observer *o) {
  if (!o || !o->owner || !o->retiring.request || o->active.request)
    return fault(o);
  uint8_t data[REPORT_BYTES], expected[REPORT_BYTES] = {0};
  enum ac_io rc = get(o, data, sizeof data);
  if (rc != AC_READY)
    return rc;
  header(expected, "AVA2", &o->retiring);
  if (!memcmp(expected, data, sizeof data)) {
    /* One sequenced peer. It has no right to send anything else until
     * the owner has issued the next distinct request. */
    if (ac_observer_poll(o) != AC_EMPTY)
      return fault(o);
    return retired(o);
  }
  struct ac_interval ignored;
  /* The child may independently see cancellation just after a picture
   * and post a final, data-free end before receiving the reset. The
   * owner has already withdrawn this ticket. Never publish either. */
  if (o->ended || !parse(data, &o->retiring, &ignored) ||
      (o->discarded && ignored.kind != AC_ENDED))
    return fault(o);
  o->ended = ignored.kind == AC_ENDED;
  o->discarded = 1;
  return AC_DISCARDED;
}
