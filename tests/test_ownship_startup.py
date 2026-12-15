"""Startup changes must survive interruption without replaying a write."""
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

import pytest

from ascent_core import ownship_startup as owner

BOOT = 'abcde123-aaaa-bbbb-cccc-111122223333'
REV = sha256(b'config').hexdigest()


@pytest.fixture
def package(monkeypatch):
    buf = BytesIO()
    with ZipFile(buf, 'w') as z:
        for key, name in [('DAEMON', 'ascent_ownship'), ('WATCH', 'ownship-watch.sh'), ('BOOT', 'S99zownship')]:
            z.writestr(name, key)
            monkeypatch.setattr(owner, key, sha256(key.encode()).hexdigest())
    monkeypatch.setattr(owner, 'STATES', (
        (owner.LEGACY_BOOT, None, None, None),
        (owner.LEGACY_BOOT, None, owner.WATCH, None),
        (None, owner.LEGACY_BOOT, owner.WATCH, None),
        (None, owner.LEGACY_BOOT, owner.WATCH, owner.BOOT),
    ))
    monkeypatch.setattr(owner, 'ARCHIVE', sha256(buf.getvalue()).hexdigest())
    return buf.getvalue()


def status(initial):
    values = [owner.DAEMON, owner.LEGACY_WATCH, *owner.STATES[initial], REV, owner.TAP]
    return ''.join((v or '-') + '\n' for v in values)


@pytest.mark.parametrize('after', [1, 2, 3])
@pytest.mark.parametrize('mode,begin,end', [('upgrade', 0, 3), ('rollback', 3, 0)])
def test_interrupted_writes_require_fresh_observation(package, mode, begin, end, after):
    index = begin
    steps = []

    def run(script):
        nonlocal index
        if script == owner.PROBE:
            return status(index), BOOT
        assert 'OWNSHIP_STEP_VERIFIED' in script
        assert REV in script and BOOT in script
        steps.append(script)
        index += 1 if mode == 'upgrade' else -1
        if len(steps) == after:
            raise TimeoutError
        return 'OWNSHIP_STEP_VERIFIED\n', BOOT

    def execute(expected):
        return owner.transition(run, REV, BOOT, package, mode, owner.LABELS[expected])

    with pytest.raises(TimeoutError):
        execute(begin)
    with pytest.raises(ValueError, match='STARTUP_CHANGED'):
        execute(begin)
    assert len(steps) == after
    if index != end:
        assert execute(index) == owner.LABELS[end]
    assert index == end and len(set(steps)) == len(steps) == 3


def test_refuse_foreign_inputs_and_stale_binding(package, tmp_path):
    file = tmp_path / owner.PACKAGE
    file.write_bytes(package)
    assert owner.package(tmp_path) == package
    file.write_bytes(package + b'changed')
    with pytest.raises(ValueError):
        owner.package(tmp_path)
    for digest in [owner.LEGACY_WATCH, owner.LEGACY_BOOT, owner.DAEMON, owner.TAP, REV]:
        with pytest.raises(ValueError):
            owner.inspect(status(0).replace(digest, '0' * 64), REV)
    with pytest.raises(ValueError, match='BOOT_CHANGED'):
        owner.observe(lambda _: (status(0), 'changed'), REV, BOOT)


def test_refuse_preexisting_owner_or_conflicting_hooks(package):
    from dataclasses import replace
    idle, _ = owner.inspect(status(0), REV)
    for active in [replace(idle, supervisor_present=True), replace(idle, daemon_present=True),
                   replace(idle, startup=owner.BOOT)]:
        with pytest.raises(ValueError):
            owner.command(package, active, REV, BOOT, 'upgrade')


