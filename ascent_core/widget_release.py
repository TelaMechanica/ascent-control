"""Receiver release identity. The host must also check selection, boot, lease and runtime."""

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
import re
from types import MappingProxyType
from typing import Mapping
from zipfile import BadZipFile, ZipFile


_MAX_PAYLOAD_BYTES = 64 * 1024 * 1024


def validate_payload_archive(archive):
    """Check size and file identity at each ZIP layer before reading any entry."""
    from .widget_sdk import _archive_names
    names = _archive_names(archive, max_expanded_bytes=_MAX_PAYLOAD_BYTES, max_files=4096)
    if any(entry.orig_filename != entry.filename for entry in archive.infolist()):
        raise ValueError('Ambiguous receiver archive member')
    return names


def payload_digests(archive_bytes, *, names):
    """Digest the exact deployed payload the signed receiver archive carries.

    `archive_bytes` is a profile variant (``variants/<profile>.zip``) or a flat
    receiver bundle; the deployed files live under ``payload/``. The caller passes
    the EXACT deployed file set it already supports, so a signed payload update may
    change file *bytes* but not the deployment contract (the file set). Trust still
    comes from the catalog signature over the enclosing bundle's digest; this only
    reads the per-file digests of already-authenticated bytes. It never executes,
    extends, or extracts to disk.
    """
    if not isinstance(archive_bytes, (bytes, bytearray)) or not 0 < len(archive_bytes) <= _MAX_PAYLOAD_BYTES:
        raise ValueError('Invalid receiver archive')
    wanted = {_path(name) for name in names} if names is not None else None
    if wanted is not None and not wanted:
        raise ValueError('Missing deployed payload names')
    found = {}
    try:
        with ZipFile(BytesIO(bytes(archive_bytes))) as archive:
            validate_payload_archive(archive)
            for info in archive.infolist():
                if not info.filename.startswith('payload/'):
                    continue
                name = _path(info.filename[len('payload/'):])
                if wanted is not None and name not in wanted:
                    raise ValueError('Unexpected receiver payload member')
                if name in found or info.file_size <= 0:
                    raise ValueError('Duplicate or empty payload member')
                found[name] = sha256(archive.read(info)).hexdigest()
    except (BadZipFile, OSError, EOFError) as exc:
        raise ValueError('Malformed receiver archive') from exc
    if not found or (wanted is not None and set(found) != wanted):
        raise ValueError('Deployed payload file set differs from the supported contract')
    return found


def _digest(value):
    if not isinstance(value, str) or not re.fullmatch('[a-f0-9]{64}', value):
        raise ValueError('Invalid release digest')
    return value


def _path(value):
    if not isinstance(value, str) or not all(
        re.fullmatch('[a-zA-Z0-9_+.-]+', part) and part not in ('.', '..')
        for part in value.split('/')
    ):
        raise ValueError('Invalid release path')
    return value


@dataclass(frozen=True)
class PairedRelease:
    """An independently reviewed provider and receiver payload forming one release.

    Commands run under the caller's exclusive widget lease. No receiver input
    is interpreted as a version. The receiver stores the canonical manifest
    outside the provider's managed directory. Only its digest is returned.
    """

    widget: str
    family: str
    version: str
    component_version: str
    provider_sha256: str
    bundle_sha256: str
    files: Mapping[str, str]

    def __post_init__(self):
        for field in (self.widget, self.family):
            if not re.fullmatch('[a-z][a-z0-9_-]*', field):
                raise ValueError('Invalid release identifier')
        for field in (self.version, self.component_version):
            if not re.fullmatch(r'[0-9]+(?:\.[0-9]+)+', field):
                raise ValueError('Invalid release version')
        _digest(self.provider_sha256)
        _digest(self.bundle_sha256)
        if not self.files:
            raise ValueError('Missing deployed files')
        files = {_path(path): _digest(value) for path, value in self.files.items()}
        object.__setattr__(self, 'files', MappingProxyType(files))

    @property
    def document(self):
        return json.dumps({**vars(self), 'files': dict(self.files), 'schema': 1},
                          sort_keys=True, separators=(',', ':')) + '\n'

    @property
    def digest(self):
        return sha256(self.document.encode('ascii')).hexdigest()

    def _read(self):
        return f"""set -eu
receipt=/usrdata/ascent/.{self.widget}-release-v1
if [ -e /usrdata/ascent ] || [ -L /usrdata/ascent ]; then
    test -d /usrdata/ascent
    test "$(readlink -f /usrdata/ascent)" = /usrdata/ascent
fi
test ! -L "$receipt"
if [ -e "$receipt" ]; then
    test -f "$receipt"
    sum=$(sha256sum "$receipt")
    previous=${{sum%% *}}
else previous=absent
fi
"""

    def probe(self):
        return self._read() + 'echo "release $previous"\n'

    def _payload(self, root, *, removed=False):
        if not root.startswith('/usrdata/'):
            raise ValueError('Invalid deployment root')
        _path(root[1:])
        commands = []
        for name, expected in sorted(self.files.items()):
            path = root + '/' + name
            commands.append(f'test ! -L {path}')
            if removed:
                commands.append(f'test ! -e {path}')
            else:
                commands.extend([f'test -f {path}', f'test "$(readlink -f {path})" = {path}',
                                 f'sum=$(sha256sum {path})', f'test "${{sum%% *}}" = {expected}'])
        return '\n'.join(commands) + '\n'

    def verify(self, root):
        return (self._read() + f'test "$previous" = {self.digest}\n' +
                self._payload(root) + 'echo RELEASE_VERIFIED\n')

    def commit(self, root, previous='absent', *, create_only=False):
        if create_only and previous != 'absent':
            raise ValueError('Cannot replace an existing release')
        publish = 'ln -T "$temp" "$receipt"\nrm "$temp"' if create_only else 'mv -f "$temp" "$receipt"'
        if previous != 'absent':
            _digest(previous)
        return (self._read() + f'test "$previous" = {previous}\n' + self._payload(root) +
                f"""umask 077
temp=$(mktemp "$receipt.XXXXXX")
trap 'rm -f "$temp"' EXIT
printf '%s' '{self.document}' >"$temp"
sum=$(sha256sum "$temp")
test "${{sum%% *}}" = {self.digest}
{publish}
trap - EXIT
sync
echo RELEASE_COMMITTED
""")

    def remove(self, root):
        return (self._read() + self._payload(root, removed=True) +
                f"""if [ "$previous" != absent ]; then
    test "$previous" = {self.digest}
    rm "$receipt"
    sync
fi
echo RELEASE_REMOVED
""")
