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
