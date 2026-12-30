"""Exercise the actual lifecycle shell on a disposable filesystem, without a receiver."""
from contextlib import nullcontext
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import shutil
import signal
import subprocess
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from ascent_core import mapster_lifecycle as life
from ascent_core.receiver_ssh import ReadinessSsh, _WidgetUpload
from ascent_core.service_access import AccessDenied

WF = dict(device_name='Ascent_VRX_max_WF', firmware='Ascent_VRX_Max_19_2_17')
BOOT = '12345678-1234-1234-1234-123456789abc'


def digest(data):
    return sha256(data).hexdigest()


def fixture_package(monkeypatch, engine):
    archive = BytesIO()
    files = {name: name.encode() for name in life._FILES}
    files['payload/ascent_map_engine'] = engine
    with ZipFile(archive, 'w') as z:
        for name, content in files.items():
            z.writestr(name, content)
    monkeypatch.setattr(life, '_PROVIDER', digest(b'desktop'))
    monkeypatch.setattr(life, '_RECEIVER', digest(archive.getvalue()))
    monkeypatch.setattr(life, '_FILES', {key: digest(value) for key, value in files.items()})
    for key, name in zip(('_ENGINE', '_START', '_HOOK', '_BRIDGE', '_OVERLAY'),
                         ('ascent_map_engine', 'ascent-start.sh', 'S99zascent',
                          'ascent_runtime_bridge', 'libascent_frame_overlay.so')):
        monkeypatch.setattr(life, key, life._FILES['payload/' + name])
    return archive.getvalue()


def test_provider_and_receiver_both_required(monkeypatch):
    engine = b'e' * 87944
    package = fixture_package(monkeypatch, engine)
    assert life.build_mapster_max_transfer(b'desktop', package) == engine
    for desktop, receiver in ((b'old', package), (b'desktop', package + b'x')):
        with pytest.raises(AccessDenied):
            life.run_max_lifecycle(WF, 'unload', desktop, receiver, None, boot_id=BOOT)
    command = life._command(BOOT, 'load')
    assert life.verified_engine_transfer(command, engine)
    assert not life.verified_engine_transfer(command, b'x' + engine[1:])
    assert not life.verified_engine_transfer(command + ' ', engine)
    assert not life.verified_engine_transfer(life._command(BOOT, 'unload'), engine)
    monkeypatch.setitem(life._FILES, 'payload/ascent_runtime_bridge', 'f' * 64)
    with pytest.raises(AccessDenied, match='PAYLOAD_UNVERIFIED'):
        life.build_mapster_max_transfer(b'desktop', package)


@pytest.mark.parametrize('variant', ['HF', 'WF'])
@pytest.mark.parametrize('build', [14, 17])
def test_both_max_variants_reach_inventory(variant, build):
    device = dict(device_name='Ascent_VRX_max_' + variant, firmware=f'Ascent_VRX_Max_19_2_{build}')
    assert life.max_inventory(device, lambda *a: dict(rc=0, stdout='ABSENT\n'), boot_id=BOOT)['load_available']


@pytest.mark.parametrize('device,boot', [
    (dict(WF, firmware='19.2.13'), BOOT),
    (dict(WF, device_name='Ascent_VRX_Max'), BOOT),
    (dict(WF, device_name='Ascent_VRX_Pro'), BOOT),
    (WF, BOOT + ' '), (WF, None),
])
def test_wrong_profile_or_boot_never_reaches_receiver(device, boot):
    with pytest.raises(AccessDenied):
        life.max_inventory(device, None, boot_id=boot)


@pytest.mark.parametrize('final', ['INACTIVE\n', 'ABSENT\n', 'RUNNING 0\nextra\n', ''])
def test_acknowledgement_never_substitutes_for_readback(monkeypatch, final):
    archive = fixture_package(monkeypatch, b'engine')
    replies = iter(['ABSENT\n', 'MAPSTER_LOADED\n', final])
    with pytest.raises(AccessDenied):
        life.run_max_lifecycle(WF, 'load', b'desktop', archive,
                               lambda *a, **kw: dict(rc=0, stdout=next(replies)), boot_id=BOOT)


