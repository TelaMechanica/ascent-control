/* Private descriptors for a Linux test build of the visual supervisor.
 * This header and its implementation are excluded from the host kit. */
#ifndef ASCENT_MANAGED_LAB_H
#define ASCENT_MANAGED_LAB_H
#ifndef AC_SIMULATE_MANAGED
#error This interface requires an explicit simulation build.
#endif
#include <stdint.h>
#include <sys/types.h>

struct ac_lab_launch {
  uint64_t generation, instance;
  unsigned revision, channel;
  int fd;
  pid_t pid;
#ifdef AC_SIMULATE_CHOICES
  unsigned axes, weight;
  uint64_t nonce;
#endif
};
/* Register once, in the trusted test host, before any launch. The
 * supervisor owns the descriptor. The owner may borrow it from start
 * until stop returns. Stop must synchronously revoke and finish using
 * it even after a partially failed start. No callbacks from the child. */
struct ac_lab_owner {
  int (*start)(const struct ac_lab_launch *launch);
  void (*stop)(void);
};
int ac_lab_register(const char *sha256, uint32_t channels,
                    const struct ac_lab_owner *owner);

#ifdef AC_SIMULATE_CHOICES
/* One test launch only. The observer gets no settings or permission to
 * change them. The manager reads the choice after a verified start. */
struct ac_lab_choices {
  uint64_t nonce;
  unsigned revision, channel, axes, weight;
};
int ac_lab_read(const char *sha256, struct ac_lab_choices *out);
int ac_lab_apply(const char *sha256, const struct ac_lab_choices *request,
                 int release, int (*restart)(int release));
#endif

/* Called only by the supervisor and its child immediately before exec. */
int ac_lab_prepare(const char *sha256, unsigned revision, unsigned channel);
char *ac_lab_argument(void);
int ac_lab_inherit(void);
void ac_lab_parent(pid_t pid);
int ac_lab_ready(pid_t pid, uint64_t instance);
void ac_lab_detach(void);
int ac_lab_before_reap(pid_t pid);
#endif
