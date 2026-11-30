"""Approved receiver adapters only submit pinned commands from isolated workers."""
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

import pytest

from ascent_core.reviewed_receiver_program import ReceiverProgram, run_receiver_program
from ascent_core.service_access import AccessDenied


def build_program(command, allowed_command):
    source = f"""
import os
assert 'ASCENT_HOST_SESSION_TOKEN' not in os.environ

def unload(session):
    reply = session.transport.run({command!r}, 12)
    return {{'ok': reply['exit'] == 0 and reply['stdout'] == 'fixture response'}}
"""
    raw = BytesIO()
    with ZipFile(raw, 'w') as bundle:
        bundle.writestr('host/fixture.py', source)
    archive = raw.getvalue()
    program = ReceiverProgram(sha256(archive).hexdigest(), ('host/fixture.py',), 'fixture', 'unload',
                              {sha256(allowed_command.encode()).hexdigest(): 12})
    return archive, program


def test_reviewed_receiver_program_can_exchange_only_the_pinned_command(monkeypatch):
    monkeypatch.setenv('ASCENT_HOST_SESSION_TOKEN', 'fixture-private-token')
    archive, program = build_program('fixture allowlisted command', 'fixture allowlisted command')
    calls = []

    def reply(command, timeout):
        calls.append((command, timeout))
        return {'exit': 0, 'stdout': 'fixture response'}

    assert run_receiver_program(archive, program, reply) == {'ok': True}
    assert calls == [('fixture allowlisted command', 12)]


def test_reviewed_receiver_program_rejects_modified_archive_and_unapproved_step():
    archive, program = build_program('fixture rejected command', 'fixture allowlisted command')

    def unexpected(*_):
        pytest.fail('The host was asked to execute an unapproved command')

    with pytest.raises(AccessDenied, match='ARCHIVE_UNVERIFIED'):
        run_receiver_program(archive + b'changed', program, unexpected)
    with pytest.raises(AccessDenied, match='COMMAND_UNAPPROVED'):
        run_receiver_program(archive, program, unexpected)
    from dataclasses import replace

    with pytest.raises(AccessDenied, match='FILES_MISSING'):
        run_receiver_program(archive, replace(program, files=('host/missing.py',)), unexpected)


def test_import_retains_the_exact_picker_provider_when_the_library_zip_is_removed(tmp_path, monkeypatch):
    from ascent_core import picker_widget_program as picker

    archive, _ = build_program('fixture command', 'fixture command')
    library = tmp_path / 'Widgets'
    library.mkdir()
    store = tmp_path / 'provider-archive'
    name = picker.ARCHIVE_NAME
    monkeypatch.setattr(picker, '_RELEASE_ARCHIVE_DIGEST', sha256(archive).hexdigest())
    (library / name).write_bytes(archive)
    picker.remember_picker_provider(library, store)
    assert picker.picker_provider_root(library, store) == library
    (library / name).unlink()
    assert picker.picker_provider_root(library, store) == store
    assert (store / name).read_bytes() == archive
    (library / name).write_bytes(archive + b'tampered')
    with pytest.raises(AccessDenied, match='ARCHIVE_UNVERIFIED'):
        picker.remember_picker_provider(library, store)
    assert (store / name).read_bytes() == archive


def test_worker_upload_requires_an_explicit_host_callback():
    source = """
from pathlib import Path


def load(session):
    payload = Path('verified-picker-receiver.zip')
    assert payload.read_bytes() == b'fixture payload'
    return session.transport.upload(payload, 'reviewed-fixture')
"""
    raw = BytesIO()
    with ZipFile(raw, 'w') as bundle:
        bundle.writestr('host/fixture.py', source)
    archive = raw.getvalue()
    program = ReceiverProgram(sha256(archive).hexdigest(), ('host/fixture.py',), 'fixture', 'load', {})
    payload = b'fixture payload'
    calls = []

    def upload(name):
        calls.append(name)
        return {'remote_path': '/tmp/reviewed-fixture'}

    def unexpected(*_):
        pytest.fail('Unexpected receiver command')

    with pytest.raises(AccessDenied, match='COMMAND_UNAPPROVED'):
        run_receiver_program(archive, program, unexpected, payload=payload)
    assert run_receiver_program(archive, program, unexpected, payload=payload, upload=upload) == {
        'remote_path': '/tmp/reviewed-fixture'}
    assert calls == ['reviewed-fixture']
