"""Receiver update offers can use a verified unified package already in the library."""
from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
import json
from types import SimpleNamespace
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

import pytest

from ascent_core import tracker_bench
from ascent_core.service_access import AccessDenied
from ascent_core.service_receiver import ReceiverService
from ascent_core.service_target import ReceiverBinding
from ascent_core.widget_sdk import PackageInvalid


def archive(entries):
    out = BytesIO()
    with ZipFile(out, 'w') as z:
        for name, blob in entries.items():
            z.writestr(name, blob)
    return out.getvalue()


@pytest.fixture
def package(tmp_path, monkeypatch):
    release_id = 'netrunner-max-2.10.2'
    files = {'tool': b'reviewed receiver tool'}
    digests = {name: sha256(blob).hexdigest() for name, blob in files.items()}
    flat_out = BytesIO()
    with ZipFile(flat_out, 'w') as flat:
        for name, blob in files.items():
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            flat.writestr(entry, blob, compress_type=ZIP_DEFLATED, compresslevel=9)
    flat = flat_out.getvalue()
    pin = {'widget_id': 'netrunner', 'version': '2.10.2',
           'sha256': sha256(flat).hexdigest(), 'files': digests}
    old = {'widget_id': 'netrunner', 'version': '2.10.1',
           'sha256': '1' * 64, 'files': {'tool': '2' * 64}}
    pins = {'netrunner-max-2.10.1': old, release_id: pin}
    manifest = {'schema': 'ascent.receiver_widget_bundle.v1', 'id': 'netrunner',
                'version': '2.10.2', 'profiles': {
                    'max': {'file': 'variants/max.zip', 'version': '2.10.2'}}}
    receiver = archive({'bundle.json': json.dumps(manifest).encode(),
                        'variants/max.zip': archive({'payload/tool': files['tool']})})
    desktop = b'reviewed desktop bundle'
    desktop_review = SimpleNamespace(build='fixture', digest=sha256(desktop).hexdigest())
    name = 'ascent-netrunner-2.10.12.zip'
    outer_manifest = {'schema': 'ascent.widget.package.v1', 'id': 'netrunner', 'version': '2.10.12'}
    unified = archive({'ascent-netrunner-bench-fixture.zip': desktop,
                       tracker_bench.NETRUNNER_BUNDLE: receiver,
                       'widget-package.json': json.dumps(outer_manifest, sort_keys=True).encode()})
    monkeypatch.setattr(tracker_bench, 'NETRUNNER_VARIANTS', {'max': release_id})
    monkeypatch.setitem(tracker_bench.RECEIVER_BUNDLES, tracker_bench.NETRUNNER_BUNDLE,
                        ('netrunner', '2.10.2', sha256(receiver).hexdigest()))
    monkeypatch.setattr(tracker_bench.reviewed_views, 'CLIENT_LINK_NETRUNNER', desktop_review)
    monkeypatch.setitem(tracker_bench.UNIFIED_WIDGET_SPECS, name,
                        ('netrunner', '2.10.12', desktop_review, 'ascent-netrunner-bench-fixture.zip', tracker_bench.NETRUNNER_BUNDLE))
    path = tmp_path / name
    path.write_bytes(unified)
    return SimpleNamespace(root=tmp_path, name=name, pin=pin, pins=pins,
                           release_id=release_id, flat=flat, unified=unified)


def test_unified_inspection_is_read_only_and_rejects_component_tampering(package):
    assert tracker_bench.netrunner_unified_release(package.root, package.release_id, package.pins) == package.flat
    assert sorted(p.name for p in package.root.iterdir()) == [package.name]
    with ZipFile(BytesIO(package.unified)) as z:
        files = {n: z.read(n) for n in z.namelist()}
    files['ascent-netrunner-bench-fixture.zip'] = b'tampered desktop'
    (package.root / package.name).write_bytes(archive(files))
    with pytest.raises(PackageInvalid):
        tracker_bench.netrunner_unified_release(package.root, package.release_id, package.pins)
    assert sorted(p.name for p in package.root.iterdir()) == [package.name]


