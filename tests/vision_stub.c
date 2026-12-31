/* Host fixture for child lifetime and reporting. No media or transport. */
#define _POSIX_C_SOURCE 200809L
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
static volatile sig_atomic_t stopped;
static void finish(int sig) {
  (void)sig;
  stopped = 1;
}
static long long ms(void) {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (long long)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}
int main(int n, char **args) {
  if ((n != 2 && n != 3) || strcmp(args[1], "observe"))
    return 2;
  long long instance = ms() * 1000;
  signal(SIGTERM, finish);
  struct timespec delay = {0, 20000000};
  if (!access("stubborn", F_OK))
    signal(SIGTERM, SIG_IGN);
  if (!unlink("fail-once")) {
    signal(SIGTERM, SIG_IGN);
    for (;;)
      pause();
  }
  while (!stopped) {
    if (access("stalled", F_OK)) {
      FILE *fp = fopen("new", "w");
      if (!fp)
        return 3;
      fprintf(fp, "vision-v1 %ld %lld %lld centered 3 1", (long)getpid(),
              instance, ms());
      if (n == 3) {
        const char *ch = !access("wrong-channel", F_OK) ? "1" : args[2];
        fprintf(fp, " aux-v1 %s %u", ch, strcmp(ch, "0") ? 1500u : 0u);
      }
      fputc('\n', fp);
      if (fclose(fp) || rename("new", "status"))
        return 4;
    }
    nanosleep(&delay, NULL);
  }
  unlink("status");
  return 0;
}
