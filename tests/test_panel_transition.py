"""Run the fixed MAX shell program through a pseudo-terminal, without hardware."""
import os
import select
import subprocess
import sys
from pathlib import Path
import pytest
from ascent_core.service_receiver import _factory_transition_command

BOOT = '01234567-89ab-cdef-0123-456789abcdef'


def frame(opcode, payload):
    return bytes((254, 239, opcode, 0, len(payload))) + payload + sum(payload).to_bytes(2, 'big') + b'\r\n'


@pytest.mark.skipif(sys.platform != 'linux', reason='Linux receiver terminal fixture')
@pytest.mark.parametrize('mode,patch,result', [(1,4,4), (2,5,5), (2,5,4), (2,0,0), (1,4,None), (0,4,4), (0,5,5), (0,4,6), (0,4,5)])
def test_exclusive_transition(tmp_path, mode, patch, result):
    import termios
    master, slave = os.openpty()
    original = termios.tcgetattr(slave)
    name = os.ttyname(slave)
    stage = tmp_path / 'fw'
    stage.mkdir()
    boot = tmp_path / 'boot'
    boot.write_text(BOOT)
    script = _factory_transition_command(BOOT, probe_only=not mode).replace('/tmp/esp', str(tmp_path)).replace(
        '/dev/ttyS0', name).replace('/ar8030soc/fw', str(stage)).replace(
        '/proc/sys/kernel/random/boot_id', str(boot)).replace('/etc/init.d/S99ztracker', str(tmp_path/'hook'))
    # The fixture holds a slave fd so it can compare termios after the script exits.
    script = script.replace('/proc/[0-9]*/fd/', '/proc/999999999/fd/')
    script = script.replace('gui=$(pidof GlassesUI)', 'gui=123').replace(
        'ls -l "/proc/$gui/fd" 2>/dev/null | grep -F " -> $uart" >/dev/null',
        'test ! -e "$lock"')
    lock = tmp_path / 'lock'
    def read(size):
        data = b''
        while len(data) < size:
            assert select.select([master], [], [], 4)[0], data
            data += os.read(master, size - len(data))
        return data
    try:
        with subprocess.Popen(['sh', '-c', script], stdout=subprocess.PIPE) as process:
            if not mode:
                assert read(9) == frame(0xe1, b'')
                reply = frame(0x61, bytes((0,1,18,patch)))
                os.write(master, b'noise' + reply + frame(0x61, bytes((0,1,18,result))))
                stdout = process.communicate(timeout=6)[0]
                assert not select.select([master], [], [], .05)[0]
                assert not lock.exists() and original == termios.tcgetattr(slave)
                if patch == result:
                    assert process.returncode == 0 and stdout == f'VERSION {patch}\nRELEASED\n'.encode()
                else:
                    assert process.returncode == 4 and stdout == b'RELEASED\n'
                return
            query = read(13)
            nonce = query[5:9]
            assert query == frame(0xf4, nonce)
            assert lock.exists()
            os.write(master, frame(0x74, bytes((1,mode,patch)) + nonce))
            if patch:
                assert read(19) == frame(0xf5, nonce + bytes((mode,patch)) + b'FACT')
                for _ in range(1 if result else 4):
                    assert read(9) == frame(0xe1, b'')
                    if result:
                        os.write(master, frame(0x61, bytes((0,1,18,result))))
            stdout = process.communicate(timeout=6)[0]
            assert stdout.endswith(b'RELEASED\n')
            if not patch:
                assert process.returncode == 3 and stdout.startswith(b'NO_MATCH')
                assert not select.select([master], [], [], .05)[0]
            elif not result:
                assert process.returncode == 4
            else:
                assert stdout == f'REQUESTED {patch}\nVERSION {result}\nRELEASED\n'.encode()
            assert not lock.exists()
            assert original == termios.tcgetattr(slave)
    finally:
        os.close(master)
        os.close(slave)


