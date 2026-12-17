"""Run the first-generation card transaction on isolated files, without a radio."""
from contextlib import nullcontext
from hashlib import sha256
from io import BytesIO
import subprocess
from tarfile import TarInfo, open as open_tar
from types import SimpleNamespace

import pytest

from ascent_core import netrunner_card as card, tracker_bench as bench
from ascent_core.service_access import AccessDenied, ReceiverBinding
from ascent_core.service_receiver import ReceiverService

BOOT = '00000000-0000-0000-0000-000000000001'
NEW = '2.10.12'
OLD = '2.10.11'


@pytest.fixture
def rig(tmp_path, monkeypatch):
    payload = BytesIO()
    files = {name: name.encode() for name in card.FILES}
    with open_tar(fileobj=payload, mode='w') as archive:
        for name, data in files.items():
            info = TarInfo(name)
            info.size = len(data)
            archive.addfile(info, BytesIO(data))
    monkeypatch.setattr(card, 'FILES', {k: sha256(v).hexdigest() for k, v in files.items()})
    monkeypatch.setattr(card, 'imported', lambda *a: b'fixture')
    monkeypatch.setattr(card, 'payload', lambda bundle: payload.getvalue())
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
        device_name='Ascent_VRX', firmware='Ascent_G_Gnd_19_2_17',
        serial_number='fixture', hardware='FPV-Ascent-Gnd-485-V1.1-1.0', host='fixture', source_ip=None)
    mount = tmp_path / 'card'
    mount.mkdir()
    root = mount / 'ascent/netrunner-vrx-v1'
    mounts = tmp_path / 'mounts'
    mounts.write_text(f'/dev/mmcblk2p1 {mount} exfat rw 0 0\n')
    boot = tmp_path / 'boot'
    boot.write_text(BOOT)
    modules = tmp_path / 'modules'
    modules.touch()
    rig = SimpleNamespace(mount=mount, mounts=mounts, root=root, modules=modules, target=target,
                          corrupt=False, lose=False, writes=0, hostapd=False, free="50000")
    def run(enrollment, script, timeout, source_data=None):
        script = (script.replace('/tmp/', str(tmp_path) + '/').replace('/usrdata/record', str(mount)).replace('/proc/mounts', str(mounts))
                  .replace('/proc/sys/kernel/random/boot_id', str(boot))
                  .replace('/proc/modules', str(modules))
                  .replace('/sys/class/net/', str(tmp_path)+'/net/'))
        assert '/usrdata/' not in script
        write = 'NETRUNNER_CARD_OK' in script
        rig.writes += int(write)
        radio = 'test "$1" = hostapd' if rig.hostapd else 'return 1'
        if getattr(rig, 'manager', False):
            radio = 'test "$1" = ascent_autowifi'
        script = ("sync(){ :; }; pidof(){ " + radio + "; }; df(){ echo '/dev/mmcblk2p1 50000 0 " + rig.free + " 0% "
                  + str(mount) + "'; };\n" + script)
        result = subprocess.run(['sh', '-c', script], input=b'truncated' if rig.corrupt and write
                                else source_data or b'', capture_output=True, timeout=5)
        if write and rig.lose:
            raise OSError('Lost reply')
        return dict(rc=result.returncode, stdout=result.stdout.decode())
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
        enrollments=None, transport=SimpleNamespace(_run_reviewed_widget_command=run), enabled=lambda: True)
    service.enrolled = lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None))
    def action(operation, version=NEW, expected_boot=BOOT):
        return service.apply_netrunner_widget_action(reviewed_target=service._widget_target_document(target),
            library=tmp_path, release_id=card.RELEASE+'@'+version, release_pins={}, action=operation,
            expected_boot_id=expected_boot, expected_binding=target.binding)
    def status():
        report = service.netrunner_widget_status(library=tmp_path, release_pins={})
        rig.storage = report['widget_storage']
        report['receiver_session'] = {'receiver_id': 'fixture', 'boot_id': BOOT}
        return bench.receiver_lifecycle(report, [])['widgets']['netrunner']
    rig.status, rig.action, rig.service = status, action, service
    return rig


