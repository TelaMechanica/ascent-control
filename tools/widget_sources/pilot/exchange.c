#include "exchange.h"

_Static_assert(ATOMIC_LLONG_LOCK_FREE == 2 && ATOMIC_LONG_LOCK_FREE == 2,
               "The host requires native atomic counters");

/* Single writer per direction. Every field is sequentially consistent,
 * including fields read during publication. Odd versions are unusable.
 * A reader does no retries. Exhaustion leaves the channel closed. */
static uint64_t writing(_Atomic uint64_t *version) {
  uint64_t current = *version;
  if ((current & 1) || current >= UINT64_MAX - 2) {
    *version = UINT64_MAX;
    return 0;
  }
  *version = current + 1;
  return current + 2;
}

static uint64_t policy(const struct ac_assignment *a) {
  return ((uint64_t)a->revision << 32) | ((uint64_t)a->channel << 16) |
         ((uint64_t)a->axes << 8) | a->weight;
}

void ac_exchange_end(struct ac_exchange *p) {
  if (!p)
    return;
  uint64_t version = writing(&p->publishing);
  p->pulse = p->instance = p->worker = p->settings = p->count = 0;
  for (unsigned i = 0; i < AC_HISTORY; ++i)
    for (unsigned j = 0; j < AC_REPORT_WORDS; ++j)
      p->rows[i][j] = 0;
  if (version)
    p->publishing = version;
}

int ac_exchange_begin(struct ac_exchange *p, const struct ac_assignment *a,
                      uint64_t now) {
  if (!p)
    return 0;
  int active = p->instance != 0;
  ac_exchange_end(p);
  if (active || !a || !a->instance || !a->worker || !a->revision ||
      a->channel < 5 || a->channel > 16 || a->axes > 3 || a->weight > 100 ||
      !now)
    return 0;
  uint64_t version = writing(&p->publishing);
  if (!version)
    return 0;
  p->worker = a->worker;
  p->settings = policy(a);
  p->instance = a->instance;
  p->pulse = now;
  p->publishing = version;
  return 1;
}

int ac_exchange_beat(struct ac_exchange *p, uint64_t now) {
  if (!p || !p->instance || !now || now < p->pulse || !p->publishing ||
      (p->publishing & 1)) {
    ac_exchange_end(p);
    return 0;
  }
  p->pulse = now;
  return 1;
}

int ac_exchange_post(struct ac_exchange *p, const struct ac_interval *v) {
  return ac_exchange_post_at(p, v, 0);
}

int ac_exchange_post_at(struct ac_exchange *p, const struct ac_interval *v,
                        uint64_t received) {
  if (!p || !p->instance || !v || !v->ticket.request ||
      (received && (received < p->pulse || received < v->stamp)) ||
      v->ticket.instance != p->instance || v->ticket.worker != p->worker ||
      !v->ticket.stream || !v->ticket.opened || p->count >= UINT64_MAX - 1 ||
      (v->kind != AC_ENDED && v->kind != AC_SEARCHING &&
       v->kind != AC_MEASURED)) {
    ac_exchange_end(p);
    return 0;
  }
  uint64_t version = writing(&p->publishing);
  if (!version) {
    ac_exchange_end(p);
    return 0;
  }
  uint64_t n = p->count;
  _Atomic uint64_t *w = p->rows[n % AC_HISTORY];
  w[0] = v->ticket.request;
  w[1] = v->ticket.opened;
  w[2] = v->ticket.stream;
  w[3] = v->frame;
  w[4] = v->stamp;
  w[5] = v->target;
  w[6] = ((uint64_t)v->left << 16) | v->right;
  w[7] = v->kind;
  w[8] = received;
  p->count = n + 1;
  p->publishing = version;
  return 1;
}

int ac_exchange_load(const struct ac_exchange *p, struct ac_window *out) {
  if (!out)
    return 0;
  *out = (struct ac_window){0};
  if (!p)
    return 0;
  uint64_t version = p->publishing;
  if (!version || (version & 1))
    return 0;
  uint64_t settings = p->settings;
  struct ac_assignment a = {.instance = p->instance,
                            .worker = p->worker,
                            .revision = (uint32_t)(settings >> 32),
                            .channel = (uint8_t)(settings >> 16),
                            .axes = (uint8_t)(settings >> 8),
                            .weight = (uint8_t)settings};
  if (!a.instance || !a.worker || !a.revision || a.channel < 5 ||
      a.channel > 16 || a.axes > 3 || a.weight > 100 || policy(&a) != settings)
    return 0;
  struct ac_window copy = {.assignment = a,
                           .version = version,
                           .pulse = p->pulse,
                           .count = p->count};
  for (unsigned i = 0; i < AC_HISTORY; ++i) {
    const _Atomic uint64_t *w = p->rows[i];
    uint64_t pair = w[6];
    copy.received[i] = w[8];
    copy.rows[i] = (struct ac_interval){.ticket = {.instance = a.instance,
                                                   .worker = a.worker,
                                                   .request = w[0],
                                                   .opened = w[1],
                                                   .stream = (uint32_t)w[2]},
                                        .frame = w[3],
                                        .stamp = w[4],
                                        .target = w[5],
                                        .left = (uint16_t)(pair >> 16),
                                        .right = (uint16_t)pair,
                                        .kind = (uint8_t)w[7]};
  }
  if (!copy.pulse || copy.count == UINT64_MAX || p->publishing != version)
    return 0;
  *out = copy;
  return 1;
}

const struct ac_interval *ac_exchange_at(const struct ac_window *w,
                                         uint64_t n) {
  if (!w || !w->version || !n || n > w->count || w->count - n >= AC_HISTORY)
    return 0;
  return &w->rows[(n - 1) % AC_HISTORY];
}

int ac_exchange_current(const struct ac_exchange *p, uint64_t version,
                        uint64_t now, uint32_t max_age) {
  if (!p || !version || (version & 1) || !max_age)
    return 0;
  uint64_t pulse = p->pulse;
  return pulse && pulse <= now && now - pulse <= max_age &&
         p->publishing == version;
}

int ac_exchange_select(struct ac_exchange *p, const struct ac_ticket *v) {
  if (!p)
    return 0;
  uint64_t version = writing(&p->requesting);
  if (!version)
    return 0;
  int usable =
      v && v->instance && v->worker && v->request && v->opened && v->stream;
  p->fields[0] = usable ? v->instance : 0;
  p->fields[1] = usable ? v->worker : 0;
  p->fields[2] = usable ? v->request : 0;
  p->fields[3] = usable ? v->opened : 0;
  p->fields[4] = usable ? v->stream : 0;
  p->requesting = version;
  return usable || !v;
}

enum ac_io ac_exchange_next(const struct ac_exchange *p, uint64_t *version,
                            struct ac_ticket *out) {
  if (!p || !out || !version)
    return AC_FAULT;
  *out = (struct ac_ticket){0};
  uint64_t current = p->requesting;
  if (current == UINT64_MAX || current < *version)
    return AC_FAULT;
  if ((current & 1) || current == *version)
    return AC_EMPTY;
  struct ac_ticket t = {.instance = p->fields[0],
                        .worker = p->fields[1],
                        .request = p->fields[2],
                        .opened = p->fields[3],
                        .stream = (uint32_t)p->fields[4]};
  if (p->requesting != current)
    return AC_EMPTY;
  *version = current;
  if (!t.request)
    return AC_RESET;
  if (!t.instance || !t.worker || !t.opened || !t.stream)
    return AC_FAULT;
  *out = t;
  return AC_READY;
}
