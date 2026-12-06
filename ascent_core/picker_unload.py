"""Reviewed MAX Picker payload inventory and uninstall command fingerprints."""

from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from zipfile import BadZipFile, ZipFile

from .service_access import AccessDenied
from .reviewed_receiver_program import ReceiverProgram, read_receiver_provider, receiver_program_for_archive


PICKER_MAX_FILES = {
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

PICKER_MAX_UNLOAD = ReceiverProgram(
    # Picker 94ba4e3. A new desktop package needs a separate command review.
    'a57a57d6cf6ae718ef6722bfcf66cf1fce3cb1367ac6cdc591ded1a654ba4b69',
    ('host/picker_deploy.py', 'host/caddx_picker_runtime.py'),
    'picker_deploy',
    'unload',
    {
        **_STATUS_STEPS,
        '5852e5f672978d8b975287fbcdffc36e2cf62bd18d9a89766d47bd140e09a860': 20,
        'b24046cc09af1c6c352532de122765f3f37c6bdd3b5a511d149c0b7f4ddc8443': 12,
        'ff439a2a3f4e1f490da9af3bed98d8b08f14cf52df9558a8162bd3d702c4c7ee': 20,
        'b4465680eea7906f1572627bb6eb86f91f94835e64b1fcd393181c3353fad048': 35,
        '2fadf6d7073074bf50ef26c7a75771b5e9bbddc8d33f86d94aea55357dade474': 12,
    },
)


PICKER_MAX_LOAD = replace(
    PICKER_MAX_UNLOAD,
    function='managed_load',
    command_timeouts={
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
    },
)
PICKER_MAX_BUNDLE = 'ascent-picker-1.2.1-bundle.zip'
# The presentation revision leaves both reviewed command-provider files unchanged.
_PICKER_MAX_PRESENTATIONS = {
    'ascent-picker-bench-796060b.zip': 'a9612a03aa125914e1df8e2887bea3d96b22e7f2b683d13af8f31bd4f59d6530',
    'ascent-picker-bench-2f9a278.zip': '075f3e5ee752c479580da9fa8354cbbf52008e81e13eab56b9c7caa9efab3587',
    'ascent-picker-bench-6c27e6a.zip': '242ad9a7df369bb91e1db2104a14ba453e81f0554e3b6be3bc965a742e0981ca',
    'ascent-picker-bench-1b8f5d9.zip': '5faf3b67ab411f1b7cde0b3d17d4d32479baf1ce011b578babdb21756ed89b65',
}
PICKER_MAX_PROVIDERS = (*_PICKER_MAX_PRESENTATIONS, 'ascent-picker-bench-94ba4e3.zip')


def picker_max_program(archive, *, loading):
    program = PICKER_MAX_LOAD if loading else PICKER_MAX_UNLOAD
    return receiver_program_for_archive(archive, program, _PICKER_MAX_PRESENTATIONS.values())


def picker_max_load_assets(bundle):
    """Return the exact five upload assets from the reviewed receiver bundle."""
    if sha256(bundle).hexdigest() != '5731ec078c88fbae460a29070f00e18f585c89728ca7b5100c18b9604097fe7a':
        raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED')
    try:
        with ZipFile(BytesIO(bundle)) as outer:
            entry = outer.read('variants/max.zip')
        with ZipFile(BytesIO(entry)) as variant:
            files = {name: variant.read('payload/' + name) for name in PICKER_MAX_FILES}
    except (BadZipFile, KeyError):
        raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED') from None
    if any(sha256(data).hexdigest() != PICKER_MAX_FILES[name] for name, data in files.items()):
        raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED')
    return {'picker-' + name: data for name, data in files.items()}


def picker_max_provider(library):
    """Read a reviewed provider, falling back only when no sidecar exists."""
    from .reviewed_receiver_program import read_receiver_provider
    from .widget_catalog_io import open_folder
    try:
        with open_folder(library) as folder:
            return read_receiver_provider(folder, PICKER_MAX_PROVIDERS)
    except FileNotFoundError:
        from .tracker_bench import reviewed_unified_component
        return reviewed_unified_component(library, 'picker', PICKER_MAX_PROVIDERS)


def picker_max_bundle(library):
    from .widget_catalog_io import open_folder
    from .widget_sdk import MAX_ARCHIVE_BYTES
    try:
        with open_folder(library) as folder:
            return folder.read(PICKER_MAX_BUNDLE, folder.stat(PICKER_MAX_BUNDLE), MAX_ARCHIVE_BYTES)
    except FileNotFoundError:
        from .tracker_bench import reviewed_unified_component
        return reviewed_unified_component(library, 'picker', (PICKER_MAX_BUNDLE,))


def picker_max_load_available(library):
    """Check the reviewed desktop provider and receiver bundle without contacting either."""
    try:
        provider = picker_max_provider(library)
        bundle = picker_max_bundle(library)
        picker_max_program(provider, loading=True)
        return bool(picker_max_load_assets(bundle))
    except (OSError, ValueError, AccessDenied):
        return False

# Classic receiver revision 16 has payload version 1.2.0 inside the 1.2.8
# desktop package. Its lifecycle kit owns three executables and no shared hooks.
CLASSIC_PICKER_KIT = 'ascent-picker-classic-lifecycle.zip'
CLASSIC_PICKER_DIGEST = 'c8a5177967e1eee1bcc40026cc855ef17e239aacfea015bde47100f222195902'
CLASSIC_PICKER_RELEASE = 'picker-classic-1.2.0'
CLASSIC_PICKER_KITS = {
    'ascent-picker-classic-lifecycle-1.2.9.zip': 'c5434a01e1b5b769f06c3f447f0cd6acc03da47329bca0b91e3d3696a72ab547',
    CLASSIC_PICKER_KIT: CLASSIC_PICKER_DIGEST,
}
CLASSIC_STARTUP_WORKER = 'classic-widget-stage-1.2.9.zip'
CLASSIC_STARTUP_WORKER_DIGEST = 'b7b39a3fd157384606c12120c286cc317460150c9ba9964e66068dcf0e750aff'
CLASSIC_STARTUP_KIT = 'classic-widget-startup.zip'
CLASSIC_STARTUP_DIGEST = 'e33b89381a76d9b51512477cc862fa8160bb230c3cc71541bce07dd5cbc8fcd9'


def read_classic_picker_kit(library):
    from .widget_catalog_io import open_folder

    with open_folder(library) as folder:
        for name, digest in CLASSIC_PICKER_KITS.items():
            try:
                entry = folder.stat(name)
            except FileNotFoundError:
                continue
            data = folder.read(name, entry, 256 * 1024)
            if sha256(data).hexdigest() != digest:
                raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED')
            return data
    raise FileNotFoundError(CLASSIC_PICKER_KIT)


def read_classic_picker_startup(library):
    from .widget_catalog_io import open_folder

    with open_folder(library) as folder:
        result = []
        for name, digest in ((CLASSIC_STARTUP_KIT, CLASSIC_STARTUP_DIGEST),
                             (CLASSIC_STARTUP_WORKER, CLASSIC_STARTUP_WORKER_DIGEST)):
            data = folder.read(name, folder.stat(name), 256 * 1024)
            if sha256(data).hexdigest() != digest:
                raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED')
            result.append(data)
        return tuple(result)
