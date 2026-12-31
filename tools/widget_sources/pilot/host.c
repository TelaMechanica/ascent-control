#include "host.h"

void ac_host_stop(struct ac_host *h) {
  if (!h)
    return;
  if (h->shared)
    ac_exchange_end(h->shared);
  *h = (struct ac_host){0};
}

static int stop(struct ac_host *h) {
  ac_host_stop(h);
  return 0;
}

int ac_host_start(struct ac_host *h, struct ac_exchange *p,
                  const struct ac_managed_launch *v, uint64_t now) {
  if (!h || h->shared || !p || !v || !v->generation || !v->nonce ||
      !v->revision || v->pid <= 1 || v->fd < 3 || !v->instance ||
      v->channel < 5 || v->channel > 16 || v->axes > 3 || v->weight > 100 ||
      !now || !ac_observer_owner(&h->observer, v->fd, v->pid) ||
      ac_observer_poll(&h->observer) != AC_EMPTY) {
    ac_exchange_end(p);
    return stop(h);
  }
  h->shared = p;
  h->instance = v->instance;
  h->version = p->requesting;
  h->tick = now;
  struct ac_assignment a = {.instance = v->instance,
                            .worker = (uint64_t)v->pid,
                            .revision = v->revision,
                            .channel = (uint8_t)v->channel,
                            .axes = (uint8_t)v->axes,
                            .weight = (uint8_t)v->weight};
  if ((h->version & 1) || !ac_exchange_begin(p, &a, now))
    return stop(h);
  return 1;
}

static int step(struct ac_host *h, uint64_t now) {
  struct ac_observer *o = &h->observer;
  if (h->resetting) {
    if (now - h->resetting > 35000)
      return 0;
    enum ac_io rc = ac_observer_drain(o);
    if (rc == AC_READY) {
      h->resetting = 0;
      h->ended = 0;
    } else if (rc != AC_DISCARDED && rc != AC_EMPTY)
      return 0;
    return 1;
  }
  struct ac_ticket t;
  uint64_t version = h->version;
  enum ac_io cmd = ac_exchange_next(h->shared, &version, &t);
  if (cmd == AC_FAULT)
    return 0;
  if (cmd != AC_EMPTY) {
    if (o->active.request) {
      if (ac_observer_revoke(o) != AC_READY)
        return 0;
      h->resetting = now;
      /* A new grant cannot overtake the reset acknowledgement. */
      if (cmd == AC_RESET)
        h->version = version;
      return 1;
    }
    h->version = version;
    if (cmd == AC_RESET || t.instance != h->instance)
      return ac_observer_poll(o) == AC_EMPTY;
    if (t.worker != (uint64_t)o->peer || t.request <= h->last_request ||
        !t.opened || t.opened > now || now - t.opened > 45000 ||
        ac_observer_poll(o) != AC_EMPTY || ac_observer_issue(o, &t) != AC_READY)
      return 0;
    h->last_request = t.request;
    h->ended = 0;
    return 1;
  }

  struct ac_interval sample;
  enum ac_io rc = ac_observer_take(o, &sample);
  if (rc == AC_EMPTY)
    return 1;
  if (rc != AC_READY || h->ended)
    return 0;
  enum ac_io queued = ac_observer_poll(o);
  if (queued == AC_READY) {
    /* A worker can independently end its request immediately after a
     * picture, before the owner publishes reset. Supersede that picture
     * atomically with the verified end. Never publish both or drain an
     * arbitrary backlog. Only a fresh request can resume observations. */
    if (sample.kind == AC_ENDED ||
        ac_observer_take(o, &sample) != AC_READY ||
        sample.kind != AC_ENDED || ac_observer_poll(o) != AC_EMPTY)
      return 0;
  } else if (queued != AC_EMPTY)
    return 0;
  h->ended = sample.kind == AC_ENDED;
  uint64_t accepted = h->clock_us ? h->clock_us() : now;
  if (accepted < now)
    return 0;
  return ac_exchange_post_at(h->shared, &sample, accepted);
}

int ac_host_step(struct ac_host *h, uint64_t now) {
  if (!h || !h->shared || !h->instance || h->shared->instance != h->instance ||
      !now || now < h->tick || !step(h, now) ||
      !ac_exchange_beat(h->shared, now))
    return stop(h);
  h->tick = now;
  return 1;
}

static struct {
  struct ac_host host;
  struct ac_exchange *shared;
  uint64_t (*clock_us)(void);
} service;

static int start(const struct ac_managed_launch *v) {
  if (!ac_host_start(&service.host, service.shared, v, service.clock_us()))
    return 0;
  service.host.clock_us = service.clock_us;
  return 1;
}

void ac_host_withdraw(void) { ac_host_stop(&service.host); }

int ac_host_register(struct ac_exchange *shared, const char *sha256,
                     uint32_t channels, uint64_t (*clock_us)(void)) {
  const struct ac_managed_owner owner = {start, ac_host_withdraw};
  if (service.shared || !shared || shared->instance || !clock_us ||
      !clock_us() || !ac_managed_register(sha256, channels, &owner))
    return 0;
  service.shared = shared;
  service.clock_us = clock_us;
  return 1;
}

int ac_host_service(void) {
  if (!service.shared)
    return 0;
  if (!service.host.shared)
    return 1;
  return ac_host_step(&service.host, service.clock_us());
}
