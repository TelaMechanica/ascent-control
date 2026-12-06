"""Pinned, additive Mapster Ownship receiver package."""
from .mapster_status import _receiver_transfer
from .widget_sdk import verify_release_payload

ARCHIVE_NAME = 'ascent-mapster-ownship-max-candidate.zip'
UNIFIED_NAME = 'ascent-mapster-1.2.13.zip'
ARCHIVE_SHA256 = 'ec4c8c364f8f1d4f5b4a99fe342df29a7c8c3643b44ca34f45d9d389755c236c'
INSTALLER_SHA256 = '16bdf8779d034bc1f24592678a2e13090bf5c706be91e6d31450636275e503f6'
HOOK_SHA256 = '1949c7390853b5f8c2433be7914e9fb9ebf06e1f8e0a97a87dfc53809605a388'
FILES = {
    'install-ownship-max.sh': INSTALLER_SHA256,
    'payload/S99zmapster-ownship': HOOK_SHA256,
    'payload/ascent_ownship': '7fe3ef77e51a8801389f10f6be890ef4b2065b2d2cbc149978d73bd391d86f9b',
    'payload/supervisor.sh': '279f488f46f58a85b9d46345452d7369fcfbe197ae4ae53330272be1ae0da504',
    'receiver-package.json': '6517ed73f38d3767224733906fe44fcdb4b6bc49308cde998fa71d636b0149ea',
}


def read_archive(library):
    """Read the reviewed receiver component, including from the combined ZIP.

    Discovery can find a combined release already in the library without
    extracting its components. Do not require users to manually unpack it.
    A present but invalid standalone component must still fail verification.
    """
    from .widget_catalog_io import open_folder
    from .widget_sdk import MAX_ARCHIVE_BYTES
    with open_folder(library) as folder:
        try:
            return folder.read(ARCHIVE_NAME, folder.stat(ARCHIVE_NAME), MAX_ARCHIVE_BYTES)
        except FileNotFoundError:
            from .tracker_bench import MAX_CONSOLIDATED_BYTES, _unified_widget
            data = folder.read(UNIFIED_NAME, folder.stat(UNIFIED_NAME), MAX_CONSOLIDATED_BYTES)
            item, components = _unified_widget(data, UNIFIED_NAME, {})
            if item.get('id') != 'mapster' or item.get('version') != '1.2.13':
                raise ValueError('Unexpected Mapster package')
            return components[ARCHIVE_NAME]


def build_transfer(data):
    files = verify_release_payload(data, archive_digest=ARCHIVE_SHA256, file_digests=FILES)
    return _receiver_transfer({name.removeprefix('payload/'): blob for name, blob in files.items()
                               if name != 'receiver-package.json'})
