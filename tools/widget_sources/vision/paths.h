#ifndef ASCENT_VISION_PATHS_H
#define ASCENT_VISION_PATHS_H
#include "approved.h"
#include <fcntl.h>
#include <stdint.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

/* This first integration exposes exactly one registered visual channel. */
#define VISION_BASE "/tmp/ascent-vision-v1"
#define VISION_RUNTIME VISION_BASE "/" VISION_WIDGET
#define VISION_FRAME VISION_RUNTIME "/ascent_" VISION_WIDGET "_frame.bin"
#define VISION_REPORT VISION_RUNTIME "/status"
#define VISION_ACK VISION_BASE "/presentation"
#define VISION_LEASE VISION_BASE "/instance"
#define VISION_SOCKET VISION_BASE "/manager.sock"
#define VISION_ROOT "/usrdata/ascent/widgets/" VISION_WIDGET
#define VISION_STORE VISION_ROOT "/vision-v1"
#define VISION_HIDDEN VISION_ROOT "/vision-hidden-v1"

static inline uint64_t vision_ms(void) {
  struct timespec ts;
  if (clock_gettime(CLOCK_MONOTONIC, &ts) || ts.tv_sec < 0)
    return 0;
  return (uint64_t)ts.tv_sec * 1000u + (uint64_t)ts.tv_nsec / 1000000u;
}

static inline int private_directory(const char *path) {
  struct stat st;
  return !lstat(path, &st) && S_ISDIR(st.st_mode) && st.st_uid == geteuid() &&
         !(st.st_mode & 0077);
}

static inline int private_file(const char *path, off_t limit) {
  for (int attempt = 0; attempt < 3; ++attempt) {
    int fd = open(path, O_RDONLY | O_CLOEXEC | O_NONBLOCK | O_NOFOLLOW);
    if (fd < 0)
      return -1;
    struct stat st;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_uid != geteuid() ||
        st.st_nlink > 1 || (st.st_mode & 0022) || st.st_size < 1 ||
        st.st_size > limit) {
      close(fd);
      return -1;
    }
    if (st.st_nlink == 1)
      return fd;
    /* Atomic publication replaced our open inode. Never consume an
     * unlinked descriptor. A bounded retry reads the new generation. */
    close(fd);
  }
  return -1;
}
#endif
