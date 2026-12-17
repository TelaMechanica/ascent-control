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
    assert support_archives('ascent-netrunner-2.10.16.zip') == support_archives(usb.PACKAGE)
    assert support_archives(usb.SAVE_PREDECESSOR) == support_archives(usb.PACKAGE)
    assert not support_archives('ascent-netrunner-2.10.19.zip')
    assert support_archives('ascent-netrunner-2.10.19.zip', bundled=True) == support_archives(usb.PACKAGE)
