"""An operation can reuse only existing protected receiver enrollment."""
from types import SimpleNamespace
import pytest
from ascent_core.service_access import AccessDenied, ReceiverBinding
from ascent_core.service_enrollment import ReceiverEnrollment
from ascent_core.service_receiver import ReceiverService
from ascent_core.service_records import host_key_fingerprint
from test_service_credentials import synthetic


def test_existing_enrollment_is_required_and_scoped_to_the_operation():
    credential = synthetic()
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                             device_name='fixture', firmware='fixture')
    record = ReceiverEnrollment('fixture', credential.public_key, host_key_fingerprint(credential.public_key))
    state = {'target': target, 'record': None}

    def selected(current):
        if current != state['target']:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')

    service = ReceiverService(
        selector=SimpleNamespace(check=selected, check_selection=selected),
        enrollments=SimpleNamespace(lookup=lambda identity: state['record']),
        credentials=lambda kind: SimpleNamespace(load=lambda: credential),
        transport=None, enabled=lambda: True,
    )
    with pytest.raises(AccessDenied, match='ENROLLMENT_REQUIRED'):
        with service.enrolled(target, key_type='ed25519'):
            pytest.fail('an untrusted receiver was admitted')

    state['record'] = record
    with service.enrolled(target, key_type='ed25519') as lease:
        assert lease.target == target and lease.host_public_key == record.host_public_key
        lease.check()
        state['target'] = None
        with pytest.raises(AccessDenied, match='BINDING_CHANGED'):
            lease.check()
        state['target'] = target
        state['record'] = None
        with pytest.raises(AccessDenied, match='ENROLLMENT_CHANGED'):
            lease.check()
    with pytest.raises(AccessDenied, match='LEASE_CLOSED'):
        lease.check()


def test_network_inventory_uses_pinned_connection_and_rejects_incomplete_reply(tmp_path):
    from contextlib import contextmanager
    from ascent_core.service_receiver import EnrolledReceiver
    from ascent_core.receiver_ssh import ReadinessSsh

    credential = synthetic()
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'))
    identity = tmp_path / 'fixture-key'

    @contextmanager
    def materialize(current):
        assert current == credential
        yield identity, {}, tmp_path

    @contextmanager
    def channel(current, check):
        assert current is target
        check()
        yield '127.0.0.1', 1234

    complete = b'__LINK__\neth0\n__ADDR__\n__LEASE__\n__NETWORK_INVENTORY_END__\n'
    responses = iter([(0, complete), (0, complete.split(b'__NETWORK_INVENTORY_END__')[0])])

    def capture(args, env):
        assert 'StrictHostKeyChecking=yes' in args
        assert 'PreferredAuthentications=publickey' in args
        assert args[-2] == '127.0.0.1' and 'ip -o link show' in args[-1]
        assert (tmp_path / 'known').read_text().endswith(credential.public_key + '\n')
        return next(responses)

    transport = ReadinessSsh(channel=SimpleNamespace(open=channel), materializer=materialize, capture=capture)
    enrollment = EnrolledReceiver(target, credential.public_key, credential, lambda: None)
    assert transport.read_network_inventory(enrollment) == '__LINK__\neth0\n__ADDR__\n__LEASE__\n'
    with pytest.raises(AccessDenied, match='INVENTORY_INCOMPLETE'):
        transport.read_network_inventory(enrollment)


def test_netrunner_transfer_accepts_only_pinned_bytes_and_fixed_staging_names(monkeypatch):
    from contextlib import contextmanager
    import hashlib
    from ascent_core.receiver_ssh import ReadinessSsh

    payload = b'test receiver asset'
    digest = hashlib.sha256(payload).hexdigest()
    calls = []

    @contextmanager
    def authenticated(*args, stdin):
        assert stdin
        yield ['test-openssh'], {}

    def capture(args, env, *, source):
        assert source.read() == payload
        assert 'cat > /usrdata/ascent/netrunner/.wpa_cli.new-0123456789abcdef' in args[-1]
        assert 'mv ' not in args[-1]
        calls.append(args)
        return 0, b'NETRUNNER_STAGE_VERIFIED\n'

    transport = ReadinessSsh(channel=None, capture=capture)
    monkeypatch.setattr(transport, '_authenticated_args', authenticated)
    enrolled = SimpleNamespace(target=None, host_public_key=None, credential=None, check=None)
    arguments = {'filename': 'wpa_cli', 'transaction': '0123456789abcdef',
                 'payload': payload, 'expected_digest': digest}
    for changed, error in (({'filename': '../wpa_cli'}, 'TOOL_NOT_ALLOWED'),
                           ({'payload': b'changed'}, 'TOOL_DIGEST_MISMATCH'),
                           ({'transaction': 'other'}, 'STAGE_ID_INVALID')):
        with pytest.raises(AccessDenied, match=error):
            transport.stage_netrunner_tool(enrolled, **(arguments | changed))
    assert not calls
    transport.stage_netrunner_tool(enrolled, **arguments)
    assert len(calls) == 1


@pytest.mark.parametrize('action', ['install', 'update'])
def test_complete_netrunner_package_is_staged_through_one_enrollment(monkeypatch, tmp_path, action):
    from contextlib import contextmanager
    import hashlib
    import zipfile

    target = object()
    binding = object()
    calls = []

    def stage(enrollment, **data):
        assert enrollment is binding
        calls.append(data)

    def verify(enrollment, **data):
        assert enrollment is binding
        assert {item['filename']: item['expected_digest'] for item in calls} == data['expected_files']
        assert {item['transaction'] for item in calls} == {data['transaction']}

    previous = {name: hashlib.sha256(('old-' + name).encode()).hexdigest()
                for name in ('wpa_cli', 'wpa_supplicant', 'ascent_wifi_channels')}
    starting_inventory = previous if action == 'update' else {}
    installed = starting_inventory.copy()
    publish_activation = True

    def activate(enrollment, expected_current, **data):
        assert expected_current == (previous if action == 'update' else None)
        verify(enrollment, **data)
        if publish_activation:
            installed.update(data['expected_files'])

    transport = SimpleNamespace(inspect_netrunner_tools=lambda current: {name: installed.get(name) for name in files},
                                prepare_netrunner_stage=lambda current: None,
                                stage_netrunner_tool=stage, verify_netrunner_stage=verify,
                                activate_netrunner_stage=activate)
    service = ReceiverService(selector=None, credentials=None, enrollments=None,
                              transport=transport, enabled=lambda: True)
    binding = SimpleNamespace(check=lambda: None)

    @contextmanager
    def enrolled(current, *, key_type):
        assert current is target and key_type == 'ed25519'
        yield binding

    monkeypatch.setattr(service, 'enrolled', enrolled)
    files = {name: name.encode() for name in ('wpa_cli', 'wpa_supplicant', 'ascent_wifi_channels')}
    versions = {'2.10.0': previous, '2.10.1': {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}}
    archive = tmp_path / 'widget.zip'
    with zipfile.ZipFile(archive, 'w') as package:
        for name, data in files.items():
            package.writestr(name, data)
    with pytest.raises(AccessDenied, match='INVENTORY_INVALID'):
        service.manage_netrunner_release(target, key_type='ed25519', version='2.10.1',
            approved_versions=versions, action=action, verified_files={'wpa_cli': b'partial'})
    assert not calls
    tx = service.apply_netrunner_download(target, key_type='ed25519', archive=archive,
        archive_digest=hashlib.sha256(archive.read_bytes()).hexdigest(), version='2.10.1',
        approved_versions=versions, action=action)
    assert len(calls) == 3
    for step in calls:
        assert step['transaction'] == tx
        assert step['expected_digest'] == hashlib.sha256(step['payload']).hexdigest()

    installed.clear()
    installed.update(starting_inventory)
    calls.clear()
    publish_activation = False
    with pytest.raises(AccessDenied, match='NETRUNNER_ACTIVATION_UNCONFIRMED'):
        service.apply_netrunner_download(target, key_type='ed25519', archive=archive,
            archive_digest=hashlib.sha256(archive.read_bytes()).hexdigest(), version='2.10.1',
            approved_versions=versions, action=action)
    assert len(calls) == 3
    assert installed == starting_inventory


@pytest.mark.parametrize('failure', [None, 'stale', 'interrupted', 'boot'])
def test_activate_netrunner_bundle_preserves_previous_files_on_failure(tmp_path, monkeypatch, failure):
    from contextlib import contextmanager
    import hashlib
    from pathlib import Path
    import subprocess
    from ascent_core import receiver_ssh

    monkeypatch.setattr(receiver_ssh, '_NETRUNNER_ROOT', str(tmp_path))
    names = ('ascent_wifi_channels', 'wpa_cli', 'wpa_supplicant')
    transaction = '0123456789abcdef'
    old = {name: b'previous ' + name.encode() for name in names}
    new = {name: b'next ' + name.encode() for name in names}
    for name in names:
        (tmp_path / name).write_bytes(old[name])
        (tmp_path / f'.{name}.new-{transaction}').write_bytes(new[name])
    if failure == 'stale':
        (tmp_path / 'wpa_cli').write_bytes(b'changed outside install')

    @contextmanager
    def authenticated(*args):
        yield ['local test shell'], {}

    def capture(args, env):
        prefix = ('mv() { case "$2" in *".wpa_cli.new-"*) return 9;; esac; command mv "$@"; }; '
                  if failure == 'interrupted' else '')
        result = subprocess.run(['sh', '-c', prefix + args[-1]], capture_output=True, timeout=5)
        return result.returncode, result.stdout

    ssh = receiver_ssh.ReadinessSsh(channel=None, capture=capture)
    monkeypatch.setattr(ssh, '_authenticated_args', authenticated)
    enrollment = SimpleNamespace(target=None, host_public_key=None, credential=None, check=None)
    hashes = lambda files: {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    args = {'transaction': transaction, 'expected_files': hashes(new), 'expected_current': hashes(old)}
    if failure == 'boot':
        current_boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        other_boot = '00000000-0000-0000-0000-000000000000'
        if current_boot == other_boot:
            other_boot = '11111111-1111-1111-1111-111111111111'
        args['expected_boot_id'] = other_boot
    if failure:
        with pytest.raises(AccessDenied, match='ACTIVATION_UNCONFIRMED'):
            ssh.activate_netrunner_stage(enrollment, **args)
        expected = old | ({'wpa_cli': b'changed outside install'} if failure == 'stale' else {})
    else:
        ssh.activate_netrunner_stage(enrollment, **args)
        expected = new
    assert {name: (tmp_path / name).read_bytes() for name in names} == expected
    assert not (tmp_path / '.install-lock').exists()


def test_selected_pro_never_uses_max_download_or_unrelated_board(tmp_path, monkeypatch):
    binding = ReceiverBinding(1, 'fixture', 'attached')
    target = SimpleNamespace(binding=binding, device_name='Ascent_VRX_pro', serial_number='1234',
                             hardware='Ascent-VRX-Pro-V3.0-1.0', firmware='Ascent_VRX_Pro_18_21_10')
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=None, enabled=lambda: True)
    selected = []
    monkeypatch.setattr(service, 'apply_netrunner_download', lambda current, **args: selected.append(args))
    pin = {'widget_id': 'netrunner', 'version': '2.10.1', 'files': {'test': 'digest'}, 'sha256': 'a' * 64}
    pins = {'netrunner-max-2.10.1': pin, 'netrunner-pro-2.10.1': {**pin, 'profile': 'pro-18.21.10'}}
    args = {'expected_binding': binding, 'key_type': 'ed25519', 'library': tmp_path, 'release_id': None,
            'release_pins': pins, 'action': 'install'}
    with pytest.raises(AccessDenied, match='DOWNLOAD_REQUIRED'):
        service.apply_selected_netrunner_download(**args)
    (tmp_path / 'netrunner-pro-2.10.1.zip').write_bytes(b'synthetic archive')
    with pytest.raises(AccessDenied, match='RELEASE_NOT_APPROVED'):
        service.apply_selected_netrunner_download(**{**args, 'release_id': 'netrunner-max-2.10.1'})
    assert not selected
    service.apply_selected_netrunner_download(**args)
    assert selected[0]['archive'].name == 'netrunner-pro-2.10.1.zip'
    target.hardware = 'unqualified board'
    with pytest.raises(AccessDenied, match='PROFILE_UNSUPPORTED'):
        service.apply_selected_netrunner_download(**args)
    assert len(selected) == 1


