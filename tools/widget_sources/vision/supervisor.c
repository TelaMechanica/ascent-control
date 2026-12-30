/* Only the supervisor owns a child. No pidfile is ever used to signal a PID. */
#define _GNU_SOURCE
#include "service.h"
#include "vision.h"
#include <errno.h>
#include <inttypes.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/wait.h>

static struct {
  pid_t pid;
  int release;
  uint64_t start, instance, samples, outlines, heartbeat;
  char state[20];
} child;

static int recent(uint64_t now, uint64_t stamp, uint64_t limit) {
  return stamp && stamp <= now && now - stamp <= limit;
}

static int record(const char *path, char *out) {
  int fd = private_file(path, 191);
  if (fd < 0)
    return 0;
  ssize_t n = read(fd, out, 192);
  close(fd);
  if (n < 2 || n > 191 || out[n - 1] != '\n' || memchr(out, 0, (size_t)n))
    return 0;
  out[n - 1] = 0;
  return 1;
}

const char *display_state(void) {
  static uint64_t last_present;
  char line[192], tail;
  uint64_t stamp, instance, seq, sample;
  int read_ok =
      record(VISION_ACK, line) &&
      sscanf(line,
             "present-v1 %" SCNu64 " %" SCNu64 " %" SCNu64 " %" SCNu64 "%c",
             &stamp, &instance, &seq, &sample, &tail) == 4;
  uint64_t now = vision_ms();
  int valid =
      read_ok && recent(now, stamp, 750) && stamp >= last_present &&
      ((!seq && !sample && !instance) ||
       (seq && sample && instance && recent(stamp, sample, VISION_FRESH_MS)));
  if (valid)
    last_present = stamp;
  /* A missed read may retain only recent renderer liveness. Never claim
   * that a particular frame was submitted based on cached evidence. */
  if (!recent(now, last_present, 750))
    return "missing";
  if (hidden())
    return "hidden";
  if (valid && child.pid && child.instance && instance == child.instance &&
      seq && recent(now, sample, VISION_FRESH_MS) &&
      !access(VISION_LEASE, F_OK))
    return "submitted";
  return "ready";
}

static int valid_state(const char *s) {
  static const char *const names[] = {"waiting",  "paused",    "unsupported",
                                      "stale",    "searching", "offset",
                                      "centered", "partial"};
  for (size_t i = 0; i < sizeof names / sizeof *names; ++i)
    if (!strcmp(s, names[i]))
      return 1;
  return 0;
}

static int exited(void) {
  if (!child.pid)
    return 1;
  int status;
  pid_t result = waitpid(child.pid, &status, WNOHANG);
  if (result == child.pid || (result < 0 && errno == ECHILD)) {
    unlink(VISION_LEASE);
    memset(&child, 0, sizeof child);
    return 1;
  }
  return 0;
}

int running_release(void) { return exited() ? -1 : child.release; }

int stop_worker(void) {
  unlink(VISION_LEASE);
  if (exited())
    return 1;
  if (kill(child.pid, SIGTERM) && errno != ESRCH)
    return 0;
  for (int i = 0; i < 25 && !exited(); ++i)
    usleep(20000);
  if (exited())
    return 1;
  /* The only signal target is our own still-unreaped child. Keep both
   * waits bounded so a failed replacement can restore the previous worker
   * within the local client's transaction timeout. */
  if (kill(child.pid, SIGKILL) && errno != ESRCH)
    return 0;
  for (int i = 0; i < 25 && !exited(); ++i)
    usleep(20000);
  return exited();
}