@pytest.fixture
def bench(tmp_path, monkeypatch):
    if not Path('/proc/uptime').exists() or not shutil.which('cc'):
        pytest.skip('Linux shell and C compiler required for process fixture')
    # A harmless stand-in writes a fresh status and sleeps. Restrict pidof
    # to the fixture PID, even if another host process has the same name.
    root = tmp_path / 'root'
    state = tmp_path / 'state'
    boot = tmp_path / 'boot'
    for path in (root / 'bin', root / 'var', state, boot):
        path.mkdir(parents=True)
    (tmp_path / 'boot_id').write_text(BOOT)
    source = tmp_path / 'idle.c'
    source.write_text(r"""
#include <stdio.h>
#include <unistd.h>
int main(void) {
    FILE *p=fopen("pid","w");
    fprintf(p,"%d\n",getpid()); fclose(p);
    usleep(100000);
    double t; p=fopen("/proc/uptime","r"); fscanf(p,"%lf",&t); fclose(p);
    p=fopen("status","w");
    fprintf(p,"published_ms=%.0f\nmap_file_missing=0\n",t*1000); fclose(p);
    sleep(20); return 0;
}
""")
    subprocess.run(['cc', str(source), '-o', 'idle'], cwd=tmp_path, check=True)
    archive = fixture_package(monkeypatch, (tmp_path / 'idle').read_bytes())
    shared = [root / 'ascent-start.sh', root / 'bin/ascent_runtime_bridge',
              root / 'bin/libascent_frame_overlay.so', boot / 'S99zascent']
    for path in shared:
        path.write_bytes(('payload/' + path.name).encode())
        path.chmod(0o755)
    manifest = root / 'ascent.manifest'
    manifest.write_text(''.join(f'{digest(p.read_bytes())}  {p.relative_to(root)}\n' for p in shared[:-1]))
    (state / 'mapster.unloaded').touch(mode=0o600)
    for path in (root / 'var/show_map', root / 'var/ascent_map_engine.log', root / 'var/dataset',
                 state / 'ascent_overlay_visible', state / 'ascent_picker_geom', boot / 'S99zmapster-ownship'):
        path.write_bytes(b'retain')
    (tmp_path / 'bridge').symlink_to(shared[1])
    pid = tmp_path / 'pid'
    engine = root / 'bin/ascent_map_engine'

    def execute(cmd, timeout, *, source_data=None):
        for key, value in (('/opt/ascent', root), ('/usrdata/ascent/widget_state', state),
                           ('/etc/init.d', boot), ('/tmp/ascent_map_status', tmp_path / 'status'),
                           ('/proc/sys/kernel/random/boot_id', tmp_path / 'boot_id'),
                           ('/proc/$bridge/exe', tmp_path / 'bridge')):
            cmd = cmd.replace(key, str(value))
        prefix = r"""
sync() { :; }
mv() {
    if test -e interrupt && test "$1" = "$lock/after"; then return 2; fi
    command mv "$@"
}
pidof() {
    if test "$1" = ascent_runtime_bridge; then echo 400; return; fi
    test -f pid && test "$(readlink "/proc/$(cat pid)/exe")" = "$engine" || return 1
    cat pid
}
"""
        proc = subprocess.run(['sh', '-c', prefix + cmd], cwd=tmp_path, capture_output=True,
                              input=source_data or b'', timeout=timeout)
        return dict(rc=proc.returncode, stdout=proc.stdout.decode())

    monkeypatch.setattr(life, '_SETTINGS_PROVIDER', digest(b'settings'))
    def act(action, desktop=b'desktop', release_id=None, *, package=archive, receiver=WF):
        return life.run_max_lifecycle(receiver, action, desktop, package, execute, boot_id=BOOT, release_id=release_id)

    try:
        yield act
    finally:
        if pid.exists():
            number = int(pid.read_text())
            if Path(f'/proc/{number}/exe').resolve() == engine:
                os.kill(number, signal.SIGTERM)


def test_load_and_unload_preserve_platform_and_preferences(bench, tmp_path):
    def snapshot():
        return {f: (f.read_bytes(), f.stat().st_mode) for base in ('root', 'state', 'boot')
                for f in (tmp_path / base).rglob('*') if f.is_file()}

    initial = snapshot()
    running = bench('load')
    assert running['runtime_verified'] and running['installed_version'] == '1.2.3'
    assert running['unload_available'] and running['startup_enabled']
    assert not running['load_available'] and running['map_file_missing'] is False
    with pytest.raises(AccessDenied, match='STATE_CHANGED'):
        bench('load')
    result = bench('unload')
    assert not result['files_present'] and result['load_available'] and not result['startup_enabled']
    assert snapshot() == initial