def test_widget_status_verifies_pinned_download_and_action_rechecks_it(monkeypatch, tmp_path):
    from contextlib import contextmanager
    import hashlib
    import zipfile

    from ascent_core.widget_sdk import PackageInvalid

    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
        device_name='Ascent_VRX_max_WF', serial_number='fixture-serial',
        hardware='fixture-hardware', firmware='fixture-firmware',
        host='127.0.0.1', source_ip='127.0.0.1')
    release_id = 'netrunner-max-2.10.2'
    missing_id = 'netrunner-max-2.10.1'
    archive = tmp_path / (release_id + '.zip')
    files = {name: name.encode() for name in ('ascent_wifi_channels', 'wpa_cli', 'wpa_supplicant')}
    with zipfile.ZipFile(archive, 'w') as package:
        for name, data in files.items():
            package.writestr(name, data)
    valid = archive.read_bytes()
    pin = {'widget_id': 'netrunner', 'version': '2.10.2',
           'sha256': hashlib.sha256(valid).hexdigest(),
           'files': {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}}
    pins = {missing_id: {**pin, 'version': '2.10.1'}, release_id: pin}
    enrollment_checks = []

    @contextmanager
    def enrolled(current, *, key_type):
        assert current is target
        enrollment_checks.append(current)
        yield SimpleNamespace(check=lambda: None)

    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
        enrollments=None, enabled=lambda: True,
        transport=SimpleNamespace(inspect_netrunner_tools=lambda _: dict.fromkeys(files)))
    monkeypatch.setattr(service, 'enrolled', enrolled)
    args = {'library': tmp_path, 'release_pins': pins}
    status = service.netrunner_widget_status(**args)
    assert status['release_archives'] == [
        {'id': missing_id, 'version': '2.10.1', 'state': 'missing'},
        {'id': release_id, 'version': '2.10.2', 'state': 'verified'}]
    assert status['available_releases'] == [
        {'id': release_id, 'version': '2.10.2', 'action': 'install'}]
    assert archive.read_bytes() == valid

    archive.write_bytes(b'replaced after status')
    with pytest.raises(PackageInvalid, match='digest differs'):
        service.apply_netrunner_widget_action(reviewed_target=status['receiver'],
            release_id=release_id, action='install', **args)
    assert enrollment_checks == [target]
    status = service.netrunner_widget_status(**args)
    assert status['release_archives'][1]['state'] == 'invalid'
    assert status['available_releases'] == []


@pytest.mark.parametrize('condition', [
    'clear', 'approved-backup', 'unknown-backup', 'known-hook', 'hook', 'linked-config',
    'known-hook-backup', 'unknown-hook-backup',
    'transient', 'unowned-control', 'unexpected', 'stale', 'network', 'bad-pid', 'lock',
    'vendor-process', 'owned-process', 'owned-ap', 'owned-process-stuck', 'legacy-dhcp',
    'interrupted', 'interrupted-hook',
])
def test_remove_netrunner_verifies_ownership(tmp_path, monkeypatch, condition):
    import hashlib
    import subprocess
    from contextlib import contextmanager

    from ascent_core import receiver_ssh

    root = tmp_path / 'netrunner'
    root.mkdir()
    hook = tmp_path / 'startup'
    monkeypatch.setattr(receiver_ssh, '_NETRUNNER_ROOT', str(root))
    monkeypatch.setattr(receiver_ssh, '_NETRUNNER_STARTUP', str(hook))
    logs = tmp_path / 'netrunner.log'
    control = tmp_path / 'control'
    ap_config = tmp_path / 'ap.conf'
    monkeypatch.setattr(receiver_ssh, '_NETRUNNER_AP_CONFIG_FILES', (str(ap_config),))
    monkeypatch.setattr(receiver_ssh, '_NETRUNNER_TEMP_FILES', (str(logs), str(ap_config)))
    monkeypatch.setattr(receiver_ssh, '_NETRUNNER_CONTROL_DIR', str(control))
    names = ('ascent_wifi_channels', 'wpa_cli', 'wpa_supplicant')
    for name in names:
        (root / name).write_text(name)
    backup = root / '.previous-0123456789abcdef'
    backup.mkdir()
    digests = {name: hashlib.sha256(name.encode()).hexdigest() for name in names}
    if condition in ('approved-backup', 'unknown-backup'):
        for name in names:
            (backup / name).write_text(name if condition == 'approved-backup' else 'unknown')
    if condition in ('known-hook-backup', 'unknown-hook-backup'):
        startup_backup = root / 'startup-backups' / 'startup.before-1.3.1.backup'
        startup_backup.parent.mkdir()
        startup_backup.write_text('reviewed startup hook' if condition == 'known-hook-backup' else 'unknown hook')
    if condition == 'lock':
        (root / '.install-lock').mkdir()
    if condition == 'owned-ap':
        ap_config.write_text('widget AP fixture')
    if condition == 'legacy-dhcp':
        (root / 'wpa.conf').write_text('widget client fixture')
    if condition in ('transient', 'unowned-control'):
        logs.write_text('widget fixture log')
        control.mkdir()
        if condition == 'unowned-control':
            (control / 'foreign').write_text('retain')
    if condition in ('known-hook', 'interrupted-hook'):
        hook.write_text('reviewed startup hook')
        (root / 'boot.conf').write_text('fixture boot settings')
        (root / 'wpa.conf').write_text('fixture client settings')
    elif condition == 'linked-config':
        outside = tmp_path / 'keep'
        outside.write_text('leave intact')
        (root / 'wpa.conf').symlink_to(outside)
    elif condition == 'hook':
        hook.write_text('unreviewed startup hook')
    elif condition == 'unexpected':
        (root / 'unowned').write_text('leave untouched')
    elif condition == 'stale':
        (root / 'wpa_cli').write_text('changed after readback')

    @contextmanager
    def authenticated(*_, **options):
        assert options == {'channel_timeout': 30}
        yield ['local test shell'], {}

    def capture(args, env, *, timeout):
        assert timeout == 25
        prefix = 'pidof() { return '+('0' if condition == 'network' else '1')+'; }; '
        command = args[-1]
        if condition in ('vendor-process', 'owned-process', 'owned-ap', 'owned-process-stuck', 'legacy-dhcp'):
            fake = tmp_path / 'proc' / '321'
            fake.mkdir(parents=True)
            vendor = tmp_path / 'vendor'
            vendor.write_text('fixture binary')
            current = vendor if condition in ('vendor-process', 'owned-ap', 'legacy-dhcp') else root / 'wpa_supplicant'
            (fake / 'exe').symlink_to(current)
            argv = [str(current)]
            if condition == 'owned-ap':
                argv.append(str(ap_config))
            elif condition == 'legacy-dhcp':
                argv.extend(['-i', 'wlan0'])
            (fake / 'cmdline').write_bytes(b'\0'.join(arg.encode() for arg in argv) + b'\0')
            (fake / 'stat').write_text('321 (fixture) ' + ' '.join(['S'] + ['0'] * 19))
            stopped = tmp_path / 'stopped'
            prefix = (
                f'pidof() {{ if [ ! -f {stopped} ]; then echo 321; else return 1; fi; }}; '
                'sleep() { :; }; '
                + (f'kill() {{ test "$1" = 321 && touch {stopped}; }}; '
                   if condition in ('owned-process', 'owned-ap') else 'kill() { test "$1" = 321; }; ')
            )
            command = command.replace('/proc/', str(fake.parent) + '/')
        if condition == 'bad-pid':
            prefix = 'pidof() { echo 0; }; kill() { return 99; }; '
        if condition in ('interrupted', 'interrupted-hook'):
            prefix += 'mv() { case "$1" in */wpa_cli) return 9;; esac; command mv "$@"; }; '
        result = subprocess.run(['sh', '-c', prefix + command], capture_output=True, timeout=10)
        return result.returncode, result.stdout

    ssh = receiver_ssh.ReadinessSsh(channel=None, capture=capture)
    monkeypatch.setattr(ssh, '_authenticated_args', authenticated)
    enrollment = SimpleNamespace(target=None, host_public_key=None, credential=None, check=None)
    request = {'transaction': '0123456789abcdef', 'expected_files': digests,
               'approved_backups': [digests],
               'startup_hashes': [hashlib.sha256(b'reviewed startup hook').hexdigest()]}
    if condition in ('clear', 'approved-backup', 'known-hook', 'known-hook-backup', 'transient', 'vendor-process', 'owned-process', 'owned-ap'):
        ssh.remove_netrunner(enrollment, **request)
        assert not root.exists()
        assert not hook.exists()
        assert not logs.exists()
        assert not control.exists()
    else:
        with pytest.raises(AccessDenied, match='OWNERSHIP_UNVERIFIED|NETWORK_STATE_UNVERIFIED|LEGACY_DHCP_ACTIVE|RECEIVER_LOCK_HELD|REMOVAL_UNCONFIRMED'):
            ssh.remove_netrunner(enrollment, **request)
        assert all((root / name).is_file() for name in names)
        assert (root / '.install-lock').exists() == (condition == 'lock')
    assert not (tmp_path / 'netrunner.unload-0123456789abcdef').exists()
    if condition in ('vendor-process', 'owned-process', 'owned-ap', 'owned-process-stuck', 'legacy-dhcp'):
        assert (tmp_path / 'stopped').exists() == (condition in ('owned-process', 'owned-ap'))
    if condition == 'legacy-dhcp':
        assert (root / 'wpa.conf').read_text() == 'widget client fixture'
    if condition == 'owned-ap':
        assert not ap_config.exists()
    if condition == 'unknown-hook-backup':
        assert startup_backup.read_text() == 'unknown hook'
    if condition == 'unowned-control':
        assert (control / 'foreign').read_text() == 'retain'
        assert logs.read_text() == 'widget fixture log'
    if condition == 'interrupted-hook':
        assert hook.read_text() == 'reviewed startup hook'
        assert (root / 'boot.conf').read_text() == 'fixture boot settings'
        assert (root / 'wpa.conf').read_text() == 'fixture client settings'
    if condition == 'linked-config':
        assert outside.read_text() == 'leave intact'
        assert (root / 'wpa.conf').is_symlink()


