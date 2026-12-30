"""Exercise the real service binding and UI with synthetic receiver replies."""
from contextlib import nullcontext
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ascent_core import tracker_bench as bench, vision_service as visual
from ascent_core.receiver_profiles import MAX_HF_NORMAL, MAX_WF_NORMAL
from ascent_core.receiver_ssh import widget_session_command
from ascent_core.service_access import AccessDenied, ReceiverBinding
from ascent_core.service_receiver import ReceiverService
from ascent_core.widget_sdk import PackageInvalid
from vision_samples import HEADER, admit, sample

BOOT = '12345678-1234-1234-1234-123456789abc'
OTHER = '87654321-1234-1234-1234-123456789abc'
ROOT = Path(__file__).resolve().parents[1]
WF, HF = 'vrx.max.wf', 'vrx.max.hf'
ABSENT = 'absent - - ready - 0 0'
MISSING = 'absent - - missing - 0 0'


def receiver(board=MAX_WF_NORMAL, version='17'):
    return SimpleNamespace(binding=ReceiverBinding(1, 'fixture-id', 'attached'),
                           device_name=board[0], serial_number='fixture', hardware=board[1],
                           firmware='Ascent_VRX_Max_19_2_' + version, host='fixture', source_ip=None)


@pytest.mark.parametrize('board,profile', [(MAX_WF_NORMAL, WF), (MAX_HF_NORMAL, HF)])
@pytest.mark.parametrize('version', ['14', '17'])
def test_exact_receiver(board, profile, version):
    current = ReceiverService._widget_target_document(receiver(board, version))
    assert visual.profile(current) == profile
    assert visual.profile(dict(current, device_name=board[0].upper())) == profile
    for change in (dict(hardware='other'), dict(firmware='19.2.17'), dict(device_name='Ascent_VRX_Max'),
                   dict(firmware='Ascent_VRX_Max_19_2_99'), dict(serial_number='')):
        assert visual.profile(dict(current, **change)) is None


class Station:
    def __init__(self, monkeypatch, folder, *records):
        admit(monkeypatch, *records)
        self.folder, self.rows = folder, []
        self.release = records[0][0]
        for release, _, data in records:
            (folder / release.name).write_bytes(data)
        self.rows = bench.discover({'library': folder}, {})
        self.selected, self.enabled, self.replies, self.calls = receiver(), True, [], []
        self.check = Mock()
        self.service = ReceiverService(selector=SimpleNamespace(capture=lambda: self.selected),
                                       credentials=None, enrollments=None, enabled=lambda: self.enabled,
                                       transport=SimpleNamespace(_run_reviewed_widget_command=self.transport))
        self.enroll = Mock(side_effect=lambda *_, **__: nullcontext(SimpleNamespace(check=self.check)))
        monkeypatch.setattr(self.service, 'enrolled', self.enroll)
        self.binding = self.selected.binding
        self.doc = self.service._widget_target_document(self.selected)
        self.session = dict(receiver_id=self.binding.receiver_identity, boot_id=BOOT, observed_at_unix_ms=123)
        self.running = f'running {self.release.worker_sha256} - ready searching 7 0'
        self.hidden = self.running.replace(' ready ', ' hidden ')
        self.submitted = self.running.replace('ready searching 7 0', 'submitted centered 9 1')

    def transport(self, enrollment, script, timeout, *, source_data=None):
        self.calls.append((script, source_data))
        assert timeout == (20 if source_data else 12)
        assert 'test "$boot" = ' + BOOT in script
        assert visual.HOST in script
        if source_data:
            assert visual.verified_upload(script, source_data)
        reply = self.replies.pop(0)
        if callable(reply):
            reply = reply()
        if isinstance(reply, dict):
            return reply
        return dict(rc=0, stdout=f'vision-v1 outline {WF} {reply}\nBOOT_ID {BOOT}\n')

    def call(self, action='status', **extra):
        args = dict(reviewed_target=(self.binding, self.doc), boot_id=BOOT,
                    widget_id='outline', action=action, library=self.folder)
        if action != 'status':
            args['release_id'] = self.release.release_id(WF)
        return self.service.vision_widget_operation(**{**args, **extra})

    def report(self, text, **changes):
        status = visual._parse(f'vision-v1 outline {WF} {text}\n', 'outline', WF)
        value = dict(receiver=self.doc, receiver_session=self.session, selection_epoch=1,
                     ok=True, vision_inventory={'outline': status}, picker_inventory={'state': 'Absent'})
        value.update(changes)
        value['lifecycle'] = bench.receiver_lifecycle(value, self.rows)
        return value


@pytest.fixture
def station(tmp_path, monkeypatch):
    return Station(monkeypatch, tmp_path, sample())


