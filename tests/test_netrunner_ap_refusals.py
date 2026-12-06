import sys
import subprocess
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'runtime'))
import dev_harness as host
from ascent_core.service_receiver import ReceiverService


def test_ap_refusals_distinguish_preflight_and_unknown_outcome():
    network = host._netrunner_ap_start_refusal('NETRUNNER_AP_NETWORK_IN_USE')
    assert network['ok'] is False and 'No access point start was sent' in network['message']
    radio = host._netrunner_ap_start_refusal('NETRUNNER_AP_RADIO_IN_USE')
    assert radio['ok'] is False and 'Wi-Fi process' in radio['message']
    unknown = host._netrunner_ap_start_refusal('NETRUNNER_AP_START_UNCONFIRMED')
    assert unknown['ok'] is False and 'outcome may be unknown' in unknown['message']


def test_unknown_errors_do_not_expose_arbitrary_internal_text():
    result = host._netrunner_ap_start_refusal('fixture sensitive internal detail')
    assert 'fixture sensitive internal detail' not in result['message']


def test_missing_iw_can_observe_only_an_owned_confirmed_ap():
    head = '__WIFI__\n__WIFI_LINK__\n__WIFI_STATIONS__\n__WIFI_AP_OWNER__\n'
    status = '__WIFI_AP_STATUS__\nstate=ENABLED\nfreq=2437\nssid[0]=fixture\n__WIFI_END__\n'
    def observe(owner, body=status):
        return ReceiverService._netrunner_wifi_observation({'rc': 0, 'stdout': head + owner + body})
    assert observe('started\nhostapd\ndhcp\n') == ('AP', {
        'ap_cleanup_pending': True, 'ap_owned': True, 'channel': 6, 'ssid': 'fixture'})
    assert observe('started\nhostapd\n') == (None, {'ap_cleanup_pending': True})
    assert observe('') == (None, {})
    assert observe('started\nhostapd\ndhcp\n', status.replace('state=ENABLED', 'state=DISABLED')) == (
        None, {'ap_cleanup_pending': True})
    assert observe('started\nhostapd\ndhcp\n', status.replace('freq=2437', 'freq=9999')) == (
        None, {'ap_cleanup_pending': True})


@pytest.mark.parametrize('stage', ['LINK', 'ADDRESS', 'HOSTAPD', 'AP_READY'])
def test_ap_start_reports_fixed_failure_phase_without_device_access(tmp_path, stage):
    root = tmp_path / 'ap'
    command = ReceiverService._NETRUNNER_START_AP.replace(
        'root=/tmp/ascent-netrunner-ap-v1', f'root={root}')
    prefix = f'''FAIL_STAGE={stage}
pidof() {{ return 1; }}
ip() {{
  if [ "$*" = 'link set dev wlan0 up' ] && [ "$FAIL_STAGE" = LINK ]; then return 1; fi
  if [ "$1 $2 $3" = '-4 addr add' ] && [ "$FAIL_STAGE" = ADDRESS ]; then return 1; fi
  return 0
}}
hostapd() {{ [ "$FAIL_STAGE" != HOSTAPD ]; }}
hostapd_cli() {{ return 1; }}
sleep() {{ :; }}
'''
    result = subprocess.run(['sh', '-c', prefix + command], input=b'fixture\n', capture_output=True, timeout=5)
    assert result.returncode != 0
    assert result.stdout == f'NETRUNNER_AP_FAILED:{stage}\n'.encode()
