"""Mapster renderer status and reviewed receiver package access."""
from contextlib import contextmanager
from errno import EADDRINUSE
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address
from io import BytesIO
import json
import os
import re
import socket
import struct
from secrets import token_hex
import stat
from tarfile import TarInfo, open as open_tar
from threading import Event, Lock, Thread
from time import monotonic, sleep


from .widget_sdk import verify_release_payload
from .mapster_lifecycle import (
    MAPSTER_MAX_PROVIDERS, MAPSTER_MAX_RECEIVER_ARCHIVE, build_mapster_max_transfer,
)
from .reviewed_receiver_program import ReceiverProgram, run_receiver_program
from .service_access import AccessDenied
from .service_channel import IP_UNICAST_IF, windows_source_socket

_BRIDGE_PORT = 50140
_BRIDGE_REPLY_LIMIT = 8192
_COT_FORWARD_PORT = 4242
_COT_MAX_FORWARD_BYTES = 32768


def mapster_max_provider(library):
    """Use a standalone reviewed view or its verified combined release."""
    from .reviewed_receiver_program import read_receiver_provider
    from .widget_catalog_io import open_folder
    from .mapster_lifecycle import _EXTRA_PROVIDERS
    from .tracker_bench import UNIFIED_WIDGET_SPECS
    extra = sorted(_EXTRA_PROVIDERS, key=lambda v: tuple(map(int, v.split('.'))), reverse=True)
    names = tuple(UNIFIED_WIDGET_SPECS[f'ascent-mapster-{v}.zip'][3] for v in extra) + MAPSTER_MAX_PROVIDERS
    try:
        with open_folder(library) as folder:
            return read_receiver_provider(folder, names)
    except FileNotFoundError:
        from .tracker_bench import reviewed_unified_component
        return reviewed_unified_component(library, 'mapster', names)


def mapster_max_receiver_package(library, version=None):
    """Read a receiver component without writing extracted package files.

    A signed payload update renames the receiver bundle; `version` selects it.
    """
    from .mapster_lifecycle import receiver_release
    from .widget_catalog_io import open_folder
    from .widget_sdk import MAX_ARCHIVE_BYTES
    name = MAPSTER_MAX_RECEIVER_ARCHIVE if version is None else receiver_release(version)[0]
    try:
        with open_folder(library) as folder:
            return folder.read(name, folder.stat(name), MAX_ARCHIVE_BYTES)
    except FileNotFoundError:
        from .tracker_bench import reviewed_unified_component
        return reviewed_unified_component(library, 'mapster', (name,))


def mapster_pair(library, *, rollback_to=None):
    """Require the complete catalog release for the settings-aware provider."""
    from . import tracker_bench, widget_release_catalog
    from .mapster_lifecycle import VERSION, provider_version
    from .widget_catalog_io import open_folder
    if rollback_to is None:
        desktop = mapster_max_provider(library)
    else:
        from .mapster_lifecycle import providers
        from .reviewed_views import MAX_VIEW_BYTES
        if rollback_to not in providers() or rollback_to == VERSION:
            raise AccessDenied('MAPSTER_STATE_CHANGED')
        name = tracker_bench.UNIFIED_WIDGET_SPECS[f'ascent-mapster-{rollback_to}.zip'][3]
        with open_folder(library) as folder:
            desktop = folder.read(name, folder.stat(name), MAX_VIEW_BYTES)
        if provider_version(desktop) != rollback_to:
            raise AccessDenied('MAPSTER_PAIR_MISMATCH')
    version = provider_version(desktop)
    receiver = mapster_max_receiver_package(library, version)
    if version != VERSION:
        package = f'ascent-mapster-{version}.zip'
        with open_folder(library) as folder:
            data = folder.read(package, folder.stat(package), widget_release_catalog.MAX_PACKAGE_BYTES)
        row = widget_release_catalog.verify_package(tracker_bench.manager_catalog(), package, data)
        if (row['provider']['sha256'] != sha256(desktop).hexdigest()
                or row['bundle']['sha256'] != sha256(receiver).hexdigest()):
            raise AccessDenied('MAPSTER_PAIR_MISMATCH')
    return desktop, receiver


def mapster_max_release(library):
    from .mapster_lifecycle import provider_version
    try:
        desktop, receiver = mapster_pair(library)
        build_mapster_max_transfer(desktop, receiver)
        return provider_version(desktop)
    except (OSError, ValueError, AccessDenied):
        return None


def mapster_max_package_available(library):
    return mapster_max_release(library) is not None


def _receiver_transfer(files):
    output = BytesIO()
    with open_tar(fileobj=output, mode='w') as bundle:
        for name, data in files.items():
            entry = TarInfo(name)
            entry.size = len(data)
            entry.mode = 0o600
            bundle.addfile(entry, BytesIO(data))
    return output.getvalue()


CLASSIC_STATUS_ARCHIVE = 'classic-status.zip'

_CLASSIC_STATUS_PROGRAM = ReceiverProgram(
    'fbc385afea51c0d60f6492109f7c2b84f75291499463af42a185e5b864a51662',
    ('host/mapster_classic_inventory.py',), 'mapster_classic_inventory', 'status',
    {'10c66fe649f3b5732f2cc9c108c8fa3a363aec308f0e2a6f43fce5c32f9336c1': 20},
)

_CLASSIC_SHARED_FILES = {
    'native-start.sh': 'b81b9ae3432516a930c87d6aea66508d922861cc1c2530f2b7c454034e49d268',
    'ui-launch.sh': '9ab8d5f8fad620ee87eae2438872b08ca78b42886a8962cd52136192c079adb7',
    'gui_run.native.sh': 'fa6968282c7e80835f079beceed6f5b793ea0bd2754ed5a10bd8408ad02d9eef',
    'uart-launch.sh': '1ac2f1dd52f7be9313896195ee8105c2686ae45ffefe9ff34cb5a01944ec23b7',
    'libascent_native_qt_overlay.so': '98937757b2017602be22f140f3df3b6baf54ec37812436505d7ed4ea4f483373',
    'libascent_native_uart_tap.so': '00b050f4e5d3b71423ddc8cb2cb3ef4cd76ce1c039d5eccfed6e7fa6e3ec9381',
}

_CLASSIC_COMPONENTS = {
    'ascent_map_engine': '914fec10502d3eeb99cee9b99f5b7fd31535ef59b07038d15cbb471316881ebe',
    'ascent_runtime_bridge': '894f2c9a55eb0d56f37363778bd8ca488628a8a5f71cda84a5deda649c9eb47c',
}

CLASSIC_STOCK_FILES = {
    'ascent_map_engine': '914fec10502d3eeb99cee9b99f5b7fd31535ef59b07038d15cbb471316881ebe',
    'ascent_runtime_bridge': '894f2c9a55eb0d56f37363778bd8ca488628a8a5f71cda84a5deda649c9eb47c',
    'gui_run.native.sh': 'fa6968282c7e80835f079beceed6f5b793ea0bd2754ed5a10bd8408ad02d9eef',
    'libascent_native_qt_overlay.so': '98937757b2017602be22f140f3df3b6baf54ec37812436505d7ed4ea4f483373',
    'libascent_native_uart_tap.so': '00b050f4e5d3b71423ddc8cb2cb3ef4cd76ce1c039d5eccfed6e7fa6e3ec9381',
    'manifest.json': '8608ebf7d13ac49e58a33700e256104b9a4a6d6fb99a71da986d1a03d5e675b2',
    'native-start.sh': '08c9ee3306af76acedd9529779b0176f6d91e29f30b0cbe16d8f026e3d446473',
    'payload.sha256': 'f62a78c2a5b32cc18910a0e78bf4653bfb0108c569fbba90f311a506ac23b508',
    'uart-launch.sh': '1ac2f1dd52f7be9313896195ee8105c2686ae45ffefe9ff34cb5a01944ec23b7',
    'ui-launch.sh': '9ab8d5f8fad620ee87eae2438872b08ca78b42886a8962cd52136192c079adb7',
}

CLASSIC_UNLOAD_ARCHIVE = 'classic-unload.zip'

_CLASSIC_UNLOAD_PROGRAM = ReceiverProgram(
    '7c216b9dd30af4f6171413c7ea5d9d61e2771843adcf816b40311626dffde338',
    ('host/mapster_classic_inventory.py', 'host/mapster_classic_unload.py'),
    'mapster_classic_unload', 'unload',
    {'c7889635142b07db8705db663c035a165776731f2db1e5372ad97d4c0195af92': 35},
)

CLASSIC_LOAD_ARCHIVE = 'classic-load.zip'

_CLASSIC_LOAD_PROGRAM = ReceiverProgram(
    'fad8354b29713895658e97c1164f8c90f9f316c2af3d5801bbbd4520d95a5a6e',
    (*_CLASSIC_UNLOAD_PROGRAM.files, 'host/mapster_classic_load.py'),
    'mapster_classic_load', 'load',
    {'7f79123e289286af9ce477eceb343814be0710cdb2c4730f3a840495e1412974': 35},
)

