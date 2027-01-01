/* Max receiver management endpoint for a reviewed shared host build.
 * Both ends run this same pinned program. The worker never handles credentials
 * or commands. Only the local endpoint accepts the six fixed request fields.
 */
#define _GNU_SOURCE
#include "service.h"
#ifdef AC_MANAGED_INPUT
#include "host.h"
#endif
#if defined(AC_SIMULATE_CHOICES) || defined(AC_MANAGED_INPUT)
#include "managed.h"
#endif
#include <errno.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/un.h>

static volatile sig_atomic_t closing;
static const struct sockaddr_un address = {.sun_family = AF_UNIX,
                                           .sun_path = VISION_SOCKET};
static void stop(int sig) {
  (void)sig;
  closing = 1;
}

enum action { STATUS, LOAD, UPDATE, ROLLBACK, UNLOAD, RECOVER, SHOW, HIDE, SELECTOR };
static const char *const actions[] = {"status", "install", "update", "rollback",
                                      "unload", "recover", "show",   "hide", "selector"};

struct request {
  int32_t v, profile, action, wanted, current, pending;
  uint32_t revision, channel;
#if defined(AC_SIMULATE_CHOICES) || defined(AC_MANAGED_INPUT)
  uint64_t nonce;
  uint32_t axes, weight;
#endif
};
#if defined(AC_SIMULATE_CHOICES) || defined(AC_MANAGED_INPUT)
enum { READ_CHOICES = SELECTOR + 1, APPLY_CHOICES };
_Static_assert(sizeof(struct request) == 48, "managed request layout");
#else
_Static_assert(sizeof(struct request) == 32, "local request layout");
#endif

static int target(const char *profile) {
  return !strcmp(profile, "vrx.max.wf")   ? 1
         : !strcmp(profile, "vrx.max.hf") ? 2
                                          : 0;
}

static int valid(const struct request *r) {
  if (r->v != 1 || (r->profile != 1 && r->profile != 2) || r->wanted < -1 ||
      r->current < -1 || r->pending < -1 || r->wanted >= (int)release_count ||
      r->current >= (int)release_count || r->pending >= (int)release_count)
    return 0;
#if defined(AC_SIMULATE_CHOICES) || defined(AC_MANAGED_INPUT)
  if (r->action == APPLY_CHOICES || r->action == READ_CHOICES) {
    if (r->current < 0 || r->current != r->wanted || r->pending != -1)
      return 0;
    if (r->action == READ_CHOICES)
      return !r->nonce && !r->revision && !r->channel && !r->axes && !r->weight;
    return r->nonce && r->revision && r->revision <= 2147483647u &&
           r->channel && valid_switch(r->current, r->channel) &&
           r->axes <= 3 && r->weight <= 100;
  }
  if (r->nonce || r->axes || r->weight)
    return 0;
#endif
  if (r->action == SELECTOR)
    return r->pending == -1 && r->current == r->wanted &&
           r->revision < 2147483647u && valid_switch(r->current, r->channel);
  if (r->revision || r->channel)
    return 0;
  if (r->action == STATUS)
    return r->wanted == -1 && r->current == -1 && r->pending == -1;
  if (r->wanted < 0)
    return 0;
  if (r->action == RECOVER)
    return r->wanted == (r->pending >= 0 ? r->pending : r->current);
  if (r->pending != -1)
    return 0;
  if (r->action == LOAD)
    return r->current == -1;
  if (r->current < 0)
    return 0;
  return (r->action == UPDATE && r->wanted > r->current) ||
         (r->action == ROLLBACK && r->wanted < r->current) ||
         ((r->action == UNLOAD || r->action == SHOW || r->action == HIDE) &&
          r->wanted == r->current);
}

