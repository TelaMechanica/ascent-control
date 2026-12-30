"""Package inspection for the provisional widget SDK. Validation never installs or executes.

Digests detect corruption; they do not authenticate publishers. Runtime isolation,
user grants and publisher verification remain separate production requirements.
"""
from contextlib import contextmanager
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import stat
from tempfile import TemporaryDirectory
import zipfile
import zlib

SDK_VERSION = '0.3.0-dev'
PROFILE_READ = 'receiver.profile.read'
MANIFEST_SCHEMA = 'ascent.widget.v0'
MANIFEST_SDK = '0.2'
VIEW_TYPE = 'text'
MAX_ARCHIVE_BYTES = 2 * 1024 * 1024
MAX_EXPANDED_BYTES = 4 * 1024 * 1024
MAX_PINNED_EXPANDED_BYTES = 5 * 1024 * 1024
MAX_FILES = 64
ALLOWED_CAPABILITIES = frozenset({'host.version.read'})


def package_contract():
    """Describe the local package inspector without granting runtime access."""
    return {
        'sdk': SDK_VERSION,
        'manifest_schema': MANIFEST_SCHEMA,
        'manifest_sdk': MANIFEST_SDK,
        'allowed_capabilities': sorted(ALLOWED_CAPABILITIES),
        'view_types': [VIEW_TYPE, 'form'],
        'legacy_text_sdk': '0.1',
        'form_capabilities': [],
        'profile_form': {'sdk': '0.3', 'capabilities': [PROFILE_READ]},
        'executable': False,
    }


class PackageInvalid(ValueError):
    pass


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise PackageInvalid('Duplicate JSON field')
        result[key] = value
    return result



def _json(data):
    try:
        return json.loads(data, object_pairs_hook=_object)
    except PackageInvalid:
        raise
    except (ValueError, RecursionError):
        # Includes the interpreter's integer-conversion and nesting limits.
        # Preserve package rejection without exposing a raw parser traceback.
        raise PackageInvalid('Malformed package JSON') from None


def _path(value):
    if not isinstance(value, str) or not value or not value.isascii() or len(value) > 160:
        raise PackageInvalid('Invalid package path')
    parts = value.split('/')
    if any(p in ('', '.', '..') or not re.fullmatch(r'[A-Za-z0-9_.-]+', p) or p.endswith(('.', ' ')) for p in parts):
        raise PackageInvalid('Unsafe package path')
    reserved = {'CON', 'PRN', 'AUX', 'NUL'} | {f'{p}{n}' for p in ('COM', 'LPT') for n in range(1, 10)}
    if any(p.split('.')[0].upper() in reserved for p in parts):
        raise PackageInvalid('Reserved package path')
    return PurePosixPath(value).as_posix()


def inspect_package(path):
    if path.stat().st_size > MAX_ARCHIVE_BYTES:
        raise PackageInvalid('Archive exceeds limit')
    return _inspect_archive(path)


def inspect_package_bytes(data, *, include_view=False):
    """Inspect an immutable snapshot. Include literal view text only on request."""
    if not isinstance(data, bytes) or len(data) > MAX_ARCHIVE_BYTES:
        raise PackageInvalid('Archive exceeds limit or is not immutable bytes')
    with io.BytesIO(data) as stream:
        return _inspect_archive(stream, include_view=include_view)


def _archive_names(archive, *, max_expanded_bytes=MAX_EXPANDED_BYTES, max_files=MAX_FILES):
    entries = archive.infolist()
    if not 1 <= len(entries) <= max_files or sum(e.file_size for e in entries) > max_expanded_bytes:
        raise PackageInvalid('Expanded package exceeds limit')
    names = []
    for entry in entries:
        name = _path(entry.filename)
        mode = entry.external_attr >> 16
        if entry.is_dir() or stat.S_ISLNK(mode) or stat.S_IFMT(mode) not in (0, stat.S_IFREG) or entry.flag_bits & 1:
            raise PackageInvalid('Only ordinary unencrypted files are allowed')
        names.append(name)
    if len({n.casefold() for n in names}) != len(names):
        raise PackageInvalid('Duplicate or case-colliding path')
    return names


