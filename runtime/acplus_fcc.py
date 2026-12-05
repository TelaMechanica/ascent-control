"""Private AC+ adapter for the established vendor regional-mode setter.

Family-aware. Two receiver families are supported, each with its own stock
value and write mechanism, selected by exact identity:

  * MAX WF (Ascent-VRX-Max-V2.2-10.0 / 19.2.4): the shipped vendor SD-file
    setter (Ascent_std.txt), stock bb_stb = 0.
  * VRX Pro (V3.0-* / 18.21.10): a DIRECT fact_env write, stock bb_stb = 4.
    The Pro's SD crack refuses value 7, so the SD setter cannot unlock it.

Everything else (review token, host-key fingerprint pinning, boot-id readback,
pending-request capacity, the write/reboot acknowledgement gates) is identical
across families.
"""
from dataclasses import dataclass
import re
import secrets
import time

import caddx_fcc_unlock as vendor
from ascent_core.service_access import AccessDenied
from ascent_core.service_records import host_key_fingerprint


@dataclass(frozen=True)
class _Family:
    # off: the stock bb_stb for this family; mechanism: 'sd' | 'fact_env'.
    # stock_verified: False when `off` is a safe assumption, not a hardware-read
    # fact -- the restore path still locks (gate is strictly ==7), but the exact
    # stock value is unconfirmed, so the UI must say so.
    off: int
    mechanism: str
    stock_verified: bool = True


def _family_for(target):
    """The supported FCC family for this receiver, or None.

    MATCHED ON DEVICE + HARDWARE BOARD + FIRMWARE **FAMILY PREFIX** -- NOT the exact
    firmware version. The FCC mechanism (which bb_stb field, the SD setter vs a direct
    fact_env write, the stock value) is a property of the HARDWARE FAMILY, not the
    firmware number. A Caddx firmware bump on the same hardware (19.2.4 -> 19.2.17 -> the
    next one) must therefore NOT disqualify the unit -- that pinning was the bug the
    operator kept hitting. The hardware string does not change across a firmware update,
    so it stays the anchor; only the version-bearing firmware tail is matched by family
    prefix. Everything else fails closed -- compatibility is never inferred from a family
    name alone, and a different device_name or hardware board still resolves to None.
    """
    dn = target.device_name
    hw = str(target.hardware or '')
    fw = str(target.firmware or '')
    # MAX WF: the shipped vendor SD setter (Ascent_std.txt), stock bb_stb 0. Any Max firmware.
    if dn == 'Ascent_VRX_max_WF' and hw == 'Ascent-VRX-Max-V2.2-10.0' and fw.startswith('Ascent_VRX_Max_'):
        return _Family(vendor.BB_STB_OFF, 'sd')
    # VRX Pro V3.0: direct fact_env write, stock bb_stb 4 (its SD crack refuses 7). Any Pro firmware.
    if dn == 'Ascent_VRX_pro' and hw.startswith('Ascent-VRX-Pro-V3.0-') and fw.startswith('Ascent_VRX_Pro_'):
        return _Family(vendor.BB_STB_PRO_OFF, 'fact_env')
    # Classic / Gnd485: direct fact_env write (no SD setter), same bb_stb field + ==7 gate
    # enforced in ar_ldy_gnd. Enable (=7) is static-confirmed; stock value HW-unverified.
    # Any Gnd firmware.
    if dn == 'Ascent_VRX' and hw == 'FPV-Ascent-Gnd-485-V1.1-1.0' and fw.startswith('Ascent_G_Gnd_'):
        return _Family(vendor.BB_STB_CLASSIC_OFF, 'fact_env', stock_verified=False)
    return None


_BOOT_ID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
_REVIEW_AGE = 60.0
_REQUEST_CAPACITY = 8


@dataclass(frozen=True)
class Observation:
    boot: str
    flag: int | None
    table: bool
    pending: bool


@dataclass(frozen=True)
class Review:
    token: str
    target: object
    family: _Family
    fingerprint: str
    observation: Observation
    expires: float


@dataclass(frozen=True)
class Request:
    fingerprint: str
    original: Observation
    enable: bool
    stage: str