def test_update_offer_prepares_component_only_when_explicitly_selected(package, monkeypatch):
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
        device_name='Ascent_VRX_max_WF', serial_number='fixture', hardware='fixture',
        firmware='fixture', host='127.0.0.1', source_ip='127.0.0.1')
    old = package.pins['netrunner-max-2.10.1']
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
        enrollments=None, enabled=lambda: True,
        transport=SimpleNamespace(inspect_netrunner_tools=lambda _: old['files']))
    @contextmanager
    def enrolled(current, *, key_type):
        assert current is target
        yield SimpleNamespace(check=lambda: None)
    monkeypatch.setattr(service, 'enrolled', enrolled)
    monkeypatch.setattr(service, '_netrunner_releases', lambda *_: ('max', package.pins))
    called = []
    monkeypatch.setattr(service, 'apply_selected_netrunner_download', lambda **kw: called.append(kw) or 'transaction')
    status = service.netrunner_widget_status(library=package.root, release_pins=package.pins)
    assert {'id': package.release_id, 'version': '2.10.2', 'action': 'update'} in status['available_releases']
    component = package.root / (package.release_id + '.zip')
    assert not component.exists()
    boot = '00000000-0000-0000-0000-000000000001'
    assert service.apply_netrunner_widget_action(reviewed_target=status['receiver'], library=package.root,
        release_id=package.release_id, release_pins=package.pins, action='update', expected_boot_id=boot) == 'transaction'
    assert component.read_bytes() == package.flat
    assert called[0]['expected_binding'] == target.binding
    assert called[0]['action'] == 'update'
    assert called[0]['expected_boot_id'] == boot


def test_update_never_overwrites_or_bypasses_a_corrupt_existing_component(package, monkeypatch):
    component = package.root / (package.release_id + '.zip')
    component.write_bytes(b'different existing file')
    with pytest.raises(FileExistsError):
        tracker_bench.prepare_netrunner_unified_release(package.root, package.release_id, package.pins)
    assert component.read_bytes() == b'different existing file'
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
        device_name='Ascent_VRX_max_WF', serial_number='fixture', hardware='fixture',
        firmware='fixture', host='127.0.0.1', source_ip='127.0.0.1')
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
        enrollments=None, enabled=lambda: True, transport=SimpleNamespace())
    monkeypatch.setattr(service, '_netrunner_releases', lambda *_: ('max', package.pins))
    calls = []
    monkeypatch.setattr(service, 'apply_selected_netrunner_download', lambda **kw: calls.append(kw))
    with pytest.raises(PackageInvalid):
        service.apply_netrunner_widget_action(reviewed_target=service._widget_target_document(target),
            library=package.root, release_id=package.release_id, release_pins=package.pins, action='update')
    assert not calls and component.read_bytes() == b'different existing file'


def test_changed_receiver_refuses_before_preparing_or_sending(package, monkeypatch):
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
        device_name='Ascent_VRX_max_WF', serial_number='fixture', hardware='fixture',
        firmware='fixture', host='127.0.0.1', source_ip='127.0.0.1')
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
        enrollments=None, enabled=lambda: True, transport=SimpleNamespace())
    monkeypatch.setattr(service, '_netrunner_releases', lambda *_: ('max', package.pins))
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        service.apply_netrunner_widget_action(reviewed_target={}, library=package.root,
            release_id=package.release_id, release_pins=package.pins, action='update')
    assert not (package.root / (package.release_id + '.zip')).exists()


@pytest.mark.parametrize('observed,error', [(None, 'WIDGET_BOOT_UNVERIFIED'),
    ('00000000-0000-0000-0000-000000000002', 'WIDGET_BOOT_CHANGED')])
def test_update_cannot_report_success_after_boot_change(monkeypatch, observed, error):
    files = {name: name.encode() for name in ('ascent_wifi_channels', 'wpa_cli', 'wpa_supplicant')}
    digests = {name: sha256(blob).hexdigest() for name, blob in files.items()}
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'))
    service = ReceiverService(selector=None, credentials=None, enrollments=None,
        enabled=lambda: True, transport=SimpleNamespace(inspect_netrunner_tools=lambda _: dict.fromkeys(files)))
    @contextmanager
    def enrolled(current, *, key_type):
        assert current is target
        yield SimpleNamespace(check=lambda: None)
    monkeypatch.setattr(service, 'enrolled', enrolled)
    calls = []
    monkeypatch.setattr(service, '_install_netrunner_tools', lambda *args, **kw: calls.append(kw) or 'transaction')
    monkeypatch.setattr(service, '_read_widget_session', lambda *_: ({'rc': 0}, {'boot_id': observed}))
    boot = '00000000-0000-0000-0000-000000000001'
    with pytest.raises(AccessDenied, match=error):
        service.manage_netrunner_release(target, key_type=None, verified_files=files,
            version='2.10.2', approved_versions={'2.10.2': digests}, action='install', expected_boot_id=boot)
    assert calls == [{'expected_boot_id': boot}]


