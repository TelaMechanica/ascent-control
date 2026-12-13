"""Run with Python 3 in an empty directory. Only the generated ZIP is imported."""
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo


def encode(value):
    return json.dumps(value, sort_keys=True).encode('utf-8')


def build(directory, version='1.0.0', *, request_profile=False):
    # Edit the text, labels and ID here. Increment version when changing the package.
    identity = 'desk-checklist'
    view = encode({
        'type': 'form',
        'text': 'Prepare your workspace.',
        'fields': [
            {'type': 'text', 'label': 'Task'},
            {'type': 'checkbox', 'label': 'Notes ready'},
            {'type': 'checkbox', 'label': 'Work saved'},
        ],
        'buttons': [
            {'action': 'save', 'label': 'Keep checklist'},
            {'action': 'reset', 'label': 'Clear checklist'},
        ],
    })
    manifest = {
        'schema': 'ascent.widget.v0', 'sdk': '0.3' if request_profile else '0.2', 'id': identity, 'version': version,
        'display_name': 'Desk checklist',
        'capabilities': ['receiver.profile.read'] if request_profile else [],
        'view': 'view.json', 'files': {'view.json': sha256(view).hexdigest()},
    }
    target = directory / f'{identity}-{version}.zip'
    with ZipFile(target, 'x') as archive:
        archive.writestr(ZipInfo('widget.json'), encode(manifest))
        archive.writestr(ZipInfo('view.json'), view)
    return target


if __name__ == '__main__':
    print(build(Path.cwd()).name)