def test_only_exact_framed_worker_allowed(monkeypatch, tmp_path):
    worker = HEADER + bytes(1024 * 1024)
    s = Station(monkeypatch, tmp_path, sample(worker=worker))
    command = visual.command(BOOT, 'outline', WF, 'install', s.release)
    expected = widget_session_command(command)
    assert visual.verified_upload(expected, worker)
    for other in (command, expected + ' ', expected.replace('wf', 'hfextra'), expected.replace(visual.HOST, '/other')):
        assert not visual.verified_upload(other, worker)
    for data in (worker[:-1], worker + b' ', worker[:-1] + b'1', None, bytearray(worker)):
        assert not visual.verified_upload(expected, data)
    s.replies.extend([ABSENT, s.running, s.submitted])
    assert s.call('install')['display'] == 'submitted'
    assert s.calls[1] == (expected, worker)
    assert s.calls[0] == s.calls[2] == (widget_session_command(visual.command(BOOT, 'outline', WF)), None)
    assert s.enroll.call_count == 1 and s.check.call_count >= 6


@pytest.mark.parametrize('bad', ['disabled', 'target', 'profile', 'boot', 'no_release', 'wrong_release', 'unknown'])
def test_no_transport_for_wrong_authority(station, bad):
    s = station
    kwargs = {}
    if bad == 'disabled':
        s.enabled = False
    if bad == 'target':
        s.selected = receiver(MAX_HF_NORMAL)
    if bad == 'profile':
        s.selected.firmware = 'unknown'
        s.doc['firmware'] = 'unknown'
    if bad == 'boot':
        kwargs['boot_id'] = 'bad'
    if bad == 'no_release':
        kwargs['release_id'] = None
    if bad == 'wrong_release':
        kwargs['release_id'] = s.release.release_id(HF)
    if bad == 'unknown':
        kwargs['widget_id'] = 'other'
    with pytest.raises(AccessDenied):
        s.call('install', **kwargs)
    assert not s.calls


@pytest.mark.parametrize('bad', ['selection', 'boot', 'session', 'reply', 'readback', 'zip', 'renderer', 'state'])
def test_changes_are_never_retried(station, bad):
    s = station

    def before():
        if bad == 'selection':
            s.selected.binding = ReceiverBinding(2, s.binding.receiver_identity, 'attached')
        if bad == 'zip':
            (s.folder / s.release.name).write_bytes(b'changed')
        if bad == 'renderer':
            return MISSING
        if bad == 'state':
            return s.running
        return ABSENT

    def mutation():
        if bad == 'boot':
            return dict(rc=0, stdout=f'vision-v1 outline {WF} {s.running}\nBOOT_ID {OTHER}\n')
        if bad == 'session':
            s.enabled = False
        if bad == 'reply':
            return dict(rc=1, stdout=f'BOOT_ID {BOOT}\n')
        return s.running

    s.replies.extend([before, mutation, ABSENT])
    with pytest.raises((AccessDenied, PackageInvalid)):
        s.call('install')
    assert len(s.calls) == (3 if bad == 'readback' else 2 if bad in ('boot', 'session', 'reply') else 1)
    assert sum(data is not None for _, data in s.calls) <= 1


def test_no_receiver_fallback_without_verified_service(station):
    s = station
    s.replies.append(dict(rc=0, stdout='vision-host-unavailable\nBOOT_ID ' + BOOT + '\n'))
    assert s.call() == {'profile': WF, 'reason': 'vision_host_unavailable', 'state': 'unknown'}
    for text in (s.running, s.hidden):
        s.replies.append(text)
        with pytest.raises(AccessDenied):
            s.call('hide' if text == s.hidden else 'show')
    assert len(s.calls) == 3


def test_status_requires_coherent_evidence(station):
    s = station
    active = s.release.worker_sha256
    partial = s.submitted.replace('centered', 'partial')
    assert visual._parse(f'vision-v1 outline {WF} {partial}\n', 'outline', WF)['worker'] == 'partial'
    for raw in (s.running.replace(active, '9'*64), ABSENT.replace('ready', 'submitted'),
                s.running.replace('searching', 'partial'),
                s.running.replace('searching', 'centered'), s.running.replace('searching', '-'),
                s.submitted.replace('9 1', '0 2'), s.running.replace('7 0', f'{2**64} 0'),
                s.hidden + '\n', s.running.replace(' - ', ' ' + active + ' '), s.running + ' extra'):
        with pytest.raises(AccessDenied):
            visual._parse(f'vision-v1 outline {WF} {raw}\n', 'outline', WF)
    with pytest.raises(AccessDenied):
        visual._parse(f'vision-v1 outline {HF} {ABSENT}\n', 'outline', WF)