def test_only_matching_version_and_released_lock_verify():
    from contextlib import nullcontext
    from types import SimpleNamespace
    from ascent_core.service_access import AccessDenied
    from ascent_core.service_receiver import ReceiverService

    target = SimpleNamespace(device_name='Ascent_VRX_max_WF', serial_number='fixture')
    receiver = {'device_id': 'wf'}
    reply = {'rc': 0}
    service = SimpleNamespace(_require=lambda: None, _selector=SimpleNamespace(capture=lambda: target),
        _widget_target_document=lambda _: receiver,
        enrolled=lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)),
        _transport=SimpleNamespace(_run_reviewed_widget_command=lambda *a: reply))
    service._factory_session = ReceiverService._factory_session.__get__(service)
    probe = ReceiverService.probe_factory_panel
    for patch in ('4','5'):
        reply['stdout'] = f'VERSION {patch}\nRELEASE_UNKNOWN\n'
        with pytest.raises(AccessDenied, match='^PANEL_UART_RELEASE_UNVERIFIED$'):
            probe(service, reviewed_target=receiver, boot_id=BOOT)
        reply['stdout'] = f'VERSION {patch}\nRELEASED\n'
        assert probe(service, reviewed_target=receiver, boot_id=BOOT)['factory_version'] == '1.18.' + patch
    for rc, output in [(0, 'RELEASE_UNKNOWN'), (0, 'VERSION 6\nRELEASE_UNKNOWN'),
                       (0, 'VERSION 4\nRELEASE_UNKNOWN\nRELEASED'), (1, 'VERSION 4\nRELEASE_UNKNOWN')]:
        reply.update(rc=rc, stdout=output)
        with pytest.raises(AccessDenied, match='^PANEL_FACTORY_UNVERIFIED$'):
            probe(service, reviewed_target=receiver, boot_id=BOOT)
    reply['rc'] = 0
    restore = ReceiverService.restore_factory_panel
    for output in ['REQUESTED 5\nVERSION 4\nRELEASED\n', 'REQUESTED 4\nRELEASED\n',
                   'REQUESTED 4\nVERSION 4\nRELEASE_UNKNOWN\n', 'VERSION 4\nRELEASED\n', '']:
        reply['stdout'] = output
        with pytest.raises(AccessDenied):
            restore(service, reviewed_target=receiver, boot_id=BOOT)
    reply['stdout'] = 'REQUESTED 5\nVERSION 5\nRELEASED\n'
    assert restore(service, reviewed_target=receiver, boot_id=BOOT)['factory_version'] == '1.18.5'
    with pytest.raises(AccessDenied):
        restore(service, reviewed_target={}, boot_id=BOOT)
    with pytest.raises(AccessDenied):
        restore(service, reviewed_target=receiver, boot_id='bad')
    reply['rc'] = 1
    with pytest.raises(AccessDenied):
        restore(service, reviewed_target=receiver, boot_id=BOOT)


@pytest.mark.skipif(sys.platform != 'linux', reason='Linux receiver terminal fixture')
@pytest.mark.parametrize('mode,scenario', [('default','ok'), ('tracker','ok'), ('tracker','wrong_mode'),
                                           ('tracker','bad_digest'), ('default','changed_patch'),
                                           ('C01','ok'), ('C02','ok'), ('C02','wrong_mode'),
                                           ('C01','wrong_app'), ('C01','legacy_reply'), ('C02','old_nonce')])