/* SO_PEERCRED captures PID/UID at connection. Never trust a pathname alone. */
static int peer(int fd) {
  struct ucred cred;
  socklen_t size = sizeof cred;
  struct timeval timeout = {.tv_sec = 10};
  char exe[64];
  struct stat local, remote;
  if (getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &cred, &size) ||
      size != sizeof cred || cred.uid != geteuid() || cred.pid < 1 ||
      setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof timeout) ||
      setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof timeout))
    return 0;
  snprintf(exe, sizeof exe, "/proc/%ld/exe", (long)cred.pid);
  return !stat("/proc/self/exe", &local) && !stat(exe, &remote) &&
         local.st_dev == remote.st_dev && local.st_ino == remote.st_ino;
}

static int upload(int action) {
  return action == LOAD || action == UPDATE || action == ROLLBACK;
}

static int display_ready(void) {
  return !closing && strcmp(display_state(), "missing");
}

/* A client may pause between any two bytes, including the end marker.
 * Use one overall deadline. Keep checking the existing worker, even while
 * the header is incomplete. A blocked sender also observes service exit. */
struct transfer {
  int source, peer, uploading, needs_worker;
  uint64_t deadline, next_check;
};

static struct transfer input_stream(int source, int peer_fd) {
  uint64_t now = vision_ms();
  return (struct transfer){
      .source = source, .peer = peer_fd, .deadline = now ? now + 8000 : 0};
}

static ssize_t receive(void *context, void *buffer, size_t length) {
  struct transfer *stream = context;
  struct pollfd events[2] = {{.fd = stream->source, .events = POLLIN},
                             {.fd = stream->peer, .events = POLLIN}};
  while (!closing) {
    uint64_t now = vision_ms();
    if (!now || now >= stream->deadline)
      break;
    if (stream->peer < 0 && now >= stream->next_check) {
      stream->next_check = now + 100;
      int visible = display_ready();
      int live = running_release() >= 0;
      if (live && (!visible || !inspect_worker())) {
        if (!stop_worker())
          break;
        live = 0;
      }
      if (stream->uploading && (!visible || (stream->needs_worker && !live)))
        break;
      continue;
    }
    uint64_t next = stream->deadline;
    if (stream->peer < 0 && stream->next_check < next)
      next = stream->next_check;
    uint64_t left = next - now;
    int ready = poll(events, 2, left < 100 ? (int)left : 100);
    if (!ready || (ready < 0 && errno == EINTR))
      continue;
    if (ready < 0 || closing || events[1].revents ||
        !(events[0].revents & (POLLIN | POLLHUP)))
      break;
    now = vision_ms();
    if (!now || now >= stream->deadline)
      break;
    ssize_t amount = stream->peer < 0
                         ? recv(stream->source, buffer, length, MSG_DONTWAIT)
                         : read(stream->source, buffer, length);
    if (amount < 0 && (errno == EINTR || errno == EAGAIN))
      continue;
    return amount;
  }
  return -1;
}

/* Resume may find either side of an interrupted exchange. Prefer the
 * active copy. If it cannot start, the operator's request also identifies
 * the only permitted fallback. Keep both until one is verified. */
static int recover_pending(const struct request *r) {
  if (r->current < 0)
    return discard(STAGED, r->pending);
  if (!display_ready())
    return 0;
  int selected = r->current, other = r->pending;
  if (!inspect_worker()) {
    if (!stop_worker() || !display_ready())
      return 0;
    if (!launch(selected)) {
      if (!stop_worker() || !display_ready() ||
          current_index(ACTIVE) != selected || current_index(STAGED) != other ||
          !switch_worker(selected))
        return 0;
      selected = r->pending;
      other = r->current;
      if (!display_ready() || !launch(selected))
        return 0;
    }
  }
  return current_index(ACTIVE) == selected && running_release() == selected &&
         inspect_worker() && display_ready() && discard(STAGED, other);
}

