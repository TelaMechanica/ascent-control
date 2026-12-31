/* Opt-in host service. A launch must already have passed the supervisor's
 * executable, profile and switch checks. A widget receives only the child
 * end of observer.h. The input owner retains exclusive access to its read. */
#ifndef ASCENT_PILOT_HOST_H
#define ASCENT_PILOT_HOST_H
#ifndef AC_MANAGED_INPUT
#error A managed input host build is required.
#endif
#include "exchange.h"
#include "managed.h"
struct ac_host {
  struct ac_exchange *shared;
  struct ac_observer observer;
  uint64_t instance, tick, version, last_request, resetting;
  int ended;
  uint64_t (*clock_us)(void);
};

int ac_host_start(struct ac_host *h, struct ac_exchange *shared,
                  const struct ac_managed_launch *launch, uint64_t now);
int ac_host_step(struct ac_host *h, uint64_t now);
void ac_host_stop(struct ac_host *h);

/* One supervisor registration before serve. The host provides private
 * storage and a common monotonic clock, never an operator-controlled path. */
int ac_host_register(struct ac_exchange *shared, const char *sha256,
                     uint32_t channels, uint64_t (*clock_us)(void));
int ac_host_service(void);
void ac_host_withdraw(void);
int ac_managed_main(int argc, char **argv);
#endif