def test_detached_transfer(tmp_path, mode, scenario):
    import hashlib
    import termios
    from ascent_core.service_receiver import _panel_transfer_job
    master, slave = os.openpty()
    original = termios.tcgetattr(slave)
    (tmp_path/'fw').mkdir()
    (tmp_path/'boot').write_text(BOOT)
    fake = tmp_path/'fake'
    fake.write_text("""#!/bin/sh
echo "$1" > argument
test "$#" = 1 && test "$1" = esp_fw_1_19_0.bin && test "$(cat "$1")" = fixture || exit 255
echo "upgrade success"
echo invoked >> calls
""")
    fake.chmod(0o700)
    image = tmp_path/'esp_fw_1_19_0.bin'
    image.write_bytes(b'fixture')
    shared = mode in ('C01','C02')
    embedded = hashlib.sha256(b'personalized app').digest()
    job = _panel_transfer_job(BOOT, mode, '5', hashlib.sha256(image.read_bytes()).hexdigest(),
                              app_digest=embedded if shared else None)
    if scenario == 'bad_digest':
        image.write_bytes(b'changed')
    for before, after in [
        ('/tmp/esp',str(tmp_path)), ('/dev/ttyS0',os.ttyname(slave)), ('/ar8030soc/fw',str(tmp_path/'fw')),
        ('/proc/sys/kernel/random/boot_id',str(tmp_path/'boot')), ('/etc/init.d/S99ztracker',str(tmp_path/'hook')),
        ('/proc/[0-9]*/fd/', '/proc/999999999/fd/'), ('gui=$(pidof GlassesUI)', 'gui=123'),
        ('ls -l "/proc/$gui/fd" 2>/dev/null | grep -F " -> $uart" >/dev/null','test ! -e "$lock"'),
        ('/usr/bin/esp_upgrade',str(fake)), ('$(uname -m)','aarch64'), ('sleep 8','sleep 0.01'),
        ('c44dd5f5f81142d323c5d3c76ac7986a5e704e2606c10732ebd3fbe8a9f5088c',hashlib.sha256(fake.read_bytes()).hexdigest())]:
        job = job.replace(before,after)
    try:
        with subprocess.Popen(['sh','-c',job], cwd=tmp_path) as proc:
            assert select.select([master],[],[],3)[0]
            assert os.read(master,64) == frame(0xe1,b'')
            os.write(master,frame(0x61,bytes((0,1,18,4 if scenario=='changed_patch' else 5))))
            refused = scenario in ('bad_digest','changed_patch')
            if not refused:
                ready = select.select([master],[],[],4)[0]
                assert (tmp_path/'argument').read_text().strip() == image.name
                assert ready
                query = os.read(master,64)
                assert query == frame(0xf6 if shared else 0xf4,query[5:9])
                number = 1 if mode in ('default','C01') or scenario=='wrong_mode' else 2
                nonce = query[5:9]
                if scenario=='old_nonce':
                    nonce=bytes([nonce[0]^1])+nonce[1:]
                payload = bytes((1,number,5))+nonce
                if shared and scenario!='legacy_reply':
                    payload += bytes(32) if scenario=='wrong_app' else embedded
                    os.write(master, b'noise'+frame(0x76,payload))
                else:
                    os.write(master, frame(0x74,payload))
            proc.wait(timeout=5)
            report = (tmp_path/'result').read_text()
            assert not image.exists() and not (tmp_path/'lock').exists()
            assert original == termios.tcgetattr(slave)
            if refused:
                assert 'REFUSED' in report and not (tmp_path/'calls').exists()
            else:
                assert (tmp_path/'calls').read_text() == 'invoked\n'
                assert ('VERIFIED' in report) == (scenario=='ok')
                assert 'RELEASED\nATTEMPTED' in report
    finally:
        os.close(master)
        os.close(slave)