@pytest.mark.parametrize('case', ['binding_changed', 'unknown_files', 'network_busy', 'partial_removal', 'empty_inventory', 'missing_tool', 'removed'])
def test_netrunner_unload_requires_current_binding_and_verified_removal(tmp_path, monkeypatch, case):
    from contextlib import nullcontext

    binding = ReceiverBinding(1, 'fixture', 'attached')
    target = SimpleNamespace(binding=binding, device_name='Ascent_VRX_max_WF',
                             serial_number='fixture', hardware='fixture', firmware='fixture',
                             host='192.0.2.1', source_ip='192.0.2.2')
    names = ('ascent_wifi_channels', 'wpa_cli', 'wpa_supplicant')
    expected = dict.fromkeys(names, 'a' * 64)
    readback = {'partial_removal': expected, 'empty_inventory': {}, 'missing_tool': dict.fromkeys(names[:-1])}
    observed = iter([dict.fromkeys(names) if case == 'unknown_files' else expected,
                     readback.get(case, dict.fromkeys(names))])
    removed = []
    transport = SimpleNamespace(inspect_netrunner_tools=lambda _: next(observed),
                                remove_netrunner=lambda _, **kwargs: removed.append(kwargs))
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=transport, enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *_args, **_kwargs: nullcontext(SimpleNamespace(check=lambda: None)))
    def settle(_):
        if case == 'network_busy':
            raise AccessDenied('NETRUNNER_AP_OWNERSHIP_UNVERIFIED')
    monkeypatch.setattr(service, '_settle_netrunner_ap_before_unload', settle)
    monkeypatch.setattr(service, '_clear_netrunner_client_address_before_unload', lambda _: None)
    receiver = service._widget_target_document(target)
    if case == 'binding_changed':
        receiver['serial_number'] = 'other'
    args = {'reviewed_target': receiver, 'library': tmp_path, 'release_id': 'fixture',
            'release_pins': {'fixture': {'widget_id': 'netrunner', 'files': expected}}, 'action': 'unload'}
    errors = {'binding_changed': 'RECEIVER_BINDING_CHANGED', 'unknown_files': 'NETRUNNER_INSTALLED_RELEASE_UNKNOWN',
              'network_busy': 'NETRUNNER_AP_OWNERSHIP_UNVERIFIED',
              **dict.fromkeys(readback, 'NETRUNNER_REMOVAL_UNCONFIRMED')}
    if case in errors:
        with pytest.raises(AccessDenied, match=errors[case]):
            service.apply_netrunner_widget_action(**args)
    else:
        transaction = service.apply_netrunner_widget_action(**args)
        assert transaction == removed[0]['transaction']
    assert bool(removed) == (case in (*readback, 'removed'))


def test_netrunner_view_reads_only_the_bound_receiver_with_verified_tools(monkeypatch):
    from contextlib import nullcontext

    binding = ReceiverBinding(1, 'fixture', 'attached')
    target = SimpleNamespace(binding=binding, device_name='Ascent_VRX_max_WF',
                             serial_number='fixture', hardware='fixture', firmware='fixture',
                             host='192.0.2.1', source_ip='192.0.2.2')
    inventory = {'wpa_cli': 'a' * 64}
    reads = []
    transport = SimpleNamespace(inspect_netrunner_tools=lambda _: inventory,
                                read_network_inventory=lambda _: reads.append(True) or '__LINK__\n',
                                _run_reviewed_widget_command=lambda *_: {'rc': 1})
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=transport, enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)))
    pins = {'fixture': {'widget_id': 'netrunner', 'files': {'wpa_cli': 'a' * 64}}}
    selected = service.netrunner_view_binding(pins)
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        service.netrunner_view_network((binding, {**selected[1], 'serial_number': 'other'}), pins)
    inventory['wpa_cli'] = None
    with pytest.raises(AccessDenied, match='NETRUNNER_INSTALLED_RELEASE_UNKNOWN'):
        service.netrunner_view_network(selected, pins)
    assert not reads
    inventory['wpa_cli'] = 'a' * 64
    status = service.netrunner_view_network(selected, pins)
    session = status.pop('receiver_session')
    assert session['receiver_id'] == 'fixture' and session['boot_id'] is None
    assert status == {
        'interfaces_text': '__LINK__\n', 'device_name': target.device_name, 'serial_number': target.serial_number,
        'observed_wifi_mode': None, 'observed_wifi': {}}
    assert reads == [True]
    boot_id = '12345678-1234-1234-1234-123456789abc'
    fallback_boot = '87654321-1234-1234-1234-123456789abc'

    def wifi_status(_enrollment, command, _timeout):
        assert 'BOOT_ID' in command
        if 'iw dev wlan0 info' in command:
            return {'rc': 0, 'stdout': f'__WIFI__\n__WIFI_END__\nBOOT_ID {boot_id}\n'}
        assert 'wlan0 status' in command
        return {'rc': 0, 'stdout': f'wpa_state=INACTIVE\nBOOT_ID {fallback_boot}\n'}

    transport._run_reviewed_widget_command = wifi_status
    with pytest.raises(AccessDenied, match='NETRUNNER_RECEIVER_BOOT_CHANGED'):
        service.netrunner_view_network(selected, pins)
    fallback_boot = boot_id
    observation = service.netrunner_view_network(selected, pins)
    assert observation['receiver_session']['boot_id'] == boot_id
    assert observation['observed_wifi_mode'] == 'CLIENT'
    assert observation['observed_wifi'] == {'associated': False}
    fallback_boot = 'unavailable'
    observation = service.netrunner_view_network(selected, pins)
    assert observation['receiver_session']['boot_id'] is None

    def scan_reply(_enrollment, command, timeout):
        assert 'scan_results' in command and 'scan freq=2412,2417' in command
        synthetic_bssid = ':'.join(f'{n:02x}' for n in (0, 17, 34, 51, 68, 85))
        return {'rc': 0, 'stdout': 'bssid / frequency / signal level / flags / ssid\n'
                f'{synthetic_bssid}\t5180\t-65\t[WPA2]\tOther-band fixture\n'}

    transport._run_reviewed_widget_command = scan_reply
    monkeypatch.setattr(service, 'netrunner_view_network', lambda *_: {'observed_wifi_mode': 'AP'})
    with pytest.raises(AccessDenied, match='NETRUNNER_SCAN_REQUIRES_CLIENT'):
        service.netrunner_view_scan(reviewed_target=selected, release_pins=pins, check_view=lambda: None)
    monkeypatch.setattr(service, 'netrunner_view_network', lambda *_: {'observed_wifi_mode': 'CLIENT'})
    assert service.netrunner_view_scan(
        reviewed_target=selected, release_pins=pins, check_view=lambda: None
    ) == {'scan_text': 'bssid / frequency / signal level / flags / ssid\n'}

    def disconnect_reply(_enrollment, command, timeout):
        assert 'clear_client_address' in command
        return {'rc': 0, 'stdout': disconnect_status}

    transport._run_reviewed_widget_command = disconnect_reply
    options = {'reviewed_target': selected, 'release_pins': pins, 'check_view': lambda: None}
    disconnect_status = 'wpa_state=COMPLETED\n'
    with pytest.raises(AccessDenied, match='NETRUNNER_DISCONNECT_UNCONFIRMED'):
        service.netrunner_view_disconnect_client(**options)
    disconnect_status = 'wpa_state=DISCONNECTED\n'
    assert service.netrunner_view_disconnect_client(**options)['address_cleanup_confirmed'] is False
    disconnect_status += 'NETRUNNER_OWNED_ADDRESS_CLEARED\n'
    assert service.netrunner_view_disconnect_client(**options) == {
        'ok': True, 'state': 'DISCONNECTED', 'address_cleanup_confirmed': True,
    }

    steps = []
    lease_ip = '198.51.100.42'
    fixture_bssid = bytes([2, 0, 0, 0, 0, 1]).hex(':')

    def reconnect_reply(_enrollment, command, timeout):
        steps.append(command)
        if 'udhcpc' in command:
            return {'rc': 0, 'stdout': f'{lease_ip} 255.255.255.0 3600\n{fixture_bssid}\n'}
        if 'addr add' in command:
            return {'rc': 0, 'stdout': 'NETRUNNER_LEASE_APPLIED\n'}
        return {'rc': 0, 'stdout': 'wpa_state=COMPLETED\n'}

    transport._run_reviewed_widget_command = reconnect_reply
    assert service.netrunner_view_reconnect_client(**options) == {
        'ok': True, 'state': 'CONNECTED', 'address': '198.51.100.42/24',
    }
    assert len(steps) == 3
    lease_ip = '192.0.2.42'
    assert service.netrunner_view_reconnect_client(**options) == {
        'ok': True, 'state': 'CONNECTED', 'address': None,
    }
    assert len(steps) == 5

    join_sources = []
    join_result = {'rc': 11}

    def join_reply(enrollment, command, timeout, *, source_data=None):
        if 'add_network' in command:
            join_sources.append(source_data)
            return join_result
        return reconnect_reply(enrollment, command, timeout)

    transport._run_reviewed_widget_command = join_reply
    change = {'ssid_hex': b'Fixture'.hex(), 'psk': '1' * 64, 'hidden': True}
    with pytest.raises(AccessDenied, match='NETRUNNER_JOIN_REQUIRES_IDLE_CLIENT'):
        service.netrunner_view_join_client(**options, change=change)
    join_result = {'rc': 0, 'stdout': 'NETRUNNER_JOIN_VERIFIED\n'}
    lease_ip = '198.51.100.42'
    assert service.netrunner_view_join_client(**options, change=change)['address'] == '198.51.100.42/24'
    assert join_sources == [f"{change['ssid_hex']}\n{change['psk']}\n1\n".encode()] * 2


