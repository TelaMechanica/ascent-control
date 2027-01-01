"""An operation can reuse only existing protected receiver enrollment."""
from types import SimpleNamespace
import pytest
from ascent_core.receiver_profiles import resolve_receiver_profile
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
        transport=SimpleNamespace(inspect_netrunner_installation=lambda _: (dict.fromkeys(files), None)))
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
    'interrupted', 'interrupted-hook', 'ap-settings', 'client-settings',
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
    if condition == 'ap-settings':
        (root / 'boot.conf').write_text('MODE=AP\n')
    if condition == 'client-settings':
        (root / 'wpa.conf').write_text('fixture client settings')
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
        assert options == {'stdin': True, 'channel_timeout': 30}
        yield ['local test shell'], {}

    def capture(args, env, *, timeout, source):
        assert timeout == 25
        program = source.read()
        assert len(args[-1]) < 512 and hashlib.sha256(program).hexdigest() in args[-1]
        # A truncated transfer must not even create the receiver lock.
        truncated = subprocess.run(['sh', '-c', args[-1]], input=program[:-10], capture_output=True)
        assert truncated.returncode != 0 and not truncated.stdout
        prefix = 'pidof() { return '+('0' if condition == 'network' else '1')+'; }; '
        command = program.decode()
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
    if condition in ('clear', 'approved-backup', 'known-hook', 'known-hook-backup', 'transient',
                     'vendor-process', 'owned-process', 'owned-ap', 'ap-settings', 'client-settings'):
        saved = {p.name: (p.stat().st_ino, p.read_bytes()) for p in root.glob('*.conf')}
        ssh.remove_netrunner(enrollment, **request)
        if saved:
            assert {p.name: (p.stat().st_ino, p.read_bytes()) for p in root.iterdir()} == saved
        else:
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


@pytest.mark.parametrize(('name', 'hardware', 'firmware', 'expected'), [
    ('Ascent_VRX', 'fixture', 'Ascent_G_Gnd_19_2_14', 'matched'),
    ('Ascent_VRX_pro', 'Ascent-VRX-Pro-V3.0-1.0', 'Ascent_VRX_Pro_18_21_10', 'matched'),
    ('Ascent_VRX_Max', 'fixture', 'Ascent_G_Gnd_19_2_14', 'ambiguous'),
])
def test_netrunner_profiles_use_the_selected_model_and_firmware(monkeypatch, name, hardware, firmware, expected):
    from contextlib import nullcontext

    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'), device_name=name,
                             firmware=firmware, hardware=hardware, serial_number='fixture',
                             host='192.0.2.1', source_ip='192.0.2.2')
    inventory = {'fixture-tool': '0' * 64}
    pins = {profile: {'widget_id': 'netrunner', 'profile': profile, 'files': inventory}
            for profile in ('pro-18.21.10', 'max')}
    radio = ('__WIFI__\n  type managed\n__WIFI_LINK__\nNot connected.\n'
             '__WIFI_STATIONS__\n__WIFI_END__\nBOOT_ID 12345678-1234-1234-1234-123456789abc\n')
    transport = SimpleNamespace(inspect_netrunner_tools=lambda _: inventory,
                                read_network_inventory=lambda _: '__LINK__\n',
                                _run_reviewed_widget_command=lambda *_: {'rc': 0, 'stdout': radio})
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=transport, enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)))
    monkeypatch.setattr(service, '_read_netrunner_classic_handoff', lambda _: {'wifi_assets': 'verified'})
    selected = service.netrunner_view_binding(pins)
    observation = service.netrunner_view_network(selected, pins)
    assert observation['observed_wifi_mode'] == 'CLIENT'
    assert observation['receiver_profile'] == resolve_receiver_profile(name, firmware)
    assert observation['receiver_profile']['status'] == expected
    assert ('receiver_hardware' in observation) == (expected == 'matched')