@pytest.mark.parametrize('family', ['hf', 'wf'])
@pytest.mark.parametrize('fault', ['none', 'stale', 'existing', 'interruption', 'missing_tap', 'foreign_hook'])
def test_first_install(tmp_path, package, monkeypatch, family, fault):
    import shutil
    import subprocess
    from contextlib import nullcontext
    from types import SimpleNamespace
    from ascent_core import ownship_settings as settings, receiver_profiles as profiles
    from ascent_core.service_access import AccessDenied
    if not all(shutil.which(tool) for tool in ('flock', 'sh', 'sha256sum', 'base64')):
        pytest.skip('POSIX shell fixture')
    name, board = profiles.MAX_HF_NORMAL if family == 'hf' else profiles.MAX_WF_NORMAL
    identity = dict(device_name=name, hardware=board, firmware='Ascent_VRX_Max_19_2_17', serial_number='fixture')
    target = SimpleNamespace(**identity, binding=SimpleNamespace(selection_epoch=4))
    parent = tmp_path / 'usrdata/ascent'
    deps = parent / 'widget-deps-v1'
    deps.mkdir(parents=True)
    hook = tmp_path / 'init/S99zownship'
    hook.parent.mkdir()
    folder = parent / 'ownship'
    home = tmp_path / 'home'
    downloads = home / 'Downloads'
    downloads.mkdir(parents=True)
    monkeypatch.setattr(settings.Path, 'home', lambda: home)
    bundled = tmp_path / 'program' / 'services'
    bundled.mkdir(parents=True)
    monkeypatch.setattr(settings, 'BUNDLED_SERVICES', bundled)
    (bundled / owner.PACKAGE).write_bytes(package)
    assert not any(downloads.iterdir())
    monkeypatch.setattr(settings, 'READ', settings.READ.replace(settings.PROVIDER, owner.DAEMON))
    monkeypatch.setattr(owner, 'TAP', sha256(b'tap').hexdigest())
    if fault != 'missing_tap':
        (deps / 'libascent_uart_mirror_tap.so').write_bytes(b'tap')
    if fault == 'existing':
        folder.mkdir()
        (folder / 'config').write_bytes(b'preserve')
    if fault == 'foreign_hook':
        hook.symlink_to(tmp_path / 'missing')
    deliveries = []

    def run(enrollment, selected, script, timeout):
        assert selected is target
        if 'echo OWNSHIP_INSTALLED' in script:
            deliveries.append(True)
            if fault == 'interruption' and len(deliveries) == 1:
                script = script.replace('trap - EXIT', 'trap - EXIT\nexit 3')
        translated = (script.replace('/usrdata', str(tmp_path / 'usrdata'))
                      .replace('/etc/init.d', str(hook.parent))
                      .replace('/tmp/ascent_ownship_supervisor.lock', str(tmp_path / 'owner'))
                      .replace('cat /proc/sys/kernel/random/boot_id', 'echo ' + BOOT)
                      .replace('pidof ascent_ownship', 'false').replace('sync\n', ':\n'))
        output = subprocess.run(['sh', '-c', translated], capture_output=True, text=True, timeout=timeout)
        return dict(stdout=output.stdout, rc=output.returncode), dict(boot_id=BOOT)

    service = SimpleNamespace(_require=lambda: None, _selector=SimpleNamespace(capture=lambda: target),
        enrolled=lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)), _read_widget_session=run)

    def call(**kw):
        return settings.settings(service, dict(receiver=identity, **kw), lambda: None, config_root=tmp_path)

    # A user copy must not conceal a damaged installed payload.
    if fault == 'none':
        (downloads / owner.PACKAGE).write_bytes(package)
        (bundled / owner.PACKAGE).write_bytes(b'changed')
        assert not call()['install_available']
        (downloads / owner.PACKAGE).unlink()
        (bundled / owner.PACKAGE).write_bytes(package)
    assert not any(downloads.iterdir()) and call()['install_available']
    request = dict(startup='install', boot_id=BOOT, selection_epoch=4, revision=None, expected_startup=None)
    if fault == 'stale':
        request['boot_id'] = 'stale'
    if fault != 'none':
        with pytest.raises(AccessDenied):
            call(**request)
        assert len(deliveries) == (0 if fault == 'stale' else 1)
        assert not hook.exists()
        if fault == 'existing':
            assert (folder / 'config').read_bytes() == b'preserve'
        if fault == 'foreign_hook':
            assert hook.is_symlink()
        if fault != 'interruption':
            return
        request.update(startup='inspect', revision=call()['revision'])
        assert call(**request)['startup'] == 'pending'
        request.update(startup='finish', expected_startup='pending')
    result = call(**request)
    assert result['startup'] == 'standalone' and not result['enabled']
    assert hook.read_bytes() == b'BOOT'
    assert (folder / 'config').read_bytes() == settings._encode('fixture', '', False, 30, 'tx')
    with pytest.raises(AccessDenied):
        call(**request)
    assert len(deliveries) == (2 if fault == 'interruption' else 1)