CLASSIC_RESTORE_ARCHIVE = 'classic-restore.zip'

CLASSIC_RESTORE_TRANSFER_DIGEST = '275d316c9c761e384266e9258d7f2648e2f00f913487daa5cb2abefa44bcb2bf'

_CLASSIC_RESTORE_DIGEST = '8693d1bcdd573526c8e12d327e9bb8fe129bfb3d3dfb1f108c17260c4e4a2e62'

_CLASSIC_RESTORE_FILES = {
    'ascent_map_engine': _CLASSIC_COMPONENTS['ascent_map_engine'],
    'manifest.json': '8b80d27be572bbb425e6f822d31ee76e24c7c46ba560ee4f7adb2fae337e1545',
    'payload.sha256': '4dde77b14f9da7b6c84ed61dd70bd63f38546964b7664bb9e176bf617fcd0c82',
}


def build_mapster_classic_restore(archive):
    files = verify_release_payload(archive, archive_digest=_CLASSIC_RESTORE_DIGEST,
                                   file_digests=_CLASSIC_RESTORE_FILES)
    transfer = _receiver_transfer(files)
    if sha256(transfer).hexdigest() != CLASSIC_RESTORE_TRANSFER_DIGEST:
        raise AccessDenied('MAPSTER_CLASSIC_RESTORE_UNVERIFIED')
    return transfer


def mapster_classic_packages_available(library, *, unloading=False):
    from .widget_catalog_io import open_folder
    from .widget_sdk import MAX_ARCHIVE_BYTES

    expected = {CLASSIC_LOAD_ARCHIVE: _CLASSIC_LOAD_PROGRAM.archive_digest,
                CLASSIC_RESTORE_ARCHIVE: _CLASSIC_RESTORE_DIGEST}
    if unloading:
        expected[CLASSIC_UNLOAD_ARCHIVE] = _CLASSIC_UNLOAD_PROGRAM.archive_digest
    try:
        with open_folder(library) as folder:
            return all(sha256(folder.read(name, folder.stat(name), MAX_ARCHIVE_BYTES)).hexdigest() == digest
                       for name, digest in expected.items())
    except OSError:
        return False


def run_mapster_classic_industrial_unload(status, unload, load, restore, execute):
    """Keep the independent Mapster engine recoverable before removal."""
    if (sha256(unload).hexdigest() != _CLASSIC_UNLOAD_PROGRAM.archive_digest
            or sha256(load).hexdigest() != _CLASSIC_LOAD_PROGRAM.archive_digest):
        raise AccessDenied('WIDGET_PROVIDER_ARCHIVE_UNVERIFIED')
    build_mapster_classic_restore(restore)
    before = run_mapster_classic_inventory(status, execute)
    if before.get('ok') is not True or before.get('state') != 'loaded':
        raise AccessDenied('MAPSTER_CLASSIC_OWNERSHIP_UNVERIFIED')
    result = run_receiver_program(unload, _CLASSIC_UNLOAD_PROGRAM, execute)
    if result.get('ok') is not True or result.get('effects') != 'REMOVED':
        raise AccessDenied('MAPSTER_CLASSIC_REMOVAL_UNCONFIRMED')
    after = run_mapster_classic_inventory(status, execute)
    if after.get('ok') is not True or after.get('state') != 'unloaded':
        raise AccessDenied('MAPSTER_CLASSIC_REMOVAL_UNCONFIRMED')
    return after


def run_mapster_classic_industrial_reload(status, load, restore, execute, stage):
    transfer = build_mapster_classic_restore(restore)
    before = run_mapster_classic_inventory(status, execute)
    if before.get('ok') is not True or before.get('state') != 'unloaded':
        raise AccessDenied('MAPSTER_CLASSIC_OWNERSHIP_UNVERIFIED')

    def restore_files(command, timeout):
        return stage(transfer, command, timeout)

    result = run_receiver_program(load, _CLASSIC_LOAD_PROGRAM, restore_files)
    if result.get('ok') is not True:
        raise AccessDenied('MAPSTER_CLASSIC_RESTORE_UNCONFIRMED')
    for attempt in range(5):
        if attempt:
            sleep(1)
        after = run_mapster_classic_inventory(status, execute)
        if after.get('ok') is True and after.get('state') == 'loaded':
            return after
    raise AccessDenied('MAPSTER_CLASSIC_RESTORE_UNCONFIRMED')


def classify_classic_inventory(report):
    if report.get('ok') is not True:
        return report
    files = report.get('files')
    marker = report.get('unload_marker')
    running = report.get('engine_running')
    if (not isinstance(files, dict) or set(files) != set(_CLASSIC_SHARED_FILES) | set(_CLASSIC_COMPONENTS)
            or type(marker) is not bool or type(running) is not bool
            or any(files[name] != digest for name, digest in _CLASSIC_SHARED_FILES.items()
                   if name != 'native-start.sh')
            or any(files[name] not in (None, digest) for name, digest in _CLASSIC_COMPONENTS.items())):
        return {**report, 'ok': False, 'error': 'MAPSTER_CLASSIC_OWNERSHIP_UNVERIFIED'}
    supervisor = files['native-start.sh']
    complete = all(files[name] == digest for name, digest in _CLASSIC_COMPONENTS.items())
    if supervisor == CLASSIC_STOCK_FILES['native-start.sh']:
        if marker and not running and files['ascent_map_engine'] is None:
            return {**report, 'state': 'stock_unloaded', 'files_present': False, 'runtime_active': False}
        if complete and not marker:
            if running:
                return {**report, 'state': 'stock_loaded', 'installed_version': '1.2.5',
                        'files_present': True, 'runtime_active': True}
            return {**report, 'state': 'stock_staged', 'runtime_active': False}
        return {**report, 'ok': False, 'error': 'MAPSTER_CLASSIC_STATE_UNVERIFIED'}
    if supervisor == 'd8be723e98867b1bfbdde09817ca44de7b2fa577add6070634d5059cc3a2fde8':
        if complete and not marker:
            # The Industrial supervisor predates unload markers. Recognize the
            # exact running pair without granting ownership to this adapter.
            return {**report, 'state': 'legacy_running' if running else 'legacy_stopped',
                    'runtime_active': running}
        return {**report, 'ok': False, 'error': 'MAPSTER_CLASSIC_LEGACY_RUNTIME_ACTIVE_OR_UNVERIFIED'}
    if supervisor != _CLASSIC_SHARED_FILES['native-start.sh']:
        return {**report, 'ok': False, 'error': 'MAPSTER_CLASSIC_OWNERSHIP_UNVERIFIED'}
    if complete and not marker and not running:
        return {**report, 'state': 'migrated_stopped', 'runtime_active': False}
    present = files['ascent_map_engine'] is not None
    if not marker and present and running and files['ascent_runtime_bridge'] is not None:
        return {**report, 'state': 'loaded', 'installed_version': '1.2.5',
                'files_present': True, 'runtime_active': True}
    if not present and not running:
        return {**report, 'state': 'unloaded' if marker else 'absent',
                'installed_version': None, 'files_present': False, 'runtime_active': False}
    return {**report, 'ok': False, 'error': 'MAPSTER_CLASSIC_STATE_UNVERIFIED'}


