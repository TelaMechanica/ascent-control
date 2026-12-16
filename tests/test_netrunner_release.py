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
from widget_shell_fixture import local_widget_shell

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
    member = 'variants/' + family + '.zip'
    descriptor = {'schema': 'ascent.receiver_widget_bundle.v1', 'id': 'netrunner', 'version': '2.10.2',
                  'profiles': {family: {'file': member, 'version': component.split('-')[-1]}}}
    bundle = archive({member: payload, 'bundle.json': json.dumps(descriptor).encode()})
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

    ssh = receiver_ssh.ReadinessSsh(channel=None, capture=local_widget_shell(capture))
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
                           component=component, lease=lease, pins=pins)


@pytest.mark.parametrize('bench', ['max', 'pro'], indirect=True)
@pytest.mark.parametrize('case', ['installed', 'previous', 'changed', 'unknown', 'truncated'])
def test_status_checks_the_receipt_and_payload_in_one_round_trip(bench, monkeypatch, case):
    pair = bench.old if case == 'previous' else bench.pair
    bench.marker.write_text('unknown' if case == 'unknown' else pair.document)
    execute = bench.ssh._run_reviewed_widget_command
    calls = []

    def observe(lease, command, timeout):
        calls.append(timeout)
        if case == 'changed':
            # Inventory was valid. Reject a file changed before receipt verification.
            (bench.root / 'wpa_cli').write_bytes(b'changed')
        result = execute(lease, command, timeout)
        if case == 'truncated':
            return {'rc': 0, 'stdout': 'release ' + pair.digest + '\n'}
        return result

    monkeypatch.setattr(bench.ssh, '_run_reviewed_widget_command', observe)
    report = bench.status()
    assert len(calls) == 1
    if case in ('installed', 'previous'):
        assert report['installed_version'] == pair.version
    else:
        assert report['installed_version'] is None
        assert report['recovery_required'] and not report['available_releases']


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


def test_provider_release_requires_unambiguous_verified_zip(bench, monkeypatch):
    views = tracker_bench.reviewed_views
    name = bench.desktop.name
    review = tracker_bench.UNIFIED_WIDGET_SPECS[LATEST][2]
    monkeypatch.setitem(views.REVIEWS, name, review)
    library = bench.desktop.parent
    archive = library / LATEST
    digest = sha256(archive.read_bytes()).hexdigest()
    row, = [r for r in tracker_bench.discover({'library': library}, bench.pins) if r['name'] == name]
    assert row['release_sha256'] == digest and row['release_version'] == '2.10.12'
    data, _, identity = views.read_view(library, name, digest)
    assert data == bench.desktop.read_bytes()
    assert identity == dict(release_name=LATEST, release_sha256=digest,
                            release_version='2.10.12', provider_build=review.build)
    with pytest.raises(ValueError, match='changed'):
        views.read_view(library, name, '0' * 64)
    monkeypatch.setitem(tracker_bench.UNIFIED_WIDGET_SPECS, 'ascent-netrunner-2.10.13.zip',
                        ('netrunner', '2.10.13', review, name, tracker_bench.NETRUNNER_BUNDLE))
    with pytest.raises(ValueError, match='Ambiguous'):
        views.read_view(library, name, digest)


@pytest.mark.parametrize('damage', ['missing', 'changed', 'bundle', 'desktop'])
def test_resume_requires_matching_release_even_with_live_process(bench, monkeypatch, damage):
    views = tracker_bench.reviewed_views
    name = bench.desktop.name
    library = bench.desktop.parent
    archive = library / LATEST
    digest = sha256(archive.read_bytes()).hexdigest()
    monkeypatch.setitem(views.REVIEWS, name, tracker_bench.UNIFIED_WIDGET_SPECS[LATEST][2])
    manager = views.ReviewedViews()
    started = []

    def launch(data, review, config, **options):
        stopped = []
        view = SimpleNamespace(binding=None, release=options['release'],
                               process=SimpleNamespace(poll=lambda: 0 if stopped else None))
        view.close = lambda: stopped.append(True)
        started.append(view)
        return view

    monkeypatch.setattr(views, 'RunningView', launch)
    try:
        manager.load(library, library, name, release_sha256=digest)
        manager.load(library, library, name, release_sha256=digest)
        assert len(started) == 1
        if damage == 'missing':
            archive.unlink()
        elif damage == 'changed':
            archive.write_bytes(archive.read_bytes() + b'changed')
        elif damage == 'bundle':
            (library / tracker_bench.NETRUNNER_BUNDLE).write_bytes(b'changed')
        else:
            bench.desktop.write_bytes(b'changed')
        with pytest.raises((ValueError, FileNotFoundError)):
            manager.load(library, library, name, release_sha256=digest)
        assert len(started) == 1
    finally:
        manager.close()


@pytest.mark.parametrize('bench', ['max', 'pro'], indirect=True)
def test_receiver_receipt_prevents_reopening_old_provider(bench):
    check = bench.service.netrunner_view_binding
    bench.marker.write_text(bench.old.document)
    assert check(bench.pins, provider_digest=bench.old.provider_sha256)
    assert bench.act('update')
    with pytest.raises(AccessDenied, match='NETRUNNER_PROVIDER_MISMATCH'):
        check(bench.pins, provider_digest=bench.old.provider_sha256)
    assert check(bench.pins, provider_digest=bench.pair.provider_sha256)


