"""Ascent VRX automatic Wi-Fi must stay linked to verified startup inputs."""
import pytest
from ascent_core import netrunner_usb as usb
from ascent_core.service_access import AccessDenied
from ascent_core.widget_release_catalog import support_archives


@pytest.mark.parametrize('seconds', [False, 0, 4, 601, '60'])
def test_invalid_grace(seconds):
    with pytest.raises(AccessDenied):
        usb.settings(dict(enabled=True, usb_timeout_seconds=seconds, expected_boot_id='fixture',
                          ssid_hex='4142', psk='a'*64, channel=6))


@pytest.mark.parametrize('ground,kernel', usb.PROFILES.items())
def test_verified_startup_identity(ground, kernel):
    reply = '\n'.join(['USB_POLICY_V1',kernel,usb.VENDOR,'b'*64,ground,'END'])
    assert usb.observe(lambda _: reply)[3] == dict(installed=False, enabled=False, usb_timeout_seconds=60)
    for invalid in (reply.replace(kernel,'a'*64),reply.replace('END', 'unknown hook\nEND')):
        with pytest.raises(AccessDenied):
            usb.observe(lambda _: invalid)


def test_support_kit_cannot_be_assumed():
    assert support_archives(usb.PACKAGE)[usb.KIT]
    old = support_archives(usb.STARTUP_PREDECESSOR)
    assert set(support_archives(usb.PACKAGE)) - set(old) == {usb.STREAM_KIT}
    assert support_archives('ascent-netrunner-2.10.16.zip') == old
    assert support_archives(usb.SAVE_PREDECESSOR) == old
    assert not support_archives('ascent-netrunner-2.10.21.zip')
    assert support_archives('ascent-netrunner-2.10.21.zip', bundled=True) == support_archives(usb.PACKAGE)


def test_stream_is_bound_to_exact_startup_and_profile():
    version = 'a'*12
    header = ['USB_POLICY_V1',usb.PROFILES[usb.GROUND17],usb.VENDOR,'b'*64,
              usb.SPECTATOR17,usb.line(version),usb.stream_line(version),'END']
    for suffix, enabled, failed in [('',True,False),('OFF',False,False),('FAILED',False,True)]:
        replies = iter(['\n'.join(header),'60\nenabled\nSTREAM\n'+suffix])
        _, ground, current, status = usb.observe(lambda _:next(replies))
        assert ground == usb.GROUND17 and current == version
        assert status['rtsp_running'] and status['rtsp_enabled'] is enabled
        assert status['rtsp_failed'] is failed
    for idx, bad in [(4,'e'*64), (6,usb.stream_line('c'*12)), (6,header[6]+' extra')]:
        rows = header.copy()
        rows[idx] = bad
        with pytest.raises(AccessDenied):
            usb.observe(lambda _:'\n'.join(rows))


def test_stream_upload_rejects_other_content():
    import gzip
    for data in [b'', b'\x1f\x8b', gzip.compress(b'0'*usb.SIZE17), gzip.compress(b'0'*(usb.SIZE17+1))]:
        assert not usb.valid_stream(data)
        assert not usb.verified_upload('',data)
    with pytest.raises(AccessDenied):
        usb.stream_line('../')