class FccControl:
    """Own one fresh review and unsettled requests for their exact receiver."""

    def __init__(self):
        # Calls are serialized by the desktop's device-operation lock.
        self._review = None
        self._requests = {}

    @staticmethod
    def _capture(service):
        target = service._selector.capture()
        family = _family_for(target)
        if family is None:
            raise AccessDenied('FCC_PROFILE_UNSUPPORTED')
        if not target.serial_number:
            raise AccessDenied('RECEIVER_IDENTITY_REQUIRED')
        return target, family

    @staticmethod
    def _run(service, lease, command):
        transport = service._transport
        with transport._authenticated_args(lease.target, lease.host_public_key,
                                           lease.credential, lease.check) as (args, env):
            result, output = transport._capture([*args, command], env)
        lease.check()
        if result != 0:
            raise AccessDenied('FCC_RECEIVER_REPLY_UNVERIFIED')
        return output

    def _observe(self, service, lease):
        read, table = vendor.read_steps()
        command = (
            'set -e; '
            "printf 'BOOT '; cat /proc/sys/kernel/random/boot_id; "
            f'{table["command"]}; '
            f'if [ -e {vendor.STD_FILE} ] || [ -L {vendor.STD_FILE} ]; '
            'then echo PENDING; else echo CLEAR; fi; '
            'echo FACT_ENV; '
            f'{read["command"]}'
        )
        output = self._run(service, lease, command)
        try:
            boot, table_state, setter_state, marker, raw = output.decode('utf-8').split('\n', 4)
            boot_id = boot.removeprefix('BOOT ')
            if (boot == boot_id or not _BOOT_ID.fullmatch(boot_id) or
                    table_state not in ('PRESENT', 'ABSENT') or
                    setter_state not in ('PENDING', 'CLEAR') or marker != 'FACT_ENV'):
                raise ValueError
        except (ValueError, UnicodeError):
            raise AccessDenied('FCC_RECEIVER_REPLY_UNVERIFIED') from None
        return Observation(boot_id, vendor.parse_fact_env_bb_stb(raw),
                           table_state == 'PRESENT', setter_state == 'PENDING')

    def status(self, service):
        self._review = None
        target, family = self._capture(service)
        flag_values = (family.off, vendor.BB_STB_ON)
        identity = target.binding.receiver_identity
        with service.enrolled(target, key_type=None) as lease:
            observed = self._observe(service, lease)
            fingerprint = host_key_fingerprint(lease.host_public_key)
        service._selector.check(target)
        request = self._requests.get(identity)
        outcome = None
        if request is not None:
            if request.fingerprint != fingerprint:
                raise AccessDenied('FCC_REQUEST_HOST_IDENTITY_CHANGED')
            intended = vendor.BB_STB_ON if request.enable else family.off
            if observed.boot != request.original.boot and not observed.pending:
                outcome = 'confirmed' if observed.flag == intended else 'readback_differs'
                if observed.flag in flag_values:
                    del self._requests[identity]
            else:
                outcome = request.stage
        token = None
        if identity not in self._requests and observed.flag in flag_values and not observed.pending:
            token = secrets.token_urlsafe(24)
            self._review = Review(token, target, family, fingerprint, observed,
                                  time.monotonic() + _REVIEW_AGE)
        return {
            'receiver': {'device_name': target.device_name, 'hardware': target.hardware,
                         'firmware': target.firmware, 'serial_number': target.serial_number},
            'flag': observed.flag,
            'observed_mode': ('fcc' if observed.flag == vendor.BB_STB_ON else
                              'stock' if observed.flag == family.off else 'unknown'),
            'expanded_table_present': observed.table,
            'vendor_request_pending': observed.pending,
            'stock_unverified': not family.stock_verified,
            'review_id': token,
            'request_outcome': outcome,
        }

    def apply(self, service, *, review_id, enable):
        review = self._review
        self._review = None
        if (type(enable) is not bool or not isinstance(review_id, str)
                or not re.fullmatch(r'[A-Za-z0-9_-]{32}', review_id) or not review
                or not secrets.compare_digest(review.token, review_id) or review.expires <= time.monotonic()):
            raise AccessDenied('FCC_REVIEW_EXPIRED')
        target, family = self._capture(service)
        if target != review.target or family != review.family:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        intended = vendor.BB_STB_ON if enable else family.off
        identity = target.binding.receiver_identity
        if intended == review.observation.flag or identity in self._requests:
            raise AccessDenied('FCC_NEW_MODE_REQUIRED')
        if len(self._requests) >= _REQUEST_CAPACITY:
            raise AccessDenied('FCC_PENDING_REQUEST_CAPACITY')
        with service.enrolled(target, key_type=None) as lease:
            fingerprint = host_key_fingerprint(lease.host_public_key)
            if fingerprint != review.fingerprint or self._observe(service, lease) != review.observation:
                raise AccessDenied('FCC_REVIEW_CHANGED')
            if family.mechanism == 'fact_env':
                # Direct fact_env edit (Pro); its own command backs up, matches exactly
                # one bb_stb, and verifies before the atomic rename. No STD_FILE guard --
                # that path is unused here.
                write, reboot = vendor.set_steps_fact_env(enable, family.off)
                guarded_write = write['command']
            else:
                write, reboot = vendor.set_steps(enable)
                # A stranded pending vendor SD request is material. Preserve it instead of
                # replacing it, and require the exact write acknowledgement before reboot.
                setter_path = vendor.STD_FILE
                guarded_write = (f'set -C; test ! -e {setter_path} && test ! -L {setter_path} && '
                                 f'{write["command"]}')
            self._requests[identity] = Request(fingerprint, review.observation, enable, 'unconfirmed')
            if self._run(service, lease, guarded_write).strip() != b'WROTE':
                raise AccessDenied('FCC_WRITE_UNCONFIRMED')
            self._requests[identity] = Request(fingerprint, review.observation, enable, 'write_acknowledged')
            if self._run(service, lease, reboot['command']).strip() != b'REBOOTING':
                raise AccessDenied('FCC_REBOOT_UNCONFIRMED')
            self._requests[identity] = Request(fingerprint, review.observation, enable, 'reboot_requested')
        return {'request_outcome': 'reboot_requested'}