def test_transfer_stage_reserves_only_after_digest_and_checks_receipt():
    from contextlib import nullcontext
    from types import SimpleNamespace
    import hashlib
    from ascent_core.service_access import AccessDenied
    from ascent_core.service_receiver import ReceiverService
    target = SimpleNamespace(device_name='Ascent_VRX_Max_WF', hardware='fixture', serial_number='unit',
                             firmware='Ascent_VRX_Max_19_2_17')
    receiver = {'device_id':'wf'}
    payload = b'fixture'
    events = []
    output = ['pending']
    digest = ['0'*64]
    def command(enrollment, command, timeout, source_data=None):
        if source_data:
            assert len(source_data)<8192 and hashlib.sha256(payload).hexdigest().encode() in source_data
            events.append('stage')
        if 'nohup sh' in command:
            events.append('launch')
        return {'rc':0,'stdout':output[0]}
    def upload(args, env, source, timeout):
        assert source.read()==payload
        events.append('upload')
        return 0,(digest[0]+'  esp_fw_1_19_0.bin\n').encode()
    service = SimpleNamespace(_require=lambda: None, _selector=SimpleNamespace(capture=lambda:target),
        _widget_target_document=lambda t:receiver,
        enrolled=lambda *a,**kw:nullcontext(SimpleNamespace(host_public_key=None,credential=None,check=lambda:None)),
        _transport=SimpleNamespace(_run_reviewed_widget_command=command,
            _authenticated_args=lambda *a,**kw:nullcontext(([],{})),_capture=upload))
    def send():
        return ReceiverService.push_panel(service,reviewed_target=receiver,boot_id=BOOT,mode='default',
            patch='5',image=payload,reserve=lambda tx:events.append('reserve'))
    with pytest.raises(AccessDenied):
        send()
    assert events==['stage','upload']
    digest[0]=hashlib.sha256(payload).hexdigest()
    tx = send()
    assert events[-4:]==['stage','upload','reserve','launch']
    def status():
        return ReceiverService.panel_transfer_status(service,reviewed_target=receiver,transaction=tx,patch='5')
    assert status()=='pending'
    output[0]='VERSION 5\nACCEPTED\nVERIFIED\nRELEASED\nATTEMPTED\nRC 0\n'
    assert status()=='verified'
    output[0]=output[0].replace('RELEASED','RELEASE_UNKNOWN')
    assert status()=='unverified'
    output[0]='VERSION 4\nRELEASED\nREFUSED\nRC 1\n'
    assert status()=='refused'
    log = b'-------esp upgrade now--------\nfile_name error, need like this:esp_fw_15_1_2.bin \n'
    rejected = 'VERSION 5\nRELEASED\nATTEMPTED\nRC 255\n' + hashlib.sha256(log).hexdigest() + '  updater.log\n'
    output[0] = rejected
    assert status() == 'filename_rejected'
    for bad in (rejected.split('RC 255')[0]+'RC 255\n', rejected.replace('VERSION 5','VERSION 4'),
                rejected.replace('RELEASED','RELEASE_UNKNOWN'), rejected.replace('9fab','8fab'),
                rejected.replace('RELEASED','ACCEPTED\nRELEASED')):
        output[0] = bad
        assert status() == 'unverified'
    target.binding = SimpleNamespace(selection_epoch=5)
    payload = b'fixture' * 20
    payload += hashlib.sha256(payload).digest()
    digest[0] = hashlib.sha256(payload).hexdigest()
    def shared(epoch):
        return ReceiverService.push_panel(service, reviewed_target=receiver, boot_id=BOOT,
            mode='C01', patch='5', image=payload, selection_epoch=epoch,
            reserve=lambda tx:events.append('reserve'))
    events.clear()
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        shared(3)
    assert events == []
    shared(5)
    assert events == ['stage', 'upload', 'reserve', 'launch']
    target.firmware='unknown'
    with pytest.raises(AccessDenied):
        send()


@pytest.mark.skipif(sys.platform != 'linux', reason='Linux receiver terminal fixture')
@pytest.mark.parametrize('fault', ['none', 'stale', 'changed', 'duplicate', 'bad_sum', 'wrong_build',
    'save', 'save_stale', 'save_lost', 'save_changed', 'save_hook', 'save_tree', 'save_mismatch', 'save_digest', 'save_nonce', 'save_busy'])
