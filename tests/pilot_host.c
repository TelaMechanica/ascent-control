/* The fixture supervisor and test input owner share an unnamed file.
 * Only the supervised observation endpoint survives exec in the worker. */
#define _GNU_SOURCE
#include "host.h"
#include <time.h>

static uint64_t now(void) {
  struct timespec ts;
  if (clock_gettime(CLOCK_MONOTONIC, &ts))
    return 0;
  return (uint64_t)ts.tv_sec * 1000000 + ts.tv_nsec / 1000;
}

#ifdef TEST_INPUT_OWNER

/* Keep the atomic layout and all native reads and writes in C. */
size_t area_bytes(void) { return sizeof(struct ac_exchange); }

int select_request(struct ac_exchange *p, uint64_t request, unsigned age) {
  if (!request)
    return ac_exchange_select(p, NULL);
  struct ac_window w;
  if (!ac_exchange_load(p, &w))
    return 0;
  struct ac_ticket t = {.instance = w.assignment.instance,
                        .worker = w.assignment.worker,
                        .stream = w.assignment.channel,
                        .request = request,
                        .opened = now() - age};
  return ac_exchange_select(p, &t);
}

int current(struct ac_exchange *p, uint64_t version) {
  return ac_exchange_current(p, version, now(), 35000);
}

int snapshot(struct ac_exchange *p, uint64_t *out) {
  struct ac_window w;
  if (!ac_exchange_load(p, &w))
    return 0;
  out[0] = w.version;
  out[1] = w.assignment.instance;
  out[2] = w.assignment.worker;
  out[3] = w.assignment.revision;
  out[4] = w.assignment.channel;
  out[5] = w.assignment.axes;
  out[6] = w.assignment.weight;
  out[7] = w.count;
  if (!w.count)
    return 1;
  const struct ac_interval *r = ac_exchange_at(&w, w.count);
  if (!r || r->ticket.instance != w.assignment.instance ||
      r->ticket.worker != w.assignment.worker ||
      r->ticket.stream != w.assignment.channel || !r->ticket.opened ||
      r->stamp < r->ticket.opened || r->kind != AC_MEASURED ||
      r->target != w.assignment.instance)
    return -1;
  out[8] = r->ticket.request;
  out[9] = r->frame;
  out[10] = r->left;
  out[11] = r->right;
  return 1;
}

#else

#include "service.h"
#include <string.h>
#include <sys/mman.h>

static uint64_t no_clock(void) { return 0; }

int main(int argc, char **argv) {
  if (argc != 3 || strcmp(argv[1], "serve"))
    return ac_managed_main(argc, argv);
  struct stat st;
  if (fstat(STDIN_FILENO, &st) || !S_ISREG(st.st_mode) || st.st_nlink ||
      st.st_size != (off_t)sizeof(struct ac_exchange) ||
      fcntl(STDIN_FILENO, F_SETFD, FD_CLOEXEC))
    return 20;
  struct ac_exchange *p = mmap(NULL, sizeof *p, PROT_READ | PROT_WRITE,
                               MAP_SHARED, STDIN_FILENO, 0);
  if (p == MAP_FAILED)
    return 21;
  const char *sha = releases[0].sha;
  unsigned mask = (1u << 8) | (1u << 16);
  if (ac_host_service() || ac_host_register(NULL, sha, mask, now) ||
      ac_host_register(p, sha, mask, NULL) ||
      ac_host_register(p, sha, mask, no_clock) ||
      ac_host_register(p, "bad", mask, now) ||
      ac_host_register(p, sha, 1u << 4, now) ||
      !ac_host_register(p, sha, mask, now) ||
      ac_host_register(p, sha, mask, now) || !ac_host_service())
    return 22;
  int rc = ac_managed_main(argc, argv);
  struct ac_window w;
  if (p->instance || p->pulse || p->count || ac_exchange_load(p, &w) ||
      munmap(p, sizeof *p))
    return 23;
  return rc;
}
#endif