def test_install_update_rollback_interruption_and_missing_display(tmp_path, monkeypatch):
    a, b = sample(), sample(version='0.2.0', worker=HEADER + b'b')
    s = Station(monkeypatch, tmp_path, a, b)
    old, new = a[0], b[0]
    live = s.running.replace(old.worker_sha256, new.worker_sha256)
    s.replies.extend([s.running, live, live, live, s.running, s.running])
    assert s.call('update', release_id=new.release_id(WF))['version'] == new.version
    assert s.call('rollback')['version'] == old.version
    assert [data for _, data in s.calls if data] == [HEADER + b'b', HEADER]
    interrupted = f'interrupted {old.worker_sha256} {new.worker_sha256} ready - 0 0'
    s.replies.extend([interrupted, s.running, s.running])
    assert s.call('recover', release_id=new.release_id(WF))['version'] == old.version
    s.replies.extend([interrupted, live, live])
    assert s.call('recover', release_id=new.release_id(WF))['version'] == new.version
    s.replies.extend([interrupted, live, s.running])
    with pytest.raises(AccessDenied, match='VISION_CHANGE_UNVERIFIED'):
        s.call('recover', release_id=new.release_id(WF))
    lost = f'runtime_unavailable {old.worker_sha256} - missing - 0 0'
    s.replies.extend([lost, MISSING, MISSING])
    assert s.call('unload')['state'] == 'absent'


def test_browser_resume_interrupted_or_stopped_visual_worker(monkeypatch, tmp_path):
    from runtime import dev_harness as host
    a, b = sample(), sample(version='0.2.0', worker=HEADER + b'b')
    s = Station(monkeypatch, tmp_path, a, b)
    old, new = a[0], b[0]
    interrupted = f'interrupted {new.worker_sha256} {old.worker_sha256} ready - 0 0'
    pending = f'interrupted - {old.worker_sha256} missing - 0 0'
    stopped = f'runtime_unavailable {old.worker_sha256} - ready - 0 0'
    other = s.running.replace(old.worker_sha256, new.worker_sha256)
    scenarios = [(interrupted, s.running, True), (interrupted, other, True),
                 (pending, MISSING, True), (stopped, s.running, True),
                 (interrupted, ABSENT, False), (stopped, other, False)]
    result = subprocess.run(['node', 'tests/widget_catalog_render.cjs', '--vision-recover'],
                            input=json.dumps([(s.report(x), s.report(y), old.version, ok,
                                               s.report(x.replace(' ready ', ' missing ')) if x == interrupted else None)
                                              for x, y, ok in scenarios]),
                            cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    monkeypatch.setattr(host, '_receiver_service', lambda: s.service)
    monkeypatch.setattr(host.local_settings, 'widget_library_root', lambda: s.folder)
    monkeypatch.setattr(s.service, 'widget_manager_session', lambda **_: (s.binding, s.session))
    for (before, after, ok), body in zip(scenarios, json.loads(result.stdout), strict=True):
        assert body['widget_id'] == 'outline' and body['release_id'] == old.release_id(WF)
        assert body['action'] == 'recover' and body['confirm'] is True
        s.replies.extend([before, after, after])
        assert host.netrunner_widget_action(body)['ok'] is ok
    assert not s.replies and all(data is None for _, data in s.calls)


def test_runtime_capabilities_and_missing_renderer(station):
    from jsonschema import validate
    s = station
    schema = json.loads((ROOT / 'docs/sdk/runtime-capabilities.schema.json').read_bytes())
    for status, permitted in [(ABSENT, {'load'}), (MISSING, set()), (s.running, {'hide', 'unload'}),
                              (s.hidden, {'show', 'unload'}), (s.submitted, {'hide', 'unload'})]:
        row = s.report(status)['lifecycle']['widgets']['outline']
        validate(row['runtime_capabilities'], schema)
        assert {k for k, op in row['operations'].items() if op['available']} == permitted
    for session in (None, dict(s.session, receiver_id='other'), dict(s.session, observed_at_unix_ms=None)):
        row = s.report(s.running, receiver_session=session)['lifecycle']['widgets']['outline']
        validate(row['runtime_capabilities'], schema)
        assert not any(op['available'] for op in row['operations'].values())


def test_browser_operations_dispatch_only_to_visual_service(monkeypatch, station):
    from runtime import dev_harness as host
    s = station
    states = [ABSENT, s.running, s.hidden, s.submitted, ABSENT]
    result = subprocess.run(['node', 'tests/widget_catalog_render.cjs', '--vision-host'],
                            input=json.dumps([s.report(state) for state in states]),
                            cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    operations = json.loads(result.stdout)
    assert [body['action'] for body in operations] == ['install', 'hide', 'show', 'unload']
    monkeypatch.setattr(host, '_receiver_service', lambda: s.service)
    monkeypatch.setattr(host.local_settings, 'widget_library_root', lambda: s.folder)
    monkeypatch.setattr(s.service, 'widget_manager_session', lambda **_: (s.binding, s.session))
    for i, body in enumerate(operations):
        assert body['widget_id'] == 'outline' and body['expected_target'] == s.doc
        assert body['expected_boot_id'] == BOOT and body['expected_selection_epoch'] == 1
        s.replies.extend([states[i], states[i+1], states[i+1]])
        assert host.netrunner_widget_action(body)['ok']
    assert len(s.calls) == 12 and not s.replies
    for change in (dict(confirm=False), dict(settings={}), dict(expected_selection_epoch=2),
                   dict(expected_boot_id=OTHER), dict(action='adjust'), dict(release_id='bad')):
        assert not host.netrunner_widget_action(dict(operations[1], **change))['ok']
    assert len(s.calls) == 12