static int change(struct transfer *stream, const struct request *r) {
  if (!check_store(0) || hidden() < 0 || current_index(ACTIVE) != r->current ||
      current_index(STAGED) != r->pending)
    return 0;
  int live = running_release();
  if (live >= 0 && live != r->current)
    return 0;
  if (r->action == UNLOAD)
    return stop_worker() && discard(ACTIVE, r->current);
  if (r->action == RECOVER && r->pending >= 0)
    return recover_pending(r);
  if (!strcmp(display_state(), "missing"))
    return 0;
  if (r->action == HIDE || r->action == SHOW)
    return inspect_worker() && set_hidden(r->action == HIDE);
  if (r->action == SELECTOR) {
    struct switch_config cfg;
    if (!inspect_worker() || !read_switch(r->current, &cfg) ||
        r->revision != cfg.revision || r->channel == cfg.channel ||
        !stop_worker())
      return 0;
    int committed = store_switch(r->current, r->revision, r->channel);
    /* Read back the on-disk selection and require a matching heartbeat.
     * A lost reply or a failure after rename never causes a write retry. */
    return display_ready() && launch(r->current) && committed;
  }
  if (r->action == RECOVER)
    return !inspect_worker() && stop_worker() && launch(r->current);
  stream->uploading = 1;
  stream->needs_worker = r->current >= 0;
  stream->next_check = 0;
  if (!upload(r->action) || !stage(r->wanted, receive, stream))
    return 0;
  if (closing || !strcmp(display_state(), "missing") ||
      current_index(ACTIVE) != r->current ||
      (stream->needs_worker && !inspect_worker()) || !stop_worker()) {
    discard(STAGED, r->wanted);
    return 0;
  }
  if (!switch_worker(r->current)) {
    /* A failed sync can leave a completed exchange. Inventory must identify
     * which release is active before taking any recovery action. */
    if (current_index(ACTIVE) == r->current && discard(STAGED, r->wanted) &&
        r->current >= 0)
      launch(r->current);
    return 0;
  }
  if (launch(r->wanted) && strcmp(display_state(), "missing"))
    return r->current < 0 || discard(STAGED, r->current);
  if (!stop_worker())
    return 0;
  if (r->current == -1)
    discard(ACTIVE, r->wanted);
  else if (current_index(STAGED) == r->current &&
           current_index(ACTIVE) == r->wanted && switch_worker(r->wanted) &&
           launch(r->current))
    discard(STAGED, r->wanted);
  return 0;
}

#if defined(AC_SIMULATE_CHOICES) || defined(AC_MANAGED_INPUT)
static int restart_for_choice(int index) {
  return stop_worker() && display_ready() && check_store(0) &&
         current_index(ACTIVE) == index && current_index(STAGED) == -1 &&
         launch(index);
}

static int input_choices(const struct request *r, const char *profile, char *out) {
  struct switch_config selected;
  const char *sha = releases[r->current].sha;
  if (!display_ready() || !check_store(0) || hidden() < 0 ||
      current_index(ACTIVE) != r->current || current_index(STAGED) != -1 ||
      running_release() != r->current || !inspect_worker() ||
      !read_switch(r->current, &selected) || !selected.channel)
    return 0;
  if (r->action == APPLY_CHOICES) {
    struct ac_managed_choices wanted = {r->nonce, r->revision, r->channel, r->axes,
                                    r->weight};
    if (r->revision != selected.revision || r->channel != selected.channel ||
        !ac_managed_apply(sha, &wanted, r->current, restart_for_choice))
      return 0;
  }
  struct ac_managed_choices got;
  if (!display_ready() || !inspect_worker() || !ac_managed_read(sha, &got) ||
      got.revision != selected.revision || got.channel != selected.channel)
    return 0;
  int n = snprintf(out, MAX_REPLY, "choices-v1 %s %s %s %u %u %llu %u %u\n",
                   VISION_WIDGET, profile, sha, got.revision, got.channel,
                   (unsigned long long)got.nonce, got.axes, got.weight);
  return n > 0 && n < MAX_REPLY;
}
#endif

static void handle(int fd, const char *profile) {
  struct request r;
  char response[MAX_REPLY], extra;
  if (!peer(fd))
    return;
  struct transfer request = input_stream(fd, -1);
  for (size_t have = 0; have < sizeof r;) {
    ssize_t n = receive(&request, (char *)&r + have, sizeof r - have);
    if (n <= 0)
      return;
    have += (size_t)n;
  }
  if (!valid(&r) || r.profile != target(profile) ||
      (!upload(r.action) && receive(&request, &extra, 1) != 0))
    return;
#if defined(AC_SIMULATE_CHOICES) || defined(AC_MANAGED_INPUT)
  if (r.action == READ_CHOICES || r.action == APPLY_CHOICES) {
    if (input_choices(&r, profile, response))
      write_all(fd, response, strlen(response));
    return;
  }
#endif
  if ((r.action != STATUS && !change(&request, &r)) ||
      !report(response, profile))
    return;
  write_all(fd, response, strlen(response));
}