@pytest.mark.parametrize(('status', 'info', 'link', 'enabled'), (
    ('state=ENABLED\n', '', '', True),
    ('bss[0]=wlan0\nstate=ENABLED\n', '  type AP\n', '', True),
    ('state=DISABLED\n', '', '', False),
    ('state=ENABLED\nstate=DISABLED\n', '', '', False),
    ('state=ENABLED\nbss[0]=wlan1\n', '', '', False),
    ('state=ENABLED\nifname=usb0\n', '', '', False),
    ('state=ENABLED\n', '  type monitor\n', '', False),
    ('state=ENABLED\n', '  type AP\n  type monitor\n', '', False),
    ('state=ENABLED\n', '  type managed\n', '', False),
    ('state=ENABLED\n', '', 'Connected to fixture (on wlan0)\n', False),
    ('', '', '', False),
))
def test_persistent_ap_requires_fresh_consistent_wlan0_status(status, info, link, enabled):
    radio = f'__WIFI__\n{info}__WIFI_LINK__\n{link}__WIFI_STATIONS__\n__WIFI_END__\n'
    output = '__PERSISTENT_AP__\n' + status + radio
    read = ReceiverService._netrunner_view_wifi_observation
    mode, observation = ReceiverService._netrunner_wifi_observation({'rc': 0, 'stdout': radio})
    assert read({'rc': 0, 'stdout': output}) == (mode, observation, enabled)
    assert not read({'rc': 1, 'stdout': output})[2]
    assert not read({'rc': 0, 'stdout': output[:-12]})[2]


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
    report = service.netrunner_view_network(selected, pins)
    session = report.pop('receiver_session')
    assert session['receiver_id'] == binding.receiver_identity and session['boot_id'] is None
    assert session['observed_at_unix_ms'] > 0
    assert report == {
        'interfaces_text': '__LINK__\n', 'device_name': target.device_name,
        'serial_number': target.serial_number, 'observed_wifi_mode': None, 'observed_wifi': {}}
    assert reads == [True]
    boot_id = '12345678-1234-1234-1234-123456789abc'
    fallback_boot = '87654321-1234-1234-1234-123456789abc'

    def wifi_status(_enrollment, command, _timeout):
        assert 'BOOT_ID' in command
        if 'iw dev wlan0 info' in command:
            return {'rc': 0, 'stdout': f'__WIFI__\n__WIFI_END__\nBOOT_ID {boot_id}\n'}
        assert 'wlan0 status' in command
        return {'rc': 0, 'stdout': f'wpa_state=INACTIVE\nBOOT_ID {fallback_boot}\n'}

    persistent = ('__PERSISTENT_AP__\nstate=ENABLED\nbss[0]=wlan0\n'
                  '__WIFI__\n__WIFI_LINK__\n__WIFI_STATIONS__\n__WIFI_END__\n')
    primary_boot = boot_id
    other_boot = boot_id
    supplicant = ''

    def persistent_ap_status(_enrollment, command, _timeout):
        if 'iw dev wlan0 info' in command:
            assert 'hostapd_cli -p /tmp/var/run/hostapd -i wlan0 status' in command
            return {'rc': 0, 'stdout': persistent + f'BOOT_ID {primary_boot}\n'}
        return {'rc': 0, 'stdout': supplicant + f'BOOT_ID {other_boot}\n'}

    transport._run_reviewed_widget_command = persistent_ap_status
    report = service.netrunner_view_network(selected, pins)
    assert report['observed_access_point'] == {'state': 'enabled', 'interface': 'wlan0'}
    assert report['observed_wifi_mode'] is None and report['observed_wifi'] == {}
    # Execute the actual shell control flow. A Max running an AP may have
    # no client supplicant, so the pinned status tool exits nonzero.
    import shutil
    import subprocess
    if shutil.which('sh'):
        def offline_client(enrollment, command, timeout):
            if 'iw dev wlan0 info' in command:
                return persistent_ap_status(enrollment, command, timeout)
            start = command.index('tool=/usrdata/ascent/netrunner/wpa_cli')
            end = command.index('wlan0 status') + len('wlan0 status')
            script = (command[:start] + 'false' + command[end:]).replace(
                'cat /proc/sys/kernel/random/boot_id', 'echo ' + primary_boot)
            result = subprocess.run(['sh', '-c', script], capture_output=True, text=True, timeout=timeout)
            assert result.returncode == 1
            return {'rc': result.returncode, 'stdout': result.stdout}

        transport._run_reviewed_widget_command = offline_client
        offline = service.netrunner_view_network(selected, pins)
        assert offline['observed_access_point'] == report['observed_access_point']
        assert offline['receiver_profile'] == report['receiver_profile']
        assert offline['observed_wifi_mode'] is None
        transport._run_reviewed_widget_command = persistent_ap_status

    other_boot = fallback_boot
    assert 'observed_access_point' not in service.netrunner_view_network(selected, pins)
    primary_boot = other_boot = 'unavailable'
    assert 'observed_access_point' not in service.netrunner_view_network(selected, pins)
    primary_boot = other_boot = boot_id
    supplicant = 'wpa_state=COMPLETED\n'
    assert 'observed_access_point' not in service.netrunner_view_network(selected, pins)

    transport._run_reviewed_widget_command = wifi_status
    with pytest.raises(AccessDenied, match='NETRUNNER_RECEIVER_BOOT_CHANGED'):
        service.netrunner_view_network(selected, pins)
    fallback_boot = boot_id
    observation = service.netrunner_view_network(selected, pins)
    assert observation['receiver_session']['boot_id'] == boot_id
    assert observation['receiver_profile'] == resolve_receiver_profile(target.device_name, target.firmware)
    assert observation['receiver_profile']['status'] == 'unqualified_firmware'
    assert observation['observed_wifi_mode'] == 'CLIENT'
    assert observation['observed_wifi'] == {'associated': False}
    fallback_boot = 'unavailable'
    observation = service.netrunner_view_network(selected, pins)
    assert observation['receiver_session']['boot_id'] is None
    assert 'receiver_profile' not in observation
    fallback_boot = boot_id
    boot_id = 'unavailable'
    observation = service.netrunner_view_network(selected, pins)
    assert observation['receiver_session']['boot_id'] == fallback_boot
    assert 'receiver_profile' not in observation

    def scan_reply(_enrollment, command, timeout):
        assert 'scan_results' in command and 'scan freq=2412,2417' in command
        bssid = ':'.join(f'{value:02x}' for value in range(6))
        return {'rc': 0, 'stdout': 'bssid / frequency / signal level / flags / ssid\n'
                f'{bssid}\t5180\t-65\t[WPA2]\tOther-band fixture\n'}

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
    transport = SimpleNamespace(_run_reviewed_widget_command=lambda *args: (
        calls.append(args) or {'rc': 0, 'stdout': 'STATUS fixture\n'}))
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=transport, enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)))
    classic = service.picker_view_binding()
    report = service.picker_view_runtime(reviewed_target=classic)
    assert report['runtime_text'] == 'STATUS fixture\n'
    assert report['receiver_session']['boot_id'] is None
    assert 'receiver_profile' not in report
    transport._run_reviewed_widget_command = lambda *_: {
        'rc': 0, 'stdout': 'STATUS fixture\nBOOT_ID 12345678-1234-1234-1234-123456789abc\n',
    }
    observed = service.picker_view_runtime(reviewed_target=classic)
    assert observed['receiver_profile'] == resolve_receiver_profile(target.device_name, target.firmware)
    assert observed['receiver_profile']['family'] == 'classic'
    transport._run_reviewed_widget_command = lambda *_: {
        'rc': 0, 'stdout': (
            '{"bb_mac_addr":["0x0","0x1","0x2","0x3"],"bb_mac_addr_1":"invalid",'
            '"bb_mac_addr_10":["0x1","0x2","0x3","0xA"],'
            '"bb_mac_addr_2":["0x1","0x2","0x3","0x2"],"unrelated":"fixture"}'
        ),
    }
    assert service.picker_view_fleet(reviewed_target=classic) == {
        'ok': True, 'candidates': [bytes(data).hex(':').upper() for data in ((0, 1, 2, 3), (1, 2, 3, 2), (1, 2, 3, 10))],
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
    trailer = 'release absent\nrunning yes\nmapped no\nstartup yes\nPICKER_INVENTORY_COMPLETE\n'
    exact = {'rc': 0, 'stdout': inventory + trailer}
    owner = 'STATUS result=status lifecycle=1 loaded=1 faulted=0'
    for status, expected in ((owner, 'Loaded'), (owner + ' loaded=0', 'Runtime unavailable')):
        replies.extend([exact, {'rc': 0, 'stdout': status + '\n'}])
        assert service.picker_max_inventory(reviewed_target=binding) == {
            'version': '1.2.1', 'state': expected, 'libraries_mapped': False}
    from ascent_core.picker_unload import PICKER_RELEASE
    paired = trailer.replace('release absent', 'release ' + PICKER_RELEASE.digest)
    replies.extend([{'rc': 0, 'stdout': inventory + paired}, {'rc': 0, 'stdout': owner + '\n'}])
    assert service.picker_max_inventory(reviewed_target=binding) == {
        'version': '1.2.9', 'component_version': '1.2.1', 'state': 'Loaded', 'libraries_mapped': False}
    for invalid in (paired.replace('startup yes', 'startup no'),
                    paired.replace(PICKER_RELEASE.digest, '0' * 64)):
        replies.append({'rc': 0, 'stdout': inventory + invalid})
        assert service.picker_max_inventory(reviewed_target=binding) == {'state': 'Unknown'}
    changed = inventory.replace(next(iter(_PICKER_MAX_FILES.values())), 'f' * 64)
    replies.append({'rc': 0, 'stdout': changed + paired})
    assert service.picker_max_inventory(reviewed_target=binding) == {'state': 'Unknown'}
    for component in ('overlay', 'uart'):
        replies.extend([{'rc': 0, 'stdout': inventory + trailer.replace('mapped no', 'mapped ' + component)},
                        {'rc': 0, 'stdout': owner + '\n'}])
        result = service.picker_max_inventory(reviewed_target=binding)
        assert result['libraries_mapped'] and result['mapped_component'] == component
    for running in ('yes', 'no'):
        flags = trailer.replace('mapped no', 'mapped yes').replace('running yes', 'running ' + running)
        replies.append({'rc': 0, 'stdout': inventory + flags})
        if running == 'yes':
            replies.append({'rc': 0, 'stdout': owner + '\n'})
        assert service.picker_max_inventory(reviewed_target=binding)['libraries_mapped'] is True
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
        assert 'ln -T "$stage" /tmp/picker-ascent_picker_rt' in args[-1]
        assert args[-1].count('/proc/uptime') == 2
        assert digest in args[-1]
        calls.append(args)
        return receipts.pop(0)

    transport = ReadinessSsh(channel=None, capture=capture)
    monkeypatch.setattr(transport, '_authenticated_args', authenticated)
    enrolled = SimpleNamespace(target=None, host_public_key=None, credential=None, check=None)
    lease = dict(token='a' * 32, owner='ac1_12345678-1234-1234-1234-123456789abc_360_' + 'a' * 32)
    for name, data in (('../ascent_picker_rt', payload), ('picker-ascent_picker_rt', b'changed')):
        with pytest.raises(AccessDenied, match='PICKER_PAYLOAD_UNVERIFIED'):
            transport._upload_reviewed_picker_asset(enrolled, name, data, **lease)
    assert not calls
    assert transport._upload_reviewed_picker_asset(enrolled, 'picker-ascent_picker_rt', payload, **lease) == {
        'remote_path': '/tmp/picker-ascent_picker_rt',
    }
    with pytest.raises(AccessDenied, match='PICKER_TRANSFER_UNCONFIRMED'):
        transport._upload_reviewed_picker_asset(enrolled, 'picker-ascent_picker_rt', payload, **lease)
    assert len(calls) == 2


@pytest.mark.parametrize('action, verified', [
    (action, success) for action in ('install', 'update', 'unload', 'recover') for success in (True, False)
])
@pytest.mark.parametrize('claim', ['normal', 'disconnect', 'held', 'ambiguous', 'lost_twice', 'reboot'])
def test_picker_lifecycle_verifies_receiver_after_provider_success(monkeypatch, tmp_path, action, verified, claim):
    from contextlib import nullcontext
    from ascent_core import picker_unload as pk, reviewed_receiver_program
    from ascent_core.service_receiver import _PICKER_MAX_FILES, _PICKER_MAX_INVENTORY, _PICKER_RUNTIME_STATUS

    loading = action in ('install', 'update')
    # Bind the synthetic provider to its own release. Multiple real releases
    # require an exact digest match before the worker can claim a lease.
    from dataclasses import replace
    from hashlib import sha256
    monkeypatch.setattr(pk, 'PICKER_RELEASE', replace(
        pk.PICKER_RELEASE, provider_sha256=sha256(b'fixture').hexdigest()))
    (tmp_path / pk.PICKER_MAX_BUNDLE).write_bytes(b'fixture')
    monkeypatch.setattr(reviewed_receiver_program, 'read_receiver_provider', lambda *_: b'fixture')
    monkeypatch.setattr(pk, 'verify_picker_pair', lambda *_: None)
    monkeypatch.setattr(pk, 'picker_max_program', lambda *_, **__: object())
    monkeypatch.setattr(pk, 'picker_max_load_assets', lambda _: {})
    calls = []
    lease = SimpleNamespace(check=lambda: None)
    boot = '12345678-1234-1234-1234-123456789abc'
    token = 'a' * 32
    monkeypatch.setattr('ascent_core.service_receiver.secrets.token_hex', lambda _: token)
    owner = 'ac1_' + boot + '_360_' + token
    guard, release = pk.lock_commands(owner, token)
    installed = action in ('update', 'unload')
    paired = not loading

    def worker(_archive, _program, execute, **options):
        nonlocal installed
        assert action in ('install', 'unload')
        execute(pk.provider_claim(loading), 12)
        if loading:
            execute('stage', 20)
        installed = loading
        execute(pk.RELEASE_LOCK, 12)
        assert release not in calls
        return {'ok': True, 'effects': 'LOADED' if loading else 'REMOVED'}

    def command(enrollment, name, _timeout):
        nonlocal paired
        assert enrollment is lease
        calls.append(name)
        def ok(value):
            return {'rc': 0, 'stdout': value + '\n'}
        if name.endswith(pk.acquire_lock(token, loading)):
            assert name.startswith('test "$(cat /proc/sys/kernel/random/boot_id)" = ' + boot)
            if claim in ('disconnect', 'lost_twice', 'reboot'):
                return {'rc': 255, 'stdout': ''}
            if claim == 'held':
                return {'rc': 8, 'stdout': ''}
            if claim == 'ambiguous':
                return {'rc': 255, 'stdout': 'partial'}
            return ok(owner)
        if name.endswith(pk.reconcile_claim(token, loading)):
            assert name.startswith('test "$(cat /proc/sys/kernel/random/boot_id)" = ' + boot)
            assert len(calls) == 2
            if claim == 'lost_twice':
                return {'rc': 255, 'stdout': ''}
            if claim == 'reboot':
                return {'rc': 9, 'stdout': ''}
            assert claim == 'disconnect'
            return ok(owner)
        if name == release:
            return ok('PICKER_RELEASED')
        if name == guard + 'stage':
            return ok('staged')
        if name == guard + 'echo PICKER_VERIFIED':
            return ok('PICKER_VERIFIED')
        if name.startswith(guard):
            assert name.endswith(pk.PICKER_RELEASE.commit(pk.PICKER_MAX_ROOT) if loading
                                 else pk.PICKER_RELEASE.remove(pk.PICKER_MAX_ROOT))
            if verified:
                paired = loading
            return ok('RELEASE_COMMITTED' if loading else 'RELEASE_REMOVED')
        if name == _PICKER_RUNTIME_STATUS:
            return ok('STATUS result=status lifecycle=1 loaded=1 faulted=0')
        assert name == _PICKER_MAX_INVENTORY
        files = _PICKER_MAX_FILES if installed else dict.fromkeys(_PICKER_MAX_FILES, 'absent')
        active = 'yes' if installed else 'no'
        lines = [*(f'{key} {value}' for key, value in files.items()),
                 'release ' + (pk.PICKER_RELEASE.digest if paired else 'absent'),
                 f'running {active}', 'mapped no', f'startup {active}', 'PICKER_INVENTORY_COMPLETE']
        return ok('\n'.join(lines))

    monkeypatch.setattr(reviewed_receiver_program, 'run_receiver_program', worker)
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                             device_name='Ascent_VRX_max_WF', serial_number='fixture',
                             hardware='fixture', firmware='fixture', host='fixture', source_ip=None)
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=SimpleNamespace(_run_reviewed_widget_command=command),
                              enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *_, **__: nullcontext(lease))
    request = dict(reviewed_target=(target.binding, service._widget_target_document(target)), library=tmp_path,
                   action=action, expected_boot_id=boot, release_id='picker-max-1.2.9')
    if claim not in ('normal', 'disconnect'):
        error = {'held': 'PICKER_RECEIVER_LOCK_HELD', 'reboot': 'WIDGET_BOOT_CHANGED'}.get(
            claim, 'PICKER_LOCK_UNCONFIRMED')
        with pytest.raises(AccessDenied, match=error):
            service.apply_picker_max_action(**request)
        assert len(calls) == (2 if claim in ('lost_twice', 'reboot') else 1)
        return
    if verified:
        service.apply_picker_max_action(**request)
    else:
        error = 'PICKER_LOAD_UNCONFIRMED' if loading else 'PICKER_REMOVAL_UNCONFIRMED'
        with pytest.raises(AccessDenied, match=error):
            service.apply_picker_max_action(**request)
    assert calls[-1] == release and calls.count(release) == 1
    assert calls.count(_PICKER_MAX_INVENTORY) >= 2
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        service.apply_picker_max_action(**{**request, 'reviewed_target': (
            ReceiverBinding(3, 'fixture', 'attached'), service._widget_target_document(target))})
    assert calls.count(release) == 1


