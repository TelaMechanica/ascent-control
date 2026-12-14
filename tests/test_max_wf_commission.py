"""Run the commissioning script with redirected receiver paths and deterministic clocks."""
from datetime import datetime, timezone
from pathlib import Path
import os
import re
import subprocess
import pytest
from ascent_core.max_wf_rtc import ASSETS, HOOK_SHA256

NOW = 1796515000
VENDOR = '3168957c0e259f4fe6ccc68c0752bef431c4a5e79e123252966bf0014ba71db0'


@pytest.fixture
def receiver(tmp_path):
    root = tmp_path
    for p in ('sys/class/rtc/rtc0','proc/sys/kernel/random','proc/1','etc/init.d','usr/sbin','bin'):
        (root/p).mkdir(parents=True,exist_ok=True)
    (root/'proc/sys/kernel/random/boot_id').write_text('test-boot')
    (root/'proc/uptime').write_text('42.10 2.01')
    rtc=root/'sys/class/rtc/rtc0'
    (rtc/'name').write_text('rk808-rtc')
    (rtc/'since_epoch').write_text(str(NOW))
    raw=root/'calendar'
    raw.write_text('0x80 0x00 0x00 0x00 0x00 0x08 0x00 0x01 0x00')
    stub={
        'id':'echo 0',
        'pidof':'echo 1',
        'sha256sum':f'case "$1" in */proc/1/exe) echo "{VENDOR}  exe";; *) exec /usr/bin/sha256sum "$@";; esac',
        'date':f'echo {NOW}',
        'busybox':f'case "$1" in date) shift; exec /usr/bin/date "$@";; hwclock) echo {NOW} > "{rtc}/since_epoch";; *) exit 1;; esac',
        'ls':'if [ "$1" = -ldn ]; then echo "-rwxr-xr-x 1 0 0"; else exec /bin/ls "$@"; fi',
    }
    for name, contents in stub.items():
        path=root/'bin'/name;path.write_text('#!/bin/sh\n'+contents+'\n');path.chmod(0o755)
    i2c=root/'usr/sbin/i2ctransfer'
    i2c.write_text('#!/bin/sh\ncase "$3" in w1@0x51) cat "$CAL";; w8@0x51) shift 4; printf "0x%02x " 128 0 "$@" > "$CAL";; *) exit 5;; esac\n')
    i2c.chmod(0o755)
    program=(ASSETS/'commission.sh').read_text()
    program=re.sub(r'(?<![\w/])/(?:sys/|proc/|etc/init[.]d|usrdata/|dev/rtc0|usr/sbin/i2ctransfer)',
                   lambda m:str(root)+m.group(),program)
    script=root/'commission.sh';script.write_text(program)
    env={**os.environ,'PATH':str(root/'bin')+':'+os.environ['PATH'],'CAL':str(raw)}
    def run(mode, boot='test-boot'):
        return subprocess.run(['sh',script,mode,str(NOW),boot,'-'],input=(ASSETS/'S99y-ascent-rtc').read_bytes(),
                              env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    return root,raw,run


def test_calendar_fixed_and_healthy_rerun_preserves_hook_inode(receiver):
    root,raw,run=receiver
    assert b'external=no hook=no' in run('inspect').stdout
    assert run('apply').stdout.strip()==b'MAX_RTC_VERIFIED'
    calendar=datetime.fromtimestamp(NOW+28800,timezone.utc)
    assert raw.read_text().split()[2:]==['0x'+s.zfill(2) for s in calendar.strftime('%S %M %H %d %w %m %y').split()]
    hook=root/'etc/init.d/S99y-ascent-rtc'
    inode=hook.stat().st_ino
    assert run('inspect').stdout.strip().endswith(b'external=yes hook=yes')
    assert run('apply').returncode==0 and hook.stat().st_ino==inode
    from hashlib import sha256
    assert sha256(hook.read_bytes()).hexdigest()==HOOK_SHA256


@pytest.mark.parametrize('fault',['unknown_hook','boot','stopped','foreign_driver','pending_seed'])
def test_refusal_preserves_calendar(receiver,fault):
    root,raw,run=receiver
    if fault=='unknown_hook': (root/'etc/init.d/S99y-ascent-rtc').write_bytes(b'foreign')
    if fault=='stopped': raw.write_text(raw.read_text().replace('0x80','0xa0',1))
    if fault=='foreign_driver':
        d=root/'sys/bus/i2c/devices/1-0051';d.mkdir(parents=True);(d/'driver').symlink_to('/driver')
    if fault=='pending_seed':
        p=root/'usrdata/record/Ascent_time.txt';p.parent.mkdir(parents=True);p.touch()
    before=raw.read_bytes()
    assert run('apply','different' if fault=='boot' else 'test-boot').returncode!=0
    assert raw.read_bytes()==before


@pytest.mark.parametrize('bad', ['', '12:34', 'unavailable'])
def test_unreadable_pmic_prevents_any_write(receiver, bad):
    root, raw, run = receiver
    (root/'sys/class/rtc/rtc0/since_epoch').write_text(bad)
    before = raw.read_bytes()
    result = run('apply')
    assert result.returncode != 0 and result.stdout.strip() == b'MAX_RTC_CLOCK_READ'
    assert raw.read_bytes() == before
    assert not (root/'etc/init.d/S99y-ascent-rtc').exists()
