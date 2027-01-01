/* Inject two GUI publication races without changing production timing APIs. */
#define _GNU_SOURCE
#undef NDEBUG
#include <assert.h>
#include <fcntl.h>
#include <stdio.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

static int replacements, opens;
static long now;

static int test_clock(clockid_t clock, struct timespec *ts) {
  assert(clock == CLOCK_MONOTONIC);
  ts->tv_sec = now / 1000;
  ts->tv_nsec = (now % 1000) * 1000000;
  return 0;
}

static void issue(void) {
  FILE *out = fopen("run/next", "w");
  assert(out);
  assert(fprintf(out, "present-v1 %ld 0 0 0\n", ++now) > 0);
  assert(!fclose(out));
  assert(!rename("run/next", "run/presentation"));
}

static int replace_before_stat(int fd, struct stat *st) {
  ++opens;
  if (replacements > 0) {
    --replacements;
    issue();
  }
  return fstat(fd, st);
}

#define fstat replace_before_stat
#define clock_gettime test_clock
#include "supervisor.c"

int main(void) {
  umask(077);
  assert(!mkdir("run", 0700));
  now = 9000;
  issue();
  replacements = 1;
  /* The second publication lands after the old inode was opened, also
   * advancing the clock. Both retry and post-read sampling are required. */
  assert(!strcmp(display_state(), "ready"));
  assert(opens == 2 && !replacements);
  replacements = 8;
  assert(!strcmp(display_state(), "ready"));
  assert(opens == 5 && replacements == 5);
  replacements = 0;
  assert(!unlink(VISION_ACK));
  now += 747;
  assert(!strcmp(display_state(), "ready"));
  ++now;
  assert(!strcmp(display_state(), "missing"));
  issue();
  assert(!link(VISION_ACK, "run/alias"));
  assert(!strcmp(display_state(), "missing"));
  assert(!unlink("run/alias"));
  assert(!strcmp(display_state(), "ready"));
  return 0;
}
