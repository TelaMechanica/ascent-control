/* The active, hash-identified executable is also the startup selection.
 * A transition contains either the staged release or the previous release.
 * Unknown bytes are never launched, overwritten, or removed. */
#define _GNU_SOURCE
#include "service.h"
#include <dirent.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <sys/wait.h>

const struct release releases[] = VISION_RELEASES;
const size_t release_count = sizeof releases / sizeof *releases;

int valid_switch(int index, unsigned channel) {
  return index >= 0 && (size_t)index < release_count &&
         releases[index].aux_mask &&
         (!channel || (channel >= 5 && channel <= 16 &&
                       (releases[index].aux_mask & (1u << channel))));
}

int release_index(const char *version) {
  if (!strcmp(version, "-"))
    return -1;
  for (size_t i = 0; i < release_count; ++i)
    if (!strcmp(version, releases[i].version))
      return (int)i;
  return -2;
}

int write_all(int fd, const void *data, size_t size) {
  const unsigned char *p = data;
  while (size) {
    ssize_t n = write(fd, p, size);
    if (n < 0 && errno == EINTR)
      continue;
    if (n <= 0)
      return 0;
    p += n;
    size -= (size_t)n;
  }
  return 1;
}

static int hash(int fd, char out[65]) {
  int pair[2];
  if (pipe2(pair, O_CLOEXEC))
    return 0;
  pid_t pid = fork();
  if (!pid) {
    if (dup2(fd, STDIN_FILENO) < 0 || dup2(pair[1], STDOUT_FILENO) < 0)
      _exit(1);
    char *argv[] = {"sha256sum", NULL}, *env[] = {"LC_ALL=C", NULL};
    execve("/usr/bin/sha256sum", argv, env);
    execve("/bin/sha256sum", argv, env);
    _exit(1);
  }
  close(pair[1]);
  size_t count = 0;
  while (pid > 0 && count < 65) {
    ssize_t n = read(pair[0], out + count, 65 - count);
    if (n < 0 && errno == EINTR)
      continue;
    if (n <= 0)
      break;
    count += (size_t)n;
  }
  close(pair[0]);
  int status;
  if (pid < 0)
    return 0;
  pid_t done;
  do {
    done = waitpid(pid, &status, 0);
  } while (done < 0 && errno == EINTR);
  if (done != pid || !WIFEXITED(status) || WEXITSTATUS(status) || count != 65 ||
      out[64] != ' ')
    return 0;
  out[64] = 0;
  return 1;
}

int current_index(const char *path) {
  struct stat a, b;
  if (lstat(path, &a))
    return errno == ENOENT ? -1 : -2;
  if (!S_ISREG(a.st_mode) || (a.st_mode & 07777) != 0500)
    return -2;
  int fd = private_file(path, MAX_WORKER);
  char actual[65];
  if (fd < 0)
    return -2;
  int ok = !fstat(fd, &b) && a.st_ino == b.st_ino && a.st_dev == b.st_dev &&
           hash(fd, actual);
  close(fd);
  if (ok)
    for (size_t i = 0; i < release_count; ++i)
      if ((size_t)a.st_size == releases[i].bytes &&
          !strcmp(actual, releases[i].sha))
        return (int)i;
  return -2;
}

/* Check parent identities one component at a time. Existing settings outside
 * the managed directory are not part of the executable inventory. */
int check_store(int create) {
  char path[] = VISION_STORE;
  struct stat st;
  for (char *p = path + 1;; ++p) {
    if (*p != '/' && *p)
      continue;
    char sep = *p;
    *p = 0;
    if (lstat(path, &st)) {
      if (errno != ENOENT)
        return 0;
      if (!create)
        return 1;
      if (!strcmp(path, "/usrdata") || mkdir(path, 0700) || lstat(path, &st))
        return 0;
    }
    if (!S_ISDIR(st.st_mode) || st.st_uid != geteuid() || (st.st_mode & 0022))
      return 0;
    if (!sep)
      break;
    *p = sep;
  }
  if (!private_directory(path))
    return 0;
  DIR *d = opendir(path);
  if (!d)
    return 0;
  int ok = 1;
  struct dirent *ent;
  errno = 0;
  while ((ent = readdir(d)) != NULL)
    if (strcmp(ent->d_name, ".") && strcmp(ent->d_name, "..") &&
        strcmp(ent->d_name, "worker") && strcmp(ent->d_name, "transition"))
      ok = 0;
  int error = errno;
  return !closedir(d) && !error && ok;
}

