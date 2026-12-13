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
