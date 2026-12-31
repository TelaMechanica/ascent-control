"""Exercise the real service binding and UI with synthetic receiver replies."""
from contextlib import nullcontext
from dataclasses import replace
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


@pytest.fixture
def switch_station(tmp_path, monkeypatch):
    release, entry, data = sample()
    return Station(monkeypatch, tmp_path, (replace(release, aux_channels=(8, 11, 16)), entry, data))


def test_selector_lifecycle_and_exact_confirmation(switch_station):
    s = switch_station
    before = s.running + ' aux-v1 0 0 0'
    after = s.running + ' aux-v1 1 11 1500'
    row = s.report(before)['lifecycle']['widgets']['outline']
    assert row['operations']['selector']['available']
    assert row['runtime_capabilities']['operations']['vision.selector']['available']
    assert row['vision']['selector'] == dict(revision=0, channel=0, pwm=0, choices=[8,11,16])
    s.replies = [before,after,after]
    assert s.call('selector', selection={'revision':0,'channel':11})['selector']['channel'] == 11
    assert ' selector ' in s.calls[1][0] and ' - 0 11' in s.calls[1][0]
    assert all(payload is None for _,payload in s.calls)
    s.replies = [after]
    with pytest.raises(AccessDenied, match='SELECTION_CHANGED'):
        s.call('selector', selection={'revision':0,'channel':16})
    s.replies = [after, s.running+' aux-v1 2 16 0', after]
    with pytest.raises(AccessDenied, match='CHANGE_UNVERIFIED'):
        s.call('selector', selection={'revision':1,'channel':16})
    assert sum(' selector ' in cmd for cmd,_ in s.calls) == 2


def test_selector_is_bound_to_approved_channels(switch_station):
    s = switch_station
    for channel in (True, 1, 7, -1, 17, 8.0, '8', None, [], '8 extra'):
        with pytest.raises(AccessDenied):
            s.call('selector', selection={'revision':0,'channel':channel})
    for rev in (True,-1,2147483647,0.0,'0'):
        with pytest.raises(AccessDenied):
            s.call('selector', selection={'revision':rev,'channel':8})
    with pytest.raises(AccessDenied):
        s.call('status',selection={'revision':0,'channel':8})
    assert not s.calls
    for suffix in ('', ' aux-v1 0 8 1500', ' aux-v1 1 7 1500', ' aux-v1 2 0 1500',
                   ' aux-v1 1 11 799', ' aux-v1 1 16 2201', ' aux-v1 1 11 0 extra'):
        with pytest.raises(AccessDenied):
            s.report(s.running+suffix)


def test_corrupt_selector_allows_only_removal(switch_station):
    s = switch_station
    with pytest.raises(AccessDenied):
        s.report(s.running + ' aux-v1 invalid')
    broken = f'runtime_unavailable {s.release.worker_sha256} - ready - 0 0 aux-v1 invalid'
    row = s.report(broken)['lifecycle']['widgets']['outline']
    assert row['vision']['selector_invalid']
    assert row['operations']['unload']['available']
    assert all(not op['available'] for name, op in row['operations'].items()
               if name not in ('unload', 'status'))


@pytest.mark.parametrize('channels', [
    (7, 7), (16, 5), (False,), ('8',), (5.0,), (4,), (17,), (0,), [5, 6], None,
])
def test_switch_allowlist_rejects_bad_approval(switch_station, channels):
    release = replace(switch_station.release, aux_channels=channels)
    with pytest.raises(ValueError, match='switch channels'):
        release.aux_mask()


