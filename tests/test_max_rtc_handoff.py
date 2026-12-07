import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest


HOOK = Path(__file__).resolve().parents[1] / "tools/max_rtc/S99y-ascent-rtc"
VENDOR = "3168957c0e259f4fe6ccc68c0752bef431c4a5e79e123252966bf0014ba71db0"
RESET = 1501837208
NOW = int(datetime(2026, 12, 31, 15, 59, 59, tzinfo=timezone.utc).timestamp())


def registers(epoch):
    local = datetime.fromtimestamp(epoch, timezone.utc) + timedelta(hours=8)
    fields = local.strftime("%S %M %H %d %w %m %y").split()
    return "0x80 0x00 " + " ".join("0x" + value.zfill(2) for value in fields)


@pytest.fixture
def bench(tmp_path):
    hook = tmp_path / "hook"
    source = HOOK.read_text()
    for path in ("/sys/", "/proc/", "/usr/sbin/i2ctransfer", "/dev/rtc0"):
        source = source.replace(path, str(tmp_path) + path)
    hook.write_text(source)
    rtc = tmp_path / "sys/class/rtc/rtc0"
    rtc.mkdir(parents=True)
    (rtc / "name").write_text("rk808-rtc rk808-rtc\n")
    epoch = rtc / "since_epoch"
    epoch.write_text(str(RESET))
    commands = tmp_path / "bin"
    commands.mkdir()
    transfer = tmp_path / "usr/sbin/i2ctransfer"
    transfer.parent.mkdir(parents=True)
    stubs = {
        transfer: 'test "$*" = "-y 1 w1@0x51 0x00 r9" || exit 1\nprintf "%s\\n" "$REGISTERS"',
        commands / "pidof": "echo 123",
        commands / "sha256sum": 'echo "$VENDOR_HASH  vendor"',
        commands / "date": 'echo "$NOW"',
        commands / "logger": 'echo "$*" >> "$BENCH/log"',
        commands / "sleep": ":",
        commands / "busybox": '''
case "$1" in
    date) shift; exec /bin/date "$@" ;;
    hwclock)
        test "$*" = "hwclock -w -u -f $BENCH/dev/rtc0" || exit 1
        echo write >> "$BENCH/writes"
        echo "$NOW" > "$BENCH/sys/class/rtc/rtc0/since_epoch" ;;
    *) exit 1 ;;
esac''',
    }
    for path, body in stubs.items():
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    def run(action="start", **overrides):
        env = dict(os.environ, BENCH=str(tmp_path), NOW=str(NOW),
                   REGISTERS=registers(NOW), VENDOR_HASH=VENDOR,
                   PATH=str(commands) + os.pathsep + os.environ["PATH"])
        subprocess.run(["sh", str(hook), action], env={**env, **overrides},
                       check=True, timeout=10, capture_output=True)
        return (tmp_path / "writes").read_text().splitlines() if (tmp_path / "writes").exists() else []

    return run, epoch


@pytest.mark.parametrize("delta", [-2, 0, 2])
def test_restore_after_vendor_time_including_new_year(bench, delta):
    run, epoch = bench
    assert run(REGISTERS=registers(NOW + delta)) == ["write"]
    assert int(epoch.read_text()) == NOW
    assert run() == ["write"]


@pytest.mark.parametrize("overrides", [
    {"REGISTERS": registers(NOW).replace("0x59 ", "0xd9 ", 1)},
    {"REGISTERS": registers(NOW).replace("0x80 ", "0xa0 ", 1)},
    {"REGISTERS": registers(NOW - 28800)},
    {"REGISTERS": registers(NOW + 3)},
    {"REGISTERS": "0x80 0x00 malformed"},
    {"VENDOR_HASH": "unknown"},
    {"NOW": str(RESET), "REGISTERS": registers(RESET)},
])
def test_uncorroborated_time_cannot_change_pmic(bench, overrides):
    run, epoch = bench
    assert run(**overrides) == []
    assert int(epoch.read_text()) == RESET


def test_preserve_shutdown_and_valid_pmic(bench):
    run, epoch = bench
    assert run("stop") == []
    epoch.write_text(str(NOW - 60))
    assert run() == []
    assert int(epoch.read_text()) == NOW - 60
