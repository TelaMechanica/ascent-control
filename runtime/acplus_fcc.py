"""Private AC+ adapter for the established vendor regional-mode setter."""
from dataclasses import dataclass
import re
import secrets
import time

import caddx_fcc_unlock as vendor
from ascent_core.receiver_profiles import resolve_receiver_profile
from ascent_core.service_access import AccessDenied
from ascent_core.service_records import host_key_fingerprint


# Older MAX WF evidence establishes the 0/7 vendor setter. Later MAX software
# can use a different value; do not infer compatibility from the family name.
_PROFILE = ('Ascent_VRX_max_WF', 'Ascent-VRX-Max-V2.2-10.0', 'Ascent_VRX_Max_19_2_4')
# A status observation is independent of qualification for a change. Match
# the recorded board and firmware as well as the shared catalog identity.
_STATUS_ONLY = {
    (_PROFILE[0], _PROFILE[1], 'Ascent_VRX_Max_19_2_14'): ('vrx.max.wf', vendor.BB_STB_OFF),
    (_PROFILE[0], _PROFILE[1], 'Ascent_VRX_Max_19_2_17'): ('vrx.max.wf', vendor.BB_STB_OFF),
    ('Ascent_VRX_pro', 'Ascent-VRX-Pro-V3.0-1.0', 'Ascent_VRX_Pro_18_21_10'): ('vrx.pro', 4),
}
_FLAG_VALUES = (vendor.BB_STB_OFF, vendor.BB_STB_ON)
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
    def _capture(service, *, observation=False):
        target = service._selector.capture()
        key = (target.device_name, target.hardware, target.firmware)
        if key != _PROFILE:
            allowed = _STATUS_ONLY.get(key) if observation else None
            profile = resolve_receiver_profile(target.device_name, target.firmware)
            if not allowed or profile.get('status') != 'matched' or profile.get('definition_id') != allowed[0]:
                raise AccessDenied('FCC_PROFILE_UNSUPPORTED')
        if not target.serial_number:
            raise AccessDenied('RECEIVER_IDENTITY_REQUIRED')
        return target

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
        target = self._capture(service, observation=True)
        key = (target.device_name, target.hardware, target.firmware)
        read_only = key != _PROFILE
        stock = _STATUS_ONLY[key][1] if read_only else vendor.BB_STB_OFF
        identity = target.binding.receiver_identity
        with service.enrolled(target, key_type=None) as lease:
            observed = self._observe(service, lease)
            fingerprint = host_key_fingerprint(lease.host_public_key)
        service._selector.check(target)
        request = None if read_only else self._requests.get(identity)
        outcome = None
        if request is not None:
            if request.fingerprint != fingerprint:
                raise AccessDenied('FCC_REQUEST_HOST_IDENTITY_CHANGED')
            intended = vendor.BB_STB_ON if request.enable else vendor.BB_STB_OFF
            if observed.boot != request.original.boot and not observed.pending:
                outcome = 'confirmed' if observed.flag == intended else 'readback_differs'
                if observed.flag in _FLAG_VALUES:
                    del self._requests[identity]
            else:
                outcome = request.stage
        token = None
        if not read_only and identity not in self._requests and observed.flag in _FLAG_VALUES and not observed.pending:
            token = secrets.token_urlsafe(24)
            self._review = Review(token, target, fingerprint, observed, time.monotonic() + _REVIEW_AGE)
        return {
            'receiver': {'device_name': target.device_name, 'hardware': target.hardware,
                         'firmware': target.firmware, 'serial_number': target.serial_number},
            'flag': observed.flag,
            'read_only': read_only,
            'observed_mode': ('fcc' if observed.flag == vendor.BB_STB_ON else
                              'stock' if observed.flag == stock else 'unknown'),
            'expanded_table_present': observed.table,
            'vendor_request_pending': observed.pending,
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
        target = self._capture(service)
        if target != review.target:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        intended = vendor.BB_STB_ON if enable else vendor.BB_STB_OFF
        identity = target.binding.receiver_identity
        if intended == review.observation.flag or identity in self._requests:
            raise AccessDenied('FCC_NEW_MODE_REQUIRED')
        if len(self._requests) >= _REQUEST_CAPACITY:
            raise AccessDenied('FCC_PENDING_REQUEST_CAPACITY')
        with service.enrolled(target, key_type=None) as lease:
            fingerprint = host_key_fingerprint(lease.host_public_key)
            if fingerprint != review.fingerprint or self._observe(service, lease) != review.observation:
                raise AccessDenied('FCC_REVIEW_CHANGED')
            write, reboot = vendor.set_steps(enable)
            self._requests[identity] = Request(fingerprint, review.observation, enable, 'unconfirmed')
            # A stranded pending vendor request is material. Preserve it instead of
            # replacing it, and require the exact write acknowledgement before reboot.
            setter_path = vendor.STD_FILE
            guarded_write = (f'set -C; test ! -e {setter_path} && test ! -L {setter_path} && '
                             f'{write["command"]}')
            if self._run(service, lease, guarded_write).strip() != b'WROTE':
                raise AccessDenied('FCC_WRITE_UNCONFIRMED')
            self._requests[identity] = Request(fingerprint, review.observation, enable, 'write_acknowledged')
            if self._run(service, lease, reboot['command']).strip() != b'REBOOTING':
                raise AccessDenied('FCC_REBOOT_UNCONFIRMED')
            self._requests[identity] = Request(fingerprint, review.observation, enable, 'reboot_requested')
        return {'request_outcome': 'reboot_requested'}