def test_sidebar_selector_reaches_bound_service(monkeypatch, switch_station):
    from runtime import dev_harness as host
    s = switch_station
    before = s.running+' aux-v1 0 0 0'
    after = s.running+' aux-v1 1 11 1500'
    result = subprocess.run(['node', 'tests/vision_switch.cjs'], input=json.dumps(s.report(before)),
                            cwd=ROOT, capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
    body = json.loads(result.stdout)
    assert body['selection'] == {'channel':11, 'revision':0}
    monkeypatch.setattr(host, '_receiver_service', lambda: s.service)
    monkeypatch.setattr(host.local_settings, 'widget_library_root', lambda: s.folder)
    monkeypatch.setattr(s.service, 'widget_manager_session', lambda **_: (s.binding, s.session))
    for change in (dict(confirm=False), dict(widget_id='other'), dict(action='show'),
                   dict(selection={'revision':0,'channel':3}), dict(expected_selection_epoch=2),
                   dict(expected_boot_id=OTHER), dict(release_id='bad')):
        assert host.netrunner_widget_action(dict(body, **change))['ok'] is False
    assert not s.calls
    s.replies = [before, after, after]
    reply = host.netrunner_widget_action(body)
    assert reply['ok'] and reply['vision']['selector']['channel'] == 11
    assert len(s.calls)==3 and not s.replies


def test_legacy_worker_has_no_selector(station):
    s = station
    assert 'selector' not in s.report(s.running)['lifecycle']['widgets']['outline']['operations']
    with pytest.raises(AccessDenied):
        s.call('selector',selection={'revision':0,'channel':8})
    with pytest.raises(AccessDenied):
        s.report(s.running+' aux-v1 0 0 0')
    assert not s.calls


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


LAUNCH = str(2**64-1)
NEXT_LAUNCH = str(2**63+1)
CHANGE = dict(revision=2, channel=11, nonce=LAUNCH, roll=True, yaw=True, weight=53)


def choice_reply(s, nonce=LAUNCH, axes=0, weight=0, *, rev=2, channel=11, profile=WF, worker=None):
    raw = f"choices-v1 outline {profile} {worker or s.release.worker_sha256} {rev} {channel} {nonce} {axes} {weight}"
    return dict(rc=0, stdout=f'{raw}\nBOOT_ID {BOOT}\n')


@pytest.fixture
def managed_station(switch_station, monkeypatch):
    s = switch_station
    r = s.release
    s.approval = (r.widget, r.version, r.package_sha256, r.worker_sha256, r.aux_channels, visual.HOST_SHA256)
    monkeypatch.setattr(visual.vision_registry, 'MANAGED_INPUTS', (s.approval,), raising=False)
    s.started = s.running + ' aux-v1 2 11 1000'
    s.confirmed = choice_reply(s, NEXT_LAUNCH, 3, 53)
    return s


def test_passive_host_never_grants_input(switch_station):
    s = switch_station
    text = s.running + ' aux-v1 2 11 1000'
    assert 'input' not in s.report(text)['lifecycle']['widgets']['outline']['operations']
    assert not visual.supported('outline', 'input', s.release.release_id(WF))
    with pytest.raises(AccessDenied):
        s.call('input', selection=CHANGE)
    assert not s.calls


def test_settings_require_every_host_pin(managed_station, monkeypatch):
    s = managed_station
    for index, other in enumerate(('other', '0.0.0', '9'*64, '7'*64, (8, 11), '8'*64)):
        row = list(s.approval)
        row[index] = other
        monkeypatch.setattr(visual.vision_registry, 'MANAGED_INPUTS', (tuple(row),))
        assert not visual.supported('outline', 'input', s.release.release_id(WF))
        with pytest.raises(AccessDenied):
            s.call('input', selection=CHANGE)
    assert not s.calls


def test_settings_require_running_assigned_launch(managed_station):
    s = managed_station
    for text in (ABSENT, s.running + ' aux-v1 0 0 0', s.running + ' aux-v1 4 0 0'):
        s.replies = [text]
        assert 'input' not in s.call()
        s.replies = [text]
        with pytest.raises(AccessDenied):
            s.call('input', selection=CHANGE)
    s.selected.firmware = 'Ascent_VRX_Max_19_2_14'
    s.doc = s.service._widget_target_document(s.selected)
    s.replies = [s.started]
    assert 'input' not in s.call()
    with pytest.raises(AccessDenied):
        s.call('input', selection=CHANGE)
    assert all(' input-' not in script for script, _ in s.calls)


@pytest.mark.parametrize('altered', [
    dict(nonce=1), dict(nonce='01'), dict(nonce='0'), dict(nonce=str(2**64)),
    dict(nonce='1\n'), dict(revision=True), dict(channel=9), dict(revision=0),
    dict(roll=1), dict(yaw=0), dict(pitch=False), dict(throttle=True), dict(axes=3),
    dict(weight=True), dict(weight=101), dict(weight=-1), dict(weight=0.5),
])
def test_settings_reject_untyped_requests_before_transport(managed_station, altered):
    s = managed_station
    with pytest.raises(AccessDenied):
        s.call('input', selection=dict(CHANGE, **altered))
    assert not s.calls


@pytest.mark.parametrize('changes', [
    dict(profile=HF), dict(worker='f'*64), dict(rev=1), dict(channel=8),
    dict(nonce='01'), dict(nonce=str(2**64)), dict(axes=4), dict(weight=101),
    dict(nonce='7 3 50\n'), dict(axes='01'), dict(weight='00'),
])
def test_settings_read_only_exact_receiver_replies(managed_station, changes):
    s = managed_station
    s.replies = [s.started, choice_reply(s, **changes)]
    with pytest.raises(AccessDenied, match='VISION_INPUT_UNVERIFIED'):
        s.call('input', selection=CHANGE)
    assert len(s.calls) == 2 and all(' input-set ' not in script for script, _ in s.calls)


@pytest.mark.parametrize('mask,weight', [(0,0), (1,100), (2,1), (3,53)])
def test_settings_explicit_axes_and_shared_percentage(managed_station, mask, weight):
    s = managed_station
    intent = dict(CHANGE, roll=bool(mask&1), yaw=bool(mask&2), weight=weight)
    accepted = choice_reply(s, NEXT_LAUNCH, mask, weight)
    s.replies = [s.started, choice_reply(s), accepted, s.started, accepted]
    result = s.call('input', selection=intent)
    assert result['input'] == dict(intent, nonce=NEXT_LAUNCH)
    assert len(s.calls) == 5 and all(data is None for _,data in s.calls)
    assert f' input-set {s.release.version} 2 11 {LAUNCH} {mask} {weight}\n' in s.calls[2][0]
    assert s.calls[1] == s.calls[4] and f' input-read {s.release.version}\n' in s.calls[1][0]


def test_stale_or_ambiguous_launch_is_never_replayed(managed_station):
    s = managed_station
    for field, value in (('nonce','1'), ('channel',16), ('revision',3)):
        s.replies = [s.started, choice_reply(s)]
        with pytest.raises(AccessDenied, match='VISION_SELECTION_CHANGED'):
            s.call('input', selection=dict(CHANGE, **{field:value}))
    assert all(' input-set ' not in script for script, _ in s.calls)
    for tail in ([choice_reply(s, LAUNCH, 3, 53)], [choice_reply(s, '1', 1, 53)],
                 [dict(s.confirmed, rc=1)], [dict(s.confirmed, stdout=s.confirmed['stdout'].replace(BOOT, OTHER))],
                 [s.confirmed, ABSENT], [s.confirmed, s.started, choice_reply(s, '13', 3, 53)],
                 [s.confirmed, s.started.replace('2 11', '3 11'), s.confirmed]):
        s.calls.clear()
        s.replies = [s.started, choice_reply(s), *tail]
        with pytest.raises(AccessDenied):
            s.call('input', selection=CHANGE)
        assert sum(' input-set ' in script for script, _ in s.calls) == 1


def test_input_settings_reach_only_bound_service(monkeypatch, managed_station):
    from runtime import dev_harness as host
    s = managed_station
    s.replies = [s.started, choice_reply(s)]
    state = s.call()
    report = s.report(s.started, vision_inventory={'outline':state})
    row = report['lifecycle']['widgets']['outline']
    assert row['operations']['input']['available']
    assert row['runtime_capabilities']['operations']['vision.input']['available']
    result = subprocess.run(['node','tests/vision_input.cjs'], input=json.dumps(report), cwd=ROOT,
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
    body = json.loads(result.stdout)
    assert body['selection'] == CHANGE
    monkeypatch.setattr(host, '_receiver_service', lambda: s.service)
    monkeypatch.setattr(host.local_settings, 'widget_library_root', lambda: s.folder)
    monkeypatch.setattr(s.service, 'widget_manager_session', lambda **_: (s.binding, s.session))
    s.calls.clear()
    for change in (dict(confirm=False),dict(action='selector'),dict(widget_id='other'),
                   dict(expected_selection_epoch=2),dict(expected_boot_id=OTHER),dict(release_id='bad'),
                   dict(selection=dict(CHANGE,pitch=True)),dict(selection=None)):
        assert not host.netrunner_widget_action(dict(body, **change))['ok']
    assert not s.calls
    s.replies = [s.started, choice_reply(s), s.confirmed, s.started, s.confirmed]
    reply = host.netrunner_widget_action(body)
    assert reply['ok'] and reply['vision']['input'] == dict(CHANGE, nonce=NEXT_LAUNCH)
    assert not s.replies and len(s.calls) == 5


def test_host_build_requires_separate_matching_input_registration(tmp_path):
    from tools.compose_vision import _registration
    r, entry, _ = sample()
    r = replace(r, aux_channels=(8, 11, 16))
    pins = (r.widget, r.version, r.package_sha256, r.worker_sha256, r.aux_channels, '1'*64)
    for altered in ((pins[:-1] + ('0'*64,),), (pins,pins), (pins[:-2]+((11,),pins[-1]),)):
        with pytest.raises(ValueError):
            _registration(tmp_path, (), [r], [entry], '1'*64, managed_inputs=altered)
    for use in (False, True):
        stage = tmp_path / str(use)
        data = stage / 'ascent_core/vision_registry.py'
        index = stage / 'runtime/widget-release-catalog.json'
        data.parent.mkdir(parents=True)
        index.parent.mkdir()
        data.touch()
        index.write_bytes(bench.station_catalog())
        _registration(stage, (('outline', 'OUTLINE', 'TelaMechanica/outline-sample'),),
                      [r], [entry], '1'*64, managed_inputs=(pins,) if use else ())
        assert ('MANAGED_INPUTS = ' + repr((pins,)) in data.read_text()) == use
