"""Commission the independent calendar on a supported and already enrolled MAX."""
from hashlib import sha256
from pathlib import Path
import re
import shlex
import time

from .service_access import AccessDenied
from .receiver_profiles import widget_dependency_plan


MODEL = 'ascent_vrx_max_wf'
FIRMWARE = 'Ascent_VRX_Max_19_2_17'
ASSETS = Path(__file__).resolve().parents[1] / 'tools' / 'max_rtc'
WORKER_SHA256 = 'b3f8376d7da715c6fc399e2367caf5ac43da63d8ba2afea8cff31ba31c116e8a'
HOOK_SHA256 = 'ee7851f3997c1e868ff8ba7e942d293e438c3289b1c7853a1d36ada0fba4f753'
BOOT = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
INSPECT = re.compile(r'MAX_RTC_INSPECT system=(yes|no) pmic=(yes|no) external=(yes|no) hook=(yes|no)')


def recover(enrollment, execute, *, now=time.time, monotonic=time.monotonic):
    """Check all three clocks and the installed hook. Repair only a recognized target."""
    t = enrollment.target
    if (str(t.device_name).lower() != MODEL or t.firmware != FIRMWARE or not t.serial_number):
        raise AccessDenied('RECEIVER_CLOCK_PROFILE_UNSUPPORTED')
    profile = widget_dependency_plan(t.device_name, t.hardware, t.firmware)
    if not profile or profile['definition_id'] != 'vrx.max.wf':
        raise AccessDenied('RECEIVER_CLOCK_PROFILE_UNSUPPORTED')
    worker = (ASSETS / 'commission.sh').read_bytes()
    hook = (ASSETS / 'S99y-ascent-rtc').read_bytes()
    if sha256(worker).hexdigest() != WORKER_SHA256 or sha256(hook).hexdigest() != HOOK_SHA256:
        raise AccessDenied('RECEIVER_CLOCK_PAYLOAD_UNVERIFIED')

    def run(command, data=None):
        enrollment.check()
        result = execute(command, 25, source_data=data)
        enrollment.check()
        if result.get('rc') != 0:
            raise AccessDenied('RECEIVER_CLOCK_READBACK_UNCONFIRMED')
        return result.get('stdout', '').strip()

    boot = run('cat /proc/sys/kernel/random/boot_id')
    if not BOOT.fullmatch(boot):
        raise AccessDenied('RECEIVER_CLOCK_READ_INVALID')
    first_time, first_tick = now(), monotonic()

    def call(action):
        current = now()
        if (not 1767225600 <= current < 2145916800
                or abs((current-first_time) - (monotonic()-first_tick)) > 2):
            raise AccessDenied('PC_CLOCK_UNTRUSTED')
        command = f'sh -c {shlex.quote(worker.decode("ascii"))} max-rtc {action} {int(current)} {boot} -'
        return run(command, hook if action == 'apply' else None)

    baseline = INSPECT.fullmatch(call('inspect'))
    if not baseline:
        raise AccessDenied('RECEIVER_CLOCK_READ_INVALID')
    changed = 'no' in baseline.groups()
    if changed:
        # A lost reply can follow a successful mutation. Never auto-replay it.
        try:
            result = call('apply')
        except Exception:
            raise AccessDenied('RECEIVER_CLOCK_WRITE_UNCONFIRMED') from None
        if result != 'MAX_RTC_VERIFIED':
            raise AccessDenied('RECEIVER_CLOCK_WRITE_UNCONFIRMED')
        try:
            checked = INSPECT.fullmatch(call('inspect'))
        except Exception:
            raise AccessDenied('RECEIVER_CLOCK_READBACK_UNCONFIRMED') from None
        if not checked or 'no' in checked.groups():
            raise AccessDenied('RECEIVER_CLOCK_READBACK_UNCONFIRMED')
    return {'state':'synchronized', 'external_calendar':'verified', 'boot_hook':'verified',
            'rtc_retention':'unverified', 'changed':changed}
