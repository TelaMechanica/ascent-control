/* Managed input reader for hosts that own the existing source call.
 * No path, descriptor, packet queue or transport is exposed to a widget. */
#ifndef ASCENT_SIDE_READER_H
#define ASCENT_SIDE_READER_H
#include "side.h"

typedef ptrdiff_t (*ac_read_source)(void *source, void *buffer, size_t count);

/* The host supplies its normal input operation and a private owner.
 * The source is invoked once even if the owner is offline or disabled.
 * The original count and error state are returned to the calling host.
 * The host must not dispatch another buffer or use the status as a length. */
ptrdiff_t ac_reader_receive(ac_read_source original, void *source,
                            struct ac_side *owner, void *buffer,
                            size_t capacity, enum ac_decision *decision);
/* Equivalent completion point for a host which already owns the read.
 * Call once after preserving the original for passive observers and
 * before dispatch. Preserve errno from the original call on entry. */
ptrdiff_t ac_reader_complete(struct ac_side *owner, void *buffer,
                             size_t capacity, ptrdiff_t size,
                             enum ac_decision *decision);
#endif