@pytest.mark.parametrize('info, link, stations, expected', [
    ('\ttype AP\n\tssid Fixture AP\n\tchannel 6 (2437 MHz), width: 20 MHz\n', '', '3\n',
     ('AP', {'ssid': 'Fixture AP', 'channel': 6, 'width_mhz': 20, 'associated_clients': 3})),
    ('\ttype managed\n\tchannel 6 (2437 MHz), width: 20 MHz\n', 'Not connected.\n', '',
     ('CLIENT', {'associated': False})),
    ('\ttype managed\n', f'Connected to {bytes([2, 0, 0, 0, 0, 1]).hex(":")} (on wlan0)\n\tSSID: Fixture LAN\n', '',
     ('CLIENT', {'associated': True, 'ssid': 'Fixture LAN'})),
    ('\ttype managed\n', 'unexpected response\n', '',
     ('CLIENT', {})),
    ('\ttype AP\n\ttype managed\n', '', '',
     (None, {})),
])
def test_netrunner_wifi_observation_requires_qualified_readback(info, link, stations, expected):
    output = f'__WIFI__\n{info}__WIFI_LINK__\n{link}__WIFI_STATIONS__\n{stations}__WIFI_END__\n'
    assert ReceiverService._netrunner_wifi_observation({'rc': 0, 'stdout': output}) == expected
    assert ReceiverService._netrunner_wifi_observation({'rc': 0, 'stdout': output[:-2]}) == (None, {})


def test_netrunner_rtsp_reads_only_the_bound_receiver_and_projects_encoder_fields(monkeypatch, tmp_path):
    from base64 import b64encode
    from contextlib import nullcontext
    from hashlib import sha256

    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                             device_name='Ascent_VRX_max_WF', serial_number='fixture',
                             hardware='fixture', firmware='fixture', host='fixture', source_ip=None)
    inventory = {'probe': 'a' * 64}
    pins = {'fixture': {'widget_id': 'netrunner', 'files': dict(inventory)}}
    replies = []
    reads = []
    writes = []
    transport = SimpleNamespace(
        inspect_netrunner_tools=lambda _: inventory,
        _run_reviewed_widget_command=lambda *args: reads.append(args) or replies.pop(0))
    def save_settings(_, encoder, expected, payload):
        writes.append((expected, payload))
        saved = sha256(payload).hexdigest()
        replies.append({'rc': 0, 'stdout': f'{saved}\n{b64encode(payload).decode()}\n{saved}\n'})
        return {'rc': 0, 'stdout': 'RTSP_ENCODER_SAVED:' + saved}

    transport.save_netrunner_rtsp_settings = save_settings
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=transport, enabled=lambda: True,
                              rtsp_baseline_db=tmp_path / 'encoder.sqlite3')
    monkeypatch.setattr(service, 'enrolled', lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)))
    selected = service.netrunner_view_binding(pins)
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        service.netrunner_view_rtsp_settings((target.binding, {}), pins, lambda: None)
    inventory.clear()
    with pytest.raises(AccessDenied, match='NETRUNNER_INSTALLED_RELEASE_UNKNOWN'):
        service.netrunner_view_rtsp_settings(selected, pins, lambda: None)
    assert not reads
    inventory.update(pins['fixture']['files'])
    raw = b'{"rtsp_br":4096,"venc_gop":true,"other":"fixture"}'
    digest = sha256(raw).hexdigest()
    payload = b64encode(raw).decode('ascii')
    stock = {'rc': 0, 'stdout': f'{digest}\n{payload}\n{digest}\n'}
    replies.append(stock)
    assert service.netrunner_view_rtsp_settings(selected, pins, lambda: None) == {
        'digest': digest, 'runtime_state': 'unknown', 'baseline_available': False,
        'fields': {
            'rtsp_br': {'present': True, 'valid': True, 'startup_value': 4096},
            'venc_gop': {'present': True, 'valid': False, 'startup_value': 30},
        },
    }
    replies.append({'rc': 0, 'stdout': f'{digest}\n{payload}\n{"0" * 64}\n'})
    with pytest.raises(AccessDenied, match='NETRUNNER_RTSP_SETTINGS_UNAVAILABLE'):
        service.netrunner_view_rtsp_settings(selected, pins, lambda: None)

    from json import loads
    args = {'reviewed_target': selected, 'release_pins': pins, 'check_view': lambda: None}
    change = {'digest': digest, 'rtsp_br': 8192, 'venc_gop': 45}
    replies.append(stock)
    with pytest.raises(AccessDenied, match='NETRUNNER_RTSP_SETTINGS_CHANGED'):
        service.netrunner_view_save_rtsp(**args, change={**change, 'digest': '0' * 64})
    assert not writes
    replies.append(stock)
    saved = service.netrunner_view_save_rtsp(**args, change=change)
    assert saved['changed'] and saved['baseline_available']
    assert loads(writes[0][1]) == {'rtsp_br': 8192, 'venc_gop': 45, 'other': 'fixture'}
    current = b64encode(writes[0][1]).decode()
    new_digest = saved['digest']
    replies.append({'rc': 0, 'stdout': f'{new_digest}\n{current}\n{new_digest}\n'})
    restored = service.netrunner_view_restore_rtsp(**args, digest=new_digest)
    assert restored['changed']
    assert loads(writes[1][1]) == loads(raw)


def test_netrunner_startup_read_matches_the_installed_release(monkeypatch):
    from contextlib import nullcontext

    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                             device_name='Ascent_VRX_max_WF', serial_number='fixture',
                             hardware='fixture', firmware='fixture', host='fixture', source_ip=None)
    installed = {'probe': 'a' * 64}
    startup_digest = 'b' * 64
    pins = {'fixture': {'widget_id': 'netrunner', 'files': dict(installed),
                        'startup_sha256': startup_digest}}
    replies = []
    transport = SimpleNamespace(inspect_netrunner_tools=lambda _: installed,
                                _run_reviewed_widget_command=lambda *_: replies.pop(0))
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=transport, enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)))
    selected = service.netrunner_view_binding(pins)
    options = {'reviewed_target': selected, 'release_pins': pins, 'check_view': lambda: None}
    for output, expected in (
        (f'SCRIPT {startup_digest}\nMODE=CLIENT\n', {'state': 'saved', 'mode': 'CLIENT'}),
        (f'SCRIPT {"c" * 64}\nMODE=CLIENT\n', {'state': 'unverified', 'mode': None}),
        ('ABSENT\n', {'state': 'absent', 'mode': None}),
    ):
        replies.append({'rc': 0, 'stdout': output})
        assert service.netrunner_view_startup_policy(**options) == expected
    import hashlib

    script = b'#!/bin/sh\nexit 0\n'
    channel_digest = 'd' * 64
    installed['ascent_wifi_channels'] = channel_digest
    pins['fixture']['files'] = dict(installed)
    pins['fixture']['startup_sha256'] = hashlib.sha256(script).hexdigest()
    replies.append({'rc': 0, 'stdout': 'ABSENT\n'})
    assert service.netrunner_view_startup_policy(**options) == {
        'state': 'absent', 'mode': None, 'startup_channel_digest': channel_digest,
    }
    with pytest.raises(AccessDenied, match='NETRUNNER_STARTUP_UNVERIFIED'):
        service.netrunner_view_install_startup_policy(**options, payload=b'unreviewed')
    writes = []
    def write_startup(enrollment, command, timeout, *, source_data):
        writes.append(source_data)
        return replies.pop(0)
    transport._run_reviewed_widget_command = write_startup
    replies.append({'rc': 11})
    with pytest.raises(AccessDenied, match='NETRUNNER_STARTUP_ALREADY_PRESENT'):
        service.netrunner_view_install_startup_policy(**options, payload=script)
    replies.append({'rc': 0, 'stdout': 'NETRUNNER_STARTUP_INSTALLED\n'})
    assert service.netrunner_view_install_startup_policy(**options, payload=script) == {
        'state': 'saved', 'mode': 'OFF',
    }
    assert writes == [script, script]
    target.host = '192.0.2.1'
    target.source_ip = '192.0.2.2'
    options['reviewed_target'] = service.netrunner_view_binding(pins)
    change = {'mode': 'AP', 'ssid_hex': b'Fixture'.hex(), 'psk': '1' * 64,
              'hidden': False, 'channel': 6}

    def run_ap_policy(enrollment, command, timeout, *, source_data=None):
        if source_data is None:
            return {'rc': 0, 'stdout': '{"source":"nl80211_get_wiphy","interface":"wlan0","channels":[6]}'}
        return write_startup(enrollment, command, timeout, source_data=source_data)

    transport._run_reviewed_widget_command = run_ap_policy
    with pytest.raises(AccessDenied, match='NETRUNNER_AP_CHANNEL_UNAVAILABLE'):
        service.netrunner_view_save_startup_policy(**options, change={**change, 'channel': 7})
    replies.append({'rc': 0, 'stdout': 'NETRUNNER_STARTUP_SAVED\n'})
    assert service.netrunner_view_save_startup_policy(**options, change=change) == {
        'state': 'saved', 'mode': 'AP',
    }
    assert writes[-1].splitlines()[-1] == b'CHANNEL=6'
    replies.append({'rc': 0, 'stdout': 'NETRUNNER_STARTUP_SAVED\n'})
    assert service.netrunner_view_save_startup_policy(
        **options, change={'mode': 'OFF', 'ssid_hex': None, 'psk': None,
                           'hidden': False, 'channel': None}) == {'state': 'saved', 'mode': 'OFF'}
    assert writes[-1] == b'MODE=OFF\n'
    installed.clear()
    with pytest.raises(AccessDenied, match='NETRUNNER_INSTALLED_RELEASE_UNKNOWN'):
        service.netrunner_view_startup_policy(**options)


