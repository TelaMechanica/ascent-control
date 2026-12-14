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
