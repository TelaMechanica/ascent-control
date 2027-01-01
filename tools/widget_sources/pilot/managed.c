/* The managed host contains one serial launch supervisor. No
 * registration, descriptor or service exists in a regular visual build. */
#define _GNU_SOURCE
#include "managed.h"
#include "observer.h"
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#if defined(AC_SIMULATE_CHOICES) || defined(AC_MANAGED_INPUT)
#include <sys/random.h>
#endif
#include <sys/wait.h>
#include <unistd.h>

static struct {
  struct ac_managed_owner owner;
  uint32_t mask;
  char approved[65];
  uint64_t generation;
  int locked;
} policy;

static struct {
  struct ac_managed_launch launch;
  int worker, connected, started;
  char argument[32];
} link_state;

#if defined(AC_SIMULATE_CHOICES) || defined(AC_MANAGED_INPUT)
/* The manager is single-threaded. A request lives only across its own
 * synchronous stop and relaunch. There is no pending file or retry. */
static struct ac_managed_choices next;
static int changing;

int ac_managed_read(const char *sha256, struct ac_managed_choices *out) {
  if (!out)
    return 0;
  *out = (struct ac_managed_choices){0};
  const struct ac_managed_launch *v = &link_state.launch;
  if (!link_state.connected || !link_state.started || !v->nonce ||
      !v->instance || !sha256 || strcmp(sha256, policy.approved))
    return 0;
  *out = (struct ac_managed_choices){v->nonce, v->revision, v->channel, v->axes,
                                 v->weight};
  return 1;
}

int ac_managed_apply(const char *sha256, const struct ac_managed_choices *request,
                 int release, int (*restart)(int release)) {
  struct ac_managed_choices active;
  if (!request || !restart || release < 0 || changing ||
      !ac_managed_read(sha256, &active) || active.nonce != request->nonce ||
      active.revision != request->revision ||
      active.channel != request->channel || request->axes > 3 ||
      request->weight > 100)
    return 0;
  next = *request;
  changing = 1;
  int ok = restart(release);
  int taken = !next.nonce;
  next = (struct ac_managed_choices){0};
  changing = 0;
  struct ac_managed_choices fresh;
  if (!ok || !taken || !ac_managed_read(sha256, &fresh) ||
      fresh.nonce == active.nonce || fresh.revision != active.revision ||
      fresh.channel != active.channel || fresh.axes != request->axes ||
      fresh.weight != request->weight) {
    ac_managed_detach();
    return 0;
  }
  return 1;
}
#endif

int ac_managed_register(const char *sha256, uint32_t channels,
                    const struct ac_managed_owner *owner) {
  if (policy.locked || policy.mask || !owner || !owner->start || !owner->stop ||
      !sha256 || strlen(sha256) != 64 ||
      strspn(sha256, "0123456789abcdef") != 64 || !channels ||
      (channels & ~0x1ffe0u))
    return 0;
  memcpy(policy.approved, sha256, sizeof policy.approved);
  policy.mask = channels;
  policy.owner = *owner;
  return 1;
}

void ac_managed_detach(void) {
  if (!link_state.connected)
    return;
  if (link_state.started)
    policy.owner.stop();
  close(link_state.launch.fd);
  if (link_state.worker >= 0)
    close(link_state.worker);
  memset(&link_state, 0, sizeof link_state);
}

int ac_managed_prepare(const char *sha256, unsigned revision, unsigned channel) {
  policy.locked = 1;
  if (link_state.connected)
    return 0;
  /* Ordinary visual releases, unassigned switches and absent input
   * owners retain the original arguments with no inherited endpoint. */
  if (!policy.mask || !channel || !sha256 || strcmp(sha256, policy.approved) ||
      channel > 16 || !(policy.mask & (1u << channel)))
    return 1;
  if (!revision || policy.generation == UINT64_MAX)
    return 0;
#if defined(AC_SIMULATE_CHOICES) || defined(AC_MANAGED_INPUT)
  if (changing &&
      (!next.nonce || next.revision != revision || next.channel != channel))
    return 0;
  uint64_t nonce = 0;
  if (getrandom(&nonce, sizeof nonce, GRND_NONBLOCK) != sizeof nonce ||
      !nonce || nonce == next.nonce)
    return 0;
#endif
  int ends[2];
  if (!ac_observer_pair(ends))
    return 0;
  link_state.connected = 1;
  link_state.worker = ends[1];
  link_state.launch = (struct ac_managed_launch){.generation = ++policy.generation,
                                             .revision = revision,
                                             .channel = channel,
                                             .fd = ends[0]};
#if defined(AC_SIMULATE_CHOICES) || defined(AC_MANAGED_INPUT)
  link_state.launch.nonce = nonce;
  if (changing) {
    link_state.launch.axes = next.axes;
    link_state.launch.weight = next.weight;
    next = (struct ac_managed_choices){0};
  }
#endif
  int n = snprintf(link_state.argument, sizeof link_state.argument,
                   "interval=%d", ends[1]);
  if (ends[0] < 3 || ends[1] < 3 || n <= 0 ||
      (size_t)n >= sizeof link_state.argument) {
    ac_managed_detach();
    return 0;
  }
  return 1;
}

char *ac_managed_argument(void) {
  return link_state.connected ? link_state.argument : NULL;
}

int ac_managed_inherit(void) {
  if (!link_state.connected)
    return 1;
  /* No other descriptor is made inheritable. The child must set
   * close-on-exec again immediately after validating the argument. */
  return close(link_state.launch.fd) == 0 &&
         fcntl(link_state.worker, F_SETFD, 0) == 0;
}

void ac_managed_parent(pid_t pid) {
  if (!link_state.connected)
    return;
  if (pid <= 0) {
    ac_managed_detach();
    return;
  }
  close(link_state.worker);
  link_state.worker = -1;
  link_state.launch.pid = pid;
}

int ac_managed_ready(pid_t pid, uint64_t instance) {
  if (!link_state.connected)
    return 1;
  struct ac_managed_launch *record = &link_state.launch;
  if (pid <= 0 || pid != record->pid || !instance ||
      (link_state.started && record->instance != instance)) {
    ac_managed_detach();
    return 0;
  }
  if (!link_state.started) {
    struct ac_observer check;
    if (!ac_observer_owner(&check, record->fd, pid) ||
        ac_observer_poll(&check) != AC_EMPTY) {
      ac_managed_detach();
      return 0;
    }
    record->instance = instance;
    link_state.started = 1;
    if (policy.owner.start(record) != 1) {
      ac_managed_detach();
      return 0;
    }
  }
  return 1;
}

int ac_managed_before_reap(pid_t pid) {
  if (!link_state.connected)
    return 1;
  if (pid <= 0 || pid != link_state.launch.pid) {
    ac_managed_detach();
    return 0;
  }
  /* A successful probe while running cannot be followed by a waitpid
   * that might reap a child exiting in between. Only wait after detach. */
  siginfo_t change = {0};
  if (waitid(P_PID, (id_t)pid, &change,
             WEXITED | WSTOPPED | WNOWAIT | WNOHANG)) {
    if (errno == EINTR)
      return 0;
    ac_managed_detach();
    return 1;
  }
  if (!change.si_pid)
    return 0;
  ac_managed_detach();
  return 1;
}
