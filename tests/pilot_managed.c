/* Compile the real manager entry point only into this isolated test. */
#define main fixture_main
#include "manager.c"
#undef main
#include "managed.h"
#include "observer.h"
#include <sys/wait.h>

static struct ac_lab_launch selected;
static struct ac_observer link_peer;
static int active;

static void evidence(const char *kind) {
  int fd = open("events",
                O_APPEND | O_WRONLY | O_CLOEXEC | O_NOFOLLOW | O_CREAT, 0600);
  if (fd < 0 ||
      dprintf(fd, "%s %llu %u %u %ld\n", kind,
              (unsigned long long)selected.generation, selected.revision,
              selected.channel, (long)selected.pid) < 0 ||
      close(fd))
    _exit(20);
}

static void stop_owner(void) {
  siginfo_t info = {0};
  if (!active || fcntl(selected.fd, F_GETFD) < 0 ||
      waitid(P_PID, (id_t)selected.pid, &info, WNOHANG | WNOWAIT | WEXITED))
    _exit(21);
  evidence("stop");
  active = 0;
}
static int start_owner(const struct ac_lab_launch *v) {
  if (active || !v || !v->channel || !v->revision || !v->instance ||
      v->generation <= selected.generation ||
      !ac_observer_owner(&link_peer, v->fd, v->pid))
    _exit(22);
  active = 1;
  selected = *v;
#ifdef AC_SIMULATE_CHOICES
  int capture = open("captured", O_APPEND | O_WRONLY | O_CLOEXEC | O_NOFOLLOW |
                                       O_CREAT, 0600);
  if (capture < 0 ||
      dprintf(capture, "%llu %u %u %u %u\n", (unsigned long long)v->nonce,
              v->revision, v->channel, v->axes, v->weight) < 0 ||
      close(capture))
    _exit(25);
#endif
  evidence("start");
  if (!unlink("decline-next"))
    return 0;
  struct ac_ticket request = {.instance = v->instance,
                              .request = v->generation,
                              .worker = (uint64_t)v->pid,
                              .opened = v->instance,
                              .stream = v->channel};
  if (ac_observer_issue(&link_peer, &request) != AC_READY)
    return 0;
  /* Only this test waits for the child's one proof of receipt.
   * An input owner must never block while handling a packet. */
  struct pollfd event = {.fd = v->fd, .events = POLLIN};
  struct ac_interval m;
  if (poll(&event, 1, 1200) != 1 || event.revents != POLLIN ||
      ac_observer_take(&link_peer, &m) != AC_READY || m.target != v->instance ||
      m.kind != AC_MEASURED || m.left != 21 || m.right != 213 || m.frame != 1)
    return 0;
  evidence("measurement");
  return 1;
}

int main(int argc, char **argv) {
  if (argc == 3 && !strcmp(argv[1], "serve") && access("ordinary", F_OK)) {
    const struct ac_lab_owner owner = {.start = start_owner,
                                       .stop = stop_owner};
    unsigned mask = (1u << 8) | (1u << 16);
    const char *sha = releases[0].sha;
    if (ac_lab_register(NULL, mask, &owner) ||
        ac_lab_register("bad", mask, &owner) ||
        ac_lab_register(sha, mask, NULL) || ac_lab_register(sha, 0, &owner) ||
        ac_lab_register(sha, 1u << 3, &owner) ||
        !ac_lab_register(sha, mask, &owner) ||
        ac_lab_register(sha, mask, &owner))
      return 23;
  }
  int result = fixture_main(argc, argv);
  return active ? 24 : result;
}
