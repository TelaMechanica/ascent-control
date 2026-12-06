"""Bounded MAX clock synchronization over an already authenticated channel."""
import re
import time

from .service_access import AccessDenied

_BOOT = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
_MIN_EPOCH = 1767225600  # 2026-01-01 UTC: reject obviously unset PC clocks.
_MAX_EPOCH = 2145916800  # 2038-01-01 UTC: receiver uses a 32-bit-compatible clock.
_READ = ('set -e; cat /proc/sys/kernel/random/boot_id; date -u +%s; '
         'cat /sys/class/rtc/rtc0/since_epoch')


def _snapshot(execute, check):
    check()
    result = execute(_READ, 10)
    check()
    if result.get('rc') != 0:
        raise AccessDenied('RECEIVER_CLOCK_READ_UNAVAILABLE')
    fields = result.get('stdout', '').splitlines()
    if (len(fields) != 3 or not _BOOT.fullmatch(fields[0])
            or any(not re.fullmatch(r'[0-9]{1,11}', value) for value in fields[1:])):
        raise AccessDenied('RECEIVER_CLOCK_READ_INVALID')
    return fields[0], int(fields[1]), int(fields[2])


def sync_max_clock(execute, check, *, now=time.time):
    """Sync UTC and RTC, returning verified status; never infer cold-boot retention.

    ``execute`` is an authenticated, receiver-bound SSH operation. The caller
    serializes mutations and binds the selection for the lifetime of this call.
    A system write may succeed even if an RTC write or a later check fails.
    """
    host_epoch = int(now())
    if not _MIN_EPOCH <= host_epoch < _MAX_EPOCH:
        raise AccessDenied('PC_CLOCK_UNTRUSTED')
    boot, system, rtc = _snapshot(execute, check)
    if abs(system - host_epoch) <= 5 and abs(rtc - host_epoch) <= 5:
        return {'state': 'synchronized', 'rtc_retention': 'unverified'}
    write_epoch = int(now())
    if not _MIN_EPOCH <= write_epoch < _MAX_EPOCH or abs(write_epoch - host_epoch) > 30:
        raise AccessDenied('PC_CLOCK_UNTRUSTED')
    # Both substitutions are bounded: boot is an exact validated UUID and time
    # is an internally generated integer, never caller-supplied shell text.
    command = (
        "set -e; [ \"$(cat /proc/sys/kernel/random/boot_id)\" = '" + boot + "' ]; "
        "busybox date -u -s @" + str(write_epoch) + " >/dev/null; "
        "busybox hwclock -w -u >/dev/null; "
        "[ \"$(cat /proc/sys/kernel/random/boot_id)\" = '" + boot + "' ]; "
        "printf 'CLOCK_WRITE_COMPLETE\\n'"
    )
    check()
    try:
        result = execute(command, 15)
        check()
    except Exception:
        # Execution may already have stepped the system clock. Do not retry an
        # unknown outcome automatically, even if the channel disappeared.
        raise AccessDenied('RECEIVER_CLOCK_WRITE_UNCONFIRMED') from None
    if result.get('rc') != 0 or result.get('stdout') != 'CLOCK_WRITE_COMPLETE\n':
        raise AccessDenied('RECEIVER_CLOCK_WRITE_UNCONFIRMED')
    try:
        boot_after, system, rtc = _snapshot(execute, check)
        host_after = int(now())
    except Exception:
        raise AccessDenied('RECEIVER_CLOCK_READBACK_UNCONFIRMED') from None
    if (boot_after != boot or not _MIN_EPOCH <= host_after < _MAX_EPOCH
            or abs(host_after - write_epoch) > 30
            or abs(system - host_after) > 10 or abs(rtc - host_after) > 10):
        raise AccessDenied('RECEIVER_CLOCK_READBACK_UNCONFIRMED')
    return {'state': 'synchronized', 'rtc_retention': 'unverified'}
