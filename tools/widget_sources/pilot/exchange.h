/* In-process or process-shared host memory. The trusted service allocates a
 * new, zeroed, private instance per pair of owners. Never map this into a
 * widget. The only data flowing toward the supervisor is a selection ticket.
 * The input owner stays on its original call stack and never waits. */
#ifndef ASCENT_INPUT_EXCHANGE_H
#define ASCENT_INPUT_EXCHANGE_H
#include "observer.h"
#include <stdatomic.h>

enum { AC_HISTORY = 4, AC_REPORT_WORDS = 9, AC_REQUEST_WORDS = 5 };
struct ac_exchange {
  _Atomic uint64_t publishing, pulse, instance, worker, settings, count;
  _Atomic uint64_t rows[AC_HISTORY][AC_REPORT_WORDS];
  _Atomic uint64_t requesting, fields[AC_REQUEST_WORDS];
};

struct ac_assignment {
  uint64_t instance, worker;
  uint32_t revision;
  uint8_t channel, axes, weight;
};

struct ac_window {
  struct ac_assignment assignment;
  uint64_t version, count, pulse;
  struct ac_interval rows[AC_HISTORY];
  uint64_t received[AC_HISTORY];
};

/* Only the verified supervisor can publish. Revoke before changing or
 * releasing anything, even on failed startup. No renewal after revoke. */
int ac_exchange_begin(struct ac_exchange *p, const struct ac_assignment *a,
                      uint64_t now);
int ac_exchange_beat(struct ac_exchange *p, uint64_t now);
void ac_exchange_end(struct ac_exchange *p);
int ac_exchange_post(struct ac_exchange *p, const struct ac_interval *v);

/* This optional time comes from the trusted supervisor after validating
 * the report. An untimed report has no earlier receipt guarantee. */
int ac_exchange_post_at(struct ac_exchange *p, const struct ac_interval *v,
                        uint64_t received);

/* A reader which missed an interval or has no consistent snapshot
 * withdraws its request. Check the version again at the point of use. */
int ac_exchange_load(const struct ac_exchange *p, struct ac_window *out);
int ac_exchange_current(const struct ac_exchange *p, uint64_t version,
                        uint64_t now, uint32_t max_age);
const struct ac_interval *ac_exchange_at(const struct ac_window *w, uint64_t n);

/* The reader is the only ticket writer. A zero ticket revokes the
 * selection. An unstable snapshot must never be treated as a grant. */
int ac_exchange_select(struct ac_exchange *p, const struct ac_ticket *value);
enum ac_io ac_exchange_next(const struct ac_exchange *p, uint64_t *version,
                            struct ac_ticket *out);
#endif