CLASSIC_STOCK_INSTALL_ARCHIVE = 'classic-stock-install.zip'
_CLASSIC_STOCK_INSTALL_PROGRAM = ReceiverProgram(
    '4a4a15c0d6bb01cbad47d9b7740d9616bd5540917ae8edd9842b0e8a5f6127e6',
    (*_CLASSIC_STATUS_PROGRAM.files, 'host/mapster_classic_stock_install.py'),
    'mapster_classic_stock_install', 'install',
    {'4aa1705d733bd1777c44b268faebf1aef08e7c75cc69fac3a3ca975974b5940d': 45},
)
CLASSIC_STOCK_ACTIVATE_ARCHIVE = 'classic-stock-activate.zip'
_CLASSIC_STOCK_ACTIVATE_PROGRAM = ReceiverProgram(
    '6baea94a2cd9a04b3f4b7ae878b497685c62c8348b37170c35aa19172a433209',
    (*_CLASSIC_UNLOAD_PROGRAM.files, 'host/mapster_classic_migrate.py', 'host/mapster_classic_activate.py',
     'host/mapster_classic_stock_install.py', 'host/mapster_classic_stock_activate.py'),
    'mapster_classic_stock_activate', 'activate_stock',
    {'6fca2d69850f89e5c9b52af2b5c0d0a8dc1d11062f3cb79dc03e261e424bc967': 45},
)
CLASSIC_STOCK_BOOT_ARCHIVE = 'classic-stock-boot.zip'
_CLASSIC_STOCK_BOOT_PROGRAM = ReceiverProgram(
    '78e39c444c965f298cd853de66f54b188969ae07c483de42da78f6ab8216d71e',
    (*_CLASSIC_STOCK_INSTALL_PROGRAM.files, 'host/mapster_classic_boot.py'),
    'mapster_classic_boot', 'attach_boot',
    {'2cad00a0b07ab09bb9e79b0bf66ef90d5b827fbd4f3fd1d4eec2e7cd84c54760': 45},
)
CLASSIC_OBSERVER_BOOT_ARCHIVE = 'classic-observer-boot.zip'
_CLASSIC_OBSERVER_BOOT_PROGRAM = ReceiverProgram(
    '5fbeb90fa72e28172ed143ff7b17c1c5239db846f9b2502cbfe349a9050e3236',
    (*_CLASSIC_STOCK_INSTALL_PROGRAM.files, 'host/mapster_classic_observer_boot.py'),
    'mapster_classic_observer_boot', 'attach_observer',
    {'9bcab528dab55f884e7c374d21dd6758ae47c7e6d158447939fdd6e11fda7e4e': 45},
)
CLASSIC_STOCK_LIFECYCLE_ARCHIVE = 'classic-stock-lifecycle.zip'
_CLASSIC_STOCK_UNLOAD_PROGRAM = ReceiverProgram(
    '7c37475c6002d394d33334201d7de37d5676a8ef1350adf51424d0aab6173962',
    (*_CLASSIC_LOAD_PROGRAM.files, 'host/mapster_classic_stock_install.py', 'host/mapster_classic_stock_lifecycle.py'),
    'mapster_classic_stock_lifecycle', 'unload_stock',
    {'41376297c469ccfa88eb97c235d00ea5776c5962d9029e896c9d485467be22fb': 35},
)
_CLASSIC_STOCK_RELOAD_PROGRAM = ReceiverProgram(
    _CLASSIC_STOCK_UNLOAD_PROGRAM.archive_digest, _CLASSIC_STOCK_UNLOAD_PROGRAM.files,
    'mapster_classic_stock_lifecycle', 'reload_stock',
    {'d14a8046f0517c1006c16f83e5e848a130668181d7af7ff4c780ee84811aacdc': 35},
)
CLASSIC_STOCK_DETACH_ARCHIVE = 'classic-stock-detach.zip'
_CLASSIC_STOCK_DETACH_PROGRAM = ReceiverProgram(
    'cac8a26b26e2e82c5d06268118a6c690fb5de026482e31f4182f796af391648a',
    (*_CLASSIC_STOCK_UNLOAD_PROGRAM.files, 'host/mapster_classic_boot.py',
     'host/mapster_classic_observer_boot.py', 'host/mapster_classic_stock_detach.py'),
    'mapster_classic_stock_detach', 'detach_stock',
    {'4dfe8acaa5cd7ba58b702441c94721b7a9145de30cdfdd1626512f1a6e0236a3': 45},
)

CLASSIC_STOCK_PAYLOAD = 'classic-mapster-stock.zip'
_CLASSIC_STOCK_PAYLOAD_DIGEST = '657dffe9809c7f65b92a4a4f053cbf142627a6641c286bb86cefb4352b04399c'
_CLASSIC_STOCK_TRANSFER_DIGEST = 'ff0e0a21bb5388860d3f56da3a2354a7f98bbaeecbf7d32129734354fb4e67d9'
_CLASSIC_STOCK_RELOAD_TRANSFER_DIGEST = '46499d8034ed7a459a7c4d796c200c7d3016e793430b5be7db56c6776b1a2c87'


def shared_engine_transfer(archives):
    files = verify_release_payload(archives[CLASSIC_STOCK_PAYLOAD], archive_digest=_CLASSIC_STOCK_PAYLOAD_DIGEST,
                                   file_digests=CLASSIC_STOCK_FILES)
    return _receiver_transfer({name: files[name] for name in _CLASSIC_COMPONENTS})


def build_mapster_classic_stock_transfer(archive, *, reload=False):
    files = verify_release_payload(archive, archive_digest=_CLASSIC_STOCK_PAYLOAD_DIGEST,
                                   file_digests=CLASSIC_STOCK_FILES)
    if reload:
        files = {name: files[name] for name in _CLASSIC_RESTORE_FILES}
    transfer = _receiver_transfer(files)
    expected = _CLASSIC_STOCK_RELOAD_TRANSFER_DIGEST if reload else _CLASSIC_STOCK_TRANSFER_DIGEST
    if sha256(transfer).hexdigest() != expected:
        raise AccessDenied('MAPSTER_CLASSIC_STOCK_TRANSFER_UNVERIFIED')
    return transfer


def classic_boot_guard(boot_id):
    """Pin each request to the boot observed by Widget Manager."""
    from .mapster_lifecycle import _BOOT
    if not isinstance(boot_id, str) or not _BOOT.fullmatch(boot_id):
        raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
    return f'test "$(cat /proc/sys/kernel/random/boot_id)" = {boot_id} || exit 87\n'


CLASSIC_STOCK_ABSENCE_COMMAND = """set -eu
parent=/usrdata/ascent
root="$parent/native-widgets-v1"
test -d /usrdata
test "$(readlink -f /usrdata)" = /usrdata
if [ -e "$parent" ] || [ -L "$parent" ]; then
    test -d "$parent"
    test ! -L "$parent"
    test "$(readlink -f "$parent")" = "$parent"
fi
test ! -e "$root"
test ! -L "$root"
echo MAPSTER_CLASSIC_RUNTIME_ABSENT
"""


def run_mapster_classic_inventory(archive, execute):
    """Identify which reviewed Classic runtime layout is present."""
    return classify_classic_inventory(run_receiver_program(archive, _CLASSIC_STATUS_PROGRAM, execute))


_CLASSIC_STOCK_WORKERS = {
    CLASSIC_STOCK_INSTALL_ARCHIVE: _CLASSIC_STOCK_INSTALL_PROGRAM,
    CLASSIC_STOCK_ACTIVATE_ARCHIVE: _CLASSIC_STOCK_ACTIVATE_PROGRAM,
    CLASSIC_STOCK_BOOT_ARCHIVE: _CLASSIC_STOCK_BOOT_PROGRAM,
    CLASSIC_OBSERVER_BOOT_ARCHIVE: _CLASSIC_OBSERVER_BOOT_PROGRAM,
    CLASSIC_STOCK_LIFECYCLE_ARCHIVE: _CLASSIC_STOCK_UNLOAD_PROGRAM,
    CLASSIC_STOCK_DETACH_ARCHIVE: _CLASSIC_STOCK_DETACH_PROGRAM,
}


INDUSTRIAL_PACKAGE = 'ascent-mapster-1.2.10.zip'
_MIGRATE_PROGRAM = ReceiverProgram(
    '99e4fbc9de922469d21c77e4def467efb234e09d05c3320e54e53951d948a542',
    (*_CLASSIC_UNLOAD_PROGRAM.files, 'host/mapster_classic_migrate.py'),
    'mapster_classic_migrate', 'migrate',
    {'2be9d4aba9625be911cd0ca085bc4f64678e333c2f12340d8ff29be879bd16a2': 35},
)
_ACTIVATE_PROGRAM = ReceiverProgram(
    'eb4197ed53cc326e9feaf35dbfd4a8c961f57bb350e6c259af7e4508926af179',
    (*_MIGRATE_PROGRAM.files, 'host/mapster_classic_activate.py'),
    'mapster_classic_activate', 'activate',
    {'63328d03d3b0d2866d46d3e0a82e5d0649b2adc547b28993ce5853065c0e7e23': 45},
)
INDUSTRIAL_ARCHIVES = {
    'classic-migrate.zip': _MIGRATE_PROGRAM.archive_digest,
    'classic-activate.zip': _ACTIVATE_PROGRAM.archive_digest,
    'classic-migration.zip': '6bf87b82b801b26b71e5daa3b1226162505cddd16444f3255286205f4e2f6739',
}
_MIGRATION_FILES = {name: _CLASSIC_SHARED_FILES[name] if name == 'native-start.sh' else _CLASSIC_RESTORE_FILES[name]
                    for name in ('native-start.sh', 'manifest.json', 'payload.sha256')}
_MIGRATION_TRANSFER = '1b5779f1058d6653f147b1bb06e96a76c89d0aea62bc423cd1e57ada78979351'
CLASSIC_PACKAGE = 'ascent-mapster-1.2.5.zip'
CLASSIC_ARCHIVES = {
    CLASSIC_STATUS_ARCHIVE: _CLASSIC_STATUS_PROGRAM.archive_digest,
    CLASSIC_LOAD_ARCHIVE: _CLASSIC_LOAD_PROGRAM.archive_digest,
    CLASSIC_UNLOAD_ARCHIVE: _CLASSIC_UNLOAD_PROGRAM.archive_digest,
    CLASSIC_RESTORE_ARCHIVE: _CLASSIC_RESTORE_DIGEST,
    CLASSIC_STOCK_PAYLOAD: _CLASSIC_STOCK_PAYLOAD_DIGEST,
    **{name: program.archive_digest for name, program in _CLASSIC_STOCK_WORKERS.items()},
}
SHARED_RELEASE = 'mapster-classic-shared-1.2.10'
INDUSTRIAL_START = 'mapster-classic-industrial-1.2.6'
INDUSTRIAL_RELEASE = 'mapster-classic-1.2.6'
INDUSTRIAL_ROOT = '/usrdata/ascent/native-widgets-v1'


