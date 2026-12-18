"""A verified dormant bridge can migrate without resuming the old display owner."""
import subprocess
from ascent_core import tracker_bench as bench, tracker_station as station
from ascent_core import tracker_recovery as recovery


def test_paused_station_only_offers_fields_update():
    receiver = dict(device_name='Ascent_VRX_Max_WF', firmware='Ascent_VRX_Max_19_2_17',
                    hardware='Ascent-VRX-Max-V2.2-10.0', serial_number='fixture', device_id='local')
    row = dict(state='runtime_unavailable', startup=False, version='0.2.0',
               package_version='0.2.0', package_action='switch_paused')
    report = dict(receiver=receiver, receiver_session={'boot_id': 'fixture', 'receiver_id': 'local'},
                  tracker_inventory=row)

    def actions():
        view = bench.receiver_lifecycle(report, [])['widgets']['tracker']
        return [(op, offer['receiver_payload_version']) for op, entry in view['operations'].items()
                for offer in entry['offers']]

    assert actions() == [('update', '0.2.3')]
    row['startup'] = True
    assert actions() == []
    row.update(startup=False, package_action=None)
    assert actions() == []


def test_paused_probe_does_not_resume_old_bridge():
    boot = '0a1b2c3d-2222-3333-4444-555555555555'
    probe = station._package_probe(boot)
    assert 'echo TRACKER_PAUSED' in probe
    assert 'echo TRACKER_PAUSED' not in station._package_probe(boot, '0.2.3')
    assert '"$main" start' not in recovery._PAUSED
    assert 'absent "$run/bridge.pid"' in recovery._PAUSED
    subprocess.run(['sh', '-n'], input=probe, text=True, check=True)
