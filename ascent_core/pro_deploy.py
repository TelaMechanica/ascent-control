"""VRX Pro unified widget deploy -- pinned package verification and transfer build.

Mirrors ascent_core/mapster_status.build_mapster_max_transfer: the host verifies a
single digest-pinned receiver archive (ascent-pro-widgets-1.0.0.zip, built by
ascent-picker/tools/build_pro_receiver_package.py from the bench-proven binaries)
and assembles the fixed tar that the authenticated transport streams into
receiver/install-pro.sh on the Pro. No caller-supplied bytes, path or command ever
reaches the device; every member is digest-checked host-side here and again
device-side by install-pro.sh.
"""
from hashlib import sha256
from io import BytesIO
from tarfile import TarInfo, open as open_tar

from .service_access import AccessDenied
from .widget_sdk import verify_release_payload

PRO_RECEIVER_ARCHIVE = 'ascent-pro-widgets-1.0.0.zip'
_PRO_RECEIVER_ARCHIVE_DIGEST = '57b2f128ee7e9f1bafc7b22323b4cc5ae5b84bd7e7a3a99339e3294f48ef10c6'
# The installer the device runs; pinned both here and inside the archive manifest.
INSTALLER_DIGEST_PRO = 'fc76761bb408714690526e0cba5ffe0174c9e94174e578c6b495c3a7d3e6a3ac'
_INSTALLER_MEMBER = 'receiver/install-pro.sh'

# Every archive member -> sha256. verify_release_payload requires the exact set.
_PRO_RECEIVER_FILES = {
    'payload/S99zascent': '8ce5712663ea3f239bbe6345eaef967f237e6a66434f34affcfaf7e7ad4f2a49',
    'payload/S99zascentpicker': 'fbf70405e99adfd19f5d56aa8a49ddac481de443afc8099b0b9b2636eceb646a',
    'payload/ascent-start.sh': 'ebf36e97c09b1ac0ef8aff57b25b4adea03b33b2a5baec81686da87cfe89535c',
    'payload/ascent_map_engine': '1c3feb0d3549928e8f5e47b29665b09fc136354da9081cb245d4c7798081ac4d',
    'payload/ascent_picker_overlay': 'cb0c85988aebbcf928559536bfab8c9bfac0022185d8f7efc9c375bce4731e0c',
    'payload/ascent_picker_rt': '933463555123d5f2aab3c30ef39b193f3c6a4a4f5652535ad6ea3fd1626248fe',
    'payload/ascent_runtime_bridge': '067433ea4599bb8f2c3482daf94a426aea4092a01370b5ea2a2eefc58314a9c8',
    'payload/libascent_frame_overlay.so': 'b9a0ee64bd7213f94b9f366a2754a0c184fee8e1704d4930fa7e931931306128',
    'payload/libascent_uart_mirror_tap.so': '35b27ea25dc1189bedacfcf15b4193103092bec0cb66421b2e0b3c62e9b5b4b7',
    'payload/picker-start.sh': 'fbf70405e99adfd19f5d56aa8a49ddac481de443afc8099b0b9b2636eceb646a',
    'payload/picker_ascent_picker_overlay': 'cb0c85988aebbcf928559536bfab8c9bfac0022185d8f7efc9c375bce4731e0c',
    'payload/picker_libascent_frame_overlay.so': 'b9a0ee64bd7213f94b9f366a2754a0c184fee8e1704d4930fa7e931931306128',
    'receiver-package.json': 'd8448dec5103c25b6ecc1600183f1c67798dbb0af4c020b7f15532706b067248',
    'receiver/install-pro.sh': 'fc76761bb408714690526e0cba5ffe0174c9e94174e578c6b495c3a7d3e6a3ac',
}
_RECEIVER_ARCHIVE_BYTES = 8 * 1024 * 1024


def pro_widget_package_available(library):
    """True only when the pinned Pro receiver archive is present and byte-exact."""
    from .widget_catalog_io import open_folder
    try:
        with open_folder(library) as folder:
            data = folder.read(PRO_RECEIVER_ARCHIVE, folder.stat(PRO_RECEIVER_ARCHIVE),
                               _RECEIVER_ARCHIVE_BYTES)
        return sha256(data).hexdigest() == _PRO_RECEIVER_ARCHIVE_DIGEST
    except OSError:
        return False


def read_pro_receiver_archive(library):
    """Read the pinned Pro receiver archive bytes, or raise the deploy error."""
    from .widget_catalog_io import open_folder
    try:
        with open_folder(library) as folder:
            return folder.read(PRO_RECEIVER_ARCHIVE, folder.stat(PRO_RECEIVER_ARCHIVE),
                               _RECEIVER_ARCHIVE_BYTES)
    except OSError:
        raise AccessDenied('PRO_WIDGET_REVIEWED_PACKAGE_REQUIRED') from None


def build_pro_widget_transfer(receiver):
    """Verify the pinned archive and build the fixed install-pro.sh tar input.

    The tar carries install-pro.sh plus the flat payload members it reads as
    "$payload/<member>" -- the same shape install-max.sh/_install_reviewed_mapster
    uses. Nothing here is caller-controlled; the inputs are the application's own
    pinned digests.
    """
    payload = verify_release_payload(receiver, archive_digest=_PRO_RECEIVER_ARCHIVE_DIGEST,
                                     file_digests=_PRO_RECEIVER_FILES)
    installer = payload[_INSTALLER_MEMBER]
    if sha256(installer).hexdigest() != INSTALLER_DIGEST_PRO:
        raise AccessDenied('PRO_WIDGET_INSTALLER_UNVERIFIED')
    files = {'install-pro.sh': installer}
    files.update({name.removeprefix('payload/'): data for name, data in payload.items()
                  if name.startswith('payload/')})
    return _receiver_transfer(files)


def _receiver_transfer(files):
    output = BytesIO()
    with open_tar(fileobj=output, mode='w') as bundle:
        for name, data in files.items():
            entry = TarInfo(name)
            entry.size = len(data)
            entry.mode = 0o600
            bundle.addfile(entry, BytesIO(data))
    return output.getvalue()