def industrial_pair():
    from .reviewed_views import INDUSTRIAL_MAPSTER
    from .widget_release import PairedRelease
    return PairedRelease('mapster', 'classic', '1.2.6', '1.2.5', INDUSTRIAL_MAPSTER.digest,
                         INDUSTRIAL_ARCHIVES['classic-migration.zip'],
                         {**_CLASSIC_SHARED_FILES, **_CLASSIC_COMPONENTS})


def industrial_paired(execute, *, loaded):
    pair = industrial_pair()
    reply = execute(pair.probe(), 10)
    if reply.get('rc') == 0 and reply.get('stdout') == 'release absent\n':
        return False
    if reply.get('rc') != 0 or reply.get('stdout') != f'release {pair.digest}\n':
        raise AccessDenied('MAPSTER_PAIR_MISMATCH')
    if loaded:
        reply = execute(pair.verify(INDUSTRIAL_ROOT), 20)
        if reply.get('rc') != 0 or reply.get('stdout') != 'RELEASE_VERIFIED\n':
            raise AccessDenied('MAPSTER_PAIR_MISMATCH')
    return True



CLASSIC_RELEASES = {'mapster-classic-1.2.5': False, 'mapster-classic-stock-1.2.5': True,
                    INDUSTRIAL_START: False, INDUSTRIAL_RELEASE: False, SHARED_RELEASE: True}


# This is a property of the historical supervisor's start command, not a
# firmware allowlist for Service Mode or for other receiver adapters.
INDUSTRIAL_READY = """set -eu
root=/usrdata/ascent/native-widgets-v1
test "$(readlink -f "$root")" = "$root"
for path in "$root/.enabled" /tmp/ascent-native-supervisor /tmp/ascent_native_widgets.enable \\
    /tmp/ascent-native-supervisor.mapster-migration /usrdata/ascent/widget_state/mapster.unloaded; do
    test ! -e "$path" && test ! -L "$path" || exit 1
done
gate="$root/.mapster-classic-unload"
if [ -e "$gate" ] || [ -L "$gate" ]; then
    test -L "$gate"
    test "$(readlink "$gate")" = .mapster-transition-v1
fi
for entry in /proc/[0-9]*/exe; do
    target=$(readlink "$entry" 2>/dev/null) || continue
    case "$target" in "$root"/*) exit 1 ;; esac
done
gui=$(sha256sum /tmp/fpvdata/bin/GlassesUI)
test "${gui%% *}" = 4da6a97374139187246fd7b0869720ccafb5c8cf531951d72a5c1c03b5022b06
echo MAPSTER_INDUSTRIAL_STOPPED
"""


def industrial_ready(execute):
    reply = execute(INDUSTRIAL_READY, 10)
    return reply.get('rc') == 0 and reply.get('stdout') == 'MAPSTER_INDUSTRIAL_STOPPED\n'


# The pre-split installation has one owner for both applications. Prove
# ownership and an idle lifecycle-aware Picker immediately before pausing it.
_INDUSTRIAL_ACTIVE = r"""set -eu
root=/usrdata/ascent/native-widgets-v1
owner=/tmp/ascent-native-supervisor
cd "$root"
test "$(pwd -P)" = "$root"
for f in manifest.json payload.sha256 .enabled "$owner/pid" /tmp/ascent_native_widgets.enable; do
    test -f "$f" && test ! -L "$f" || exit 1
done
for f in "$root/.mapster-classic-unload" /tmp/ascent-native-supervisor.mapster-migration \
    /usrdata/ascent/widgets/picker/.config-lock /usrdata/ascent/widget_state/mapster.unloaded; do
    test ! -e "$f" && test ! -L "$f" || exit 1
done
test "$(readlink -f "$owner")" = "$owner"
pid=$(cat "$owner/pid")
case "$pid" in ''|*[!0-9]*) exit 1;; esac
test "$(tr '\000' ' ' < "/proc/$pid/cmdline")" = "/bin/sh $root/native-start.sh supervise "
test "$(sha256sum payload.sha256 | cut -d' ' -f1)" = 3d5929425c601b5ea8096051a985effcaf991a43ff282b539f9d88574f67b232
test "$(sha256sum manifest.json | cut -d' ' -f1)" = 1ebf316e1b2c75683ed8cbf74a25cc0d929f58966fde4922c68ae088e6aab1b2
test "$(sha256sum /tmp/fpvdata/bin/GlassesUI | cut -d' ' -f1)" = 4da6a97374139187246fd7b0869720ccafb5c8cf531951d72a5c1c03b5022b06
while read -r digest name; do test -f "$name" && test ! -L "$name" || exit 1; done < payload.sha256
sha256sum -c payload.sha256 >/dev/null 2>&1
space=$(df -k /usrdata | awk 'END {print $4}')
test "$space" -ge 512
picker_check() {
    answer=$(printf '%s\n' "$1" | ./ascent_picker_ipc_client) || return 1
    printf '%s\n' "$answer" | awk -v result="$2" -v loaded="$3" '
        NR != 1 || $1 != "STATUS" {bad=1}
        {for (i=2;i<=NF;i++) {
            if(split($i,p,"=")!=2 || seen[p[1]]++) bad=1
            fields[p[1]]=p[2]
        }}
        END {exit !(NR==1 && !bad && fields["result"]==result &&
            fields["busy"]=="0" && fields["faulted"]=="0" &&
            fields["lifecycle"]=="1" && fields["loaded"]==loaded)}'
}
picker_check STATUS status 1
"""
_INDUSTRIAL_STOP = _INDUSTRIAL_ACTIVE + """
picker_check QUIESCE quiesced 0
/bin/sh "$root/native-start.sh" stop
test ! -e "$owner"
test ! -e "$root/.enabled"
test ! -e /tmp/ascent_native_widgets.enable
echo INDUSTRIAL_PAIR_STOPPED
"""


def industrial_upgrade_ready(execute):
    from .mapster_shared import _UPGRADE_LAYOUT
    reply = execute(_INDUSTRIAL_ACTIVE + _UPGRADE_LAYOUT + 'echo INDUSTRIAL_PAIR_IDLE\n', 15)
    return reply.get('rc') == 0 and reply.get('stdout') == 'INDUSTRIAL_PAIR_IDLE\n'


def run_industrial_start(archives, execute, stage):
    """LOAD only resumes an already stopped installation."""
    for name, expected in INDUSTRIAL_ARCHIVES.items():
        if sha256(archives.get(name, b'')).hexdigest() != expected:
            raise AccessDenied('MAPSTER_REVIEWED_PACKAGE_REQUIRED')
    files = verify_release_payload(archives['classic-migration.zip'],
                                   archive_digest=INDUSTRIAL_ARCHIVES['classic-migration.zip'],
                                   file_digests=_MIGRATION_FILES)
    transfer = _receiver_transfer({name: files[name] for name in _MIGRATION_FILES})
    if sha256(transfer).hexdigest() != _MIGRATION_TRANSFER:
        raise AccessDenied('MAPSTER_CLASSIC_TRANSFER_UNVERIFIED')

    def observe(*states):
        report = run_mapster_classic_inventory(archives[CLASSIC_STATUS_ARCHIVE], execute)
        if report.get('ok') is not True or report.get('state') not in states:
            raise AccessDenied('MAPSTER_CLASSIC_OWNERSHIP_UNVERIFIED')
        return report

    observe('legacy_stopped', 'migrated_stopped')
    industrial_paired(execute, loaded=False)
    if not industrial_ready(execute):
        raise AccessDenied('MAPSTER_CLASSIC_OWNERSHIP_UNVERIFIED')
    # Replay also verifies an already switched tree and clears only an owned
    # transition. A lost reply always ends this request before activation.
    result = run_receiver_program(archives['classic-migrate.zip'], _MIGRATE_PROGRAM,
                                  lambda command, timeout: stage(transfer, command, timeout))
    if result != {'ok': True, 'effects': 'MIGRATED'}:
        raise AccessDenied('MAPSTER_CLASSIC_MIGRATION_UNCONFIRMED')
    observe('migrated_stopped')
    if not industrial_ready(execute):
        raise AccessDenied('MAPSTER_CLASSIC_OWNERSHIP_UNVERIFIED')
    if not industrial_paired(execute, loaded=True):
        reply = execute(industrial_pair().commit(INDUSTRIAL_ROOT, create_only=True), 20)
        if reply.get('rc') != 0 or reply.get('stdout') != 'RELEASE_COMMITTED\n':
            raise AccessDenied('MAPSTER_CLASSIC_MIGRATION_UNCONFIRMED')
        if not industrial_paired(execute, loaded=True):
            raise AccessDenied('MAPSTER_PAIR_MISMATCH')
    result = run_receiver_program(archives['classic-activate.zip'], _ACTIVATE_PROGRAM, execute)
    if result != {'ok': True, 'effects': 'ACTIVATED'}:
        raise AccessDenied('MAPSTER_CLASSIC_ACTIVATION_UNCONFIRMED')
    return {**observe('loaded'), 'installed_version': '1.2.6'}