BOOT = '00000000-0000-0000-0000-000000000001'
RESTART = '00000000-0000-0000-0000-000000000002'


@pytest.mark.parametrize('restart_after', ['inventory', 'ap_probe', 'ap_stop', 'address', 'remove', None])
def test_unload_is_bound_to_one_boot_through_readback(tmp_path, monkeypatch, restart_after):
    """Run the host's actual shell commands against a disposable simulated receiver."""
    import subprocess
    from ascent_core import receiver_ssh

    root = tmp_path / 'tools'
    root.mkdir()
    hook = tmp_path / 'startup'
    ap = tmp_path / 'ap'
    ap.mkdir()
    (ap / 'started').write_text('NETRUNNER_AP_STARTED\n')
    tools = ('ascent_wifi_channels', 'wpa_cli', 'wpa_supplicant')
    for name in tools:
        (root / name).write_text(name)
    files = {name: sha256(name.encode()).hexdigest() for name in tools}
    boot = tmp_path / 'boot'
    boot.write_text(BOOT + '\n')
    monkeypatch.setattr(receiver_ssh, '_NETRUNNER_ROOT', str(root))
    monkeypatch.setattr(receiver_ssh, '_NETRUNNER_STARTUP', str(hook))
    monkeypatch.setattr(receiver_ssh, '_NETRUNNER_CONTROL_DIR', str(tmp_path / 'control'))
    monkeypatch.setattr(receiver_ssh, '_NETRUNNER_TEMP_FILES', (str(tmp_path / 'ap.log'),))
    monkeypatch.setattr(receiver_ssh, '_NETRUNNER_AP_CONFIG_FILES', (str(tmp_path / 'ap.conf'),))
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
        device_name='Ascent_VRX_max_WF', serial_number='fixture', hardware='fixture', firmware='19.2.17',
        host='192.0.2.1', source_ip='192.0.2.2')
    calls = []

    def capture(args, env, **options):
        script = args[-1].replace('/proc/sys/kernel/random/boot_id', str(boot))
        script = script.replace('/tmp/ascent-netrunner-ap-v1', str(ap))
        prefix = 'pidof() { return 1; }; ip() { return 0; }; sync() { :; }; '
        result = subprocess.run(['sh', '-c', prefix + script], capture_output=True, timeout=5)
        for token, phase in [('NETRUNNER_INVENTORY_COMPLETE', 'inventory'),
                             ('NETRUNNER_AP_PRESENT', 'ap_probe'), ('NETRUNNER_AP_STOPPED', 'ap_stop'),
                             ('NETRUNNER_OWNED_ADDRESS_CLEARED', 'address'), ('NETRUNNER_TOOLS_REMOVED', 'remove')]:
            if token.encode() in result.stdout:
                calls.append(phase)
                if phase == restart_after:
                    boot.write_text(RESTART + '\n')
        return result.returncode, result.stdout

    @contextmanager
    def authenticated(*_args, **_kwargs):
        yield ['fixture'], {}

    @contextmanager
    def enrolled(*_args, **_kwargs):
        yield SimpleNamespace(target=target, host_public_key=None, credential=None, check=lambda: None)

    ssh = receiver_ssh.ReadinessSsh(channel=None, capture=capture)
    monkeypatch.setattr(ssh, '_authenticated_args', authenticated)
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=ssh, enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', enrolled)
    args = dict(reviewed_target=service._widget_target_document(target), library=tmp_path,
                release_id='fixture', release_pins={'fixture': {'widget_id': 'netrunner', 'files': files}},
                action='unload', expected_boot_id=BOOT)
    if restart_after:
        with pytest.raises(AccessDenied, match='WIDGET_BOOT_CHANGED'):
            service.apply_netrunner_widget_action(**args)
    else:
        assert service.apply_netrunner_widget_action(**args)
    assert ap.exists() == (restart_after in ('inventory', 'ap_probe'))
    assert root.exists() == (restart_after not in ('remove', None))
    if root.exists():
        assert {p.name: sha256(p.read_bytes()).hexdigest() for p in root.iterdir()} == files
    if restart_after and restart_after != 'remove':
        assert calls[-1] == restart_after