@pytest.mark.parametrize('case', ['bridge', 'manifest', 'engine', 'marker', 'boot', 'lock', 'transfer'])
def test_unverified_install_never_publishes_engine(bench, tmp_path, case, monkeypatch):
    root = tmp_path / 'root'
    engine = root / 'bin/ascent_map_engine'
    if case == 'bridge':
        (root / 'bin/ascent_runtime_bridge').write_bytes(b'unknown')
    elif case == 'manifest':
        (root / 'ascent.manifest').write_bytes(b'')
    elif case == 'engine':
        engine.symlink_to(tmp_path / 'missing')
    elif case == 'marker':
        (tmp_path / 'state/mapster.unloaded').unlink()
    elif case == 'boot':
        (tmp_path / 'boot_id').write_text(BOOT[::-1])
    elif case == 'lock':
        (root / '.mapster-unload-lock').mkdir()
    elif case == 'transfer':
        monkeypatch.setattr(life, 'build_mapster_max_transfer', lambda *a: b'truncated')
    manifest = (root / 'ascent.manifest').read_bytes()
    with pytest.raises(AccessDenied):
        bench('load')
    assert (root / 'ascent.manifest').read_bytes() == manifest
    assert not engine.exists()
    assert (root / '.mapster-unload-lock').exists() == (case == 'lock')


@pytest.mark.parametrize('action', ['load', 'unload'])
def test_interrupted_publication_restores_files_and_startup_marker(bench, tmp_path, action):
    if action == 'unload':
        bench('load')
    root = tmp_path / 'root'
    manifest = root / 'ascent.manifest'
    previous = manifest.read_bytes()
    (tmp_path / 'interrupt').touch()
    with pytest.raises(AccessDenied, match='UNCONFIRMED'):
        bench(action)
    assert manifest.read_bytes() == previous
    assert (root / 'bin/ascent_map_engine').exists() == (action == 'unload')
    assert (tmp_path / 'state/mapster.unloaded').exists() == (action == 'load')
    assert not (root / '.mapster-unload-lock').exists()


def test_transport_allows_only_the_verified_engine_and_exact_load_command(monkeypatch):
    engine = b'e' * 87944
    fixture_package(monkeypatch, engine)
    command = life._command(BOOT, 'load')
    captured = []

    def capture(args, env, *, source, timeout):
        assert isinstance(source, _WidgetUpload)
        assert command.encode() in source.payload[:source.boundary]
        captured.append(source.payload[source.boundary:])
        return 0, b'MAPSTER_LOADED\n\n__AC_WIDGET_RC__0\n'

    channel = ReadinessSsh(channel=None, capture=capture)
    channel._authenticated_args = lambda *a, **kw: nullcontext(([], {}))
    lease = SimpleNamespace(target=None, host_public_key=None, credential=None, check=None)
    for cmd, payload in ((command + ' ', engine), (command, engine[:-1])):
        with pytest.raises(AccessDenied, match='WIDGET_PROGRAM_INPUT_INVALID'):
            channel._run_reviewed_widget_command(lease, cmd, 35, source_data=payload)
    result = channel._run_reviewed_widget_command(lease, command, 35, source_data=engine)
    assert result['rc'] == 0 and result['stdout'] == 'MAPSTER_LOADED\n'
    assert captured == [engine]


def test_update_verifies_files_and_preserves_running_engine(bench, tmp_path):
    assert bench('load')['installed_version'] == '1.2.3'
    pid = (tmp_path / 'pid').read_bytes()
    report = bench('update', b'settings')
    assert report['installed_version'] == '1.2.4' and report['runtime_verified']
    assert (tmp_path / 'pid').read_bytes() == pid
    receipt = tmp_path / 'root/.mapster-release-v1'
    assert receipt.read_text() == life.paired_release().document
    with pytest.raises(AccessDenied, match='STATE_CHANGED'):
        bench('update', b'settings')
    assert bench('unload', b'settings')['state'] == 'absent'
    assert not receipt.exists()
    assert bench('load', b'settings')['installed_version'] == '1.2.4'
    receipt.write_text('bogus')
    with pytest.raises(AccessDenied, match='OWNERSHIP'):
        bench('unload', b'settings')


def test_stale_release_action_rejected_before_receiver_write(bench, tmp_path):
    with pytest.raises(AccessDenied, match='STATE_CHANGED'):
        bench('load', b'settings', 'mapster-max-1.2.3')
    assert not (tmp_path / 'root/bin/ascent_map_engine').exists()
    bench('load', b'settings', 'mapster-max-1.2.4')
    with pytest.raises(AccessDenied, match='STATE_CHANGED'):
        bench('unload', b'settings', 'mapster-max-1.2.3')
    assert (tmp_path / 'root/.mapster-release-v1').is_file()
    assert bench('unload', b'settings', 'mapster-max-1.2.4')['state'] == 'absent'