def classic_manager_status(service, reviewed_target, boot_id, library):
    inventory = service.mapster_classic_inventory(
        reviewed_target=reviewed_target, boot_id=boot_id, library=library)
    state = inventory.get('state')
    if inventory.get('ok') is True and state == 'legacy_running' and inventory.get('runtime_active') is True:
        return dict(ok=True, legacy=True, files_present=True, engine_running=True, installed_version=None,
                    upgrade_available=inventory.get("industrial_upgrade_ready") is True,
                    load_available=False, unload_available=False)
    if (inventory.get('ok') is True and state in ('legacy_stopped', 'migrated_stopped')
            and inventory.get('runtime_active') is False and inventory.get('industrial_ready') is True):
        return dict(ok=True, files_present=True, installed_version=None, lifecycle_release=INDUSTRIAL_START,
                    runtime_verified=False, load_available=True, unload_available=False)
    if inventory.get('ok') is True and state == 'startup_interrupted':
        return dict(ok=True, stock=True, startup_interrupted=True)
    if inventory.get('ok') is not True or state not in (
            'stock_absent', 'stock_staged', 'stock_unloaded', 'stock_loaded', 'unloaded', 'loaded'):
        return {'ok': False, 'error': 'MAPSTER_CLASSIC_OWNERSHIP_UNVERIFIED'}
    stock = state.startswith('stock_')
    loaded = state in ('loaded', 'stock_loaded')
    staged = state == 'stock_staged'
    verified = (inventory.get('stock_kit_verified') is True if stock
                else mapster_classic_packages_available(library, unloading=loaded))
    verified = verified and not inventory.get('missing_pair')
    active = False
    details = {}
    if loaded and inventory.get('runtime_active') is True:
        try:
            renderer = service.mapster_renderer_status(reviewed_target=reviewed_target)
            if renderer.get('connected') is True:
                # A live bridge can report an idle engine waiting for its first map.
                # Neither a process alone nor an unexplained idle reply is sufficient.
                waiting = (renderer.get('renderer') == 'IDLE'
                           and renderer.get('engine_publishing') is False
                           and renderer.get('map_file_missing') is True)
                active = renderer.get('engine_publishing') is True or waiting
                details['map_file_missing'] = waiting
                details['overlay_failed'] = renderer.get('overlay_failed') is True
                if type(renderer.get('overlay_attached')) is bool:
                    details['overlay_attached'] = renderer['overlay_attached']
        except (AccessDenied, OSError):
            # Preserve verified file evidence even if the renderer is down.
            pass
    paired = inventory.get('industrial_paired') is True and not stock
    shared = inventory.get('shared_release') is True and stock
    version = '1.2.6' if paired else '1.2.5'
    if shared:
        version = inventory.get('shared_version') or '1.2.10'
        # The Industrial 1.2.6 baseline and the retained 1.2.7 and 1.2.8 shared release
        # all upgrade to the current 1.2.10; 1.2.10 itself is already current.
        details['update_available'] = (version in ('1.2.6', '1.2.7', '1.2.8', '1.2.9') and active
                                       and inventory.get('startup_update_supported') is True)
    return dict(ok=True, stock=stock, files_present=loaded or staged,
                lifecycle_release=INDUSTRIAL_RELEASE if paired else SHARED_RELEASE if shared else None,
                installed_version=version if loaded or staged else None,
                runtime_verified=active, load_available=verified and not loaded,
                unload_available=verified and loaded, **details)


def verify_mapster_classic_stock_kit(archives):
    """Check the stock lifecycle archives locally before attempting a receiver operation."""
    for name, program in _CLASSIC_STOCK_WORKERS.items():
        if sha256(archives.get(name, b'')).hexdigest() != program.archive_digest:
            raise AccessDenied('MAPSTER_CLASSIC_STOCK_PROVIDER_UNVERIFIED')
    payload = archives.get(CLASSIC_STOCK_PAYLOAD, b'')
    if sha256(payload).hexdigest() != _CLASSIC_STOCK_PAYLOAD_DIGEST:
        raise AccessDenied('MAPSTER_CLASSIC_STOCK_TRANSFER_UNVERIFIED')
    return payload


def mapster_classic_stock_kit_available(library):
    from .widget_catalog_io import open_folder
    from .widget_sdk import MAX_ARCHIVE_BYTES

    try:
        with open_folder(library) as folder:
            names = (*_CLASSIC_STOCK_WORKERS, CLASSIC_STOCK_PAYLOAD)
            archives = {name: folder.read(name, folder.stat(name), MAX_ARCHIVE_BYTES) for name in names}
        verify_mapster_classic_stock_kit(archives)
    except (OSError, AccessDenied):
        return False
    return True


def run_mapster_classic_stock_action(status, archives, execute, stage, *, action, fresh_install=None):
    payload = verify_mapster_classic_stock_kit(archives)
    reload_transfer = build_mapster_classic_stock_transfer(payload, reload=True)
    before = run_mapster_classic_inventory(status, execute)
    state = before.get('state') if before.get('ok') is True else None

    def run(name, *, program=None, transfer=None):
        selected = program or _CLASSIC_STOCK_WORKERS[name]
        operation = execute if transfer is None else lambda command, timeout: stage(
            selected, transfer, command, timeout)
        result = run_receiver_program(archives[name], selected, operation)
        if result.get('ok') is not True:
            raise AccessDenied(result.get('error') or 'MAPSTER_CLASSIC_STOCK_ACTION_UNCONFIRMED')
        return result

    if action == 'unload':
        if state not in ('stock_loaded', 'stock_unloaded'):
            raise AccessDenied('MAPSTER_CLASSIC_OWNERSHIP_UNVERIFIED')
        if state == 'stock_loaded':
            run(CLASSIC_STOCK_LIFECYCLE_ARCHIVE)
        result = run(CLASSIC_STOCK_DETACH_ARCHIVE)
        after = run_mapster_classic_inventory(status, execute)
        if after.get('ok') is not True or after.get('state') != 'stock_unloaded':
            raise AccessDenied('MAPSTER_CLASSIC_REMOVAL_UNCONFIRMED')
        return {**after, 'reboot_required': result.get('reboot_required') is True}

    if action != 'install':
        raise AccessDenied('MAPSTER_ACTION_INVALID')
    if state == 'stock_unloaded':
        run(CLASSIC_STOCK_LIFECYCLE_ARCHIVE, program=_CLASSIC_STOCK_RELOAD_PROGRAM, transfer=reload_transfer)
    elif state not in ('stock_loaded', 'stock_staged'):
        if before.get('error') != 'MAPSTER_CLASSIC_INVENTORY_UNVERIFIED':
            raise AccessDenied('MAPSTER_CLASSIC_OWNERSHIP_UNVERIFIED')
        absent = execute(CLASSIC_STOCK_ABSENCE_COMMAND, 10)
        if absent.get('rc') != 0 or absent.get('stdout') != 'MAPSTER_CLASSIC_RUNTIME_ABSENT\n':
            raise AccessDenied('MAPSTER_CLASSIC_OWNERSHIP_UNVERIFIED')
        if fresh_install is not None:
            return fresh_install()
        run(CLASSIC_STOCK_INSTALL_ARCHIVE, transfer=build_mapster_classic_stock_transfer(payload))

    for name in (CLASSIC_STOCK_BOOT_ARCHIVE, CLASSIC_OBSERVER_BOOT_ARCHIVE):
        if run(name).get('reboot_required') is not True:
            raise AccessDenied('MAPSTER_CLASSIC_STARTUP_UNCONFIRMED')
    run(CLASSIC_STOCK_ACTIVATE_ARCHIVE)
    for attempt in range(5):
        if attempt:
            sleep(1)
        after = run_mapster_classic_inventory(status, execute)
        if after.get('ok') is True and after.get('state') == 'stock_loaded':
            return {**after, 'reboot_required': True}
    raise AccessDenied('MAPSTER_CLASSIC_STOCK_ACTIVATION_UNCONFIRMED')