@pytest.mark.parametrize('interrupted', [False, True])
def test_picker_load_checks_absence_again_under_install_lock(monkeypatch, tmp_path, interrupted):
    from contextlib import nullcontext

    from ascent_core import picker_unload, reviewed_receiver_program
    from ascent_core.service_receiver import _PICKER_MAX_INVENTORY

    from hashlib import sha256

    provider_name = picker_unload.provider_names('1.2.9')[0]
    provider = b'new desktop provider fixture'
    (tmp_path / provider_name).write_bytes(provider)
    from dataclasses import replace
    monkeypatch.setattr(picker_unload, 'PICKER_RELEASE', replace(
        picker_unload.PICKER_RELEASE, provider_sha256=sha256(provider).hexdigest()))
    monkeypatch.setattr(picker_unload, 'PICKER_MAX_LOAD', replace(
        picker_unload.PICKER_MAX_LOAD, archive_digest=sha256(provider).hexdigest()))
    (tmp_path / picker_unload.PICKER_MAX_BUNDLE).write_bytes(b'bundle fixture')
    monkeypatch.setattr(picker_unload, 'verify_picker_pair', lambda *_: None)
    monkeypatch.setattr(picker_unload, 'picker_max_load_assets', lambda _: {'picker-ascent_picker_rt': b'fixture'})
    calls = []
    install_lock = picker_unload.provider_claim(True)
    release_lock = picker_unload.RELEASE_LOCK
    token = 'a' * 32
    monkeypatch.setattr('ascent_core.service_receiver.secrets.token_hex', lambda _: token)
    owner = 'ac1_12345678-1234-1234-1234-123456789abc_360_' + token
    boot = owner.split('_')[1]
    acquire = f'test "$(cat /proc/sys/kernel/random/boot_id)" = {boot} || exit 9\n' + picker_unload.acquire_lock(token, True)
    _, release = picker_unload.lock_commands(owner, token)

    def run(_enrollment, command, _timeout):
        calls.append(command)
        return {'rc': 0, 'exit': 0, 'stdout': {
            acquire: owner,
            _PICKER_MAX_INVENTORY: 'PICKER_SHARED_NATIVE',
            release: 'PICKER_RELEASED',
        }[command]}

    def worker(_archive, _program, execute, **_options):
        assert execute(install_lock, 12)['exit'] == 0
        if interrupted:
            raise AccessDenied('WIDGET_PROGRAM_UNCONFIRMED')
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
    error = 'WIDGET_PROGRAM_UNCONFIRMED' if interrupted else 'PICKER_LOAD_UNCONFIRMED'
    with pytest.raises(AccessDenied, match=error):
        service.apply_picker_max_action(reviewed_target=(target.binding, service._widget_target_document(target)),
                                        expected_boot_id=boot, release_id='picker-max-1.2.9',
                                        library=tmp_path, action='install')
    assert calls == ([acquire, release] if interrupted else [acquire, _PICKER_MAX_INVENTORY, release])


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
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        service.picker_classic_runtime(reviewed_target={})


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
    host, source = ('.'.join(map(str, (192, 0, 2, last))) for last in (1, 2))
    target = SimpleNamespace(binding=binding, device_name='Ascent_VRX_max_WF',
                             serial_number='fixture', hardware='fixture', firmware='fixture',
                             host=host, source_ip=source)
    inventory = {'wpa_cli': 'a' * 64, 'wpa_supplicant': 'b' * 64}
    commands = []

    def run(_enrollment, command, _timeout):
        if command == f'ip -o route get {source}':
            return {'rc': 0, 'stdout': f'{source} dev {management_dev} src {host}\n'}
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