def test_netrunner_ap_ownership_requires_the_marker_and_both_daemons():
    base = '__WIFI__\n\ttype AP\n__WIFI_LINK__\n__WIFI_STATIONS__\n2\n__WIFI_AP_OWNER__\n'
    for receipt, expected in (
        ('', {'associated_clients': 2}),
        ('started\nhostapd\n', {'associated_clients': 2, 'ap_cleanup_pending': True}),
        ('started\nhostapd\ndhcp\n', {'associated_clients': 2, 'ap_cleanup_pending': True, 'ap_owned': True}),
    ):
        response = {'rc': 0, 'stdout': base + receipt + '__WIFI_END__\n'}
        assert ReceiverService._netrunner_wifi_observation(response) == ('AP', expected)


def test_picker_runtime_accepts_classic_and_keeps_receiver_binding(monkeypatch):
    from contextlib import nullcontext

    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                             device_name='Ascent_VRX', serial_number='fixture',
                             hardware='FPV-Ascent-Gnd-485-V1.1-1.0', firmware='Ascent_G_Gnd_19_2_14',
                             host='fixture', source_ip=None)
    calls = []
    boot_id = '12345678-1234-1234-1234-123456789abc'
    transport = SimpleNamespace(_run_reviewed_widget_command=lambda *args: (
        calls.append(args) or {'rc': 0, 'stdout': f'STATUS fixture\nBOOT_ID {boot_id}\n'}))
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=transport, enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)))
    classic = service.picker_view_binding()
    runtime = service.picker_view_runtime(reviewed_target=classic)
    assert runtime['runtime_text'] == 'STATUS fixture\n'
    assert runtime['receiver_session']['receiver_id'] == 'fixture'
    assert runtime['receiver_session']['boot_id'] == boot_id
    transport._run_reviewed_widget_command = lambda *_: {
        'rc': 0, 'stdout': (
            '{"bb_mac_addr":["0x0","0x1","0x2","0x3"],"bb_mac_addr_1":"invalid",'
            '"bb_mac_addr_10":["0x1","0x2","0x3","0xA"],'
            '"bb_mac_addr_2":["0x1","0x2","0x3","0x2"],"unrelated":"fixture"}'
        ),
    }
    assert service.picker_view_fleet(reviewed_target=classic) == {
        'ok': True, 'candidates': [':'.join(f'{v:02X}' for v in parts)
                                   for parts in ((0, 1, 2, 3), (1, 2, 3, 2), (1, 2, 3, 10))],
    }
    config = ('ascent_picker_rt v1\nhold_ms 0\nrc_channel 1\nrc_enabled 0\n'
              'cooldown_ms 0\niconscale 100\ntheme 0\niconstyle default\ndisplay_hidden 0\n')
    fleet_read = service.picker_view_fleet
    monkeypatch.setattr(service, 'picker_view_fleet', lambda **_: {'ok': True, 'candidates': []})
    transport._run_reviewed_widget_command = lambda *_: {'rc': 0, 'stdout': 'absent\n'}
    assert service.picker_view_config(reviewed_target=classic) == {'digest': None}
    change = {'configuration': config, 'expected_digest': None}
    transport._run_reviewed_widget_command = lambda *_: {'rc': 8, 'stdout': 'PICKER_CONFIG_CONFLICT\n'}
    with pytest.raises(AccessDenied, match='PICKER_CONFIG_CONFLICT'):
        service.picker_view_config(reviewed_target=classic, change=change)
    transport._run_reviewed_widget_command = lambda *_: {'rc': 0, 'stdout': 'PICKER_CONFIG_OK\n'}
    assert service.picker_view_config(reviewed_target=classic, change=change)['ok']
    monkeypatch.setattr(service, 'picker_view_fleet', fleet_read)
    target.device_name = 'Ascent_VRX_pro'
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        service.picker_view_runtime(reviewed_target=classic)
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        service.picker_view_fleet(reviewed_target=classic)
    with pytest.raises(AccessDenied, match='PICKER_PROFILE_UNSUPPORTED'):
        service.picker_view_binding()
    assert len(calls) == 1


def test_classic_netrunner_handoff_does_not_infer_assets_from_the_sd_card():
    report = ('\n__CLASSIC_SD__\nvfat:rw\nEND\n__CLASSIC_STREAM__\nEND\n'
              '__CLASSIC_WIFI_ASSETS__\nABSENT\nEND\n')
    assert ReceiverService._netrunner_classic_handoff({'rc': 0, 'stdout': report}) == {
        'sd': {'mounted': True, 'filesystem': 'vfat', 'writable': True}, 'wifi_assets': 'absent',
    }
    report = report.replace('ABSENT', 'unrecognized assets')
    assert ReceiverService._netrunner_classic_handoff({'rc': 0, 'stdout': report})['wifi_assets'] == 'unverified'


def test_picker_manager_distinguishes_exact_payload_from_live_owner(monkeypatch):
    from contextlib import nullcontext
    from ascent_core.service_receiver import _PICKER_MAX_FILES

    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                             device_name='Ascent_VRX_max_WF', serial_number='fixture',
                             hardware='fixture', firmware='fixture', host='fixture', source_ip=None)
    replies = []
    transport = SimpleNamespace(_run_reviewed_widget_command=lambda *_: replies.pop(0))
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=transport, enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)))
    binding = service._widget_target_document(target)
    inventory = ''.join(f'{name} {digest}\n' for name, digest in _PICKER_MAX_FILES.items())
    trailer = 'running yes\nmapped no\nstartup yes\nPICKER_INVENTORY_COMPLETE\n'
    exact = {'rc': 0, 'stdout': inventory + trailer}
    owner = 'STATUS result=status lifecycle=1 loaded=1 busy=0 faulted=0'
    for status, expected in ((owner, 'Loaded'), (owner + ' loaded=0', 'Runtime unavailable')):
        replies.extend([exact, {'rc': 0, 'stdout': status + '\n'}])
        assert service.picker_max_inventory(reviewed_target=binding) == {
            'version': '1.2.1', 'state': expected,
            'unload_available': False, 'unload_reason': 'picker_unload_not_safe'}
    mapped = {'rc': 0, 'stdout': inventory + trailer.replace('mapped no', 'mapped yes')}
    replies.extend([mapped, {'rc': 0, 'stdout': owner + '\n'}])
    assert service.picker_max_inventory(reviewed_target=binding) == {
        'version': '1.2.1', 'state': 'Loaded', 'unload_available': False,
        'unload_reason': 'picker_unload_not_safe'}
    unknown = inventory.replace(next(iter(_PICKER_MAX_FILES.values())), '0' * 64, 1)
    replies.append({'rc': 0, 'stdout': unknown + trailer})
    assert service.picker_max_inventory(reviewed_target=binding) == {'state': 'Unknown'}


def test_picker_upload_requires_a_pinned_asset_and_exact_receiver_receipt(monkeypatch):
    from contextlib import contextmanager
    from hashlib import sha256

    from ascent_core.picker_unload import PICKER_MAX_FILES
    from ascent_core.receiver_ssh import ReadinessSsh

    payload = b'picker asset fixture'
    digest = sha256(payload).hexdigest()
    monkeypatch.setitem(PICKER_MAX_FILES, 'ascent_picker_rt', digest)
    calls = []
    receipts = [(0, b'PICKER_TRANSFER_VERIFIED\n'), (0, b'other\n')]

    @contextmanager
    def authenticated(*args, stdin, channel_timeout):
        assert stdin and channel_timeout == 30
        yield ['test-openssh'], {}

    def capture(args, _env, *, source, timeout):
        assert source.read() == payload
        assert timeout == 25
        assert '(set -C; cat > /tmp/picker-ascent_picker_rt)' in args[-1]
        assert digest in args[-1]
        calls.append(args)
        return receipts.pop(0)

    transport = ReadinessSsh(channel=None, capture=capture)
    monkeypatch.setattr(transport, '_authenticated_args', authenticated)
    enrolled = SimpleNamespace(target=None, host_public_key=None, credential=None, check=None)
    for name, data in (('../ascent_picker_rt', payload), ('picker-ascent_picker_rt', b'changed')):
        with pytest.raises(AccessDenied, match='PICKER_PAYLOAD_UNVERIFIED'):
            transport._upload_reviewed_picker_asset(enrolled, name, data)
    assert not calls
    assert transport._upload_reviewed_picker_asset(enrolled, 'picker-ascent_picker_rt', payload) == {
        'remote_path': '/tmp/picker-ascent_picker_rt',
    }
    with pytest.raises(AccessDenied, match='PICKER_TRANSFER_UNCONFIRMED'):
        transport._upload_reviewed_picker_asset(enrolled, 'picker-ascent_picker_rt', payload)
    assert len(calls) == 2


@pytest.mark.parametrize('verified', [True, False])
def test_picker_lifecycle_verifies_receiver_after_provider_success(monkeypatch, tmp_path, verified):
    from contextlib import nullcontext
    from ascent_core import picker_unload, reviewed_receiver_program
    from ascent_core.service_receiver import _PICKER_MAX_FILES, _PICKER_MAX_INVENTORY, _PICKER_RUNTIME_STATUS

    loading, action = True, 'install'
    (tmp_path / picker_unload.PICKER_MAX_BUNDLE).write_bytes(b'fixture')
    monkeypatch.setattr(reviewed_receiver_program, 'read_receiver_provider', lambda *_: b'fixture')
    monkeypatch.setattr(picker_unload, 'picker_max_program', lambda *_, **__: object())
    monkeypatch.setattr(picker_unload, 'picker_max_load_assets', lambda _: {})
    calls = []
    lease = SimpleNamespace(check=lambda: None)

    def worker(*_, **__):
        calls.append('provider')
        return {'ok': True, 'effects': 'LOADED' if loading else 'REMOVED'}

    def command(enrollment, name, _timeout):
        assert enrollment is lease
        calls.append(name)
        if name == _PICKER_RUNTIME_STATUS:
            return {'rc': 0, 'stdout': f'STATUS result=status lifecycle=1 loaded={int(verified)} faulted=0\n'}
        assert name == _PICKER_MAX_INVENTORY
        files = _PICKER_MAX_FILES if loading or not verified else dict.fromkeys(_PICKER_MAX_FILES, 'absent')
        active = 'yes' if loading or not verified else 'no'
        lines = [*(f'{key} {value}' for key, value in files.items()),
                 f'running {active}', f'mapped {active}', f'startup {active}', 'PICKER_INVENTORY_COMPLETE']
        return {'rc': 0, 'stdout': '\n'.join(lines) + '\n'}

    monkeypatch.setattr(reviewed_receiver_program, 'run_receiver_program', worker)
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                             device_name='Ascent_VRX_max_WF', serial_number='fixture',
                             hardware='fixture', firmware='fixture', host='fixture', source_ip=None)
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=SimpleNamespace(_run_reviewed_widget_command=command),
                              enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *_, **__: nullcontext(lease))
    request = dict(reviewed_target=service._widget_target_document(target), library=tmp_path, action=action)
    if verified:
        service.apply_picker_max_action(**request)
    else:
        error = 'PICKER_LOAD_UNCONFIRMED' if loading else 'PICKER_REMOVAL_UNCONFIRMED'
        with pytest.raises(AccessDenied, match=error):
            service.apply_picker_max_action(**request)
    expected = ['provider', _PICKER_MAX_INVENTORY]
    if loading or not verified:
        expected.append(_PICKER_RUNTIME_STATUS)
    assert calls == expected