def test_options_without_tracker(tmp_path, fault, monkeypatch):
    import termios
    master, slave = os.openpty()
    original = termios.tcgetattr(slave)
    name = os.ttyname(slave)
    stage = tmp_path / 'fw'
    stage.mkdir()
    boot = tmp_path / 'boot'
    boot.write_text(BOOT)
    from ascent_core.service_receiver import _direct_panel_query, _direct_panel_receipt
    from ascent_core.service_access import AccessDenied
    import hashlib
    import ascent_core.service_receiver as receiver
    digest = bytes(range(1, 33))
    state = bytes((2, 1, 2, 3, 4, 5)) + bytes(range(8)) + (4).to_bytes(4,'big') + bytes((0,2,3,4,0,4,7,8,5))
    values = [3,6,10,11,2,5,2,4,7]
    revision = hashlib.sha256(bytes((1,1,5)) + digest + state).hexdigest()
    saving = fault.startswith('save')
    if saving:
        monkeypatch.setattr(receiver, '_APPROVED_PANEL_OPTIONS', {('C01','1.18.5',digest.hex())})
        script, challenges = _direct_panel_query(BOOT, revision, values)
    else:
        script, challenges = _direct_panel_query(BOOT)
    script = script.replace('/usrdata', str(tmp_path)).replace('/etc/init.d/S99ztracker', str(tmp_path/'hook'))
    script = script.replace('/etc/init.d', str(tmp_path))
    script = script.replace('/tmp/esp', str(tmp_path)).replace(
        '/dev/ttyS0', name).replace('/ar8030soc/fw', str(stage)).replace(
        '/proc/sys/kernel/random/boot_id', str(boot)).replace('/etc/init.d/S99ztracker', str(tmp_path/'hook'))
    # The fixture holds a slave fd so it can compare termios after the script exits.
    script = script.replace('/proc/[0-9]*/fd/', '/proc/999999999/fd/')
    script = script.replace('gui=$(pidof GlassesUI)', 'gui=123').replace(
        'ls -l "/proc/$gui/fd" 2>/dev/null | grep -F " -> $uart" >/dev/null',
        'test ! -e "$lock"')
    lock = tmp_path / 'lock'
    def read(size):
        data = b''
        while len(data) < size:
            assert select.select([master], [], [], 4)[0], data
            data += os.read(master, size - len(data))
        return data
    try:
        with subprocess.Popen(['sh', '-c', script], stdout=subprocess.PIPE) as process:

            first, header, last = challenges[:3]
            assert read(13) == frame(0xf6, first)
            assert lock.exists()
            payload = bytes((1, 1, 5)) + first + (bytes(32) if fault == 'save_digest' else digest)
            os.write(master, frame(0x76, payload))
            assert read(47) == frame(0xf8, header + bytes(28))
            if fault == 'save_hook':
                (tmp_path/'hook-settings').symlink_to('missing')
            if fault == 'save_tree':
                (tmp_path/'ascent/widgets').mkdir(parents=True)
                (tmp_path/'ascent/widgets/tracker').symlink_to('missing')
            if fault == 'save_stale':
                state = state[:-1] + bytes([1])
            if fault == 'save_busy':
                (tmp_path/'hook').touch()
            answer = (bytes(10) if fault in ('stale','save_nonce') else header) + state + bytes(1)
            answer += bytes(8) if fault=='wrong_build' else digest[:8]
            response = frame(0x78, answer)
            if fault=='bad_sum':
                response = response[:-4] + bytes(2) + response[-2:]
            os.write(master, response * (2 if fault=='duplicate' else 1))
            refused = fault in ('bad_sum','duplicate','save_tree','save_hook','save_stale','save_digest','save_nonce','save_busy')
            if saving and not refused:
                update, verify = challenges[3:5]
                assert read(47) == frame(0xf8, update + state[:18] + bytes(values) + bytes(1))
                wanted = state[:14] + (5).to_bytes(4,'big') + bytes(values) + bytes(1) + digest[:8]
                if fault != 'save_lost':
                    os.write(master, frame(0x78, update + wanted))
                    assert read(47) == frame(0xf8, verify + bytes(28))
                    if fault == 'save_mismatch':
                        wanted = state + bytes(1) + digest[:8]
                    os.write(master, frame(0x78, verify + wanted))
            if not refused and fault != 'save_lost':
                assert read(13) == frame(0xf6, last)
                end = bytes((1, 1, 4 if fault in ('changed','save_changed') else 5)) + last + digest
                os.write(master, frame(0x76, end))
            output = process.communicate(timeout=6)[0].decode()
            assert not select.select([master], [], [], .05)[0]
            assert not lock.exists() and original == termios.tcgetattr(slave)
            reply = dict(rc=process.returncode,stdout=output)
            if fault == 'save':
                receipt = _direct_panel_receipt(reply, challenges)
                assert receipt['generation'] == 5 and receipt['writable']
                assert receipt['buttons'] + receipt['fields'] == values
                assert receipt['revision'] != revision
                return
            if fault == 'none':
                receipt = _direct_panel_receipt(reply, challenges)
                assert receipt['revision'] == hashlib.sha256(payload[:3]+digest+state).hexdigest()
                assert receipt['buttons'] == [0,2,3,4,0] and receipt['fields'] == [4,7,8,5]
                assert receipt['generation'] == 4 and not receipt['writable']
                reply['stdout'] = output.replace('RELEASED','RELEASE_UNKNOWN')
            with pytest.raises(AccessDenied):
                _direct_panel_receipt(reply, challenges)
    finally:
        os.close(master)
        os.close(slave)


def test_direct_panel_save_requires_exact_approval(monkeypatch):
    import ascent_core.service_receiver as receiver
    from ascent_core.service_access import AccessDenied
    monkeypatch.setattr(receiver, '_APPROVED_PANEL_OPTIONS', frozenset())
    with pytest.raises(AccessDenied, match='READ_ONLY'):
        receiver._direct_panel_query(BOOT, 'a'*64, [0]*9)
    with pytest.raises(AccessDenied, match='INVALID'):
        receiver._direct_panel_query(BOOT, 'a'*64, [0]*8+[10])
    assert receiver._valid_panel_selectors([0]*8+[9])
