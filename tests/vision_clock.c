
/* Linked only into the isolated replacement test's copy of surface.c. */
#define _POSIX_C_SOURCE 200809L
#include <stdint.h>
#include <time.h>

static uint64_t now;

void test_surface_ms(uint64_t value) { now = value; }

int __wrap_clock_gettime(clockid_t id, struct timespec *stamp) {
  if (id != CLOCK_MONOTONIC || !now)
    return -1;
  stamp->tv_sec = (time_t)(now / 1000);
  stamp->tv_nsec = (long)(now % 1000) * 1000000;
  return 0;
}