def test_picker_unload_refuses_before_receiver_or_package_access(tmp_path):
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                             device_name='Ascent_VRX_max_WF', serial_number='fixture',
                             hardware='fixture', firmware='fixture', host='fixture', source_ip=None)
    def unexpected(*args, **kwargs):
        pytest.fail('unsafe unload accessed receiver or package')
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=SimpleNamespace(
                                  _run_reviewed_widget_command=unexpected), enabled=lambda: True)
    with pytest.raises(AccessDenied, match='PICKER_UNLOAD_NOT_SAFE'):
        service.apply_picker_max_action(reviewed_target=service._widget_target_document(target),
                                        library=tmp_path, action='unload')


def test_picker_load_checks_absence_again_under_install_lock(monkeypatch, tmp_path):
    from contextlib import nullcontext
    from hashlib import sha256

    from ascent_core import picker_unload, reviewed_receiver_program
    from ascent_core.service_receiver import _PICKER_MAX_INVENTORY

    provider_name = picker_unload.PICKER_MAX_PROVIDERS[0]
    provider = b'new desktop provider fixture'
    (tmp_path / provider_name).write_bytes(provider)
    monkeypatch.setattr(picker_unload, '_PICKER_MAX_PRESENTATIONS', {provider_name: sha256(provider).hexdigest()})
    (tmp_path / picker_unload.PICKER_MAX_BUNDLE).write_bytes(b'bundle fixture')
    monkeypatch.setattr(picker_unload, 'picker_max_load_assets', lambda _: {'picker-ascent_picker_rt': b'fixture'})
    calls = []
    install_lock = 'fixture echo PICKER_INSTALL_LOCKED'
    release_lock = 'fixture remove lock'

    def run(_enrollment, command, _timeout):
        calls.append(command)
        return {'rc': 0, 'exit': 0, 'stdout': {
            install_lock: 'PICKER_INSTALL_LOCKED',
            _PICKER_MAX_INVENTORY: 'PICKER_SHARED_NATIVE',
            release_lock: '',
        }[command]}

    def worker(archive, program, execute, **_options):
        assert archive == provider
        assert program.archive_digest == sha256(provider).hexdigest()
        assert execute(install_lock, 12)['exit'] == 0
        assert execute('fixture would proceed to staging', 20)['exit'] == 1
        assert execute(release_lock, 12)['exit'] == 0
        return {'ok': False}

    monkeypatch.setattr(reviewed_receiver_program, 'run_receiver_program', worker)
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                             device_name='Ascent_VRX_max_WF', serial_number='fixture',
                             hardware='fixture', firmware='fixture', host='fixture', source_ip=None)
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=SimpleNamespace(_run_reviewed_widget_command=run),
                              enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)))
    with pytest.raises(AccessDenied, match='PICKER_LOAD_UNCONFIRMED'):
        service.apply_picker_max_action(reviewed_target=service._widget_target_document(target),
                                        library=tmp_path, action='install')
    assert calls == [install_lock, _PICKER_MAX_INVENTORY, release_lock]


@pytest.mark.parametrize('verified', [True, False])
def test_max_mapster_install_verifies_inventory_after_activation(monkeypatch, tmp_path, verified):
    from contextlib import nullcontext
    from ascent_core import mapster_status, reviewed_receiver_program

    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                             device_name='Ascent_VRX_max_WF', serial_number='fixture',
                             hardware='fixture', firmware='fixture', host='fixture', source_ip=None)
    (tmp_path / mapster_status.MAPSTER_MAX_RECEIVER_ARCHIVE).write_bytes(b'fixture payload')
    calls = []

    def inventory(archive, _execute):
        assert archive == b'fixture provider'
        calls.append('inventory')
        if calls == ['inventory'] or not verified:
            return {'ok': True, 'files_present': False}
        return {'ok': True, 'files_present': True, 'installed_version': '1.2.2'}

    def install(_lease, transfer):
        assert transfer == b'fixture transfer'
        calls.append('install')

    def activate(_lease, command, timeout):
        assert command == mapster_status.ACTIVATE_COMMAND and timeout == 60
        calls.append('activate')
        return {'rc': 0, 'stdout': 'MAPSTER_RUNTIME_RUNNING\n'}

    def renderer(receiver, check):
        assert receiver is target
        check()
        calls.append('renderer')
        return {'renderer': 'IDLE'}

    monkeypatch.setattr(reviewed_receiver_program, 'read_receiver_provider', lambda *_: b'fixture provider')
    monkeypatch.setattr(mapster_status, 'build_mapster_max_transfer', lambda *_: b'fixture transfer')
    monkeypatch.setattr(mapster_status, 'run_mapster_max_inventory', inventory)
    monkeypatch.setattr(mapster_status, 'read_mapster_renderer', renderer)
    service = ReceiverService(
        selector=SimpleNamespace(capture=lambda: target), credentials=None, enrollments=None,
        transport=SimpleNamespace(_run_reviewed_widget_command=activate, _install_reviewed_mapster_files=install),
        enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)))
    request = dict(reviewed_target=service._widget_target_document(target), library=tmp_path,
                   payload_library=tmp_path, action='install')
    if verified:
        service.mapster_max_widget(**request)
    else:
        with pytest.raises(AccessDenied, match='MAPSTER_ACTIVATION_UNCONFIRMED'):
            service.mapster_max_widget(**request)
    assert calls == ['inventory', 'install', 'activate', 'renderer', 'inventory']


def test_max_mapster_runtime_requires_the_right_processes_and_a_bridge_reply(monkeypatch):
    from contextlib import nullcontext
    from ascent_core import mapster_status

    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                             device_name='Ascent_VRX_max_WF', serial_number='fixture',
                             hardware='fixture', firmware='fixture', host='fixture', source_ip=None)
    replies = iter(('MAPSTER_RUNTIME_UNAVAILABLE\n', 'MAPSTER_RUNTIME_RUNNING\n',
                    'MAPSTER_RUNTIME_RUNNING\n'))
    calls = []

    def command(_enrollment, command, timeout):
        assert command == mapster_status.RUNTIME_STATUS_COMMAND and timeout == 10
        return {'rc': 0, 'stdout': next(replies)}

    def bridge(receiver, check):
        assert receiver is target
        check()
        calls.append(receiver)
        if len(calls) == 2:
            raise AccessDenied('MAPSTER_BRIDGE_REPLY_INVALID')
        return {'renderer': 'IDLE'}

    monkeypatch.setattr(mapster_status, 'read_mapster_renderer', bridge)
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=SimpleNamespace(_run_reviewed_widget_command=command),
                              enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)))
    binding = service.capture_mapster_view()
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        service.mapster_max_runtime_verified(reviewed_target=None)
    assert service.mapster_max_runtime_verified(reviewed_target=binding) is False
    assert not calls
    assert service.mapster_max_runtime_verified(reviewed_target=binding) is True
    with pytest.raises(AccessDenied, match='MAPSTER_BRIDGE_REPLY_INVALID'):
        service.mapster_max_runtime_verified(reviewed_target=binding)


def test_classic_picker_requires_a_live_well_formed_status(monkeypatch):
    identity = {'device_name': 'Ascent_VRX', 'hardware': 'FPV-Ascent-Gnd-485-V1.1-1.0'}
    binding = ('classic fixture', identity)
    service = ReceiverService(selector=None, credentials=None, enrollments=None, transport=None, enabled=lambda: True)
    monkeypatch.setattr(service, 'picker_view_binding', lambda: binding)
    valid = 'STATUS result=status enabled=0 busy=0 faulted=0\n'
    for text, expected in ((valid, {'state': 'Loaded'}), (valid.rstrip(), None),
                           (valid.replace('faulted=0', 'faulted=1'), None),
                           (valid.replace('busy=0', 'busy=0 busy=1'), None),
                           (valid.replace('\n', ' lifecycle=1 loaded=0\n'), None)):
        monkeypatch.setattr(service, 'picker_view_runtime', lambda **_: {'runtime_text': text})
        assert service.picker_classic_runtime(reviewed_target=identity) == expected
    from ascent_core.service_receiver import _PICKER_CLASSIC_OWNER_SHA256
    for digest, expect_version in ((_PICKER_CLASSIC_OWNER_SHA256, True), ('0' * 64, False)):
        monkeypatch.setattr(service, 'picker_view_runtime',
                            lambda **_: {'runtime_text': valid, 'owner_digest': digest})
        actual = service.picker_classic_runtime(reviewed_target=identity)
        assert actual.get('version') == ('1.2.0' if expect_version else None)
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        service.picker_classic_runtime(reviewed_target={})


def test_reviewed_widget_command_uses_the_real_authenticated_channel_path(tmp_path):
    from contextlib import contextmanager
    from ascent_core.receiver_ssh import ReadinessSsh
    from ascent_core.service_receiver import EnrolledReceiver

    credential = synthetic()
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'))
    lifetimes = []

    @contextmanager
    def materialize(_credential):
        yield tmp_path / 'fixture-key', {}, tmp_path

    @contextmanager
    def open_channel(_target, check, *, lifetime=8):
        check()
        lifetimes.append(lifetime)
        yield '127.0.0.1', 1234

    def capture(args, _env, *, timeout):
        assert 'StrictHostKeyChecking=yes' in args
        assert args[-1] == 'fixture' and timeout == 20
        return 0, b'fixture receipt\n'

    transport = ReadinessSsh(channel=SimpleNamespace(open=open_channel), materializer=materialize, capture=capture)
    enrollment = EnrolledReceiver(target, credential.public_key, credential, lambda: None)
    assert transport._run_reviewed_widget_command(enrollment, 'fixture', 20)['stdout'] == 'fixture receipt\n'
    assert lifetimes == [25]