@pytest.mark.parametrize('model,firmware,expected_gui', [
    ('Ascent_VRX_max_WF', '19.2.17', '4da6a973'),
    ('Ascent_VRX', '19.2.14', '4da6a973'),
    ('Ascent_VRX', '19.2.17', 'b05695c5'),
    ('Ascent_VRX', 'Ascent_G_Gnd_19_2_17', 'b05695c5'),
    ('Ascent_VRX', 'Ascent_G_Gnd_19_2_14', '4da6a973'),
    ('Ascent_VRX_max_HF', 'Ascent_VRX_Max_19_2_17', '4da6a973'),
])
def test_picker_select_dispatches_once_and_refuses_unpowered_or_changed_fleet(
        monkeypatch, model, firmware, expected_gui):
    from contextlib import nullcontext

    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                             device_name='Ascent_VRX_max_WF', serial_number='fixture',
                             hardware='fixture', firmware='fixture', host='fixture', source_ip=None)
    target.device_name = model
    target.firmware = firmware
    if model == 'Ascent_VRX':
        target.hardware = 'FPV-Ascent-Gnd-485-V1.1-1.0'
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
    bbid = bytes((1, 2, 3, 4)).hex(':')
    monkeypatch.setattr(service, 'picker_view_fleet', lambda **_: {'ok': True, 'candidates': [bbid]})
    change = {'target': bbid, 'target_powered': True}

    def select(**overrides):
        return service.picker_view_select(reviewed_target=binding, check_view=lambda: None,
                                          change={**change, **overrides})

    with pytest.raises(AccessDenied, match='PICKER_SELECT_INVALID'):
        select(target_powered=False)
    with pytest.raises(AccessDenied, match='PICKER_SELECT_INVALID'):
        select(target=bbid + '; additional')
    with pytest.raises(AccessDenied, match='PICKER_FLEET_CHANGED'):
        select(target=bytes((1, 2, 3, 5)).hex(':'))
    assert calls == []
    assert select() == {'ok': True, 'runtime_text': 'STATUS fixture\n'}
    [call] = calls
    assert call[1] == 50
    assert f"'SELECT BBID {bbid}'" in call[0]
    assert expected_gui in call[0]
    if model == 'Ascent_VRX':
        assert '88972c86' in call[0]  # reviewed native IPC client
    assert 'timeout 45 bash' in call[0]
    response['rc'] = 7
    assert select() == {'ok': False, 'error': 'PICKER_OUTCOME_UNKNOWN'}
    assert len(calls) == 2
    target.serial_number = 'other'
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        select()
    assert len(calls) == 2


