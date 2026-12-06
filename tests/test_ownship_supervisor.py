from pathlib import Path
import shlex
import signal
import subprocess
import time


def test_supervisor_restarts_its_daemon_and_stops_its_child(tmp_path):
    log = tmp_path / 'starts'
    daemon = tmp_path / 'daemon'
    daemon.write_text('#!/bin/sh\nprintf "start\\n" >> ' + shlex.quote(str(log)) + '\nexit 0\n')
    daemon.chmod(0o700)
    source = Path('receiver/ownship/supervisor.sh').read_text()
    script = tmp_path / 'supervisor.sh'
    script.write_text(source.replace('daemon=/usrdata/ascent/ownship/ascent_ownship',
                                     'daemon=' + shlex.quote(str(daemon))))
    process = subprocess.Popen(['sh', str(script)])
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and (not log.exists() or len(log.read_text().splitlines()) < 2):
            time.sleep(.05)
        assert log.read_text().splitlines()[:2] == ['start', 'start']
    finally:
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=3) == 0