@pytest.mark.parametrize(
    ('requested_mode', 'management_dev', 'active_mode', 'expected_error'),
    [
        ('CLIENT', 'usb0', None, None),
        ('AP', 'usb0', None, None),
        ('AP', 'wlan0', None, 'NETRUNNER_PREPARE_USB_REQUIRED'),
        ('CLIENT', 'usb0', 'AP', 'NETRUNNER_PREPARE_WIFI_IN_USE'),
        ('OFF', 'usb0', None, 'NETRUNNER_PREPARE_INVALID'),
    ],
)
def test_prepare_netrunner_wifi_requires_verified_usb_and_preserves_active_sessions(
        monkeypatch, requested_mode, management_dev, active_mode, expected_error):
    from contextlib import nullcontext

    binding = ReceiverBinding(1, 'fixture', 'attached')
    target = SimpleNamespace(binding=binding, device_name='Ascent_VRX_max_WF',
                             serial_number='fixture', hardware='fixture', firmware='fixture',
                             host='192.0.2.1', source_ip='192.0.2.2')
    inventory = {'wpa_cli': 'a' * 64, 'wpa_supplicant': 'b' * 64}
    commands = []

    def run(_enrollment, command, _timeout):
        if command == 'ip -o route get 192.0.2.2':
            return {'rc': 0, 'stdout': f'192.0.2.2 dev {management_dev} src 192.0.2.1\n'}
        if command == ReceiverService._NETRUNNER_READ_WIFI:
            radio = 'type AP\n' if active_mode == 'AP' else ''
            return {'rc': 0, 'stdout': f'__WIFI__\n{radio}__WIFI_LINK__\n__WIFI_STATIONS__\n__WIFI_END__\n'}
        commands.append(command)
        return {'rc': 0, 'stdout': 'NETRUNNER_WIFI_PREPARED\n'}

    transport = SimpleNamespace(inspect_netrunner_tools=lambda _: inventory, _run_reviewed_widget_command=run)
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=transport, enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)))
    pins = {'fixture': {'widget_id': 'netrunner', 'files': {**inventory}}}
    selected = service.netrunner_view_binding(pins)
    kwargs = dict(reviewed_target=selected, release_pins=pins, check_view=lambda: None,
                  change={'mode': requested_mode})
    if expected_error:
        with pytest.raises(AccessDenied, match=expected_error):
            service.netrunner_view_prepare_wifi(**kwargs)
        assert not commands
    else:
        assert service.netrunner_view_prepare_wifi(**kwargs) == {'ok': True, 'mode': requested_mode}
        assert len(commands) == 1
        assert 'aic8800_fdrv.ko' in commands[0]
        assert ('"$tools/wpa_supplicant" -B' in commands[0]) == (requested_mode == 'CLIENT')
        assert 'kill' not in commands[0]


def test_picker_select_dispatches_once_and_refuses_unpowered_or_changed_fleet(monkeypatch):
    from contextlib import nullcontext

    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                             device_name='Ascent_VRX_max_WF', serial_number='fixture',
                             hardware='fixture', firmware='fixture', host='fixture', source_ip=None)
    calls = []
    response = {'rc': 0, 'stdout': 'STATUS fixture\n'}

    def run(enrollment, command, timeout):
        calls.append((command, timeout))
        return response

    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=SimpleNamespace(_run_reviewed_widget_command=run),
                              enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)))
    binding = service.picker_view_binding()
    synthetic_target = ':'.join(f'{v:02X}' for v in (1, 2, 3, 4))
    other_target = ':'.join(f'{v:02X}' for v in (1, 2, 3, 5))
    monkeypatch.setattr(service, 'picker_view_fleet', lambda **_: {'ok': True, 'candidates': [synthetic_target]})
    change = {'target': synthetic_target, 'target_powered': True}

    def select(**overrides):
        return service.picker_view_select(reviewed_target=binding, check_view=lambda: None,
                                          change={**change, **overrides})

    with pytest.raises(AccessDenied, match='PICKER_SELECT_INVALID'):
        select(target_powered=False)
    with pytest.raises(AccessDenied, match='PICKER_SELECT_INVALID'):
        select(target=synthetic_target + '; additional')
    with pytest.raises(AccessDenied, match='PICKER_FLEET_CHANGED'):
        select(target=other_target)
    assert calls == []
    assert select() == {'ok': True, 'runtime_text': 'STATUS fixture\n'}
    [call] = calls
    assert call[1] == 50
    assert "'SELECT BBID " + synthetic_target + "'" in call[0]
    assert 'timeout 45 bash' in call[0]
    response['rc'] = 7
    assert select() == {'ok': False, 'error': 'PICKER_OUTCOME_UNKNOWN'}
    assert len(calls) == 2
    target.serial_number = 'other'
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        select()
    assert len(calls) == 2


@pytest.mark.parametrize('stored_eol', ['\n', '\r\n'])
def test_picker_max_visibility_changes_only_display_and_normal_apply_preserves_it(monkeypatch, stored_eol):
    from contextlib import nullcontext
    from hashlib import sha256
    from ascent_core.service_receiver import _CONFIG_READ_COMMAND, picker_config_command

    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                             device_name='Ascent_VRX_max_WF', serial_number='fixture',
                             hardware='fixture', firmware='fixture', host='fixture', source_ip=None)
    original = ('ascent_picker_rt v1\nhold_ms 0\nrc_channel 1\nrc_enabled 0\n'
                'cooldown_ms 0\niconscale 100\ntheme 0\niconstyle default\ndisplay_hidden 0\n')
    original = original.replace('\n', stored_eol)
    hidden = original.replace('display_hidden 0', 'display_hidden 1')
    original_digest = sha256(original.encode()).hexdigest()
    hidden_digest = sha256(hidden.encode()).hexdigest()
    applied = hidden.replace('rc_channel 1', 'rc_channel 5')
    state = {'text': original, 'expected': None}

    def run(enrollment, command, timeout):
        if command == _CONFIG_READ_COMMAND:
            return {'rc': 0, 'stdout': state['text']}
        assert command == state['expected']
        return {'rc': 0, 'stdout': 'PICKER_CONFIG_OK\n'}

    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=SimpleNamespace(_run_reviewed_widget_command=run),
                              enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)))
    monkeypatch.setattr(service, 'picker_view_fleet', lambda **_: {'candidates': []})
    binding = service.picker_view_binding()
    assert service.picker_max_visibility(reviewed_target=binding[1]) == {'visible': True}
    state['expected'] = picker_config_command(hidden, original_digest)
    assert service.picker_max_visibility(reviewed_target=binding[1], visible=False) == {'visible': False}
    state['text'] = hidden
    state['expected'] = picker_config_command(applied, hidden_digest)
    change = {'configuration': original.replace('\r\n', '\n').replace('rc_channel 1', 'rc_channel 5'), 'expected_digest': hidden_digest}
    assert service.picker_view_config(reviewed_target=binding, change=change) == {
        'ok': True, 'sha256': sha256(applied.encode()).hexdigest(),
    }
    with pytest.raises(AccessDenied, match='PICKER_CONFIG_CONFLICT'):
        service.picker_view_config(reviewed_target=binding, change={**change, 'expected_digest': original_digest})
    target.serial_number = 'other'
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        service.picker_max_visibility(reviewed_target=binding[1], visible=True)


def test_classic_rsa_is_scoped_and_still_requires_the_exact_pin(tmp_path):
    from base64 import b64encode
    from contextlib import contextmanager
    from struct import pack
    from ascent_core.receiver_ssh import ReadinessSsh

    fields = (b'ssh-rsa', b'\x01\x00\x01', b'\x00\x80' + b'\x01' * 255)
    host_key = 'ssh-rsa ' + b64encode(b''.join(pack('>I', len(field)) + field for field in fields)).decode()
    classic = SimpleNamespace(device_name='Ascent_VRX', hardware='FPV-Ascent-Gnd-485-fixture',
                              firmware='Ascent_G_Gnd_19_2_14', binding=ReceiverBinding(1, 'fixture', 'attached'))
    other = SimpleNamespace(**{**vars(classic), 'device_name': 'Ascent_VRX_max_WF'})
    scans = []

    @contextmanager
    def channel(_target, check):
        check()
        yield '127.0.0.1', 1234

    @contextmanager
    def directory(*args):
        yield (tmp_path / 'key' if args else tmp_path), {}, tmp_path

    def capture(args, _env):
        scans.append(args[args.index('-t') + 1])
        return (0, ('fixture ' + host_key + '\n').encode()) if scans[-1] == 'rsa' else (1, b'')

    transport = ReadinessSsh(channel=SimpleNamespace(open=channel), key_directory=directory,
                             materializer=directory, capture=capture)
    assert transport.observe(classic, lambda: None) == host_key
    assert scans == ['ecdsa', 'ed25519', 'rsa']
    with transport._authenticated_args(classic, host_key, synthetic(), lambda: None) as (args, _):
        assert 'StrictHostKeyChecking=yes' in args
        assert 'HostKeyAlgorithms=ssh-rsa' in args
        assert (tmp_path / 'known').read_text().endswith(host_key + '\n')
    scans.clear()
    with pytest.raises(AccessDenied, match='SSH_HOST_IDENTITY_UNOBSERVED'):
        transport.observe(other, lambda: None)
    assert scans == ['ecdsa', 'ed25519']
    with pytest.raises(AccessDenied, match='HOST_KEY_UNSUPPORTED'):
        with transport._authenticated_args(other, host_key, synthetic(), lambda: None):
            pytest.fail('Enabled the Classic legacy host algorithm on a MAX')


@pytest.mark.parametrize('renderer,valid', [
    ('ACTIVE', True), ('IDLE', True), ('unknown', False), ('', False), (None, False),
])
def test_mapster_renderer_accepts_only_reviewed_bridge_states(monkeypatch, renderer, valid):
    from ascent_core import mapster_status

    report = {'renderer': renderer}
    monkeypatch.setattr(mapster_status, '_bridge_request', lambda *args, **kwargs: report)
    if valid:
        assert mapster_status.read_mapster_renderer(object(), lambda: None) is report
    else:
        with pytest.raises(AccessDenied, match='MAPSTER_BRIDGE_REPLY_INVALID'):
            mapster_status.read_mapster_renderer(object(), lambda: None)