def test_picker_max_visibility_changes_only_display_and_normal_apply_preserves_it(monkeypatch):
    from contextlib import nullcontext
    from hashlib import sha256
    from ascent_core.service_receiver import _CONFIG_READ_COMMAND, picker_config_command

    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                             device_name='Ascent_VRX_max_WF', serial_number='fixture',
                             hardware='fixture', firmware='fixture', host='fixture', source_ip=None)
    original = ('ascent_picker_rt v1\nhold_ms 0\nrc_channel 1\nrc_enabled 0\n'
                'cooldown_ms 0\niconscale 100\ntheme 0\niconstyle default\ndisplay_hidden 0\n')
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
    change = {'configuration': original.replace('rc_channel 1', 'rc_channel 5'), 'expected_digest': hidden_digest}
    assert service.picker_view_config(reviewed_target=binding, change=change) == {
        'ok': True, 'sha256': sha256(applied.encode()).hexdigest(),
    }
    with pytest.raises(AccessDenied, match='PICKER_CONFIG_CONFLICT'):
        service.picker_view_config(reviewed_target=binding, change={**change, 'expected_digest': original_digest})
    target.serial_number = 'other'
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        service.picker_max_visibility(reviewed_target=binding[1], visible=True)


def test_reviewed_widget_command_uses_the_real_authenticated_channel_path(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from io import BytesIO
    from ascent_core import receiver_ssh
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

    class Process:
        stdin = BytesIO()
        stdout = BytesIO(b'AC_WIDGET_READY_V1\nfixture receipt\n\n__AC_WIDGET_RC__0\n')
        stderr = BytesIO()

        def __init__(self, args, **kwargs):
            assert 'StrictHostKeyChecking=yes' in args
            assert 'AC_WIDGET_READY_V1' in args[-1] and 'fixture' not in args[-1]
            assert '-n' not in args

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def wait(self, *, timeout):
            assert 0 < timeout <= 20
            return 0

    monkeypatch.setattr(receiver_ssh.subprocess, 'Popen', Process)
    transport = ReadinessSsh(channel=SimpleNamespace(open=open_channel), materializer=materialize)
    enrollment = EnrolledReceiver(target, credential.public_key, credential, lambda: None)
    assert transport._run_reviewed_widget_command(enrollment, 'fixture', 20)['stdout'] == 'fixture receipt\n'
    assert lifetimes == [25]


def test_classic_picker_real_upgrade_load_command_is_framed_not_truncated():
    # Real-package regression for the 1.2.11 -> 1.2.12 upgrade: the production LOAD
    # command embeds the reviewed release manifest and per-file verification three
    # times (the absent / prior / connected branches). Built from the real
    # PairedRelease code it exceeds the receiver command buffer, so it MUST be
    # framed through stdin -- otherwise the receiver truncates it, no sentinel
    # returns, and the upgrade raises PICKER_CLASSIC_STEP_UNCONFIRMED (the field bug).
    from tempfile import TemporaryFile
    from types import SimpleNamespace
    from ascent_core.picker_unload import classic_pair
    from ascent_core.receiver_ssh import ReadinessSsh, _WidgetUpload

    pair, prior, connected = classic_pair(), classic_pair('1.2.10'), classic_pair('1.2.11')
    root = '/usrdata/ascent/native-widgets-v1'
    # The real per-release content that drives the command past the buffer.
    command = (pair.probe() + 'sh "$stage/worker" load\n'
               + pair.commit(root) + prior.commit(root) + connected.commit(root))
    assert len(command.encode('utf-8')) > ReadinessSsh._WIDGET_COMMAND_LIMIT

    seen = {}
    def capture(args, env, *, source, timeout):
        seen['argv'], seen['source'] = args[-1], source
        return 0, b'RELEASE_COMMITTED\n\n__AC_WIDGET_RC__0\n'

    transport = ReadinessSsh(channel=None, capture=capture)
    enrollment = SimpleNamespace(check=lambda: None)
    with TemporaryFile() as src:
        src.write(b'TARPAYLOAD')
        src.seek(0)
        reply = transport._classic_picker_transfer(enrollment, ['ssh'], None, command, src)
    assert reply == {'rc': 0, 'stdout': 'RELEASE_COMMITTED\n'}
    assert isinstance(seen['source'], _WidgetUpload)
    # The oversized script and the release digests never reach argv.
    assert 'RELEASE_COMMITTED' not in seen['argv']
    assert pair.digest not in seen['argv'] and connected.digest not in seen['argv']


def test_default_widget_capture_accepts_explicit_timeout():
    import sys
    from ascent_core.receiver_ssh import _capture_keyscan

    code, output = _capture_keyscan([sys.executable, '-c', 'print("fixture")'], None, timeout=2)
    assert code == 0 and output.splitlines() == [b'fixture']


@pytest.mark.parametrize('oversized', [True, False])
def test_classic_picker_transfer_frames_an_oversized_command_off_argv(oversized):
    # The classic LOAD script embeds the full release manifest and per-file
    # verification three times (~9.8 KiB) and must not be passed on argv, where
    # the receiver command buffer (~8 KiB) silently truncates it and no sentinel
    # footer returns -> PICKER_CLASSIC_STEP_UNCONFIRMED. An oversized script must
    # be framed through stdin with the shared upload launcher, exactly as every
    # other reviewed widget transfer already is.
    from io import BytesIO
    from tempfile import TemporaryFile
    from types import SimpleNamespace
    from ascent_core.receiver_ssh import ReadinessSsh, _WidgetUpload

    marker = 'PICKER_FLEET_COMMIT_MARKER'
    command = 'set -eu\ntar -xf - -C "$stage"\n' + (
        f'# {marker}\n' + 'echo RELEASE_COMMITTED; ' * 900 if oversized else f'echo {marker}')
    seen = {}

    def capture(args, env, *, source, timeout):
        seen['argv_tail'] = args[-1]
        seen['source'] = source
        if isinstance(source, _WidgetUpload):
            # The launcher carries no command bytes; the script arrives on stdin.
            assert marker not in args[-1]
            assert source.boundary > 7000 and source.payload.endswith(b'TARDATA')
        return 0, b'RELEASE_COMMITTED\n\n__AC_WIDGET_RC__0\n'

    transport = ReadinessSsh(channel=None, capture=capture)
    enrollment = SimpleNamespace(check=lambda: None)
    with TemporaryFile() as source:
        source.write(b'TARDATA')
        source.seek(0)
        reply = transport._classic_picker_transfer(enrollment, ['ssh'], None, command, source)

    assert reply == {'rc': 0, 'stdout': 'RELEASE_COMMITTED\n'}
    if oversized:
        assert isinstance(seen['source'], _WidgetUpload)
        assert marker not in seen['argv_tail']
    else:
        # A short command keeps the direct argv path and the raw stdin payload.
        assert not isinstance(seen['source'], _WidgetUpload)
        assert marker in seen['argv_tail']


@pytest.mark.parametrize(('mode', 'has_network', 'owned', 'released'), [
    ('SCANNING', False, True, True),
    ('COMPLETED', False, True, False),
    ('DISCONNECTED', True, True, False),
    ('DISCONNECTED', False, False, False),
])
def test_netrunner_ap_releases_only_its_idle_scan_process(tmp_path, mode, has_network, owned, released):
    import os
    import subprocess

    tools = tmp_path / 'tools'
    tools.mkdir()
    preview = tmp_path / 'preview'
    preview.mkdir()
    proc = tmp_path / 'proc' / '123'
    proc.mkdir(parents=True)
    (preview / 'pid').write_text('123\n')
    (preview / 'wpa.conf').write_text('update_config=0\n')
    (proc / 'exe').symlink_to(tools / 'wpa_supplicant' if owned else tools / 'unowned')
    (proc / 'cmdline').write_bytes(f'wpa_supplicant\0-c\0{preview}/wpa.conf\0'.encode())
    pidof = tools / 'pidof'
    pidof.write_text('#!/bin/sh\nexit 0\n')
    cli = tools / 'wpa_cli'
    cli.write_text(
        '#!/bin/sh\ncase "$5" in\n'
        f"status) echo 'wpa_state={mode}';;\n"
        "list_networks) echo 'network id / ssid / bssid / flags'; "
        + ("echo '0 fixture';;\n" if has_network else ":;;\n")
        + 'terminate) mv "$FIXTURE_PROC" "$FIXTURE_PROC.released"; echo OK;;\nesac\n'
    )
    for command in (pidof, cli):
        command.chmod(0o755)
    script = ReceiverService._NETRUNNER_RELEASE_SCAN_CLIENT.replace('/proc/', f'{proc.parent}/')
    env = {**os.environ, 'PATH': str(tools) + os.pathsep + os.environ['PATH'],
           'tools': str(tools), 'preview': str(preview), 'FIXTURE_PROC': str(proc)}
    reply = subprocess.run(['sh', '-ec', script], env=env, capture_output=True, timeout=5)
    assert reply.returncode == (0 if released else 17)
    assert proc.exists() is not released
    assert preview.exists() is not released


def test_unified_picker_uses_reviewed_provider_without_legacy_archives(tmp_path):
    from ascent_core import picker_unload as picker, tracker_bench

    specs = [spec for spec in tracker_bench.UNIFIED_WIDGET_SPECS.values() if spec[0] == 'picker']
    assert specs
    for _, _, review, desktop, bundle in specs:
        assert desktop in picker.PICKER_MAX_PROVIDERS
        assert picker._PICKER_MAX_PRESENTATIONS.get(desktop, picker.PICKER_MAX_LOAD.archive_digest) == review.digest
        assert bundle == picker.PICKER_MAX_BUNDLE
        (tmp_path / desktop).write_bytes(b'corrupted provider')
        for loading in (True, False):
            with pytest.raises(AccessDenied, match='WIDGET_PROVIDER_ARCHIVE_UNVERIFIED'):
                picker.picker_max_program((tmp_path / desktop).read_bytes(), loading=loading)


@pytest.mark.parametrize('mode', ['clean', 'disconnect', 'lost_after', 'bad_header', 'closed_twice',
                                  'revoked_before_send', 'changed_session', 'partial', 'changed_payload'])
def test_widget_delivery_reconnects_only_before_sending_bytes(tmp_path, mode):
    import subprocess
    from contextlib import contextmanager
    from ascent_core.receiver_ssh import ReadinessSsh, _capture_keyscan

    attempts = []
    writes = tmp_path / 'effect'
    script = 'echo one >> effect; echo verified'
    state = {'bound': True}

    def check():
        if not state['bound']:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')

    @contextmanager
    def auth(*args, **kwargs):
        check()
        assert kwargs['stdin']
        yield ['sh', '-c'], None
        check()

    def capture(args, env, *, source, timeout):
        assert 'effect' not in args[-1]
        assert not source.started
        attempts.append(1)
        if mode == 'closed_twice' or (mode == 'disconnect' and len(attempts) == 1):
            args[-1] = 'exit 255'
        elif mode == 'changed_session':
            state['bound'] = False
            return 255, b''
        elif mode == 'bad_header':
            args[-1] = 'echo unexpected; exit 255'
        elif mode == 'revoked_before_send':
            state['bound'] = False
        elif mode == 'partial':
            source.payload = source.payload[:10]
        elif mode == 'changed_payload':
            source.payload += b'\n'
        # Run a real local shell, with the effect limited to a temporary directory.
        import shlex
        args[-1] = 'cd ' + shlex.quote(str(tmp_path)) + ' || exit 1\n' + args[-1]
        code, output = _capture_keyscan(args, env, source=source, timeout=timeout)
        if mode == 'lost_after':
            assert source.started and code == 0
            return 255, b''
        return code, output

    ssh = ReadinessSsh(channel=None, capture=capture)
    ssh._authenticated_args = auth
    enrollment = SimpleNamespace(target=None, host_public_key=None, credential=None, check=check)
    def run():
        return ssh._run_reviewed_widget_command(enrollment, script, 5)

    if mode in ('bad_header', 'revoked_before_send', 'changed_session', 'closed_twice'):
        with pytest.raises(AccessDenied):
            run()
    elif mode in ('partial', 'changed_payload'):
        assert run()['rc'] == 79
    elif mode == 'lost_after':
        assert run()['rc'] == 255
    else:
        assert run() == {'rc': 0, 'exit': 0, 'stdout': 'verified\n'}
    assert len(attempts) == (2 if mode in ('disconnect', 'closed_twice') else 1)
    if mode in ('clean', 'disconnect', 'lost_after'):
        assert writes.read_text() == 'one\n'
    else:
        assert not writes.exists()


@pytest.mark.parametrize('action,source,destination,outcome', [
    ('update', '1.2.9', '1.2.10', 'success'),
    ('rollback', '1.2.10', '1.2.9', 'success'),
    ('update', '1.2.10', '1.2.9', 'stale'),
    ('update', '1.2.10', '1.2.10', 'stale'),
    ('rollback', '1.2.9', '1.2.10', 'stale'),
    ('recover', '1.2.10', '1.2.9', 'stale'),
    ('recover', '1.2.10', '1.2.10', 'success'),
    ('update', '1.2.9', '1.2.10', 'lost'),
])
def test_picker_transition_uses_exact_receipt_under_lease(
        monkeypatch, tmp_path, action, source, destination, outcome):
    from contextlib import nullcontext
    from dataclasses import replace
    from hashlib import sha256
    from ascent_core import picker_unload as pk, service_receiver as host, reviewed_receiver_program

    # Stand in for the two approved imports. Exercise real state classification,
    # lease ownership, digest comparisons, direction checks and readback.
    def release(version):
        return replace(pk.PICKER_RELEASE, version=version,
                       provider_sha256=sha256(version.encode()).hexdigest())

    old, new = release('1.2.9'), release('1.2.10')
    monkeypatch.setattr(pk, 'PICKER_RELEASE', old)
    monkeypatch.setattr(host, 'PICKER_RELEASE', old)
    monkeypatch.setattr(pk, 'EXTRA_RELEASES', {new.version: new})
    monkeypatch.setattr(pk, 'provider_names', lambda v: (v,))
    monkeypatch.setattr(reviewed_receiver_program, 'read_receiver_provider', lambda _, names: names[0].encode())
    monkeypatch.setattr(pk, 'verify_picker_pair', lambda *_: None)
    monkeypatch.setattr(pk, 'picker_max_load_assets', lambda _: {})
    monkeypatch.setattr(reviewed_receiver_program, 'run_receiver_program',
                        lambda *_a, **_kw: pytest.fail('Transition must not run the installer'))
    (tmp_path / pk.PICKER_MAX_BUNDLE).write_bytes(b'fixture')
    boot = '12345678-1234-1234-1234-123456789abc'
    token = 'b' * 32
    monkeypatch.setattr(host.secrets, 'token_hex', lambda _: token)
    owner = 'ac1_' + boot + '_360_' + token
    guard, unlock = pk.lock_commands(owner, token)
    held = False
    current = pk.releases()[source]
    selected = pk.releases()[destination]
    removed = action == 'recover'
    writes = []

    def command(_lease, text, _timeout):
        nonlocal current, held
        def ok(value):
            return dict(rc=0, stdout=value + '\n')
        if text.endswith(pk.acquire_lock(token, not removed)):
            assert not held
            held = True
            return ok(owner)
        if text == unlock:
            assert held
            held = False
            return ok('PICKER_RELEASED')
        if text == host._PICKER_MAX_INVENTORY:
            active = 'no' if removed else 'yes'
            files = [k + ' ' + ('absent' if removed else v) for k, v in pk.PICKER_MAX_FILES.items()]
            return ok('\n'.join([*files, 'release ' + (current.digest if current else 'absent'),
                                 'running ' + active, 'mapped no', 'startup ' + active,
                                 'PICKER_INVENTORY_COMPLETE']))
        if text == host._PICKER_RUNTIME_STATUS:
            return ok('STATUS result=status lifecycle=1 loaded=1 faulted=0')
        assert held and text.startswith(guard)
        if text == guard + 'echo PICKER_VERIFIED':
            return ok('PICKER_VERIFIED')
        assert outcome != 'stale'
        expected = (selected.remove(pk.PICKER_MAX_ROOT) if removed else
                    selected.commit(pk.PICKER_MAX_ROOT, previous=current.digest))
        assert text.endswith(expected)
        writes.append(destination)
        current = None if removed else selected
        if outcome == 'lost':
            return dict(rc=255, stdout='')
        return ok('RELEASE_REMOVED' if removed else 'RELEASE_COMMITTED')

    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                             device_name='Ascent_VRX_max_WF', serial_number='fixture',
                             hardware='fixture', firmware='fixture', host='fixture', source_ip=None)
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=SimpleNamespace(_run_reviewed_widget_command=command),
                              enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *_, **__: nullcontext(SimpleNamespace(check=lambda: None)))
    doc = service._widget_target_document(target)
    request = dict(reviewed_target=(target.binding, doc), library=tmp_path,
                   action=action, expected_boot_id=boot, release_id='picker-max-' + destination)
    if outcome == 'success':
        service.apply_picker_max_action(**request)
    else:
        with pytest.raises(AccessDenied, match='UNCONFIRMED'):
            service.apply_picker_max_action(**request)
    assert not held and writes == ([] if outcome == 'stale' else [destination])
    final = service.picker_max_inventory(reviewed_target=doc)
    if removed:
        assert final == (dict(state='Interrupted', receipt_version=source)
                         if outcome == 'stale' else dict(state='Absent'))
    else:
        assert final['state'] == 'Loaded' and final['version'] == (source if outcome == 'stale' else destination)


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
        'df26872db8fec9520523a45f4394be6fef504140c3499b9e27e8237f40ce3507', sha256(manager.read_bytes()).hexdigest()
    ).replace('7e8a64af122a603e03a784a9c3865ef8c61fbd65145f8af304b47077b9aedc41', sha256(manifest.read_bytes()).hexdigest())
    assert invoke(resume).returncode == 0 and not started.exists()
    (root / '.enabled').touch()
    for shared in ('ascent_map_engine', 'ascent_runtime_bridge'):
        (root / shared).touch()
        assert invoke(resume).returncode == 0 and started.read_text() == 'start\n'
        started.unlink()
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
    # A multicall coreutils binary may refuse to run with the fixture's
    # filename. Prefer the stand-alone binary where both are installed.
    shutil.copy2(shutil.which('gnusleep') or shutil.which('sleep'), owner)
    text = ('ascent_picker_rt v1\nhold_ms 400\nrc_channel 12\nrc_enabled 0\n'
            'cooldown_ms 0\niconscale 100\ntheme 0\niconstyle default\ndisplay_hidden 0\n')
    from ascent_core.service_receiver import picker_configuration_candidates
    text = text.replace('\n', stored_eol)
    assert picker_configuration_candidates(text) == set()
    for mode in ('0 1','1 0','1 1'):
        assert picker_configuration_candidates(text + 'osd_mode ' + mode + stored_eol) == set()
    for mode in ('2 1','-1 0','1 1 0','1 0\nosd_mode 0 1'):
        with pytest.raises(AccessDenied, match='PICKER_CONFIG_INVALID'):
            picker_configuration_candidates(text + 'osd_mode ' + mode + stored_eol)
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
        {'state': 'Loaded', 'version': '1.2.13', 'shared_layout_verified': True},
        {'state': 'Loaded', 'version': '1.2.19', 'shared_layout_verified': True},
    ])

    def host_step(reviewed_target, boot_id, startup, transition=None):
        if transition:
            assert transition == 'upgrade' and startup == (b'osd', b'stage')
            calls.append(('supervisor',))
            return 'CLASSIC_WIDGET_STARTUP_VERIFIED'
        calls.append(('provision', boot_id))
        return 'CLASSIC_WIDGET_HOST_READY'

    def picker_step(reviewed_target, boot_id, kit, action):
        calls.append((action,))
        return 'PICKER_CLASSIC_LOAD_STAGED' if action == 'load' else 'PICKER_CLASSIC_UNLOADED'

    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=SimpleNamespace(), enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *_, **__: nullcontext(lease))
    monkeypatch.setattr(service, 'picker_classic_inventory', lambda **__: next(inventories))
    monkeypatch.setattr(service, '_classic_host_version', lambda *_: '1.2.12')
    monkeypatch.setattr(picker_unload, 'read_classic_picker_transitions', lambda _: {'osd': (b'osd', b'stage')})
    monkeypatch.setattr(service, '_classic_widget_host_step', host_step)
    monkeypatch.setattr(service, '_classic_picker_step', picker_step)
    monkeypatch.setattr(picker_unload, 'read_classic_picker_kit', lambda _: b'kit')
    monkeypatch.setattr(picker_unload, 'read_classic_picker_startup', lambda _: (b'k', b'w'))

    service.apply_picker_classic_action(
        reviewed_target=(target.binding, service._widget_target_document(target)), library='lib',
        boot_id='00000000-0000-0000-0000-000000000001', action='install')
    # Host provisioned exactly once, before the Picker load, on Load (not activation).
    assert calls == [('provision', '00000000-0000-0000-0000-000000000001'), ('supervisor',), ('load',)]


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
            reviewed_target=(target.binding, service._widget_target_document(target)), library='lib',
            boot_id='00000000-0000-0000-0000-000000000001', action='install')