static int sync_store(void) {
  int fd = open(VISION_STORE, O_DIRECTORY | O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
  if (fd < 0)
    return 0;
  int ok = !fsync(fd);
  return !close(fd) && ok;
}

/* A single writer holds the service lock. Keep preferences separate from
 * the replaceable worker. A different executable starts unassigned. */
#define SWITCH_RECORD VISION_ROOT "/vision-switch-v1"
#define SWITCH_FORMAT "aux-v1 %s %010u %02u %02u\n"

int read_switch(int index, struct switch_config *out) {
  *out = (struct switch_config){0};
  if (!valid_switch(index, 0))
    return 0;
  struct stat before, after;
  if (lstat(SWITCH_RECORD, &before))
    return errno == ENOENT;
  if (!S_ISREG(before.st_mode) || (before.st_mode & 07777) != 0600)
    return 0;
  int fd = private_file(SWITCH_RECORD, 95);
  if (fd < 0)
    return 0;
  char data[96], canonical[96], sha[65];
  unsigned rev, channel, inverse;
  ssize_t bytes = read(fd, data, sizeof data);
  int ok = bytes > 0 && bytes < (ssize_t)sizeof data &&
           bytes == before.st_size && !fstat(fd, &after) &&
           after.st_dev == before.st_dev && after.st_ino == before.st_ino;
  if (close(fd) || !ok)
    return 0;
  data[bytes] = 0;
  if (sscanf(data, "aux-v1 %64[0-9a-f] %10u %2u %2u", sha, &rev, &channel,
             &inverse) != 4 ||
      strlen(sha) != 64 || !rev || rev > 2147483647u || channel > 16 ||
      inverse != 16 - channel ||
      snprintf(canonical, sizeof canonical, SWITCH_FORMAT, sha, rev, channel,
               inverse) != bytes ||
      memcmp(canonical, data, (size_t)bytes))
    return 0;
  out->revision = rev;
  if (!strcmp(sha, releases[index].sha))
    out->channel = channel;
  return valid_switch(index, out->channel);
}

int store_switch(int index, unsigned expected, unsigned channel) {
  struct switch_config prior, actual;
  if (!valid_switch(index, channel) || expected >= 2147483647u ||
      !read_switch(index, &prior) || prior.revision != expected ||
      prior.channel == channel)
    return 0;
  char tmp[] = SWITCH_RECORD ".new-XXXXXX", line[96];
  int n = snprintf(line, sizeof line, SWITCH_FORMAT, releases[index].sha,
                   expected + 1, channel, 16 - channel);
  if (n <= 0 || n >= (int)sizeof line)
    return 0;
  int fd = mkstemp(tmp);
  if (fd < 0)
    return 0;
  int ok = !fchmod(fd, 0600) && write_all(fd, line, (size_t)n) && !fsync(fd);
  if (close(fd) || !ok || rename(tmp, SWITCH_RECORD)) {
    unlink(tmp);
    return 0;
  }
  fd = open(VISION_ROOT, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
  if (fd < 0)
    return 0;
  ok = !fsync(fd);
  return !close(fd) && ok && read_switch(index, &actual) &&
         actual.revision == expected + 1 && actual.channel == channel;
}

/* The display preference is outside the removable executable inventory. */
int hidden(void) {
  struct stat st;
  if (lstat(VISION_HIDDEN, &st))
    return errno == ENOENT ? 0 : -1;
  return S_ISREG(st.st_mode) && st.st_uid == geteuid() && st.st_nlink == 1 &&
                 (st.st_mode & 07777) == 0600 && !st.st_size
             ? 1
             : -1;
}

int set_hidden(int hide) {
  if (!check_store(0) || hidden() != !hide)
    return 0;
  if (hide) {
    int fd = open(VISION_HIDDEN,
                  O_WRONLY | O_EXCL | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (fd < 0)
      return 0;
    int ok = !fsync(fd);
    unlink(VISION_LEASE);
    if (close(fd) || !ok)
      return 0;
  } else if (unlink(VISION_HIDDEN))
    return 0;
  int dir = open(VISION_ROOT, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
  if (dir < 0)
    return 0;
  int ok = !fsync(dir);
  return !close(dir) && ok && hidden() == hide;
}

int stage(int wanted, vision_receive receive, void *context) {
  if (!receive || wanted < 0 || (size_t)wanted >= release_count ||
      !check_store(1))
    return 0;
  /* Until every byte and the sender's terminal marker have been verified,
   * the file has no name. A service crash must not leave an unknown partial
   * "transition" that prevents inventory or restart of the old release. */
  int out =
      open(VISION_STORE, O_TMPFILE | O_CLOEXEC | O_RDWR | O_NOFOLLOW, 0600);
  if (out < 0)
    return 0;
  char buf[8192];
  size_t left = releases[wanted].bytes;
  while (left) {
    size_t limit = left > sizeof buf ? sizeof buf : left;
    ssize_t n = receive(context, buf, limit);
    if (n <= 0 || (size_t)n > limit || !write_all(out, buf, (size_t)n))
      break;
    left -= (size_t)n;
  }
  char digest[65], source[64];
  snprintf(source, sizeof source, "/proc/self/fd/%d", out);
  int linked = !left && receive(context, buf, 1) == 1 && buf[0] == 'K' &&
               receive(context, buf, 1) == 0 && lseek(out, 0, SEEK_SET) == 0 &&
               hash(out, digest) && !strcmp(digest, releases[wanted].sha) &&
               !fchmod(out, 0500) && !fsync(out) &&
               !linkat(AT_FDCWD, source, AT_FDCWD, STAGED, AT_SYMLINK_FOLLOW);
  /* linkat never replaces another writer's file. If the link succeeded
   * but a later check fails, preserve the verified bytes for recovery. */
  return !close(out) && linked && current_index(STAGED) == wanted &&
         sync_store();
}

int switch_worker(int current) {
  /* On systems lacking atomic exchange, leave the previous release intact. */
  unsigned flags = current < 0 ? 1u : 2u; /* NOREPLACE or EXCHANGE */
  return !syscall(SYS_renameat2, AT_FDCWD, STAGED, AT_FDCWD, ACTIVE, flags) &&
         sync_store();
}

int discard(const char *path, int expected) {
  return expected >= 0 && current_index(path) == expected && !unlink(path) &&
         sync_store();
}
