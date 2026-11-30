"""Exact Picker receiver provider approved for Widget Manager lifecycle operations."""

from hashlib import sha256
from io import BytesIO
from zipfile import BadZipFile, ZipFile

from .reviewed_receiver_program import (
    ReceiverProgram, provider_archive_root, read_provider_archive,
    remember_provider_archive, run_receiver_program,
)
from .service_access import AccessDenied


ARCHIVE_NAME = 'ascent-picker-bench-b2019b0.zip'
RELEASE_ID = 'picker-max-1.2.1'
_RELEASE_ARCHIVE_DIGEST = 'f9a1e3817ca1274c07c93388fdc2d1d33631445ae3efe3c8e316cb57c44270c2'
_FILES = ('host/picker_deploy.py', 'host/caddx_picker_runtime.py')
_PAYLOAD_ARCHIVE = 'ascent-picker-1.2.1-bundle.zip'
_PAYLOAD_SHA256 = '5731ec078c88fbae460a29070f00e18f585c89728ca7b5100c18b9604097fe7a'
_PAYLOAD_FILES = {
    'ascent_picker_rt': '34f764af63d5a37e5823b6bd32e8a6ed115d5ec60ad83612f7d135fbb2069f66',
    'ascent_picker_overlay': '3ecb3a1ed94d5c510afb879be495f4c8e649fe59a80259521d0197c07d8ad6b1',
    'libascent_uart_mirror_tap.so': '35b27ea25dc1189bedacfcf15b4193103092bec0cb66421b2e0b3c62e9b5b4b7',
    'libascent_frame_overlay.so': 'f9cfa97a38d3a141eff20a7c8d90b5a12140bd2f8dc2d756e14a94f10241fe1b',
    'picker-start.sh': 'fbf70405e99adfd19f5d56aa8a49ddac481de443afc8099b0b9b2636eceb646a',
}
_STATUS_STEPS = {
    '1c72132296b680bd09e337dc3e8465b64f93e66e068945e71c4be55279e45077': 20,
    '00ebdc4ecb6b6c86cd018ce3d246f4962b219f78d69f625e860b0a594d24f813': 5,
}
# The worker can request only the exact fixed steps reviewed for this release.
_PROGRAMS = {
    'status': ReceiverProgram(_RELEASE_ARCHIVE_DIGEST, _FILES, 'picker_deploy',
                              'removal_status', _STATUS_STEPS),
    'load': ReceiverProgram(_RELEASE_ARCHIVE_DIGEST, _FILES, 'picker_deploy', 'managed_load', {
        **_STATUS_STEPS,
        '885bf1a98a31814baee59a89197057fa030020ecfb1b8d4c23fbe80e0614853b': 30,
        '73730ecd96a4b4e9ab95896d321b9731962f55a131ce3687c2e5067ab808ac16': 12,
        'ba1bf72bc4d8d27d6857c5ec607c18aedc23976831f8d44f3c7de49fb2cb2861': 20,
        '6f2d32663d27e7d3d5f06e0ae7193edac13c45972da48e971608e100c8bdcf9b': 30,
        '5242fdfb1248d01f79da0851087d1a917fe97d52565323b0a9ab922f66a96ddc': 30,
        '4e3da196d3c8e896f4574eb172845955986f98fe1babdba172167f6da0bf7521': 30,
        '3bf2f830ad2a703d6ba59ed2a49c6582c961f58139ebdafba6039a43e624b6b3': 30,
        '57859056c3cfbd1a77abc9fd051e5532cefd653c99a087e708e96d105ac9476b': 30,
        '2416ef9b7b3b8a1a485b6f79bfd502c2211a737c1ab60365102bf41f72c55891': 12,
        '66218d189ee2ac9dcb607a2a536fb52d70a7991d19292c51d72c22de54b0e208': 60,
        '9881f1fd33c456e22b42b4e02b87580e452d3c09b98ad443e0ae0d4a4c33858d': 30,
        '67eeb48c5068cafed2a893b920eb6c9dcb5c46cc4da445ed365366846d8dc999': 30,
        '2fadf6d7073074bf50ef26c7a75771b5e9bbddc8d33f86d94aea55357dade474': 12,
    }),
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
    remember_provider_archive(library, store, ARCHIVE_NAME, _RELEASE_ARCHIVE_DIGEST)


def picker_provider_root(library, store):
    return provider_archive_root(library, store, ARCHIVE_NAME)


def picker_payload_available(library):
    try:
        return sha256(read_provider_archive(library, _PAYLOAD_ARCHIVE)).hexdigest() == _PAYLOAD_SHA256
    except OSError:
        return False


def _read_picker_payload(library):
    try:
        archive = read_provider_archive(library, _PAYLOAD_ARCHIVE)
    except FileNotFoundError:
        raise AccessDenied('PICKER_PAYLOAD_REQUIRED') from None
    if sha256(archive).hexdigest() != _PAYLOAD_SHA256:
        raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED')
    try:
        with ZipFile(BytesIO(archive)) as bundle:
            entry = bundle.read('variants/max.zip')
        with ZipFile(BytesIO(entry)) as variant:
            files = {name: variant.read('payload/' + name) for name in _PAYLOAD_FILES}
    except (BadZipFile, KeyError):
        raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED') from None
    if any(sha256(data).hexdigest() != _PAYLOAD_FILES[name] for name, data in files.items()):
        raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED')
    return archive, files


def run_picker_program(library, action, execute, *, payload_library=None, upload=None):
    program = _PROGRAMS.get(action)
    if program is None:
        raise AccessDenied('PICKER_ACTION_INVALID')
    try:
        archive = read_provider_archive(library, ARCHIVE_NAME)
    except FileNotFoundError:
        raise AccessDenied('PICKER_PROVIDER_REQUIRED') from None
    if action != 'load':
        return run_receiver_program(archive, program, execute)
    if payload_library is None or upload is None:
        raise AccessDenied('PICKER_PAYLOAD_REQUIRED')
    payload, files = _read_picker_payload(payload_library)
    approved_uploads = {'picker-' + name: (blob, _PAYLOAD_FILES[name]) for name, blob in files.items()}

    def stage(filename):
        if filename not in approved_uploads:
            raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED')
        return upload(filename, *approved_uploads[filename])

    return run_receiver_program(archive, program, execute, payload=payload, upload=stage)
