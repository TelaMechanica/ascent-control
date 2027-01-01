#ifndef ASCENT_VISION_SERVICE_H
#define ASCENT_VISION_SERVICE_H
#include "paths.h"
#include <stddef.h>
#define ACTIVE VISION_STORE "/worker"
#define STAGED VISION_STORE "/transition"
#define MAX_WORKER (2 * 1024 * 1024)
#define MAX_REPLY 384

/* Ordered by release version. Each executable digest identifies exactly one
 * release. The host bundle checks these pins against the desktop registry. */
struct release {
  const char *version;
  size_t bytes;
  const char *sha;
  unsigned aux_mask;
};
struct switch_config {
  unsigned revision, channel;
};
int read_switch(int index, struct switch_config *out);
int store_switch(int index, unsigned expected, unsigned channel);
int valid_switch(int index, unsigned channel);
extern const struct release releases[];
extern const size_t release_count;
/* An index is nonnegative, -1 is absent, -2 is invalid. */
int release_index(const char *version);
int current_index(const char *path);
int check_store(int create);
int hidden(void);
int set_hidden(int hide);
typedef ssize_t (*vision_receive)(void *context, void *buffer, size_t length);
int stage(int wanted, vision_receive receive, void *context);
int switch_worker(int current);
int discard(const char *path, int expected);
int write_all(int fd, const void *data, size_t size);
int launch(int expected);
int stop_worker(void);
int inspect_worker(void);
int running_release(void);
const char *display_state(void);
int report(char *line, const char *profile);
#endif