def test_new_provider_replaces_paired_receipt_without_restarting(bench, tmp_path, monkeypatch):
    monkeypatch.setattr(life, '_EXTRA_PROVIDERS', {'1.2.5': digest(b'next')})
    bench('load', b'settings')
    pid = (tmp_path / 'pid').read_bytes()
    receipt = tmp_path / 'root/.mapster-release-v1'
    original = life._REPLACE
    monkeypatch.setattr(life, '_REPLACE', original.replace('mv "$lock/publish"', 'exit 73\nmv "$lock/publish"'))
    with pytest.raises(AccessDenied, match='UPDATE_UNCONFIRMED'):
        bench('update', b'next', 'mapster-max-1.2.5')
    assert receipt.read_text() == life.paired_release().document
    monkeypatch.setattr(life, '_REPLACE', original)
    assert bench('update', b'next', 'mapster-max-1.2.5')['installed_version'] == '1.2.5'
    assert (tmp_path / 'pid').read_bytes() == pid
    assert receipt.read_text() == life.paired_release('1.2.5').document
    with pytest.raises(AccessDenied, match='STATE_CHANGED'):
        bench('update', b'settings')
    with pytest.raises(AccessDenied, match='STATE_CHANGED'):
        bench('unload', b'settings', 'mapster-max-1.2.4')
    assert bench('rollback', b'settings', 'mapster-max-1.2.4')['installed_version'] == '1.2.4'
    assert receipt.read_text() == life.paired_release().document
    assert (tmp_path / 'pid').read_bytes() == pid
    assert bench('update', b'next', 'mapster-max-1.2.5')['installed_version'] == '1.2.5'
    assert bench('unload', b'next', 'mapster-max-1.2.5')['state'] == 'absent'
    assert bench('load', b'next', 'mapster-max-1.2.5')['installed_version'] == '1.2.5'


def test_changed_receipt_between_probe_and_lock_cannot_be_overwritten(bench, tmp_path, monkeypatch):
    monkeypatch.setattr(life, '_EXTRA_PROVIDERS', {'1.2.5': digest(b'next'), '1.2.6': digest(b'other')})
    bench('load', b'settings')
    receipt = tmp_path / 'root/.mapster-release-v1'
    original = life._command

    def competing_writer(boot, action, **kw):
        if action == 'update':
            receipt.write_text(life.paired_release('1.2.6').document)
        return original(boot, action, **kw)

    monkeypatch.setattr(life, '_command', competing_writer)
    with pytest.raises(AccessDenied, match='UPDATE_UNCONFIRMED'):
        bench('update', b'next', 'mapster-max-1.2.5')
    assert receipt.read_text() == life.paired_release('1.2.6').document