def test_classic_picker_stock_probe_and_supervisor_resume(tmp_path):
    from hashlib import sha256
    from subprocess import run
    from ascent_core.receiver_ssh import _CLASSIC_PICKER_RESUME, _CLASSIC_PICKER_STOCK_STATUS

    fpv = tmp_path / 'usrdata/fpv'
    fpv.mkdir(parents=True)
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    pidof = bin_dir / 'pidof'
    pidof.write_text('#!/bin/sh\nexit 1\n')
    pidof.chmod(0o755)
    env = {'PATH': str(bin_dir) + ':/usr/bin:/bin'}
    probe = _CLASSIC_PICKER_STOCK_STATUS
    for name, digest in (
        ('gui_run.sh', 'd6cba209b085430e7af8493ba19cbd09b6d15c23ae8169acde4a68afaf549de5'),
        ('fpv_gnd_run.sh', '4702a8049dfe33956610913d96b6f55386216333a419a991c58ceae3a2c818d7'),
    ):
        (fpv / name).write_text(name)
        probe = probe.replace(digest, sha256(name.encode()).hexdigest())

    def fixture_command(script):
        # Only substitute fixed absolute paths in the production command.
        return script.replace('/tmp/ascent-native-supervisor', str(tmp_path / 'supervisor')).replace(
            '/usrdata', str(tmp_path / 'usrdata'))

    def invoke(script):
        return run(['sh', '-eu', '-c', fixture_command(script)], env=env, capture_output=True, text=True)

    assert invoke(probe).stdout == 'PICKER_CLASSIC_STOCK_ABSENT\n'
    (fpv / 'gui_run.sh').write_text('unknown')
    assert invoke(probe).returncode == 3
    (fpv / 'gui_run.sh').write_text('gui_run.sh')
    (tmp_path / 'usrdata/ascent').symlink_to(tmp_path / 'missing')
    assert invoke(probe).returncode == 3
    (tmp_path / 'usrdata/ascent').unlink()

    root = tmp_path / 'usrdata/ascent/native-widgets-v1'
    root.mkdir(parents=True)
    assert invoke(probe).returncode == 3
    manager = root / 'native-start.sh'
    started = tmp_path / 'started'
    manager.write_text('echo "$1" > ' + str(started) + '\n')
    manifest = root / 'payload.sha256'
    manifest.write_text('fixture')
    resume = _CLASSIC_PICKER_RESUME.replace(
        '364816ccac19c3e3159178b56210398804f1ed6aa7e5ac9ca30090e53332e503', sha256(manager.read_bytes()).hexdigest()
    ).replace('120078f4e91e3f6aad83bd33a8ea7acf4bb017d464ffa60fed266f04856c782d', sha256(manifest.read_bytes()).hexdigest())
    assert invoke(resume).returncode == 0 and not started.exists()
    (root / '.enabled').touch()
    for shared in ('ascent_map_engine','ascent_runtime_bridge'):
        (root / shared).touch()
        assert invoke(resume).returncode == 0 and not started.exists()
        (root / shared).unlink()
    assert invoke(resume).returncode == 0 and started.read_text() == 'start\n'
    started.unlink()
    manifest.write_text('changed')
    assert invoke(resume).returncode == 0 and not started.exists()


@pytest.mark.parametrize('stored_eol', ['\n', '\r\n'])
def test_classic_picker_configuration_uses_running_industrial_owner(tmp_path, stored_eol):
    from hashlib import sha256
    from subprocess import Popen, run
    import shutil
    from ascent_core.service_receiver import (_CLASSIC_CONFIG_GUARD, _CONFIG_DIGEST_COMMAND, _CONFIG_READ_COMMAND,
        _OWNED_CONFIG_ROOT, _PICKER_CLASSIC_OWNER_SHA256, picker_config_command)

    parent = tmp_path / 'usrdata/ascent'
    native = parent / 'native-widgets-v1'
    native.mkdir(parents=True)
    owner = native / 'ascent_picker_rt'
    shutil.copy2(shutil.which('sleep'), owner)
    text = ('ascent_picker_rt v1\nhold_ms 400\nrc_channel 12\nrc_enabled 0\n'
            'cooldown_ms 0\niconscale 100\ntheme 0\niconstyle default\ndisplay_hidden 0\n')
    from ascent_core.service_receiver import picker_configuration_candidates
    text = text.replace('\n', stored_eol)
    assert picker_configuration_candidates(text) == set()
    with pytest.raises(AccessDenied, match='PICKER_CONFIG_INVALID'):
        picker_configuration_candidates(text.replace('rc_channel', 'rc\r_channel'))
    digest_command = _CONFIG_DIGEST_COMMAND.replace(_OWNED_CONFIG_ROOT, _CLASSIC_CONFIG_GUARD)
    read_command = _CONFIG_READ_COMMAND.replace(_OWNED_CONFIG_ROOT, _CLASSIC_CONFIG_GUARD)
    process = Popen([str(owner), '45'])
    try:
        def evaluate(command):
            script = command.replace('/usrdata', str(tmp_path / 'usrdata'))
            script = script.replace(_PICKER_CLASSIC_OWNER_SHA256, sha256(owner.read_bytes()).hexdigest())
            # Use this fixture's process explicitly even when other suites run concurrently.
            script = script.replace('$(pidof ascent_picker_rt)', str(process.pid))
            result = run(['sh', '-c', script], capture_output=True)
            return SimpleNamespace(returncode=result.returncode, stdout=result.stdout.decode('ascii'))
        assert evaluate(digest_command).stdout == 'absent\n'
        assert not (parent / 'widgets').exists()
        assert evaluate(picker_config_command(text, None, classic=True)).stdout == 'PICKER_CONFIG_OK\n'
        assert evaluate(read_command).stdout == text
        assert evaluate(digest_command).stdout.strip() == sha256(text.encode()).hexdigest()
        assert evaluate(picker_config_command(text, None, classic=True)).returncode == 8
        (parent / 'widgets/picker/config.txt').unlink()
        (parent / 'widgets/picker/config.txt').symlink_to(tmp_path / 'other')
        assert evaluate(picker_config_command(text, None, classic=True)).returncode != 0
        assert not (tmp_path / 'other').exists()
        process.terminate()
        process.wait(timeout=5)
        assert evaluate(digest_command).returncode != 0
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)


def test_classic_picker_load_provisions_the_independent_host_on_a_factory_receiver(monkeypatch):
    """A factory (STOCK) Classic + Load: Picker provisions its OWN host
    (native-widgets-v1 + widget_state) from the reviewed startup package, re-checks
    that the receiver is now loadable, then stages Picker. Reachable straight from
    Widget Manager Load (no Service Mode re-activation), never on unload, and a host
    setup that does not become loadable fails closed instead of claiming success."""
    from contextlib import nullcontext
    from ascent_core import picker_unload

    lease = SimpleNamespace(check=lambda: None)
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                             device_name='Ascent_VRX', serial_number='fixture',
                             hardware='FPV-Ascent-Gnd-485-V1.1-1.0', firmware='fixture',
                             host='fixture', source_ip=None)
    calls = []
    # STOCK -> (provision) -> ABSENT loadable -> (load) -> Loaded
    inventories = iter([
        {'state': 'Absent', 'load_available': True, 'factory_setup_required': True},
        {'state': 'Absent', 'load_available': True, 'shared_layout_verified': True},
        {'state': 'Loaded', 'version': '1.2.0', 'shared_layout_verified': True},
    ])

    def host_step(reviewed_target, boot_id, startup):
        calls.append(('provision', boot_id))
        return 'CLASSIC_WIDGET_HOST_READY'

    def picker_step(reviewed_target, boot_id, kit, action):
        calls.append((action,))
        return 'PICKER_CLASSIC_LOAD_STAGED' if action == 'load' else 'PICKER_CLASSIC_UNLOADED'

    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=SimpleNamespace(), enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *_, **__: nullcontext(lease))
    monkeypatch.setattr(service, 'picker_classic_inventory', lambda **__: next(inventories))
    monkeypatch.setattr(service, '_classic_widget_host_step', host_step)
    monkeypatch.setattr(service, '_classic_picker_step', picker_step)
    monkeypatch.setattr(picker_unload, 'read_classic_picker_kit', lambda _: b'kit')
    monkeypatch.setattr(picker_unload, 'read_classic_picker_startup', lambda _: (b'k', b'w'))

    service.apply_picker_classic_action(
        reviewed_target=service._widget_target_document(target), library='lib',
        boot_id='00000000-0000-0000-0000-000000000001', action='install')
    # Host provisioned exactly once, before the Picker load, on Load (not activation).
    assert calls == [('provision', '00000000-0000-0000-0000-000000000001'), ('load',)]


def test_classic_picker_load_fails_closed_when_host_setup_does_not_become_loadable(monkeypatch):
    # If provisioning returns a receipt but the receiver is still not loadable, the
    # action fails closed (PICKER_CLASSIC_LAYOUT_UNVERIFIED) rather than claiming
    # success -- the staging-receipt bug must not recur.
    from contextlib import nullcontext
    from ascent_core import picker_unload
    from ascent_core.service_access import AccessDenied

    lease = SimpleNamespace(check=lambda: None)
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                             device_name='Ascent_VRX', serial_number='fixture',
                             hardware='FPV-Ascent-Gnd-485-V1.1-1.0', firmware='fixture',
                             host='fixture', source_ip=None)
    inventories = iter([
        {'state': 'Absent', 'load_available': True, 'factory_setup_required': True},
        {'state': 'Absent', 'load_available': False},   # still not loadable after setup
    ])
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=SimpleNamespace(), enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *_, **__: nullcontext(lease))
    monkeypatch.setattr(service, 'picker_classic_inventory', lambda **__: next(inventories))
    monkeypatch.setattr(service, '_classic_widget_host_step', lambda *a: 'CLASSIC_WIDGET_HOST_READY')
    monkeypatch.setattr(service, '_classic_picker_step', lambda *a: (_ for _ in ()).throw(AssertionError('must not load')))
    monkeypatch.setattr(picker_unload, 'read_classic_picker_kit', lambda _: b'kit')
    monkeypatch.setattr(picker_unload, 'read_classic_picker_startup', lambda _: (b'k', b'w'))
    import pytest
    with pytest.raises(AccessDenied, match='PICKER_CLASSIC_LAYOUT_UNVERIFIED'):
        service.apply_picker_classic_action(
            reviewed_target=service._widget_target_document(target), library='lib',
            boot_id='00000000-0000-0000-0000-000000000001', action='install')