int inspect_worker(void) {
  if (exited())
    return 0;
  char line[192], state[20], tail;
  uint64_t instance, stamp, samples, outlines;
  long pid;
  if (!record(VISION_REPORT, line) ||
      sscanf(line,
             "vision-v1 %ld %" SCNu64 " %" SCNu64 " %19s %" SCNu64 " %" SCNu64
             "%c",
             &pid, &instance, &stamp, state, &samples, &outlines, &tail) != 6 ||
      pid != child.pid || !instance || instance / 1000 < child.start ||
      instance / 1000 > stamp || !recent(vision_ms(), stamp, 1000) ||
      stamp < child.heartbeat ||
      (child.instance && child.instance != instance) || !valid_state(state) ||
      samples < child.samples || outlines < child.outlines ||
      outlines > samples ||
      ((!strcmp(state, "centered") || !strcmp(state, "offset") ||
        !strcmp(state, "partial")) &&
       !outlines)) {
    unlink(VISION_LEASE);
    /* Withdraw drawing immediately. One missed heartbeat does not erase
     * the prior proof of life or extend its original expiry time. */
    return recent(vision_ms(), child.heartbeat, 1000);
  }
  if (hidden()) {
    unlink(VISION_LEASE);
  } else if (!child.instance || access(VISION_LEASE, F_OK)) {
    int fd = open(VISION_LEASE,
                  O_WRONLY | O_CLOEXEC | O_NOFOLLOW | O_EXCL | O_CREAT, 0600);
    if (fd < 0)
      return 0;
    int ok = write_all(fd, &instance, sizeof instance);
    if (close(fd) || !ok) {
      unlink(VISION_LEASE);
      return 0;
    }
  }
  child.instance = instance;
  child.samples = samples;
  child.heartbeat = stamp;
  child.outlines = outlines;
  strcpy(child.state, state);
  return 1;
}

int launch(int expected) {
  if (expected < 0 || !exited() || current_index(ACTIVE) != expected ||
      !private_directory(VISION_RUNTIME))
    return 0;
  int fd = private_file(ACTIVE, MAX_WORKER);
  struct stat a, b;
  if (fd < 0)
    return 0;
  if (fstat(fd, &a) || current_index(ACTIVE) != expected || lstat(ACTIVE, &b) ||
      a.st_ino != b.st_ino || a.st_dev != b.st_dev) {
    close(fd);
    return 0;
  }
  unlink(VISION_LEASE);
  pid_t parent = getpid();
  child.start = vision_ms();
  pid_t pid = fork();
  if (!pid) {
    char *argv[] = {"worker", "observe", NULL};
    char *env[] = {"LC_ALL=C", NULL};
    if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent ||
        chdir(VISION_RUNTIME))
      _exit(2);
    fexecve(fd, argv, env);
    _exit(3);
  }
  close(fd);
  if (pid < 0)
    return 0;
  child.pid = pid;
  child.release = expected;
  for (int i = 0; i < 100 && !exited(); ++i) {
    if (inspect_worker())
      return 1;
    usleep(20000);
  }
  stop_worker();
  return 0;
}

/* Neither the desktop package nor a live PID alone can set "running". */
int report(char *line, const char *profile) {
  if (!check_store(0) || hidden() < 0)
    return 0;
  int current = current_index(ACTIVE), pending = current_index(STAGED);
  if (current < -1 || pending < -1 ||
      (running_release() != -1 && running_release() != current))
    return 0;
  int ready = inspect_worker();
  const char *state = pending >= 0  ? "interrupted"
                      : current < 0 ? "absent"
                      : ready       ? "running"
                                    : "runtime_unavailable";
  const char *display = display_state();
  if (!ready && !strcmp(display, "submitted"))
    display = "ready";
  int n = snprintf(line, MAX_REPLY,
                   "vision-v1 %s %s %s %s %s %s %s %" PRIu64 " %" PRIu64 "\n",
                   VISION_WIDGET, profile, state,
                   current < 0 ? "-" : releases[current].sha,
                   pending < 0 ? "-" : releases[pending].sha, display,
                   ready ? child.state : "-", ready ? child.samples : 0,
                   ready ? child.outlines : 0);
  return n > 0 && n < MAX_REPLY;
}