@pytest.mark.parametrize('case', ['clean', 'partial', 'link', 'race', 'damaged', 'startup', 'stale'])
def test_fresh_max_platform_transaction(tmp_path, monkeypatch, case):
    # Run the real publication and cleanup scripts with inert fixture files.
    opt, boot, user = (tmp_path / x for x in ('opt', 'boot', 'user'))
    for path in (opt, boot, user):
        path.mkdir()
    owner = user / 'ascent' / 'widget_state'
    owner.mkdir(parents=True)
    other = owner / 'other'
    other.write_bytes(b'unchanged')
    root = opt / 'ascent'
    hook = boot / 'S99zascent'
    mirror = user / 'ascent/runtime/ascent_runtime_bridge'
    marker = owner / 'mapster.unloaded'
    (tmp_path / 'id').write_text(BOOT)
    blobs = [c * size for c, size in zip((b'a', b'b', b'c', b'd'), (849912, 53680, 12212, 425))]
    for key, data in zip(('_BRIDGE', '_OVERLAY', '_START', '_HOOK'), blobs):
        monkeypatch.setattr(life, key, digest(data))
    payload = b''.join(blobs)
    monkeypatch.setattr(life, '_PLATFORM_HASH', digest(payload))

    def run(command, data=b''):
        for key, value in (('/opt', opt), ('/etc/init.d', boot), ('/usrdata', user),
                           ('/proc/sys/kernel/random/boot_id', tmp_path / 'id')):
            command = command.replace(key, str(value))
        # Model the bridge startup at the process boundary only.
        if case != 'startup':
            start = command.find('"$root/bin/ascent_runtime_bridge" -f')
            if start >= 0:
                command = command[:start] + command[command.index('ln "$lock/hook"', start):]
        return subprocess.run(['sh', '-c', 'pidof() { return 1; }\n' + command],
                              input=data, capture_output=True, timeout=10)

    if case == 'partial':
        root.mkdir()
    if case == 'link':
        hook.symlink_to(tmp_path / 'missing')
    read = life._command(BOOT, 'inventory')
    if case not in ('link', 'partial'):
        assert run(read).stdout == b'FRESH\n'
    else:
        assert run(read).returncode
    if case == 'race':
        hook.write_bytes(b'other')
    command = life._platform_command(BOOT)
    assert life.verified_platform_transfer(command, payload)
    assert not life.verified_platform_transfer(command + ' ', payload)
    assert not life.verified_platform_transfer(command, payload[:-1])
    if case == 'stale':
        (tmp_path / 'id').write_text(BOOT[::-1])
    result = run(command, payload[:-1] if case == 'damaged' else payload)
    assert other.read_bytes() == b'unchanged'
    assert not (opt / '.ascent-mapster-first').exists()
    if case == 'clean':
        assert result.returncode == 0 and result.stdout == b'MAPSTER_PLATFORM_READY\n'
        assert mirror.read_bytes() == blobs[0] and hook.read_bytes() == blobs[3]
        assert marker.read_bytes() == b''
        assert run(command, payload).returncode
        assert not (root / 'bin/ascent_map_engine').exists()
    else:
        assert result.returncode
        assert root.exists() == (case == 'partial')
        assert hook.is_symlink() == (case == 'link')
        assert not mirror.exists() and not marker.exists()
        if case == 'race':
            assert hook.read_bytes() == b'other'
        else:
            assert not hook.exists()


@pytest.mark.parametrize('variant', ['HF', 'WF'])
def test_engine_change_and_rollback(bench, tmp_path, monkeypatch, variant):
    from ascent_core import tracker_bench
    receiver = dict(WF, device_name='Ascent_VRX_max_' + variant)
    engine = tmp_path / 'root/bin/ascent_map_engine'
    bench('load', b'settings', receiver=receiver)
    original = engine.read_bytes()
    source = tmp_path / 'idle.c'
    source.write_text(source.read_text().replace('sleep(20)', 'sleep(30)'))
    subprocess.run(['cc', str(source), '-o', 'replacement'], cwd=tmp_path, check=True)
    updated = (tmp_path / 'replacement').read_bytes()
    assert updated != original
    package = BytesIO()
    members = {k: k.encode() for k in life._FILES}
    members['payload/ascent_map_engine'] = updated
    with ZipFile(package, 'w') as z:
        for name, data in members.items():
            z.writestr(name, data)
    pins = {name: digest(data) for name, data in members.items()}
    version = '1.2.7'
    monkeypatch.setitem(life._EXTRA_PROVIDERS, version, digest(b'changed'))
    monkeypatch.setitem(tracker_bench.PAYLOAD_UPDATES, ('mapster', version), dict(
        widget='mapster', bundle_name='fixture.zip', bundle_sha256=digest(package.getvalue()),
        members=pins, component_version=version,
        files={k[8:]: v for k, v in pins.items() if k.startswith('payload/')}))
    command = life._command(BOOT, 'update', version=version, previous=life.SETTINGS_VERSION)
    assert life.verified_engine_transfer(command, updated)
    assert not life.verified_engine_transfer(command, original)
    assert not life.verified_engine_transfer(command + ' ', updated)

    def upgrade():
        return bench('update', b'changed', package=package.getvalue(), receiver=receiver)

    fault = tmp_path / 'interrupt'
    fault.touch()
    with pytest.raises(AccessDenied):
        upgrade()
    fault.unlink()
    assert engine.read_bytes() == original
    assert (tmp_path / 'root/.mapster-release-v1').read_text() == life.paired_release().document
    import time
    time.sleep(0.4)
    assert upgrade()['installed_version'] == version
    assert engine.read_bytes() == updated
    assert bench('rollback', b'settings', receiver=receiver)['installed_version'] == life.SETTINGS_VERSION
    assert engine.read_bytes() == original
    assert (tmp_path / 'root/var/dataset').read_bytes() == b'retain'
    assert bench('unload', b'settings', receiver=receiver)['state'] == 'absent'
