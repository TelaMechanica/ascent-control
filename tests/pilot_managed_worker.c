/* A pinned test child. The regular launch path has no interval argument. */
#define _POSIX_C_SOURCE 200809L
#include "observer.h"
#include <fcntl.h>
#include <inttypes.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static volatile sig_atomic_t done;
static void finish(int number) {
  (void)number;
  done = 1;
}
static uint64_t now(void) {
  struct timespec ts;
  if (clock_gettime(CLOCK_MONOTONIC, &ts))
    _exit(9);
  return (uint64_t)ts.tv_sec * 1000000 + (uint64_t)ts.tv_nsec / 1000;
}

int main(int argc, char **argv) {
  if (argc < 2 || argc > 4 || strcmp(argv[1], "observe"))
    return 2;
  int channel = 0, fd = -1;
  struct ac_observer peer = {0};
  if (argc >= 3 && sscanf(argv[2], "%d", &channel) != 1)
    return 3;
  char extra;
  if (argc == 4) {
    if (sscanf(argv[3], "interval=%d%c", &fd, &extra) != 1 || fd < 3 ||
        !channel || fcntl(fd, F_SETFD, FD_CLOEXEC) ||
        !ac_observer_child(&peer, fd))
      return 4;
  }
  if (!access("reject-argument", F_OK) && argc == 4)
    return 5;
  signal(SIGTERM, finish);
  signal(SIGINT, finish);
  uint64_t instance = now();
  while (!done) {
    if (fd >= 0) {
      struct ac_ticket ticket;
      enum ac_io result = ac_observer_next(&peer, &ticket);
      if (result == AC_FAULT) {
        close(fd);
        fd = -1;
      } else if (result == AC_READY && ticket.request) {
        struct ac_interval reply = {.ticket = ticket,
                                    .kind = AC_MEASURED,
                                    .frame = 1,
                                    .stamp = now(),
                                    .target = instance,
                                    .left = 21,
                                    .right = 213};
        if (ticket.worker != (uint64_t)getpid() ||
            ticket.stream != (uint32_t)channel ||
            ac_observer_publish(&peer, &reply) != AC_READY)
          return 6;
      }
    }
    FILE *f = fopen("report.new", "w");
    if (!f)
      return 7;
    int reported = access("wrong-channel", F_OK) ? channel : 2;
    fprintf(f, "vision-v1 %ld %" PRIu64 " %" PRIu64 " waiting 0 0",
            (long)getpid(), instance, now() / 1000);
    if (argc >= 3)
      fprintf(f, " aux-v1 %d %d", reported, reported ? 1500 : 0);
    fputc('\n', f);
    if (fclose(f) || rename("report.new", "status"))
      return 8;
    nanosleep(&(struct timespec){.tv_nsec = 5000000}, NULL);
  }
  unlink("status");
  return 0;
}