def _bridge_request(target, check, request, *, timeout, connect=None):
    if connect is None:
        if os.name != 'nt':
            raise AccessDenied('WINDOWS_RECEIVER_TRANSPORT_REQUIRED')
        connect = windows_source_socket
    stream = connect(target, check, port=_BRIDGE_PORT)
    try:
        check()
        stream.sendall(json.dumps(request, separators=(',', ':')).encode('ascii') + b'\n')
        response = bytearray()
        deadline = monotonic() + timeout
        while b'\n' not in response:
            check()
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError('Mapster bridge reply deadline exceeded')
            stream.settimeout(min(remaining, 1))
            try:
                chunk = stream.recv(min(4096, _BRIDGE_REPLY_LIMIT + 1 - len(response)))
            except TimeoutError:
                continue
            if not chunk or len(response) + len(chunk) > _BRIDGE_REPLY_LIMIT:
                raise AccessDenied('MAPSTER_BRIDGE_REPLY_INVALID')
            response.extend(chunk)
        check()
    finally:
        stream.close()
    try:
        reply = json.loads(response.partition(b'\n')[0])
    except (ValueError, RecursionError):
        raise AccessDenied('MAPSTER_BRIDGE_REPLY_INVALID') from None
    if (request['cmd'] == 'get_map_status' and isinstance(reply, dict)
            and reply.get('ok') is False and reply.get('error') == 'MAP_STATUS_UNAVAILABLE'):
        raise AccessDenied('MAP_STATUS_UNAVAILABLE')
    if (request['cmd'] in ('install_map', 'select_map', 'clear_cot', 'get_map_rc_control', 'configure_map_rc') and isinstance(reply, dict)
            and reply.get('ok') is False and reply.get('cmd', request['cmd']) == request['cmd']
            and isinstance(reply.get('error'), str) and re.fullmatch(r'[A-Z][A-Z0-9_]{2,63}', reply['error'])):
        raise AccessDenied(reply['error'])
    if (not isinstance(reply, dict) or reply.get('ok') is not True
            or (request['cmd'] != 'list_maps' and reply.get('cmd') != request['cmd'])):
        raise AccessDenied('MAPSTER_BRIDGE_REPLY_INVALID')
    return reply


def read_mapster_renderer(target, check, *, connect=None):
    """Read renderer state over the selected receiver's fixed bridge port."""
    reply = _bridge_request(target, check, {'cmd': 'get_map_status'}, timeout=4, connect=connect)
    if reply.get('renderer') not in ('ACTIVE', 'IDLE'):
        raise AccessDenied('MAPSTER_BRIDGE_REPLY_INVALID')
    return reply


def clear_mapster_markers(target, check, *, scope='markers', connect=None):
    """Publish a bounded clear request; bridge acknowledgment is not engine consumption."""
    if scope not in ('markers', 'all'):
        raise AccessDenied('MAPSTER_REQUEST_INVALID')
    reply = _bridge_request(target, check, {'cmd': 'clear_cot', 'scope': scope},
                            timeout=4, connect=connect)
    if reply.get('scope') != scope or reply.get('engine_running') is not True:
        raise AccessDenied('MAPSTER_MARKER_CLEAR_UNCONFIRMED')
    return {'ok': True, 'scope': scope,
            'note': 'The receiver accepted the request; engine consumption is not confirmed.'}


