/* In-process contract for the simulated owner of one side input.
 * Compile this into the owner fixture only. There is no serial endpoint,
 * worker callback, proxy, output queue or standalone transmitter here. */
#ifndef ASCENT_PILOT_H
#define ASCENT_PILOT_H
#include <stddef.h>
#include <stdint.h>

enum { AC_ROLL = 1, AC_YAW = 2 };
enum ac_scale { AC_PACKED_TICKS, AC_AFTER_DEADBAND };
/* AC_STARTING can only identify a verified worker waiting for its first
 * picture. All other observation fields except worker and kind must be zero. */
enum ac_observation { AC_WAIT, AC_TRACK, AC_RELEASE, AC_STARTING };
enum ac_decision {
  AC_DISABLED,
  AC_BYPASS,
  AC_OFF,
  AC_TRAIN,
  AC_NEED_LOW,
  AC_WAITING,
  AC_SELECTED,
  AC_UNCHANGED,
  AC_ADJUSTED,
  AC_DROPPED,
  AC_PENDING /* A staged change has no effect until owner confirmation. */
};

/* Owner-only data. Channel numbering starts at one. Times use monotonic
 * microseconds. Only the conventional roll 1 and yaw 4 mapping is supported.
 * The default zero policy cannot authorize anything. */
struct ac_policy {
  uint64_t worker;
  uint32_t channel_mask;
  uint32_t max_input_age, max_frame_age, max_hold;
  /* Zero disables the optional wait for the first frame after high. */
  uint32_t max_start_wait;
  uint16_t roll_cap, yaw_cap, manual_override;
  uint16_t low_us, high_us, roll_deadband_us, yaw_deadband_us;
  uint8_t channel, axes, weight;
  /* Experiment only. Zero leaves opposing effective pilot input intact. */
  uint8_t soften_opposition;
  /* Owner only. The default scales packed ticks. The optional mode uses
   * the reachable PWM outside an independently verified neutral band.
   * Neither mode may exceed the weighted packed tick cap. */
  uint8_t scale;
  /* Optional bound on independent signal evidence for a slower source.
   * Zero keeps the input deadline. Never renew on a channel delivery. */
  uint32_t max_signal_age;
};

struct ac_input {
  uint64_t sequence, stamp;
  uint32_t generation;
  /* Only an independent stream parser may confirm that the complete read
   * starts and ends on packet boundaries, including after a split. */
  uint8_t source_verified, worker_verified, framed, cancel;
};

/* This is the only worker-supplied value. It cannot define a pilot vector,
 * axis limits, weight, switch assignment, clock origin or radio protocol.
 * Signed requests are in thousandths of the owner's available range. */
struct ac_observation_sample {
  uint64_t worker, target, frame, stamp;
  int16_t roll, yaw;
  uint8_t axes, kind;
};

struct ac_pilot {
  struct ac_policy policy;
  struct ac_observation_sample last;
  uint64_t clock, sequence, stamp, high, last_rc;
  uint32_t generation;
  uint8_t enabled, seen_low, confirmed, manual_axes, starting;
};

/* Reinitialization always forgets authorization. */
int ac_pilot_init(struct ac_pilot *s, const struct ac_policy *policy);
void ac_pilot_cancel(struct ac_pilot *s);

/* Optional event in the single-threaded simulator. Only after selection,
 * the owner may report one newly received, verified observation before
 * the next input. No bytes or pilot settings are accepted. Returns one
 * for an updated observation. A rejected active update ends the request. */
int ac_pilot_observe(struct ac_pilot *s, uint64_t now, uint32_t generation,
                     int worker_verified,
                     const struct ac_observation_sample *sample);

/* Exactly one existing successful owner read. All statuses preserve length.
 * Only AC_ADJUSTED can change bytes in the private fixture buffer. */
enum ac_decision ac_pilot_read(struct ac_pilot *s, uint64_t now,
                               const struct ac_input *input,
                               const struct ac_observation_sample *sample,
                               uint8_t *bytes, size_t count);

#endif