static int prepare(const char *dir) {
  return (!mkdir(dir, 0700) || errno == EEXIST) && private_directory(dir);
}

/* Registered by the shared runtime, independent of desktop connections and
 * other widgets. VISION_STORE is only created by an explicit Load. */
static int serve(int listener, const char *profile) {
  if (!prepare(VISION_BASE) || !prepare(VISION_RUNTIME))
    return 1;
  int lock = open(VISION_BASE "/lock",
                  O_CLOEXEC | O_CREAT | O_NOFOLLOW | O_RDWR, 0600);
  if (lock < 0 || flock(lock, LOCK_EX | LOCK_NB))
    return 1;
  struct sigaction sa = {.sa_handler = stop};
  if (sigaction(SIGTERM, &sa, NULL) || sigaction(SIGINT, &sa, NULL))
    return 1;
  struct stat st;
  if (!lstat(VISION_SOCKET, &st) &&
      (!S_ISSOCK(st.st_mode) || st.st_uid != geteuid() ||
       unlink(VISION_SOCKET)))
    return 1;
  if (bind(listener, (const struct sockaddr *)&address, sizeof address) ||
      listen(listener, 4))
    return 1;
  unlink(VISION_LEASE);
  unlink(VISION_ACK);
  int selected = check_store(0) && current_index(STAGED) == -1
                     ? current_index(ACTIVE)
                     : -1;
  struct pollfd event = {.fd = listener, .events = POLLIN};
  int rc = 0;
#ifdef AC_MANAGED_INPUT
  uint64_t inspect_at = 0;
#endif
  while (!closing) {
#ifdef AC_MANAGED_INPUT
    if (!ac_host_service()) {
      ac_managed_detach();
      rc = 1;
      break;
    }
    uint64_t now = vision_ms();
    if (!now) {
      rc = 1;
      break;
    }
    if (now >= inspect_at) {
      inspect_at = now + 100;
#endif
    int enabled = strcmp(display_state(), "missing") != 0;
    if (selected >= 0 && enabled) {
      if (check_store(0) && current_index(STAGED) == -1)
        launch(selected);
      selected = -1;
    }
    if (running_release() >= 0 && (!enabled || !inspect_worker()))
      stop_worker();
#ifdef AC_MANAGED_INPUT
    }
    /* Keep observation handling separate from the slower status files.
     * A blocked management request cannot extend the input owner's lease. */
    int ready = poll(&event, 1, 2);
#else
    int ready = poll(&event, 1, 200);
#endif
    if (!ready || (ready < 0 && errno == EINTR))
      continue;
    if (ready < 0 || !(event.revents & POLLIN)) {
      rc = 1;
      break;
    }
    int fd = accept4(listener, NULL, NULL, SOCK_CLOEXEC);
    if (fd < 0) {
      if (errno == EINTR)
        continue;
      rc = 1;
      break;
    }
    if (!closing)
      handle(fd, profile);
    close(fd);
  }
#ifdef AC_MANAGED_INPUT
  ac_host_withdraw();
#endif
  if (!stop_worker())
    rc = 1;
  unlink(VISION_SOCKET);
  unlink(VISION_ACK);
  close(lock);
  return rc;
}