def verify_release_payload(data, *, archive_digest, file_digests, max_expanded_bytes=MAX_EXPANDED_BYTES):
    """Verify an opaque release archive selected by a trusted host inventory.

    Both digest inputs come from application-owned release metadata. This path
    never derives trust from a package manifest, opens devices, or runs payloads.
    """
    if type(max_expanded_bytes) is not int or not 0 < max_expanded_bytes <= MAX_PINNED_EXPANDED_BYTES:
        raise PackageInvalid('Invalid pinned release size limit')
    if (not isinstance(data, bytes) or len(data) > MAX_ARCHIVE_BYTES
            or hashlib.sha256(data).hexdigest() != archive_digest):
        raise PackageInvalid('Release archive digest differs')
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = _archive_names(archive, max_expanded_bytes=max_expanded_bytes)
            if set(names) != set(file_digests):
                raise PackageInvalid('Release payload inventory differs')
            payload = {name: archive.read(name) for name in names}
            if any(hashlib.sha256(blob).hexdigest() != file_digests[name]
                   for name, blob in payload.items()):
                raise PackageInvalid('Release payload digest differs')
            return payload
    except PackageInvalid:
        raise
    except (zipfile.BadZipFile, zlib.error, EOFError, OSError, ValueError,
            OverflowError, RuntimeError, NotImplementedError) as exc:
        raise PackageInvalid('Malformed release archive') from exc


def read_release_payload(path, *, archive_digest, file_digests, max_expanded_bytes=MAX_EXPANDED_BYTES):
    """Read and verify a flat, pinned release without extracting it."""
    from .widget_catalog_io import open_folder

    if not file_digests or any('/' in _path(name) for name in file_digests):
        raise PackageInvalid('Release files must have plain names')
    path = Path(path)
    with open_folder(path.parent) as folder:
        data = folder.read(path.name, folder.stat(path.name), MAX_ARCHIVE_BYTES)
    return verify_release_payload(data, archive_digest=archive_digest, file_digests=file_digests,
                                     max_expanded_bytes=max_expanded_bytes)


@contextmanager
def stage_release_payload(path, *, archive_digest, file_digests, max_expanded_bytes=MAX_EXPANDED_BYTES):
    """Stage a flat, pinned widget payload for a trusted host installer."""
    payload = read_release_payload(path, archive_digest=archive_digest, file_digests=file_digests,
                                   max_expanded_bytes=max_expanded_bytes)
    with TemporaryDirectory(prefix='ascent-widget-release-') as directory:
        root = Path(directory)
        for name, blob in payload.items():
            (root / name).write_bytes(blob)
        yield root