@pytest.mark.parametrize('case', ['update', 'rollback', 'drift', 'interrupted', 'restart', 'partial'])
def test_dependency_delta_checks_reused_tools_before_swapping(tmp_path, monkeypatch, case):
    import subprocess
    from ascent_core import receiver_ssh

    root = tmp_path / 'tools'
    root.mkdir()
    monkeypatch.setattr(receiver_ssh, '_NETRUNNER_ROOT', str(root))
    names = ('ascent_wifi_channels', 'wpa_cli', 'wpa_supplicant')
    original = {name: name.encode() for name in names}
    wanted = {**original, 'ascent_wifi_channels': b'new channels', 'wpa_supplicant': b'new supplicant'}
    for name, payload in original.items():
        (root / name).write_bytes(payload)
    shared = root / 'wpa_cli'
    inode = shared.stat().st_ino
    boot = tmp_path / 'boot'
    boot.write_text(BOOT + '\n')
    staged = []

    def capture(args, env, **kwargs):
        command = args[-1].replace('/proc/sys/kernel/random/boot_id', str(boot))
        if case == 'interrupted':
            command = 'mv() { case "$2" in *.wpa_supplicant.new-*) return 9;; esac; command mv "$@"; }; ' + command
        proc = subprocess.run(['sh', '-c', 'sync() { :; }; ' + command],
                              stdin=kwargs.get('source'), capture_output=True, timeout=5)
        if b'NETRUNNER_STAGE_VERIFIED' in proc.stdout:
            staged.append(kwargs['source'].tell())
            if case == 'restart':
                boot.write_text(RESTART + '\n')
        if case == 'drift' and b'NETRUNNER_BUNDLE_VERIFIED' in proc.stdout:
            shared.write_bytes(b'changed by another owner')
        if case == 'partial' and b'NETRUNNER_INVENTORY_COMPLETE' in proc.stdout:
            return 0, b'NETRUNNER_INVENTORY_COMPLETE\n'
        return proc.returncode, proc.stdout

    @contextmanager
    def authenticated(*_args, **_kwargs):
        yield ['fixture'], {}

    @contextmanager
    def enrolled(*_args, **_kwargs):
        yield SimpleNamespace(target=None, host_public_key=None, credential=None, check=lambda: None)

    ssh = receiver_ssh.ReadinessSsh(channel=None, capture=capture)
    monkeypatch.setattr(ssh, '_authenticated_args', authenticated)
    service = ReceiverService(selector=None, credentials=None, enrollments=None, transport=ssh, enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', enrolled)
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'))
    action = 'rollback' if case == 'rollback' else 'update'
    version = '2.10.0' if action == 'rollback' else '2.10.2'
    versions = {number: {n: sha256(data).hexdigest() for n, data in files.items()}
                for number, files in [('2.10.1', original), (version, wanted)]}
    errors = {'partial': 'INVENTORY_UNVERIFIED', 'restart': 'BOOT_CHANGED',
              'drift': 'ACTIVATION_UNCONFIRMED', 'interrupted': 'ACTIVATION_UNCONFIRMED'}
    args = dict(key_type=None, verified_files=wanted, version=version, approved_versions=versions,
                action=action, expected_boot_id=BOOT)
    if case in errors:
        with pytest.raises(AccessDenied, match=errors[case]):
            service.manage_netrunner_release(target, **args)
    else:
        transaction = service.manage_netrunner_release(target, **args)
        backup = root / ('.previous-' + transaction)
        assert {p.name: p.read_bytes() for p in backup.iterdir()} == original
    expected = original.copy() if case in errors else wanted
    if case == 'drift':
        expected['wpa_cli'] = b'changed by another owner'
    assert {name: (root / name).read_bytes() for name in names} == expected
    if case == 'interrupted':
        assert sorted(p.name for p in root.iterdir()) == sorted(names)
    assert shared.stat().st_ino == inode
    assert len(staged) == {'partial': 0, 'restart': 1}.get(case, 2)
