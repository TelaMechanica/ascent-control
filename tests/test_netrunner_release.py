"""Bound NetRunner release receipts on a temporary filesystem."""
from contextlib import nullcontext
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

import pytest

from ascent_core import receiver_ssh, tracker_bench
from ascent_core.service_access import AccessDenied, ReceiverBinding
from ascent_core.service_receiver import ReceiverService


BOOT = '00000000-0000-0000-0000-000000000001'
LATEST = 'ascent-netrunner-2.10.12.zip'
PREVIOUS = 'ascent-netrunner-2.10.11.zip'


def archive(entries):
    out = BytesIO()
    with ZipFile(out, 'w') as package:
        for name, blob in entries.items():
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            package.writestr(entry, blob, compress_type=ZIP_DEFLATED, compresslevel=9)
    return out.getvalue()


@pytest.fixture
def bench(tmp_path, monkeypatch, request):
    family = getattr(request, 'param', 'max')
    component = tracker_bench.NETRUNNER_VARIANTS[family]
    profile = 'max' if family == 'max' else 'pro-18.21.10'
    library = tmp_path / 'Widgets'
    platform = tmp_path / 'platform'
    root = platform / 'netrunner'
    root.mkdir(parents=True)
    marker = platform / '.netrunner-release-v1'
    boot = tmp_path / 'boot'
    boot.write_text(BOOT + '\n')
    tools = {name: name.encode() for name in receiver_ssh._NETRUNNER_TOOLS}
    payload = archive({'payload/' + key: data for key, data in tools.items()})
    bundle = archive({'variants/' + family + '.zip': payload})
    bundle_name = tracker_bench.NETRUNNER_BUNDLE
    monkeypatch.setattr(tracker_bench, 'NETRUNNER_VARIANTS', {family: component})
    monkeypatch.setitem(tracker_bench.RECEIVER_BUNDLES, bundle_name,
                        ('netrunner', '2.10.2', sha256(bundle).hexdigest()))
    pin = dict(widget_id='netrunner', profile=profile, version=component.split('-')[-1],
               sha256=sha256(archive(tools)).hexdigest(), startup_sha256='1' * 64,
               files={key: sha256(data).hexdigest() for key, data in tools.items()})
    pins = {component: pin}
    widget, version, view, name, _ = tracker_bench.UNIFIED_WIDGET_SPECS[LATEST]
    desktop = b'reviewed desktop'
    updated = replace(view, digest=sha256(desktop).hexdigest())
    monkeypatch.setattr(tracker_bench.reviewed_views, 'PROFILE_NETRUNNERS',
                        (updated, tracker_bench.reviewed_views.PROFILE_NETRUNNER))
    monkeypatch.setitem(tracker_bench.UNIFIED_WIDGET_SPECS, LATEST, (widget, version, updated, name, bundle_name))
    manifest = {'id': widget, 'version': version, 'schema': 'ascent.widget.package.v1'}
    unified = archive({name: desktop, bundle_name: bundle,
                       'widget-package.json': json.dumps(manifest, sort_keys=True).encode()})
    (tmp_path / LATEST).write_bytes(unified)
    tracker_bench.import_candidate({'downloads': tmp_path}, library, 'downloads', LATEST, pins)
    _, pairs = tracker_bench.netrunner_pairs(profile, pins)
    for key, data in tools.items():
        (root / key).write_bytes(data)
    (root / 'boot.conf').write_text('preserve-this-setting')

    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
        device_name='Ascent_VRX_max_WF' if family == 'max' else 'Ascent_VRX_pro',
        firmware='19.2.17' if family == 'max' else 'Ascent_VRX_Pro_18_21_10',
        serial_number='fixture', hardware='Ascent-VRX-Pro-V3.0-1.0', host='fixture', source_ip=None)
    def capture(args, env, **kwargs):
        script = args[-1].replace('/usrdata/ascent', str(platform))
        script = script.replace('/proc/sys/kernel/random/boot_id', str(boot))
        result = subprocess.run(['sh', '-c', 'sync() { :; }; ' + script],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
        return result.returncode, result.stdout

    ssh = receiver_ssh.ReadinessSsh(channel=None, capture=capture)
    ssh._authenticated_args = lambda *a, **k: nullcontext((['fixture'], {}))
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=ssh, enabled=lambda: True)
    lease = SimpleNamespace(target=target, host_public_key=None, credential=None, check=lambda: None)
    service.enrolled = lambda *a, **kw: nullcontext(lease)
    def operate(action, suffix='@2.10.12'):
        return service.apply_netrunner_widget_action(reviewed_target=service._widget_target_document(target),
                library=library, release_id=component + suffix, release_pins=pins, action=action, expected_boot_id=BOOT)
    return SimpleNamespace(root=root, boot=boot, marker=marker, pair=pairs[LATEST], old=pairs[PREVIOUS],
                           status=lambda: service.netrunner_widget_status(library=library, release_pins=pins),
                           act=operate, desktop=library / name, tools=tools, service=service, ssh=ssh,
                           component=component, lease=lease)


