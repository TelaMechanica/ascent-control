"""Exact Picker receiver provider approved for Widget Manager removal."""

from hashlib import sha256
import os
from tempfile import NamedTemporaryFile

from .reviewed_receiver_program import ReceiverProgram, run_receiver_program
from .service_access import AccessDenied
from .widget_catalog_io import open_folder
from .widget_sdk import MAX_ARCHIVE_BYTES


ARCHIVE_NAME = 'ascent-picker-bench-ec05d4e.zip'
RELEASE_ID = 'picker-max-1.2.1'
_RELEASE_ARCHIVE_DIGEST = '6da62d79b51fd791f01bc2ac3c38ee86dcb81a5773dff21487a8d76f5576b8c0'
_FILES = ('host/picker_deploy.py', 'host/caddx_picker_runtime.py')
_STATUS_STEPS = {
    '1c72132296b680bd09e337dc3e8465b64f93e66e068945e71c4be55279e45077': 20,
    '00ebdc4ecb6b6c86cd018ce3d246f4962b219f78d69f625e860b0a594d24f813': 5,
}
# The worker can request only the exact fixed steps reviewed for this release.
_PROGRAMS = {
    'status': ReceiverProgram(_RELEASE_ARCHIVE_DIGEST, _FILES, 'picker_deploy',
                              'removal_status', _STATUS_STEPS),
    'unload': ReceiverProgram(_RELEASE_ARCHIVE_DIGEST, _FILES, 'picker_deploy', 'unload', {
        **_STATUS_STEPS,
        '5852e5f672978d8b975287fbcdffc36e2cf62bd18d9a89766d47bd140e09a860': 20,
        'b24046cc09af1c6c352532de122765f3f37c6bdd3b5a511d149c0b7f4ddc8443': 12,
        'ff439a2a3f4e1f490da9af3bed98d8b08f14cf52df9558a8162bd3d702c4c7ee': 20,
        'b4465680eea7906f1572627bb6eb86f91f94835e64b1fcd393181c3353fad048': 35,
        '2fadf6d7073074bf50ef26c7a75771b5e9bbddc8d33f86d94aea55357dade474': 12,
    }),
}


def remember_picker_provider(library, store):
    """Retain an independently verified adapter outside the package catalog."""
    with open_folder(library) as folder:
        archive = folder.read(ARCHIVE_NAME, folder.stat(ARCHIVE_NAME), MAX_ARCHIVE_BYTES)
    if sha256(archive).hexdigest() != _RELEASE_ARCHIVE_DIGEST:
        raise AccessDenied('WIDGET_PROVIDER_ARCHIVE_UNVERIFIED')
    store.mkdir(parents=True, exist_ok=True)
    target = store / ARCHIVE_NAME
    with NamedTemporaryFile(dir=store, prefix='.picker-provider-', delete=False) as temporary:
        try:
            temporary.write(archive)
            temporary.close()
            os.replace(temporary.name, target)
        finally:
            if os.path.exists(temporary.name):
                os.unlink(temporary.name)


def picker_provider_root(library, store):
    if (library / ARCHIVE_NAME).is_file() or not (store / ARCHIVE_NAME).is_file():
        return library
    return store


def run_picker_program(library, action, execute):
    program = _PROGRAMS.get(action)
    if program is None:
        raise AccessDenied('PICKER_ACTION_INVALID')
    try:
        with open_folder(library) as folder:
            archive = folder.read(ARCHIVE_NAME, folder.stat(ARCHIVE_NAME), MAX_ARCHIVE_BYTES)
    except FileNotFoundError:
        raise AccessDenied('PICKER_PROVIDER_REQUIRED') from None
    return run_receiver_program(archive, program, execute)