@pytest.mark.parametrize('peers', [False, True])
@pytest.mark.parametrize('firmware', ['Ascent_G_Gnd_19_2_14', 'Ascent_G_Gnd_19_2_17'])
def test_independent_card_lifecycle(rig, peers, firmware):
    rig.target.firmware = firmware
    keep = ['settings'] + (['mapster', 'picker'] if peers else [])
    for name in keep:
        (rig.mount / name).write_text('unchanged')
    assert rig.status()['operations']['load']['available']
    rig.action('install', OLD)
    assert rig.status()['receiver_payload_version'] == OLD
    assert rig.status()['operations']['update']['available']
    rig.action('update')
    assert rig.status()['receiver_payload_version'] == NEW
    assert rig.status()['operations']['rollback']['available']
    rig.action('rollback', OLD)
    assert rig.status()['receiver_payload_version'] == OLD
    rig.action('unload', OLD)
    assert rig.status()['receiver_state'] == 'absent'
    assert all((rig.mount / name).read_text() == 'unchanged' for name in keep)


def test_lost_reply_requires_fresh_read(rig):
    rig.lose = True
    with pytest.raises(OSError):
        rig.action('install')
    assert rig.status()['receiver_payload_version'] == NEW
    assert rig.writes == 1
    with pytest.raises(AccessDenied):
        rig.action('install')
    assert rig.writes == 1


def test_partial_stage_offers_recovery_only(rig):
    rig.corrupt = True
    with pytest.raises(AccessDenied):
        rig.action('install')
    rig.corrupt = False
    rig.hostapd = True
    row = rig.status()
    assert row['receiver_state'] == 'interrupted'
    assert not row['operations']['recover']['available']
    assert rig.storage['netrunner_change'] == 'radio_busy'
    rig.hostapd = False
    ops = rig.status()['operations']
    assert [name for name, value in ops.items() if value['available']] == ['recover']
    rig.action('recover')
    rig.action('install')
    assert rig.status()['receiver_payload_version'] == NEW


@pytest.mark.parametrize('problem', ['foreign', 'changed', 'legacy', 'extra', 'busy', 'missing', 'readonly', 'stale'])
def test_deny_unverified_removal(rig, problem):
    rig.action('install')
    if problem == 'foreign':
        (rig.root / '.ac-release').write_text('unrecognized')
    if problem == 'changed':
        (rig.root / 'busybox').write_bytes(b'changed')
    if problem == 'legacy':
        (rig.root / '.ac-release').unlink()
    if problem == 'extra':
        (rig.root / '.user').touch()
    if problem == 'busy':
        rig.modules.write_text('8188fu 123 0 - Live')
    if problem == 'missing':
        rig.mounts.write_text('')
    if problem == 'readonly':
        rig.mounts.write_text(rig.mounts.read_text().replace(' rw ', ' ro '))
    with pytest.raises(AccessDenied):
        rig.action('unload', expected_boot=BOOT[:-1]+'2' if problem == 'stale' else BOOT)
    assert (rig.root / '8188fu.ko').exists()


def test_provider_must_match_loaded_card(rig):
    rig.action('install')
    current = card.releases()['ascent-netrunner-' + NEW + '.zip']
    assert rig.service.netrunner_view_binding({}, provider_digest=current.provider_sha256)
    with pytest.raises(AccessDenied, match='NETRUNNER_PROVIDER_MISMATCH'):
        rig.service.netrunner_view_binding({}, provider_digest='0' * 64)


def test_wrong_profile_and_stale_boot_cannot_write(rig):
    with pytest.raises(AccessDenied, match='WIDGET_BOOT_CHANGED'):
        rig.action('install', expected_boot=BOOT[:-1] + '2')
    rig.target.hardware = 'other'
    assert not rig.status()['operations']['load']['available']
    with pytest.raises(AccessDenied, match='NETRUNNER_PROFILE_UNSUPPORTED'):
        rig.action('install')
    assert rig.writes == 0


def test_empty_pending_directory_after_interruption(rig):
    stage = rig.root.parent / '.netrunner-card-pending'
    stage.mkdir(parents=True)
    assert rig.status()['operations']['load']['available']
    rig.action('install')
    assert rig.status()['receiver_payload_version'] == NEW


def test_unowned_pending_directory_is_preserved(rig):
    stage = rig.root.parent / '.netrunner-card-pending'
    stage.mkdir(parents=True)
    (stage / '.user').write_bytes(b'keep')
    assert not rig.status()['operations']['load']['available']
    with pytest.raises(AccessDenied):
        rig.action('install')
    assert (stage / '.user').read_bytes() == b'keep'
    assert rig.writes == 0