def forward_mapster_cot(target, check, data, *, socket_factory=None):
    """Send one bounded datagram on the selected receiver's correlated interface."""
    if not isinstance(data, bytes) or not 0 < len(data) <= _COT_MAX_FORWARD_BYTES:
        raise AccessDenied('MAPSTER_COT_PACKET_INVALID')
    if type(target.interface_index) is not int or not 0 < target.interface_index < 2**24:
        raise AccessDenied('RECEIVER_INTERFACE_REQUIRED')
    if socket_factory is None:
        if os.name != 'nt':
            raise AccessDenied('WINDOWS_RECEIVER_TRANSPORT_REQUIRED')
        socket_factory = socket.socket
    check()
    stream = socket_factory(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        stream.setsockopt(socket.IPPROTO_IP, IP_UNICAST_IF, struct.pack('!I', target.interface_index))
        stream.bind((target.source_ip, 0))
        stream.settimeout(1)
        check()
        sent = stream.sendto(data, (target.host, _COT_FORWARD_PORT))
        if sent != len(data):
            raise AccessDenied('MAPSTER_COT_SEND_UNCONFIRMED')
        check()
    finally:
        stream.close()
    return {'ok': True, 'sent': len(data)}


def read_mapster_rc_control(target, check, *, connect=None):
    """Read the receiver-owned aircraft RC zoom record."""
    reply = _bridge_request(target, check, {'cmd': 'get_map_rc_control'}, timeout=4, connect=connect)
    config = reply.get('config')
    if (reply.get('owner') != 'vrx_map_engine' or 'config' not in reply
            or (config is not None and (
                not isinstance(config, list) or len(config) != 37
                or any(type(value) is not int or not 0 <= value <= 2147483647 for value in config)
                or config[0] != 1 or config[2] not in (0, 1) or config[3] not in (1, 2)))):
        raise AccessDenied('MAP_RC_SCHEMA_UNKNOWN')
    return reply


def apply_mapster_rc_control(target, check, *, revision, values, connect=None):
    """Apply a bounded aircraft zoom record with revision and readback checks."""
    if (type(revision) is not int or not 0 <= revision < 2147483647
            or not isinstance(values, list) or len(values) != 35
            or any(type(value) is not int or not 0 <= value <= 2147483647 for value in values)
            or values[0] not in (0, 1) or values[1] not in (1, 2)):
        raise AccessDenied('MAP_RC_BAD_CONFIG')
    request = {'cmd': 'configure_map_rc', 'action': 'apply', 'expected_revision': revision}
    request.update({f'field_{index}': value for index, value in enumerate(values, 2)})
    reply = _bridge_request(target, check, request, timeout=4, connect=connect)
    committed = reply.get('revision')
    if type(committed) is not int or committed != revision + 1:
        raise AccessDenied('MAP_RC_OUTCOME_UNKNOWN')
    state = read_mapster_rc_control(target, check, connect=connect)
    if state['config'] != [1, committed, *values]:
        raise AccessDenied('MAP_RC_READBACK_MISMATCH')
    return state


def read_mapster_catalog(target, check, *, connect=None):
    catalog = _bridge_request(target, check, {'cmd': 'list_maps'}, timeout=4, connect=connect)
    if (type(catalog.get('catalog_schema')) is not int or catalog['catalog_schema'] != 1
            or not isinstance(catalog.get('maps'), list) or len(catalog['maps']) > 4
            or not isinstance(catalog.get('stores'), list)
            or any(not isinstance(row, dict) for row in (*catalog['maps'], *catalog['stores']))):
        raise AccessDenied('MAP_CATALOG_UNAVAILABLE')
    return catalog


@contextmanager
def _serve_dataset(target, check, source, size):
    """Serve one validated open file on the source interface for the bound receiver."""
    host = str(IPv4Address(target.source_ip))
    receiver = str(IPv4Address(target.host))
    filename = f'map-{token_hex(16)}.sqlite'
    lock = Lock()
    closed = Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if closed.is_set() or self.client_address[0] != receiver or self.path != '/' + filename:
                self.send_error(404)
                return
            if not lock.acquire(blocking=False):
                self.send_error(409)
                return
            try:
                self.connection.settimeout(5)
                check()
                source.seek(0)
                self.send_response(200)
                self.send_header('Content-Type', 'application/octet-stream')
                self.send_header('Content-Length', str(size))
                self.end_headers()
                remaining = size
                while remaining and not closed.is_set():
                    check()
                    data = source.read(min(1024 * 1024, remaining))
                    if not data:
                        return
                    self.wfile.write(data)
                    remaining -= len(data)
            except (AccessDenied, OSError):
                self.close_connection = True
            finally:
                lock.release()

        def log_message(self, *_):
            pass

    check()
    # Windows can reserve the whole preferred range. Let the OS choose
    # a free port on the same bound interface as a last resort.
    ports = (*range(50141, 50149), 0) if (host, receiver) == ('192.168.3.103', '192.168.3.102') else (0,)
    for port in ports:
        try:
            server = ThreadingHTTPServer((host, port), Handler)
            break
        except OSError as error:
            if error.errno not in (EADDRINUSE, 10048) and getattr(error, 'winerror', None) != 10013:
                raise
    else:
        raise AccessDenied('MAPSTER_TRANSFER_PORTS_BUSY')
    with server:
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': .1}, daemon=True)
        thread.start()
        try:
            yield server.server_port, filename
        finally:
            closed.set()
            server.shutdown()
            thread.join()
            # Wait for any reader to leave before the caller closes the file.
            with lock:
                pass


_LEGACY_DATASET_LIMIT = 192 * 1024 * 1024


def validate_dataset_capacity(size, status, capabilities):
    if size <= _LEGACY_DATASET_LIMIT:
        return
    schema = capabilities.get('map_transfer_size_schema')
    if type(schema) is not int or schema != 1:
        raise AccessDenied('MAP_TRANSFER_UPDATE_REQUIRED')
    store = status.get('store')
    if not isinstance(store, dict) or store.get('target') != 'sd' or store.get('sd_present') is not True:
        raise AccessDenied('MAP_SD_REQUIRED')
    free = store.get('free_bytes')
    headroom = capabilities.get('map_transfer_headroom_bytes')
    if type(free) is not int or type(headroom) is not int or free < 0 or headroom < 0:
        raise AccessDenied('MAP_SPACE_UNKNOWN')
    if size + headroom > free:
        raise AccessDenied('MAP_SPACE_INSUFFICIENT')


def deploy_mapster_dataset(target, check, package, *, digest, projection, tile_count, centre=None, connect=None):
    """Transfer an already verified dataset and wait for independent renderer readback."""
    if (not re.fullmatch(r'[A-Za-z0-9_.-]{1,89}\.sqlite', package.name)
            or '..' in package.name or not isinstance(digest, str) or not re.fullmatch(r'[a-f0-9]{64}', digest)
            or projection not in ('EPSG:4326', 'EPSG:3857')
            or type(tile_count) is not int or not 0 <= tile_count <= 2**31 - 1):
        raise AccessDenied('MAPSTER_DATASET_INVALID')
    fields = {}
    if centre:
        if not isinstance(centre, dict) or set(centre) != {'centre_lat', 'centre_lon'}:
            raise AccessDenied('MAPSTER_DATASET_INVALID')
        for key, limit in (('centre_lat', 90), ('centre_lon', 180)):
            value = centre[key]
            if (not isinstance(value, str) or len(value) > 24
                    or not re.fullmatch(r'-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?', value)
                    or not -limit <= float(value) <= limit):
                raise AccessDenied('MAPSTER_DATASET_INVALID')
            fields[key] = value
    if package.is_symlink() or not package.is_file():
        raise AccessDenied('MAPSTER_DATASET_INVALID')
    with package.open('rb') as source:
        metadata = os.fstat(source.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size <= 0:
            raise AccessDenied('MAPSTER_DATASET_INVALID')
        check()
        before = read_mapster_renderer(target, check, connect=connect)
        if metadata.st_size > _LEGACY_DATASET_LIMIT:
            capabilities = _bridge_request(target, check, {'cmd': 'get_capabilities'}, timeout=4, connect=connect)
            validate_dataset_capacity(metadata.st_size, before, capabilities)
        actual_digest = sha256()
        remaining = metadata.st_size
        while remaining:
            check()
            block = source.read(min(4 * 1024 * 1024, remaining))
            if not block:
                raise AccessDenied('MAPSTER_DATASET_DIGEST_CHANGED')
            actual_digest.update(block)
            remaining -= len(block)
        check()
        if actual_digest.hexdigest() != digest or os.fstat(source.fileno()).st_size != metadata.st_size:
            raise AccessDenied('MAPSTER_DATASET_DIGEST_CHANGED')
        generation = before.get('dataset_generation')
        failures = before.get('dataset_failures')
        if type(generation) is not int or type(failures) is not int:
            raise AccessDenied('MAPSTER_DATASET_STATUS_UNKNOWN')

        with _serve_dataset(target, check, source, metadata.st_size) as (port, filename):
            request = {'cmd': 'install_map', 'host': target.source_ip, 'port': port, 'package': filename,
                       'name': package.name, 'sha256': digest, 'projection': projection,
                       'tile_count': tile_count, 'package_bytes': metadata.st_size, **fields}
            receipt = _bridge_request(target, check, request, timeout=600, connect=connect)
            if any(receipt.get(key) != request[key] for key in ('sha256', 'name', 'projection')):
                raise AccessDenied('MAPSTER_DATASET_TRANSFER_UNCONFIRMED')
            if receipt.get('bytes') != metadata.st_size:
                raise AccessDenied('MAPSTER_DATASET_TRANSFER_UNCONFIRMED')

    status = _wait_for_dataset(target, check, name=package.name, projection=projection,
                               generation=generation, failures=failures, timeout=150, connect=connect)
    return {'ok': True, 'dataset_generation': status['dataset_generation'], 'renderer': 'ACTIVE',
            'name': package.name, 'sha256': digest, 'bytes': metadata.st_size}


def _wait_for_dataset(target, check, *, name, projection, generation, failures, timeout, connect=None):
    deadline = monotonic() + timeout
    observed = False
    while monotonic() < deadline:
        check()
        try:
            status = read_mapster_renderer(target, check, connect=connect)
        except AccessDenied as error:
            if str(error) not in ('MAPSTER_BRIDGE_REPLY_INVALID', 'MAP_STATUS_UNAVAILABLE'):
                raise
            sleep(1)
            continue
        except OSError:
            sleep(1)
            continue
        observed = True
        if type(status.get('dataset_failures')) is int and status['dataset_failures'] > failures:
            raise AccessDenied('MAPSTER_DATASET_REJECTED')
        current = status.get('dataset_generation')
        if (type(current) is int and current > generation
                and status.get('active_map_name') == name and status.get('active_projection') == projection
                and status.get('renderer') == 'ACTIVE' and not status.get('last_dataset_error')):
            return status
        sleep(1)
    raise AccessDenied('MAPSTER_DATASET_ACTIVATION_TIMEOUT' if observed else 'MAPSTER_DATASET_ACTIVATION_UNOBSERVED')


def select_mapster_dataset(target, check, *, slot_id, token, connect=None):
    if (slot_id not in ('0', '1', '2', '3') or not isinstance(token, str)
            or not re.fullmatch(r'[0-9-]{1,191}', token)):
        raise AccessDenied('MAP_SELECTION_INVALID')
    before = read_mapster_renderer(target, check, connect=connect)
    generation, failures = before.get('dataset_generation'), before.get('dataset_failures')
    if type(generation) is not int or type(failures) is not int:
        raise AccessDenied('MAPSTER_DATASET_STATUS_UNKNOWN')
    catalog = read_mapster_catalog(target, check, connect=connect)
    matches = [row for row in catalog['maps'] if row.get('id') == slot_id and row.get('token') == token]
    if len(matches) != 1 or matches[0].get('selectable') is not True:
        raise AccessDenied('MAP_CHANGED_OR_UNREADABLE')
    row = matches[0]
    path, projection = row.get('path'), row.get('projection')
    if not isinstance(path, str) or not path or projection not in ('EPSG:3857', 'EPSG:4326'):
        raise AccessDenied('MAP_CATALOG_UNAVAILABLE')
    current = (before.get('active_map_path') == path and before.get('renderer') == 'ACTIVE'
               and before.get('active_projection') == projection and not before.get('map_file_missing')
               and not before.get('last_dataset_error'))
    if current:
        return {'ok': True, 'source': 'stored', 'name': before.get('active_map_name'),
                'renderer': 'ACTIVE', 'already_active': True, 'dataset_generation': generation}
    selected = _bridge_request(target, check, {'cmd': 'select_map', 'id': slot_id, 'token': token},
                               timeout=10, connect=connect)
    name = selected.get('name')
    if (selected.get('selected_path') != path or selected.get('projection') != projection
            or not isinstance(name, str) or not name):
        raise AccessDenied('MAP_ACTIVATION_MISMATCH')
    status = _wait_for_dataset(target, check, name=name, projection=projection,
                               generation=generation, failures=failures, timeout=60, connect=connect)
    if status.get('active_map_path') != path or status.get('map_file_missing'):
        raise AccessDenied('MAP_ACTIVATION_MISMATCH')
    return {'ok': True, 'source': 'stored', 'name': name, 'renderer': 'ACTIVE',
            'projection': projection, 'dataset_generation': status['dataset_generation']}


_CLASSIC_OVERLAY_PROBE = """
set -eu
umask 077
root=/usrdata/ascent/native-widgets-v1
status=/tmp/ascent_native_overlay_bridge_status
lease=/tmp/ascent_native_widgets.enable
field() { awk -F= -v key="$1" '$1==key {print $2}' "$status"; }
active_ui() {
    [ -f "$lease" ] && [ ! -L "$lease" ] &&
    [ -f "$status" ] && [ ! -L "$status" ] || return 1
    pid=$(field pid)
    tick=$(field native_overlay_ms)
    case "$pid" in ''|*[!0-9]*) return 1;; esac
    case "$tick" in ''|*[!0-9]*) return 1;; esac
    now=$(awk '{printf "%.0f", $1*1000}' /proc/uptime)
    [ "$tick" -le "$now" ] && [ "$((now-tick))" -le 3000 ] || return 1
    executable=$(sha256sum "/proc/$pid/exe") || return 1
    # The original UI attaches with either the stock adapter or the corrected
    # 19.2.17 adapter. The 19.2.17 UI attaches only with the corrected adapter,
    # since the stock adapter fails the 19.2.17 base compositor preimage.
    case "${executable%% *}" in
        4da6a97374139187246fd7b0869720ccafb5c8cf531951d72a5c1c03b5022b06)
            mapped_overlay @OVERLAY_SHA@ @FINAL_SHA@ ;;
        b05695c528c7e582eeb51324c63b01c6ff2767c377cc66bf78dad0353b92d935)
            mapped_overlay @FINAL_SHA@ ;;
        *) return 1 ;;
    esac
}
mapped_overlay() {
    current="$root/libascent_native_qt_overlay.so"
    prior=/usrdata/ascent/.industrial-before-shared/libascent_native_qt_overlay.so
    for library in "$current" "$prior"; do
        [ -f "$library" ] && [ "$(readlink -f "$library")" = "$library" ] || return 1
        checksum=$(sha256sum "$library") || return 1
        accepted=
        for want in "$@"; do
            if [ "${checksum%% *}" = "$want" ]; then accepted=1; fi
        done
        [ -n "$accepted" ] || return 1
        inode=$(ls -i "$library" | awk '{print $1}')
        [ -n "$inode" ] || return 1
        if awk -v inode="$inode" -v path="$library" '
            ("i" $5) == ("i" inode) && $6 == path && NF == 6 {found=1}
            END {exit !found}
        ' "/proc/$pid/maps"; then
            return 0
        fi
    done
    return 1
}
""".replace('@OVERLAY_SHA@', _CLASSIC_SHARED_FILES['libascent_native_qt_overlay.so']).replace(
    '@FINAL_SHA@', '38e8e407c6e865db2150a75196c47f4f480b23295ff6391cc775e6e52af2a851')


CLASSIC_OVERLAY_STATUS_COMMAND = _CLASSIC_OVERLAY_PROBE + """
marker=/usrdata/ascent/widget_state/mapster.unloaded
if [ ! -e "$marker" ] && [ ! -L "$marker" ] &&
    [ -f "$root/.enabled" ] && [ ! -L "$root/.enabled" ] &&
    active_ui && [ "$(field attached)" = 1 ] && [ "$(field map_hidden)" = 0 ]; then
    echo MAPSTER_OVERLAY_ATTACHED
elif [ -f /tmp/ascent_native_overlay_failed ] && [ ! -L /tmp/ascent_native_overlay_failed ]; then
    echo MAPSTER_OVERLAY_FAILED
else
    echo MAPSTER_OVERLAY_UNVERIFIED
fi
"""


_RUNTIME_PROBE = """
mapster_running() {
    test ! -e /usrdata/ascent/widget_state/mapster.unloaded &&
    test ! -L /usrdata/ascent/widget_state/mapster.unloaded || return 1
    engine=no
    bridge=no
    for pid in $(pidof ascent_map_engine); do
        case "$pid" in ''|*[!0-9]*) return 1;; esac
        if [ "$(readlink "/proc/$pid/exe")" = /opt/ascent/bin/ascent_map_engine ]; then engine=yes; fi
    done
    for pid in $(pidof ascent_runtime_bridge); do
        case "$pid" in ''|*[!0-9]*) return 1;; esac
        case "$(readlink "/proc/$pid/exe")" in
            /opt/ascent/bin/ascent_runtime_bridge|/usrdata/ascent/runtime/ascent_runtime_bridge) bridge=yes;;
        esac
    done
    [ "$engine" = yes ] && [ "$bridge" = yes ]
}
"""

_OVERLAY_VISIBILITY_WRITE = r"""
write_visibility() {
    state=$1
    requested=$2
    visible=/tmp/ascent_overlay_visible
    test "$(readlink -f "$state")" = "$state" || return 1
    for path in "$state/ascent_overlay_visible" "$visible"; do
        test ! -L "$path" || return 1
        if [ -e "$path" ]; then test -f "$path" || return 1; fi
    done
    saved=$(mktemp "$state/.ascent_overlay_visible.XXXXXX") || return 1
    live=$(mktemp /tmp/.ascent_overlay_visible.XXXXXX) || return 1
    printf '%s\n' "$requested" > "$saved" || return 1
    printf '%s\n' "$requested" > "$live" || return 1
    mv -f "$saved" "$state/ascent_overlay_visible" || return 1
    mv -f "$live" "$visible" || return 1
    grep -qx "$requested" "$state/ascent_overlay_visible" &&
        grep -qx "$requested" "$visible"
}
"""


CLASSIC_SHOW_OVERLAY_COMMAND = _CLASSIC_OVERLAY_PROBE + _OVERLAY_VISIBILITY_WRITE + """
set -e
lock="$root/.mapster-classic-unload"
[ -d "$root" ] && [ "$(readlink -f "$root")" = "$root" ]
mkdir "$lock" || { echo MAPSTER_RECEIVER_LOCK_HELD; exit 0; }
saved=''
live=''
cleanup() {
    if [ -n "$saved" ]; then rm -f "$saved"; fi
    if [ -n "$live" ]; then rm -f "$live"; fi
    rmdir "$lock"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
[ -f "$root/.enabled" ] && [ ! -L "$root/.enabled" ]
marker=/usrdata/ascent/widget_state/mapster.unloaded
[ ! -e "$marker" ] && [ ! -L "$marker" ]
active_ui || { echo MAPSTER_RUNTIME_UNAVAILABLE; exit 0; }
write_visibility "$root/layout" show
for attempt in 1 2 3 4 5; do
    if active_ui && [ "$(field attached)" = 1 ] && [ "$(field map_hidden)" = 0 ]; then
        echo MAPSTER_OVERLAY_ATTACHED
        exit 0
    fi
    sleep 1
done
exit 1
"""


def _hide_overlay_command(probe, guard, state, check):
    return probe + _OVERLAY_VISIBILITY_WRITE + f"""
set -e
guard={guard}
state={state}
test "$(readlink -f "$(dirname "$guard")")" = "$(dirname "$guard")"
mkdir "$guard" || {{ echo MAPSTER_RECEIVER_LOCK_HELD; exit 0; }}
saved=''
live=''
cleanup() {{
    if [ -n "$saved" ]; then rm -f "$saved"; fi
    if [ -n "$live" ]; then rm -f "$live"; fi
    rmdir "$guard"
}}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
{check} || {{ echo MAPSTER_RUNTIME_UNAVAILABLE; exit 0; }}
write_visibility "$state" hide
echo MAPSTER_VISIBILITY_HIDDEN
"""


HIDE_OVERLAY_COMMAND = _hide_overlay_command(
    _RUNTIME_PROBE, '/opt/ascent/.mapster-unload-lock',
    '/usrdata/ascent/widget_state', 'mapster_running',
)
CLASSIC_HIDE_OVERLAY_COMMAND = _hide_overlay_command(
    _CLASSIC_OVERLAY_PROBE, '"$root/.mapster-classic-unload"', '"$root/layout"',
    '[ -f "$root/.enabled" ] && [ ! -L "$root/.enabled" ] && '
    '[ ! -e /usrdata/ascent/widget_state/mapster.unloaded ] && '
    '[ ! -L /usrdata/ascent/widget_state/mapster.unloaded ] && active_ui',
)


SHOW_OVERLAY_COMMAND = _RUNTIME_PROBE + _OVERLAY_VISIBILITY_WRITE + """
set -e
root=/opt/ascent
starter=$root/ascent-start.sh
overlay=$root/bin/libascent_frame_overlay.so
flag=$root/var/show_map
guard=$root/.mapster-unload-lock
if ! mkdir "$guard"; then echo MAPSTER_RECEIVER_LOCK_HELD; exit 0; fi
created=no
attached=no
saved=''
live=''
cleanup() {
    code=$?
    trap - 0 HUP INT TERM
    if [ -n "$saved" ]; then rm -f "$saved" || exit 74; fi
    if [ -n "$live" ]; then rm -f "$live" || exit 74; fi
    if [ "$created" = yes ] && [ "$attached" = no ]; then rm -f "$flag" || exit 74; fi
    rmdir "$guard" || exit 74
    exit "$code"
}
trap cleanup 0
trap 'exit 73' HUP INT TERM
mapster_running || { echo MAPSTER_RUNTIME_UNAVAILABLE; exit 0; }
test "$(readlink -f "$root/var")" = "$root/var"
test ! -L "$starter"
test ! -L "$overlay"
test "$(sha256sum "$starter" | cut -d ' ' -f1)" = ebf36e97c09b1ac0ef8aff57b25b4adea03b33b2a5baec81686da87cfe89535c
test "$(sha256sum "$overlay" | cut -d ' ' -f1)" = b9a0ee64bd7213f94b9f366a2754a0c184fee8e1704d4930fa7e931931306128
test ! -L "$flag"
if [ ! -e "$flag" ]; then
    (set -C; : > "$flag")
    created=yes
else
    test -f "$flag"
fi
"$starter" >/dev/null 2>&1
inode=$(ls -i "$overlay" | awk '{print $1}')
test -n "$inode"
for pid in $(pidof GlassesUI); do
    case "$pid" in ''|*[!0-9]*) exit 1;; esac
    if awk -v inode="$inode" -v path="$overlay" '
        ("i" $5) == ("i" inode) && $6 == path && NF == 6 {found=1}
        END {exit !found}
    ' "/proc/$pid/maps"; then
        write_visibility /usrdata/ascent/widget_state show
        attached=yes
        echo MAPSTER_OVERLAY_ATTACHED
        exit 0
    fi
done
exit 1
"""