@pytest.mark.parametrize('bench', ['max', 'pro'], indirect=True)
@pytest.mark.parametrize('previous', [False, True])
def test_unchanged_components_upgrade_only_the_release_receipt(bench, previous):
    if previous:
        bench.marker.write_text(bench.old.document)
    initial = {p.name: (p.stat().st_ino, p.read_bytes()) for p in bench.root.iterdir()}
    status = bench.status()
    assert status['installed_version'] == ('2.10.11' if previous else bench.pair.component_version)
    assert dict(action='update', id=bench.component + '@2.10.12', version='2.10.12') in status['available_releases']
    assert bench.act('update')
    assert bench.marker.read_bytes() == bench.pair.document.encode()
    assert initial == {p.name: (p.stat().st_ino, p.read_bytes()) for p in bench.root.iterdir()}
    report = bench.status()
    assert report['installed_version'] == '2.10.12'
    assert report['component_version'] == bench.pair.component_version
    assert report['available_releases'] == [dict(id=bench.component, version='2.10.12', action='unload')]
    report['receiver_session'] = {'boot_id': BOOT, 'receiver_id': 'fixture'}
    assert tracker_bench.receiver_lifecycle(report, [])['widgets']['netrunner']['receiver_payload_version'] == '2.10.12'
    with pytest.raises(AccessDenied, match='DIRECTION_INVALID'):
        bench.act('update')


@pytest.mark.parametrize('issue', ['boot', 'tamper', 'lock', 'foreign', 'old_offer', 'stale_file', 'lost_reply'])
def test_commit_failures_never_report_the_desktop_version_as_installed(bench, issue):
    if issue == 'boot':
        bench.boot.write_text(BOOT[::-1])
    if issue == 'tamper':
        bench.desktop.write_bytes(b'not the reviewed provider')
    if issue == 'lock':
        (bench.root / '.install-lock').mkdir()
    if issue == 'foreign':
        bench.marker.write_bytes(b'unknown')
    if issue in ('stale_file', 'lost_reply'):
        original = bench.ssh._run_reviewed_widget_command
        def execute(lease, command, timeout):
            if issue == 'stale_file' and 'RELEASE_COMMITTED' in command:
                (bench.root / 'wpa_cli').write_bytes(b'changed')
            if issue == 'lost_reply' and 'RELEASE_VERIFIED' in command:
                return {'rc': 1, 'stdout': ''}
            return original(lease, command, timeout)
        bench.ssh._run_reviewed_widget_command = execute
    with pytest.raises(AccessDenied):
        bench.act('update', '@2.10.11' if issue == 'old_offer' else '@2.10.12')
    if issue == 'foreign':
        assert bench.marker.read_bytes() == b'unknown'
    elif issue != 'lost_reply':
        assert not bench.marker.exists()
    assert bench.status()['installed_version'] != '2.10.12'


def test_interrupted_receipt_cleanup_requires_absence(bench):
    bench.marker.write_text(bench.pair.document)
    with pytest.raises(AccessDenied):
        bench.act('recover', '@clear')
    assert bench.marker.exists()
    for key in bench.tools:
        (bench.root / key).unlink()
    report = bench.status()
    assert report['recovery_required'] and report['available_releases'][0]['action'] == 'recover'
    assert bench.act('recover', '@clear')
    assert not bench.marker.exists()
    assert bench.status()['available_releases'] == [dict(action='install', version='2.10.12',
                                                         id=bench.component + '@2.10.12')]


def test_install_and_remove_record_the_verified_receiver_state(bench, monkeypatch):
    for key in bench.tools:
        (bench.root / key).unlink()
    def install(**kwargs):
        for key, data in bench.tools.items():
            (bench.root / key).write_bytes(data)
        return 'transaction'
    def remove(*args, **kwargs):
        for key in bench.tools:
            (bench.root / key).unlink()
    monkeypatch.setattr(bench.service, 'apply_selected_netrunner_download', install)
    monkeypatch.setattr(bench.ssh, 'netrunner_ap_state', lambda *a, **kw: 'NONE')
    monkeypatch.setattr(bench.ssh, 'remove_netrunner', remove)
    monkeypatch.setattr(bench.service, '_settle_netrunner_ap_before_unload', lambda *a, **kw: None)
    monkeypatch.setattr(bench.service, '_clear_netrunner_client_address_before_unload', lambda *a, **kw: None)
    assert bench.act('install') == 'transaction'
    assert bench.status()['installed_version'] == bench.pair.version
    assert bench.act('unload', '')
    assert not bench.marker.exists()
    assert not bench.status()['files_present']
    assert (bench.root / 'boot.conf').read_text() == 'preserve-this-setting'


def test_killed_writer_releases_receipt_lock_without_cleanup(bench):
    guard = receiver_ssh.netrunner_writer_guard(str(bench.root))
    with subprocess.Popen(['sh', '-ec', guard + '; echo held; exec sleep 30'],
                          stdout=subprocess.PIPE) as writer:
        try:
            assert writer.stdout.readline() == b'held\n'
            with pytest.raises(AccessDenied):
                bench.act('update')
            assert not bench.marker.exists()
        finally:
            writer.kill()
    assert not (bench.root / '.install-lock').exists()
    assert bench.act('update')
    assert bench.status()['installed_version'] == '2.10.12'