@pytest.mark.parametrize('status,output,ok', [
    (255, b'result\n\n__AC_WIDGET_RC__0\n', True),
    (0, b'result\n', False),
    (0, b'result\n\n__AC_WIDGET_RC__0\nextra', False),
])
def test_classic_picker_stream_requires_footer(status, output, ok):
    from ascent_core.receiver_ssh import ReadinessSsh
    from ascent_core.service_access import AccessDenied

    calls = []
    def capture(args, env, *, source, timeout):
        calls.append(source)
        return status, output

    ssh = ReadinessSsh(channel=None, capture=capture)
    enrollment = SimpleNamespace(check=lambda: None)
    if ok:
        assert ssh._classic_picker_transfer(enrollment, [], {}, 'fixture', b'input') == {'rc': 0, 'stdout': 'result\n'}
    else:
        with pytest.raises(AccessDenied, match='PICKER_CLASSIC_STEP_UNCONFIRMED'):
            ssh._classic_picker_transfer(enrollment, [], {}, 'fixture', b'input')
    assert calls == [b'input']


def test_classic_rsa_is_scoped_and_still_requires_the_exact_pin(tmp_path):
    from base64 import b64encode
    from contextlib import contextmanager
    from struct import pack
    from ascent_core.receiver_ssh import ReadinessSsh

    fields = (b'ssh-rsa', b'\x01\x00\x01', b'\x00\x80' + b'\x01' * 255)
    host_key = 'ssh-rsa ' + b64encode(b''.join(pack('>I', len(field)) + field for field in fields)).decode()
    from ascent_core.service_enrollment import ReceiverEnrollment
    from ascent_core.service_records import host_key_fingerprint
    from ascent_core.service_credentials import CredentialError, ManagedCredential
    record = ReceiverEnrollment('fixture', host_key, host_key_fingerprint(synthetic().public_key))
    assert ReceiverEnrollment.decode(record.encode()) == record
    with pytest.raises(CredentialError, match='CREDENTIAL_DATA_INVALID'):
        ManagedCredential(host_key, synthetic().private_key).encode()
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