static int call(int fd, const struct request *r) {
  if (!valid(r) || !private_directory(VISION_BASE) ||
      connect(fd, (const struct sockaddr *)&address, sizeof address) ||
      !peer(fd) || !write_all(fd, r, sizeof *r))
    return 1;
  if (upload(r->action)) {
    struct transfer source = input_stream(STDIN_FILENO, fd);
    size_t left = releases[r->wanted].bytes;
    char buf[8192];
    while (left) {
      ssize_t n = receive(&source, buf, left < sizeof buf ? left : sizeof buf);
      if (n <= 0 || !write_all(fd, buf, (size_t)n))
        return 1;
      left -= (size_t)n;
    }
    /* A short read, trailing data or a lost caller cannot commit a transfer. */
    if (receive(&source, buf, 1) != 0 || !write_all(fd, "K", 1))
      return 1;
  }
  if (shutdown(fd, SHUT_WR))
    return 1;
  char response[MAX_REPLY];
  ssize_t n = recv(fd, response, sizeof response, MSG_WAITALL);
  return !(n > 0 && n < MAX_REPLY && response[n - 1] == '\n' &&
           write_all(STDOUT_FILENO, response, (size_t)n));
}

static int number(const char *s, uint32_t *value) {
  if (!*s || (s[0] == '0' && s[1]) || strlen(s) > 10)
    return 0;
  uint64_t n = 0;
  while (*s) {
    if (*s < '0' || *s > '9')
      return 0;
    n = n * 10 + (unsigned)(*s++ - '0');
  }
  if (n > 2147483647u)
    return 0;
  *value = (uint32_t)n;
  return 1;
}

#if defined(AC_SIMULATE_CHOICES) || defined(AC_MANAGED_INPUT)
static int choice_call(int fd, int argc, char **argv) {
  int change = argc == 10;
#ifdef AC_MANAGED_INPUT
  const char *action = change ? "input-set" : "input-read";
#else
  const char *action = change ? "sim-choose" : "sim-read";
#endif
  if (strcmp(argv[1], VISION_WIDGET) || strcmp(argv[3], action))
    return 2;
  struct request r = {.v = 1,
                      .profile = target(argv[2]),
                      .action = change ? APPLY_CHOICES : READ_CHOICES,
                      .wanted = release_index(argv[4]),
                      .current = release_index(argv[4]),
                      .pending = -1};
  if (change) {
    const char *text = argv[7];
    if (!number(argv[5], &r.revision) || !number(argv[6], &r.channel) ||
        !number(argv[8], &r.axes) || !number(argv[9], &r.weight) ||
        !*text || *text == '0' || strlen(text) > 20 ||
        strspn(text, "0123456789") != strlen(text))
      return 2;
    errno = 0;
    r.nonce = strtoull(text, NULL, 10);
    if (errno)
      return 2;
  }
  return call(fd, &r);
}
#endif

#ifdef AC_MANAGED_INPUT
int ac_managed_main(int argc, char **argv) {
#else
int main(int argc, char **argv) {
#endif
  umask(077);
  signal(SIGPIPE, SIG_IGN);
  if (!(argc == 3 || argc == 7 || argc == 9
#if defined(AC_SIMULATE_CHOICES) || defined(AC_MANAGED_INPUT)
        || argc == 5 || argc == 10
#endif
        ) || !target(argv[2]))
    return 2;
  int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
  if (fd < 0)
    return 1;
  int result = 2;
#if defined(AC_SIMULATE_CHOICES) || defined(AC_MANAGED_INPUT)
  if (argc == 5 || argc == 10)
    result = choice_call(fd, argc, argv);
#endif
  if (argc == 3 && !strcmp(argv[1], "serve"))
    result = serve(fd, argv[2]);
  if ((argc == 7 || argc == 9) && !strcmp(argv[1], VISION_WIDGET)) {
    for (size_t i = 0; i < sizeof actions / sizeof *actions; ++i)
      if (!strcmp(actions[i], argv[3])) {
        struct request r = {.v = 1,
                            .profile = target(argv[2]),
                            .action = (int)i,
                            .wanted = release_index(argv[4]),
                            .current = release_index(argv[5]),
                            .pending = release_index(argv[6])};
        if ((i == SELECTOR) != (argc == 9) ||
            (i == SELECTOR && (!number(argv[7], &r.revision) ||
                               !number(argv[8], &r.channel))))
          break;
        result = call(fd, &r);
        break;
      }
  }
  close(fd);
  return result;
}
