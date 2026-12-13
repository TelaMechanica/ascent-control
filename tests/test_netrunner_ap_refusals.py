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


@pytest.mark.parametrize('scenario', ['delayed-pidfile', 'no-pidfile', 'foreign-process'])
def test_ap_start_waits_for_owned_dhcp_and_never_adopts_foreign_process(tmp_path, scenario):
    root = tmp_path / 'ap'
    proc = tmp_path / 'proc'
    (proc / '101').mkdir(parents=True)
    (proc / '102').mkdir()
    (proc / '101' / 'cmdline').write_bytes(b'hostapd\0' + str(root / 'hostapd.conf').encode() + b'\0')
    config = str(root / ('other.conf' if scenario == 'foreign-process' else 'dhcp.conf')).encode()
    (proc / '102' / 'cmdline').write_bytes(b'udhcpd\0' + config + b'\0')
    command = (ReceiverService._NETRUNNER_START_AP
               .replace('root=/tmp/ascent-netrunner-ap-v1', f'root={root}')
               .replace('/proc/$pid/cmdline', str(proc) + '/$pid/cmdline')
               .replace('/proc/$candidate/cmdline', str(proc) + '/$candidate/cmdline'))
    prefix = f'''SCENARIO={scenario}
pidof() {{
  if [ "$1" = udhcpd ] && [ -f "{tmp_path}/dhcp-ready" ]; then echo 102; return 0; fi
  return 1
}}
ip() {{ return 0; }}
kill() {{ return 0; }}
hostapd() {{ printf '101\\n' > '{root}/hostapd.pid'; }}
hostapd_cli() {{ echo state=ENABLED; }}
udhcpd() {{
  if [ "$SCENARIO" = delayed-pidfile ]; then
    (/bin/sleep 0.1; printf '102\\n' > '{root}/dhcp.pid') &
  else
    (/bin/sleep 0.1; touch '{tmp_path}/dhcp-ready') &
  fi
}}
'''
    result = subprocess.run(['sh', '-c', prefix + command], input=b'fixture\n', capture_output=True, timeout=8)
    if scenario == 'foreign-process':
        assert result.returncode != 0
        assert result.stdout == b'NETRUNNER_AP_FAILED:VERIFY_DHCP_MISSING\n'
    else:
        assert result.returncode == 0, result.stderr
        assert result.stdout == b'NETRUNNER_AP_STARTED\n'
        assert (root / 'dhcp.pid').read_text() == '102\n'


@pytest.mark.parametrize(('scenario', 'reason'), [
    ('missing', 'MISSING'), ('exited', 'EXITED'), ('mismatch', 'MISMATCH'),
])
def test_ap_reports_only_allowlisted_hostapd_verification_reason(tmp_path, scenario, reason):
    root = tmp_path / 'ap'
    proc = tmp_path / 'proc'
    (proc / '102').mkdir(parents=True)
    (proc / '102' / 'cmdline').write_bytes(b'hostapd\0unrelated-config\0')
    command = (ReceiverService._NETRUNNER_START_AP
               .replace('root=/tmp/ascent-netrunner-ap-v1', f'root={root}')
               .replace('/proc/$pid/cmdline', str(proc) + '/$pid/cmdline')
               .replace('/proc/$candidate/cmdline', str(proc) + '/$candidate/cmdline')
               .replace('/proc/$checked_pid/cmdline', str(proc) + '/$checked_pid/cmdline'))
    prefix = f'''SCENARIO={scenario}
pidof() {{ return 1; }}
ip() {{ return 0; }}
kill() {{ return 0; }}
sleep() {{ :; }}
hostapd() {{
  case "$SCENARIO" in exited) echo 103 > '{root}/hostapd.pid';; mismatch) echo 102 > '{root}/hostapd.pid';; esac
  return 0
}}
hostapd_cli() {{ echo state=ENABLED; }}
'''
    result = subprocess.run(['sh', '-c', prefix + command], input=b'fixture\n', capture_output=True, timeout=5)
    assert result.returncode != 0
    assert result.stdout == f'NETRUNNER_AP_FAILED:VERIFY_HOSTAPD_{reason}\n'.encode()


@pytest.mark.parametrize('scenario', ['owned', 'foreign', 'sibling'])
def test_ap_stop_only_deletes_the_exact_single_owned_address(tmp_path, scenario):
    root = tmp_path / 'ap'
    root.mkdir()
    (root / 'started').write_text('NETRUNNER_AP_STARTED\n')
    removed = tmp_path / 'removed'
    original = ReceiverService._NETRUNNER_STOP_AP
    command = original.replace('root=/tmp/ascent-netrunner-ap-v1', f'root={root}')
    prefix = f'''SCENARIO={scenario}
ip() {{
  if [ "$1 $2 $3" = '-o -4 addr' ]; then
    [ -f '{removed}' ] && return 0
    case "$SCENARIO" in
      owned) printf '%s\\n' '3: wlan0 inet 192.168.0.1/24 scope global wlan0';;
      foreign) printf '%s\\n' '3: wlan0 inet 198.51.100.3/24 scope global wlan0';;
      sibling) printf '%s\\n' '3: wlan0 inet 192.168.0.1/24 scope global wlan0' '3: wlan0 inet 198.51.100.3/24 scope global secondary wlan0';;
    esac
    return 0
  fi
  if [ "$1 $2 $3" = '-4 addr del' ]; then touch '{removed}'; return 0; fi
  return 1
}}
'''
    result = subprocess.run(['sh', '-c', prefix + command], capture_output=True, timeout=5)
    if scenario == 'owned':
        assert result.returncode == 0
        assert removed.is_file()
        assert result.stdout == b'NETRUNNER_AP_STOPPED\n'
    else:
        assert result.returncode == 11
        assert not removed.exists()
    assert 'addr flush' not in original


def test_ap_start_assigns_the_primary_address_required_by_udhcpd():
    assert 'ip -4 addr add 192.168.0.1/24 dev wlan0\n' in ReceiverService._NETRUNNER_START_AP
    assert 'label wlan0:ascent-ap' not in ReceiverService._NETRUNNER_START_AP