def valid_release_version(value):
    """Widget releases are independent of the SDK and manifest revisions."""
    return (isinstance(value, str) and len(value) <= 64
            and re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', value) is not None)


def _form_definition(view, manifest):
    """Bounded data only. There are no bindings, expressions or external actions."""
    if (manifest['sdk'] not in ('0.2', '0.3') or (manifest['sdk'] == '0.2' and manifest['capabilities']) or
            set(view) != {'type', 'text', 'fields', 'buttons'}):
        raise PackageInvalid('Invalid local form contract')

    def label(value):
        return isinstance(value, str) and 0 < len(value) <= 64 and value.strip() and value.isprintable()

    fields, buttons = view['fields'], view['buttons']
    if (not label(manifest['display_name']) or not isinstance(fields, list)
            or not 1 <= len(fields) <= 12 or not isinstance(buttons, list) or len(buttons) != 2):
        raise PackageInvalid('Invalid local form layout')
    for field in fields:
        if (not isinstance(field, dict) or set(field) != {'type', 'label'} or
                field['type'] not in ('text', 'checkbox') or not label(field['label'])):
            raise PackageInvalid('Invalid local field')
    for item, action in zip(buttons, ('save', 'reset')):
        if (not isinstance(item, dict) or set(item) != {'action', 'label'} or
                item['action'] != action or not label(item['label'])):
            raise PackageInvalid('Invalid local button')
    return {'fields': fields, 'buttons': buttons}


def _inspect_archive(source, *, include_view=False):
    try:
        with zipfile.ZipFile(source) as archive:
            names = _archive_names(archive)
            if len(names) < 2:
                raise PackageInvalid('Expanded package exceeds limit')
            if 'widget.json' not in names:
                raise PackageInvalid('Manifest missing')
            manifest = _json(archive.read('widget.json'))
            fields = {'schema', 'id', 'version', 'sdk', 'display_name', 'capabilities', 'files', 'view'}
            if not isinstance(manifest, dict) or set(manifest) != fields:
                raise PackageInvalid('Manifest fields differ from SDK contract')
            if manifest['schema'] != MANIFEST_SCHEMA or manifest['sdk'] not in ('0.1', MANIFEST_SDK, '0.3'):
                raise PackageInvalid('Unsupported SDK/schema')
            if not isinstance(manifest['id'], str) or not re.fullmatch(r'[a-z][a-z0-9-]{2,63}', manifest['id']):
                raise PackageInvalid('Invalid widget identity')
            from .vision_widget import FAMILIES
            if manifest['id'] in {'tracker', 'mapster', 'picker', 'netrunner', *FAMILIES}:
                raise PackageInvalid('Reserved built-in widget identity')
            if not valid_release_version(manifest['version']):
                raise PackageInvalid('Expected a numeric major.minor.patch release')
            if not isinstance(manifest['display_name'], str) or not 1 <= len(manifest['display_name']) <= 80:
                raise PackageInvalid('Invalid display name')
            caps = manifest['capabilities']
            profile_form = manifest['sdk'] == '0.3'
            if profile_form:
                if caps != [PROFILE_READ]:
                    raise PackageInvalid('Expected the profile form declaration')
            elif not isinstance(caps, list) or any(not isinstance(c, str) for c in caps) or len(set(caps)) != len(caps) or not set(caps) <= ALLOWED_CAPABILITIES:
                raise PackageInvalid('Unsupported capabilities')
            pins = manifest['files']
            if not isinstance(pins, dict) or set(pins) != set(names) - {'widget.json'}:
                raise PackageInvalid('Payload inventory differs')
            for name, digest in pins.items():
                _path(name)
                if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
                    raise PackageInvalid('Invalid digest')
                if hashlib.sha256(archive.read(name)).hexdigest() != digest:
                    raise PackageInvalid('Payload digest differs')
            view = manifest['view']
            if not isinstance(view, str) or view not in pins or not view.endswith('.json'):
                raise PackageInvalid('Declarative view missing')
            definition = _json(archive.read(view))
            if (not isinstance(definition, dict) or not isinstance(definition.get('text'), str)
                    or len(definition['text']) > 200):
                raise PackageInvalid('Unsupported declarative view')
            form = None
            if definition.get('type') == 'form':
                form = _form_definition(definition, manifest)
            elif profile_form or set(definition) != {'type', 'text'} or definition['type'] != VIEW_TYPE:
                raise PackageInvalid('Unsupported declarative view')
            if set(pins) != {view}:
                raise PackageInvalid('This prototype accepts only a declarative view')
            result = {'id': manifest['id'], 'version': manifest['version'], 'sdk': SDK_VERSION,
                      'validated': True, 'publisher_verified': False, 'executable': False}
            if include_view:
                result.update(display_name=manifest['display_name'], text=definition['text'])
                if form is not None:
                    result['form'] = form
                    if profile_form:
                        result['operation'] = PROFILE_READ
            return result
    except PackageInvalid:
        raise
    except (zipfile.BadZipFile, zlib.error, EOFError, KeyError, UnicodeError, ValueError,
            OSError, OverflowError, RuntimeError, NotImplementedError) as exc:
        raise PackageInvalid('Malformed package') from exc


def plan_dependencies(installed, observed, managed, widget, requested):
    """Compute a read-only component delta from trusted host inventories.

    installed maps each widget to its exact component requirements. observed
    maps component IDs to measured SHA-256 digests. managed records the last
    verified digest of each component installed by AC. A requested mapping
    replaces this widget's requirements. None means unload. This function
    never accepts paths, executes code or establishes publisher trust.
    """
    def identifier(value):
        if not isinstance(value, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', value):
            raise PackageInvalid('Invalid component or widget identifier')

    def inventory(items):
        if not isinstance(items, dict):
            raise PackageInvalid('Missing component inventory')
        for name, digest in items.items():
            identifier(name)
            if not isinstance(digest, str) or not re.fullmatch(r'[a-f0-9]{64}', digest):
                raise PackageInvalid(f'Invalid digest for {name}')

    identifier(widget)
    inventory(observed)
    inventory(managed)
    if not isinstance(installed, dict):
        raise PackageInvalid('Missing widget inventory')
    previous = installed.get(widget, {})
    owners = {}
    for owner, requirements in installed.items():
        identifier(owner)
        inventory(requirements)
        for name, digest in requirements.items():
            if observed.get(name) != digest:
                raise PackageInvalid(f'Recheck {name}: installed requirements differ from receiver')
            if owner != widget:
                owners.setdefault(name, set()).add(owner)
    if requested is None:
        if widget not in installed:
            raise PackageInvalid('Cannot unload an unrecorded widget')
        requested = {}
    inventory(requested)
    changes = []
    for name in sorted(previous.keys() | requested.keys()):
        current = observed.get(name)
        target = requested.get(name)
        if name in managed and managed[name] != current:
            raise PackageInvalid(f'Recheck {name}: managed component changed')
        if target is None:
            action = 'retain' if name in owners or name not in managed else 'remove'
        elif current == target:
            action = 'reuse'
        elif name in owners:
            raise PackageInvalid(f'{name} is required by {", ".join(sorted(owners[name]))}')
        elif current is None:
            action = 'install'
        elif name in managed and name in previous:
            action = 'update'
        else:
            raise PackageInvalid(f'Cannot replace {name}: ownership not established')
        changes.append({'component': name, 'action': action, 'before': current,
                        'after': current if action == 'retain' else target})
    return {'schema': 'ascent.widget.dependency-plan.v1', 'widget': widget, 'changes': changes}


def recover_dependencies(installed, before, managed, widget, requested, observed, *, rollback=False):
    """Reconcile a host-owned dependency snapshot with fresh component digests.

    Call only after verifying receiver identity, the original package and the
    exclusive operation lease. The first five arguments must come from the
    durable pre-operation record. No widget-supplied plan is accepted. A
    missing key in either observation means confirmed absent. The caller must
    reject incomplete scans before using this function.

    Apply the returned steps with digest preconditions, then read back and
    call again. Publish ownership only when no steps remain. The caller keeps
    the original bytes available until it commits or finishes rolling back.
    """
    if type(rollback) is not bool or not isinstance(observed, dict):
        raise PackageInvalid('Missing or invalid recovery observation')
    plan = plan_dependencies(installed, before, managed, widget, requested)
    remaining = []
    next_managed = managed.copy()
    for change in plan['changes']:
        name = change['component']
        old, new = change['before'], change['after']
        actual = observed.get(name)
        if (actual is None and name in observed) or actual not in (old, new):
            raise PackageInvalid(f'Recheck {name}: unexpected bytes during recovery')
        if not rollback and old != new:
            if new is None:
                next_managed.pop(name, None)
            else:
                next_managed[name] = new
        target = old if rollback else new
        if actual != target:
            action = 'remove' if target is None else 'install' if actual is None else 'update'
            remaining.append(dict(component=name, action=action, before=actual, after=target))

    # A sibling widget may share components outside this operation's change set.
    for owner, requirements in installed.items():
        if owner != widget:
            for name, digest in requirements.items():
                if observed.get(name) != digest:
                    raise PackageInvalid(f'Recheck {name}: {owner} dependency changed')
    if remaining:
        # Restore or install replacements before retiring previous files.
        remaining.sort(key=lambda change: change['action'] == 'remove')
        return {'changes': remaining, 'ownership': None}

    owners = {owner: requirements.copy() for owner, requirements in installed.items()}
    if not rollback:
        if requested is None:
            owners.pop(widget)
        else:
            owners[widget] = requested.copy()
    return {'changes': [], 'ownership': {'installed': owners, 'managed': next_managed}}
