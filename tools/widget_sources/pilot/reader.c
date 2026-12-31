#include "reader.h"
#include <errno.h>

ptrdiff_t ac_reader_receive(ac_read_source original, void *source,
                            struct ac_side *owner, void *buffer,
                            size_t capacity, enum ac_decision *decision) {
  if (!original) {
    ac_side_detach(owner);
    if (decision)
      *decision = AC_DISABLED;
    errno = EINVAL;
    return -1;
  }
  ptrdiff_t size = original(source, buffer, capacity);
  return ac_reader_complete(owner, buffer, capacity, size, decision);
}

ptrdiff_t ac_reader_complete(struct ac_side *owner, void *buffer,
                             size_t capacity, ptrdiff_t size,
                             enum ac_decision *decision) {
  int error = errno;
  enum ac_decision outcome = AC_DISABLED;
  if (owner && owner->session) {
    if (size > 0 && (size_t)size <= capacity && (size_t)size <= AC_READ_LIMIT &&
        buffer) {
      outcome = ac_side_read(owner, buffer, (size_t)size);
    } else if (size < 0 &&
               (error == EINTR || error == EAGAIN || error == EWOULDBLOCK)) {
      /* No data was consumed. Idle deadlines are owned by ac_side_tick. */
      outcome = AC_BYPASS;
    } else {
      ac_side_detach(owner);
      outcome = AC_DROPPED;
    }
  }
  if (decision)
    *decision = outcome;
  errno = error;
  return size;
}