@pytest.mark.parametrize('digest,expected', [
    ('1abc70673b05110c79833d85e9e066193f4c10f962c18e26805f1fe88699ae19', 'stock'),
    ('28d82894a1e11f3ae59b69b1ee6d53e975bce725e0283c25e55269c620a7b99d', 'stock'),
    ('c4594e260576b684aeef65ade0fcd86e1a91858645293ad5c3ce8aef3817b044', 'spectator60'),
    ('0' * 64, None),
])
def test_vrx_stream_recognition_is_independent_of_radio_or_asset_status(digest, expected):
    report = ('\n__CLASSIC_SD__\nexfat:rw\nEND\n__CLASSIC_STREAM__\n' + digest +
              '\nEND\n__CLASSIC_WIFI_ASSETS__\nABSENT\nEND\n')
    result = ReceiverService._netrunner_classic_handoff(dict(rc=0, stdout=report))
    assert result.get('running_profile') == expected
    assert result['wifi_assets'] == 'absent'
    assert 'card_radio' not in result


@pytest.mark.parametrize('device', ['Ascent_VRX', 'Ascent_VRX_max_WF', 'Ascent_VRX_max_HF'])
@pytest.mark.parametrize('visible', [False, True])
def test_picker_explicit_visibility_requires_matching_projection(monkeypatch, device, visible):
    from contextlib import nullcontext
    from hashlib import sha256
    from ascent_core.service_receiver import picker_config_command

    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                             device_name=device, serial_number='fixture',
                             hardware='FPV-Ascent-Gnd-485-V1.1-1.0', firmware='fixture',
                             host='fixture', source_ip=None)
    prefix = ('ascent_picker_rt v1\nhold_ms 0\nrc_channel 1\nrc_enabled 0\n'
              'cooldown_ms 0\niconscale 100\ntheme 0\niconstyle default\ndisplay_hidden ')
    old = prefix + str(int(visible)) + '\n'
    new = prefix + str(int(not visible)) + '\n'
    digest = sha256(old.encode()).hexdigest()
    sent = []

    def run(enrollment, command, timeout):
        sent.append(command)
        return {'rc': 0, 'stdout': 'PICKER_CONFIG_OK\n'}

    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=SimpleNamespace(_run_reviewed_widget_command=run),
                              enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)))
    monkeypatch.setattr(service, 'picker_view_fleet', lambda **_: {'candidates': []})
    monkeypatch.setattr(service, '_read_picker_config', lambda *a, **kw: old)
    binding = service.picker_view_binding()
    change = dict(configuration=new, expected_digest=digest)
    for length in range(9):
        truncated = ''.join(new.splitlines(keepends=True)[:length])
        with pytest.raises(AccessDenied, match='PICKER_CONFIG_INVALID'):
            service.picker_view_config(reviewed_target=binding, change=dict(change, configuration=truncated, visible=visible))
    for invalid in (not visible, 1, None):
        with pytest.raises(AccessDenied):
            service.picker_view_config(reviewed_target=binding, change=dict(change, visible=invalid))
    for edit in (change, dict(change, visible=visible)):
        assert service.picker_view_config(reviewed_target=binding, change=edit)['ok']
    assert sent == [picker_config_command(text, digest, classic=device == 'Ascent_VRX') for text in (old, new)]


