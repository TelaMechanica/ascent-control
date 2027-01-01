/* Private descriptors for an approved supervisor build. The standard
 * visual package has no observer binding or input owner. */
#ifndef ASCENT_MANAGED_INPUT_H
#define ASCENT_MANAGED_INPUT_H
#if defined(AC_MANAGED_INPUT) && (defined(AC_SIMULATE_MANAGED) || defined(AC_SIMULATE_CHOICES))
#error Choose one supervisor binding.
#elif !defined(AC_SIMULATE_MANAGED) && !defined(AC_MANAGED_INPUT)
#error This interface requires an explicit managed host build.
#endif
#include <stdint.h>
#include <sys/types.h>

struct ac_managed_launch {
  uint64_t generation, instance;
  unsigned revision, channel;
  int fd;
  pid_t pid;
#if defined(AC_SIMULATE_CHOICES) || defined(AC_MANAGED_INPUT)
  unsigned axes, weight;
  uint64_t nonce;
#endif
};
/* Register once, in the trusted host, before any launch. The
 * supervisor owns the descriptor. The owner may borrow it from start
 * until stop returns. Stop must synchronously revoke and finish using
 * it even after a partially failed start. No callbacks from the child. */
struct ac_managed_owner {
  int (*start)(const struct ac_managed_launch *launch);
  void (*stop)(void);
};
int ac_managed_register(const char *sha256, uint32_t channels,
                    const struct ac_managed_owner *owner);

#if defined(AC_SIMULATE_CHOICES) || defined(AC_MANAGED_INPUT)
/* One verified launch only. The observer gets no settings or permission to
 * change them. The manager reads the choice after a verified start. */
struct ac_managed_choices {
  uint64_t nonce;
  unsigned revision, channel, axes, weight;
};
int ac_managed_read(const char *sha256, struct ac_managed_choices *out);
int ac_managed_apply(const char *sha256, const struct ac_managed_choices *request,
                 int release, int (*restart)(int release));
#endif

/* Called only by the supervisor and its child immediately before exec. */
int ac_managed_prepare(const char *sha256, unsigned revision, unsigned channel);
char *ac_managed_argument(void);
int ac_managed_inherit(void);
void ac_managed_parent(pid_t pid);
int ac_managed_ready(pid_t pid, uint64_t instance);
void ac_managed_detach(void);
int ac_managed_before_reap(pid_t pid);
#ifdef AC_SIMULATE_MANAGED
/* Source compatibility for earlier simulator callers. */
#define ac_lab_apply ac_managed_apply
#define ac_lab_argument ac_managed_argument
#define ac_lab_before_reap ac_managed_before_reap
#define ac_lab_choices ac_managed_choices
#define ac_lab_detach ac_managed_detach
#define ac_lab_inherit ac_managed_inherit
#define ac_lab_launch ac_managed_launch
#define ac_lab_owner ac_managed_owner
#define ac_lab_parent ac_managed_parent
#define ac_lab_prepare ac_managed_prepare
#define ac_lab_read ac_managed_read
#define ac_lab_ready ac_managed_ready
#define ac_lab_register ac_managed_register
#endif
#endif