@pytest.mark.parametrize('bench', ['max', 'pro'], indirect=True)
def test_rollback_requires_retained_verified_provider_and_preserves_wifi(bench, monkeypatch):
    library = bench.desktop.parent
    widget, version, view, name, bundle = tracker_bench.UNIFIED_WIDGET_SPECS[PREVIOUS]
    desktop = b'prior reviewed desktop'
    prior = replace(view, digest=sha256(desktop).hexdigest())
    views = tracker_bench.reviewed_views
    monkeypatch.setattr(views, 'PROFILE_NETRUNNERS', (views.PROFILE_NETRUNNERS[0], prior))
    monkeypatch.setitem(tracker_bench.UNIFIED_WIDGET_SPECS, PREVIOUS, (widget, version, prior, name, bundle))
    manifest = dict(id=widget, version=version, schema='ascent.widget.package.v1')
    raw = archive({name: desktop, bundle: (library / bundle).read_bytes(),
                   'widget-package.json': json.dumps(manifest, sort_keys=True).encode()})
    initial = {p.name: (p.stat().st_ino, p.read_bytes()) for p in bench.root.iterdir()}
    assert bench.act('update')
    with pytest.raises(AccessDenied, match='NOT_APPROVED'):
        bench.act('rollback', '@2.10.11')
    (library / PREVIOUS).write_bytes(raw)
    (library / name).write_bytes(desktop)
    offer = dict(action='rollback', id=bench.component + '@2.10.11', version='2.10.11')
    assert offer in bench.status()['available_releases']
    with pytest.raises(AccessDenied, match='DIRECTION_INVALID'):
        bench.act('rollback')
    assert bench.act('rollback', '@2.10.11')
    assert bench.status()['installed_version'] == '2.10.11'
    assert bench.act('update')
    assert bench.status()['installed_version'] == '2.10.12'
    (library / name).write_bytes(b'changed')
    assert offer not in bench.status()['available_releases']
    with pytest.raises(AccessDenied, match='RELEASE_UNVERIFIED'):
        bench.act('rollback', '@2.10.11')
    assert bench.marker.read_text() == bench.pair.document
    assert initial == {p.name: (p.stat().st_ino, p.read_bytes()) for p in bench.root.iterdir()}


@pytest.mark.parametrize('interruption', [None, 'before_receipt', 'after_receipt'])
def test_changed_payload_journal_binds_both_receipts(bench, monkeypatch, interruption):
    old = bench.pair
    bench.marker.write_text(old.document)
    data = b'new executable fixture'
    files = dict(old.files, wpa_supplicant=sha256(data).hexdigest())
    new = replace(old, version='2.10.13', component_version='2.10.13', files=files)
    transaction = 'a' * 16
    staged = Path(receiver_ssh._netrunner_stage_path('wpa_supplicant', transaction))
    (bench.root / staged.name).write_bytes(data)
    untouched = bench.root / 'wpa_cli'
    inode = untouched.stat().st_ino
    real_capture = bench.ssh._capture

    def capture(args, env, **kwargs):
        if 'NETRUNNER_BUNDLE_ACTIVATED' in args[-1]:
            marker = "trap - 0; " if interruption == 'before_receipt' else "echo NETRUNNER_BUNDLE_ACTIVATED"
            assert args[-1].count(marker) == 1
            args = [*args[:-1], args[-1].replace(marker, 'kill -9 $$; ')]
        return real_capture(args, env, **kwargs)

    def activate():
        bench.ssh.activate_netrunner_stage(bench.lease, transaction=transaction,
            expected_files=files, expected_current=old.files, expected_boot_id=BOOT,
            transition=(old, new))

    if interruption:
        monkeypatch.setattr(bench.ssh, '_capture', capture)
        with pytest.raises(AccessDenied, match='ACTIVATION_UNCONFIRMED'):
            activate()
        observed, pending = bench.ssh.inspect_netrunner_installation(bench.lease)
        assert pending[5:] == (old.digest, new.digest)
        assert observed == files
        assert bench.marker.read_text() == (old if interruption == 'before_receipt' else new).document
        with pytest.raises(AccessDenied, match='RECOVERY_CONFLICT'):
            bench.ssh.recover_netrunner_stage(bench.lease, pending=pending, observed=observed,
                                              expected_boot_id=BOOT, transition=(old, replace(new, version='3.0')))
        bench.ssh.recover_netrunner_stage(bench.lease, pending=pending, observed=observed,
                                          expected_boot_id=BOOT, transition=(old, new))
    else:
        activate()
    assert bench.ssh.inspect_netrunner_installation(bench.lease) == (files, None)
    assert bench.marker.read_text() == new.document
    assert untouched.stat().st_ino == inode
    assert (bench.root / 'boot.conf').read_text() == 'preserve-this-setting'


@pytest.mark.parametrize('changed,source_present,offered', [
    (True, False, False), (True, True, True), (False, False, True)])
def test_rollback_requires_retained_source_for_payload_change(bench, monkeypatch, changed,
                                                               source_present, offered):
    service = bench.service
    old = bench.old
    if changed:
        old = replace(old, files={**old.files, next(iter(old.files)): 'f' * 64})
    pairs = {LATEST: bench.pair, PREVIOUS: old}
    monkeypatch.setattr(tracker_bench, 'netrunner_pairs', lambda *_: (bench.component, pairs))
    monkeypatch.setattr(service, '_netrunner_component_status', lambda **kw: dict(
        receiver=service._widget_target_document(bench.lease.target), files_present=True,
        installed_version=bench.pair.component_version, available_releases=[]))
    monkeypatch.setattr(service, '_netrunner_status_receipt', lambda *_: bench.pair)

    def imported(library, pins, candidates):
        if source_present and LATEST in candidates:
            return bench.pair
        return candidates.get(PREVIOUS)

    monkeypatch.setattr(tracker_bench, 'imported_netrunner_pair', imported)
    report = bench.status()
    actions = [row['action'] for row in report['available_releases']]
    assert 'unload' in actions
    assert ('rollback' in actions) is offered
    if not offered:
        assert report['package_error'] == 'NETRUNNER_RELEASE_UNVERIFIED'
