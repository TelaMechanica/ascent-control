"""Reject workstation profile paths before a panel image leaves the build."""

import re

_PROFILE = re.compile(rb'/(?:users|home|documents and settings)/[^/\x00\r\n]{1,255}/|/appdata/(?:local|roaming)/', re.I)


def check_panel_image(data):
    # Absolute paths can come from the compiler's source location macros in
    # linked SDK objects. Never echo the path into the build log.
    for encoded in (data, data.replace(b'\0', b'')):
        if _PROFILE.search(encoded.replace(b'\\', b'/')):
            raise ValueError('Panel image contains a workstation path. Rebuild with neutral compiler paths.')
