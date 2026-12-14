from types import SimpleNamespace
import pytest
from ascent_core import max_wf_rtc as rtc
from ascent_core.service_access import AccessDenied

NOW = 1796515000
BOOT = '00000000-0000-0000-0000-000000000001'
GOOD = 'MAX_RTC_INSPECT system=yes pmic=yes external=yes hook=yes'
BAD = 'MAX_RTC_INSPECT system=yes pmic=yes external=no hook=no'


def setup(replies):
    calls = []
    selected = SimpleNamespace(target=SimpleNamespace(device_name='Ascent_VRX_max_WF', hardware='Ascent-VRX-Max-V2.2-10.0', firmware=rtc.FIRMWARE, serial_number='fixture'), check=lambda:None)
    def execute(command, timeout, *, source_data):
        calls.append((command, source_data))
        return {'rc':0,'stdout':replies.pop(0)+'\n'}
    return selected, execute, calls


def test_healthy_is_inspected_without_install():
    selected, execute, calls = setup([BOOT, GOOD])
    assert rtc.recover(selected, execute, now=lambda:NOW)['changed'] is False
    assert len(calls)==2 and all(data is None for _,data in calls)


def test_missing_calendar_is_calibrated_and_read_again():
    selected, execute, calls = setup([BOOT, BAD, 'MAX_RTC_VERIFIED', GOOD])
    result = rtc.recover(selected, execute, now=lambda:NOW)
    assert result['changed'] and result['rtc_retention']=='unverified'
    assert calls[2][1]==(rtc.ASSETS/'S99y-ascent-rtc').read_bytes()
    assert calls[3][1] is None


@pytest.mark.parametrize('fault', ['model', 'firmware', 'host', 'boot', 'readback','time_step'])
def test_profile_and_clock_failures(fault):
    replies=[BOOT,BAD,'MAX_RTC_VERIFIED',BAD if fault=='readback' else GOOD]
    selected, execute, calls=setup(replies)
    times=iter([NOW,NOW,NOW+90,NOW+90]) if fault=='time_step' else None
    if fault=='model': selected.target.device_name='other'
    if fault=='firmware': selected.target.firmware='unknown'
    if fault=='boot': replies[0]='unknown'
    def now():return next(times) if times else 0 if fault=='host' else NOW
    with pytest.raises(AccessDenied):rtc.recover(selected,execute,now=now)
    if fault in ('model','firmware'):assert calls==[]
    if fault!='readback':assert all(data is None for _,data in calls)


def test_wrong_board_refused_before_access():
    selected, execute, calls = setup([])
    selected.target.hardware = 'other'
    with pytest.raises(AccessDenied, match='PROFILE_UNSUPPORTED'):
        rtc.recover(selected, execute, now=lambda: NOW)
    assert calls == []


@pytest.mark.parametrize('stage', ['WRITE', 'READBACK'])
def test_lost_response_stops_recovery(stage):
    replies = [BOOT, BAD]
    if stage == 'READBACK':
        replies.append('MAX_RTC_VERIFIED')
    selected, execute, calls = setup(replies)
    def transport(command, timeout, *, source_data):
        if not replies:
            calls.append((command, source_data))
            raise TimeoutError()
        return execute(command, timeout, source_data=source_data)
    with pytest.raises(AccessDenied, match='CLOCK_' + stage + '_UNCONFIRMED'):
        rtc.recover(selected, transport, now=lambda: NOW)
    assert sum(data is not None for _, data in calls) == 1
