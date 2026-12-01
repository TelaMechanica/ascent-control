from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

import pytest

from ascent_core.reviewed_receiver_program import ReceiverProgram, run_receiver_program
from ascent_core.service_access import AccessDenied


def test_receiver_program_forwards_only_pinned_command_and_timeout():
    contents = BytesIO()
    with ZipFile(contents, 'w') as archive:
        archive.writestr('host/provider.py', '''
def run(session):
    response = session.transport.run("fixed command", timeout=5)
    return {"ok": response["exit"] == 0}
''')
    archive = contents.getvalue()
    calls = []

    def execute(command, timeout):
        calls.append((command, timeout))
        return {'exit': 0}

    command = sha256(b'fixed command').hexdigest()
    for allowed, expected in (({}, False), ({command: 6}, False), ({command: 5}, True)):
        provider = ReceiverProgram(
            sha256(archive).hexdigest(), ('host/provider.py',), 'provider', 'run', allowed,
        )
        if expected:
            assert run_receiver_program(archive, provider, execute) == {'ok': True}
        else:
            with pytest.raises(AccessDenied, match='WIDGET_PROGRAM_COMMAND_UNAPPROVED'):
                run_receiver_program(archive, provider, execute)
    with pytest.raises(AccessDenied, match='WIDGET_PROVIDER_ARCHIVE_UNVERIFIED'):
        run_receiver_program(archive + b'altered', provider, execute)
    assert calls == [('fixed command', 5)]

def test_max_mapster_uses_new_desktop_provider_with_existing_command_guards(monkeypatch, tmp_path):
    from ascent_core import mapster_status
    from ascent_core.reviewed_receiver_program import read_receiver_provider
    from ascent_core.widget_catalog_io import open_folder

    contents = BytesIO()
    with ZipFile(contents, 'w') as archive:
        archive.writestr('host/mapster_lifecycle.py', """
def status(session):
    result = session.transport.run("fixed inventory", timeout=20)
    return {"ok": result["exit"] == 0}
""")
    name = mapster_status.MAPSTER_MAX_PROVIDERS[0]
    data = contents.getvalue()
    (tmp_path / name).write_bytes(data)
    monkeypatch.setattr(mapster_status, '_MAPSTER_MAX_PRESENTATIONS', {name: sha256(data).hexdigest()})

    with open_folder(tmp_path) as folder:
        provider = read_receiver_provider(folder, mapster_status.MAPSTER_MAX_PROVIDERS)

    calls = []
    def execute(command, timeout):
        calls.append((command, timeout))
        return {'exit': 0}

    # An admitted desktop archive still cannot invoke an unreviewed command.
    with pytest.raises(AccessDenied, match='WIDGET_PROGRAM_COMMAND_UNAPPROVED'):
        mapster_status.run_mapster_max_inventory(provider, execute)
    with pytest.raises(AccessDenied, match='WIDGET_PROVIDER_ARCHIVE_UNVERIFIED'):
        mapster_status.run_mapster_max_inventory(provider + b'altered', execute)
    assert not calls
