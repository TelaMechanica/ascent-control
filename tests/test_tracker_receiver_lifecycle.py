from hashlib import sha256
from pathlib import Path
import subprocess

import pytest

from ascent_core import tracker_bench, tracker_inventory


def test_tracker_desktop_updates_do_not_grant_receiver_actions(tmp_path, monkeypatch):
    names = tracker_bench.STATUS_DESKTOP_BUNDLES
    assert len(names) == 2
    for name in names:
        version, _ = tracker_bench.BUNDLES[name]
        payload = name.encode()
        (tmp_path / name).write_bytes(payload)
        monkeypatch.setitem(tracker_bench.BUNDLES, name, (version, sha256(payload).hexdigest()))
    packages = tracker_bench.discover({'library': tmp_path}, {})
    assert {row['name'] for row in packages} == set(names)
    report = {
        'receiver': {'device_id': 'fixture', 'device_name': 'Ascent_VRX_max_WF',
                     'firmware': 'Ascent_VRX_Max_19_2_17'},
        'receiver_session': {'receiver_id': 'fixture', 'boot_id': 'fixture-boot'},
        'tracker_inventory': {'state': 'running', 'legacy': True, 'startup': True},
    }
    tracker = tracker_bench.receiver_lifecycle(report, packages)['widgets']['tracker']
    assert tracker['legacy'] and tracker['startup']
    assert tracker['receiver_payload_version'] is None
    assert not any(entry['available'] for entry in tracker['operations'].values())


@pytest.mark.parametrize('remnant', [
    'etc/init.d/S99ztracker-settings', 'tmp/ascent-tracker/settings.pid',
    'tmp/ascent-tracker/panel-station.sock', 'tmp/ascent-tracker/panel-reply.sock',
    'tmp/esp/lock', 'proc/123/exe',
])
def test_absent_requires_no_tracker_owned_process_or_settings_hook(tmp_path, remnant):
    for directory in ('etc/init.d', 'usrdata', 'tmp/ascent-tracker', 'tmp/esp', 'proc/self', 'proc/123'):
        (tmp_path / directory).mkdir(parents=True)
    # Redirect all paths in a single pass so the fixture's own prefix is unchanged.
    import re
    cmd = re.sub(r'/(usrdata|etc|tmp|proc)/?', lambda match: str(tmp_path) + match[0],
                 tracker_inventory.READ_STATUS)

    def read():
        result = subprocess.run(['sh', '-c', cmd], text=True, capture_output=True, timeout=5)
        return tracker_inventory.classify({'rc': result.returncode, 'stdout': result.stdout})

    (tmp_path / 'etc/init.d/S99y-ascent-rtc').touch()
    (tmp_path / 'tmp/esp/lock').write_text('other-owner')
    assert read() == {'state': 'absent'}
    path = tmp_path / remnant
    if remnant == 'tmp/esp/lock':
        path.write_text('tracker:123\n')
    elif remnant == 'proc/123/exe':
        path.symlink_to(tmp_path / 'usrdata/ascent/widgets/tracker/tracker-ingress (deleted)')
    elif remnant.startswith('etc/'):
        path.symlink_to('dangling')
    else:
        path.touch()
    assert read() == {'state': 'unknown'}
