import sys
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

sys.path.insert(0, 'runtime')
import netrunner_pro
from ascent_core.service_receiver import ReceiverService
from ascent_core.service_target import ReceiverBinding
from ascent_core.service_access import AccessDenied

PRO = dict(device_name='Ascent_VRX_pro', serial_number='fix',
           hardware='Ascent-VRX-Pro-V3.0-1.0', firmware='Ascent_VRX_Pro_18_21_10',
           host='fix', source_ip='192.0.2.3')
PINS = {'netrunner-pro-2.10.1': {'widget_id': 'netrunner', 'profile': 'pro-18.21.10', 'files': {}}}


def _service(monkeypatch, run=None, inspect=None):
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fix', 'att'), **PRO)
    transport = SimpleNamespace(
        _run_reviewed_widget_command=run or (lambda *a, **k: {'rc': 0, 'stdout': ''}),
        inspect_netrunner_tools=inspect or (lambda e: {}))
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=transport, enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)))
    return service, target


def test_netrunner_pro_ap_configuration_rewrites_ht_capab_and_bounds_channel():
    out = netrunner_pro.ap_configuration('interface=wlan0\nchannel=6\nht_capab=[HT40]\n')
    assert 'ht_capab=[SHORT-GI-20]' in out and 'HT40' not in out
    with pytest.raises(ValueError):
        netrunner_pro.ap_configuration('channel=36\n')


def test_pro_ap_channels_are_the_static_2g_set_with_no_device_call(monkeypatch):
    called = []
    service, target = _service(monkeypatch, run=lambda *a, **k: called.append(1) or {'rc': 0, 'stdout': ''})
    binding = (target.binding, service._widget_target_document(target))
    out = service.netrunner_view_ap_channels(reviewed_target=binding, check_view=lambda: None, release_pins=PINS)
    assert out == {'channels': list(range(1, 14))}
    assert called == []  # answered host-side, no enrollment / command


def test_pro_prepare_wifi_builds_the_rtl8189fu_radio_command(monkeypatch):
    captured = []
    replies = iter([
        {'rc': 0, 'stdout': '192.0.2.3 dev usb0 src 192.0.2.4\n'},                 # route get -> usb0
        {'rc': 0, 'stdout': '__WIFI__\n__WIFI_LINK__\n__WIFI_STATIONS__\n__WIFI_AP_OWNER__\n__WIFI_END__\n'},
        {'rc': 0, 'stdout': 'NETRUNNER_WIFI_PREPARED\n'},                          # prepare command
    ])

    def run(enrollment, command, timeout):
        captured.append(command)
        return next(replies)

    tools = {'ascent_wifi_channels': 'a' * 64, 'wpa_cli': 'b' * 64, 'wpa_supplicant': 'c' * 64}
    pins = {'netrunner-pro-2.10.1': {'widget_id': 'netrunner', 'profile': 'pro-18.21.10', 'files': tools}}
    service, target = _service(monkeypatch, run=run, inspect=lambda e: tools)
    binding = (target.binding, service._widget_target_document(target))
    out = service.netrunner_view_prepare_wifi(reviewed_target=binding, check_view=lambda: None,
                                              release_pins=pins, change={'mode': 'AP'})
    assert out == {'ok': True, 'mode': 'AP'}
    radio = captured[-1]  # the prepare command carries the Pro radio prelude
    assert '/sys/class/gpio/gpio105' in radio
    assert 'insmod /lib/modules/RTL8189FU.ko' in radio
    assert '80fcb62724d243f6dc89d2ef812865e3c769d234b3d055e0fdb84a0d54b15609' in radio
    assert '/sys/class/net/wlan0' in radio