def test_max_mapster_engine_frames_large_verified_load(monkeypatch):
    from contextlib import nullcontext
    from ascent_core import mapster_lifecycle as life
    from ascent_core.receiver_ssh import ReadinessSsh, _WidgetUpload

    command = life._command('12345678-1234-1234-1234-123456789abc', 'load', version='1.2.10')
    engine = bytes(range(256)) * 64
    assert len(command.encode()) > ReadinessSsh._WIDGET_COMMAND_LIMIT
    monkeypatch.setattr(life, 'verified_engine_transfer',
                        lambda script, data: script == command and data == engine)
    calls = []

    def capture(args, env, *, source, timeout):
        calls.append(args)
        assert isinstance(source, _WidgetUpload)
        assert len(args[-1].encode()) < ReadinessSsh._WIDGET_COMMAND_LIMIT
        assert 'MAPSTER_LOADED' not in args[-1]
        assert command.encode() in source.payload[:source.boundary]
        assert source.payload[source.boundary:] == engine
        return 0, b'MAPSTER_LOADED\n\n__AC_WIDGET_RC__0\n'

    ssh = ReadinessSsh(channel=None, capture=capture)
    monkeypatch.setattr(ssh, '_authenticated_args', lambda *a, **kw: nullcontext((['ssh'], None)))
    lease = SimpleNamespace(target=None, credential=None, host_public_key=None, check=lambda: None)
    run = ssh._run_reviewed_widget_command
    for script, data in [(command + ' ', engine), (command, engine[:-1])]:
        with pytest.raises(AccessDenied, match='WIDGET_PROGRAM_INPUT_INVALID'):
            run(lease, script, 35, source_data=data)
    assert run(lease, command, 35, source_data=engine)['stdout'] == 'MAPSTER_LOADED\n'
    assert len(calls) == 1