@pytest.mark.parametrize('busy', ['driver', 'alias', 'ap', 'marker', 'unreadable'])
@pytest.mark.parametrize('loaded', [False, True])
def test_card_changes_wait_for_idle_radio_without_losing_identity(rig, busy, loaded):
    if loaded:
        rig.action('install')
    if busy == 'unreadable':
        rig.modules.unlink()
    elif busy == 'marker':
        (rig.mount.parent / 'ascent-ap-mode').touch()
    elif busy == 'ap':
        rig.hostapd = True
    else:
        rig.modules.write_text(('rtl8188fu' if busy == 'alias' else '8188fu') + ' 123 0 - Live')
    before = rig.writes
    row = rig.status()
    assert row['receiver_state'] == ('present' if loaded else 'absent')
    assert row['receiver_payload_version'] == (NEW if loaded else None)
    assert not any(item['available'] for item in row['operations'].values())
    assert rig.storage['netrunner_change'] == ('check_radio' if busy == 'unreadable' else 'radio_busy')
    with pytest.raises(AccessDenied, match='NETRUNNER_CARD_BUSY'):
        rig.action('unload' if loaded else 'install')
    assert rig.writes == before
    rig.hostapd = False
    rig.modules.write_text('')
    (rig.mount.parent / 'ascent-ap-mode').unlink(missing_ok=True)
    assert rig.status()['operations']['unload' if loaded else 'load']['available']


@pytest.mark.parametrize('space,reason', [('5119', 'low_space'), ('?', 'check_space'), ('5120', None)])
def test_load_threshold_is_specific_to_empty_card(rig, space, reason):
    rig.free = space
    assert rig.status()['operations']['load']['available'] is (reason is None)
    assert rig.storage.get('netrunner_change') == reason
    if reason:
        with pytest.raises(AccessDenied, match='NETRUNNER_CARD_CHANGED'):
            rig.action('install')
        assert rig.writes == 0
    rig.free = '5120'
    rig.action('install')
    rig.free = space
    assert rig.status()['operations']['unload']['available']
    assert 'netrunner_change' not in rig.storage


def test_usb_manager_allows_only_compatible_update(rig):
    rig.action('install','2.10.18')
    root = rig.mount.parent
    work = root/'ascent-ap-mode'
    work.mkdir()
    carrier = root/'net/usb0/carrier'
    carrier.parent.mkdir(parents=True)
    carrier.write_text('1\n')
    rig.manager = True
    ops = rig.status()['operations']
    assert ops['update']['available']
    assert not ops['unload']['available'] and not ops['rollback']['available']
    original = {p.name:p.read_bytes() for p in rig.root.iterdir() if p.name!='.ac-release'}
    for marker in [work/'.auto-attempt-fixture',work/'ap-fixture',root/'net/wlan0']:
        marker.touch()
        assert not rig.status()['operations']['update']['available']
        with pytest.raises(AccessDenied):
            rig.action('update','2.10.20')
        marker.unlink()
    carrier.write_text('0\n')
    with pytest.raises(AccessDenied):
        rig.action('update','2.10.20')
    carrier.write_text('1\n')
    rig.action('update','2.10.20')
    assert rig.status()['receiver_payload_version']=='2.10.20'
    assert original=={p.name:p.read_bytes() for p in rig.root.iterdir() if p.name!='.ac-release'}


def test_identical_card_upgrade_can_read_policy_before_upgrade(rig):
    rig.action('install', '2.10.18')
    status = rig.status()
    assert status['receiver_payload_version'] == '2.10.18'
    assert status['upgrade_view_version'] == '2.10.20'
    provider = card.releases()['ascent-netrunner-2.10.20.zip'].provider_sha256
    assert rig.service.netrunner_view_binding({}, provider_digest=provider)
    assert rig.status()['receiver_payload_version'] == '2.10.18'
    rig.action('update', '2.10.20')
    assert 'upgrade_view_version' not in rig.status()
    with pytest.raises(AccessDenied, match='NETRUNNER_PROVIDER_MISMATCH'):
        rig.service.netrunner_view_binding({}, provider_digest=card.releases()['ascent-netrunner-2.10.18.zip'].provider_sha256)
