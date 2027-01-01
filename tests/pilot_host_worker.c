/* Synthetic worker. It knows the selected channel and receives tickets,
 * but never sees input preferences or the test owner's shared memory. */
#define _POSIX_C_SOURCE 200809L
#include "observer.h"
#include <fcntl.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static uint64_t now(void) {
  struct timespec ts;
  if (clock_gettime(CLOCK_MONOTONIC, &ts))
    _exit(9);
  return (uint64_t)ts.tv_sec * 1000000 + ts.tv_nsec / 1000;
}

int main(int argc, char **argv) {
  unsigned channel = 0;
  int fd = -1, retiring = 0;
  char extra;
  struct ac_observer peer = {0};
  if (argc < 2 || argc > 4 || strcmp(argv[1], "observe") ||
      (argc >= 3 && sscanf(argv[2], "%u%c", &channel, &extra) != 1))
    return 2;
  if (argc == 4 &&
      (!channel || sscanf(argv[3], "interval=%d%c", &fd, &extra) != 1 ||
       fd < 3 || fcntl(STDIN_FILENO, F_GETFD) >= 0 ||
       fcntl(fd, F_SETFD, FD_CLOEXEC) || !ac_observer_child(&peer, fd)))
    return 3;
  uint64_t instance = now();
  while (access("finish", F_OK)) {
    if (fd >= 0 && !retiring) {
      struct ac_ticket t;
      enum ac_io rc = ac_observer_next(&peer, &t);
      if (rc == AC_FAULT)
        return 4;
      if (rc == AC_RESET) {
        if (!access("skip-ack", F_OK))
          retiring = 1;
        else {
          if (ac_observer_ack(&peer) != AC_READY)
            return 5;
          unlink("awaiting-ack");
        }
      } else if (rc == AC_READY) {
        struct ac_interval r = {.ticket = t,
                                .kind = AC_MEASURED,
                                .frame = 1,
                                .stamp = now(),
                                .target = instance,
                                .left = 73,
                                .right = 207};
        if (t.instance != instance || t.worker != (uint64_t)getpid() ||
            t.stream != channel || ac_observer_publish(&peer, &r) != AC_READY)
          return 6;
      }
    }
    FILE *f = fopen("report.new", "w");
    if (!f)
      return 7;
    fprintf(f, "vision-v1 %ld %" PRIu64 " %" PRIu64 " waiting 0 0",
            (long)getpid(), instance, now() / 1000);
    if (argc >= 3)
      fprintf(f, " aux-v1 %u %u", channel, channel ? 1500 : 0);
    fputc('\n', f);
    if (fclose(f) || rename("report.new", "status"))
      return 8;
    nanosleep(&(struct timespec){.tv_nsec = 3000000}, NULL);
  }
  return 0;
}
