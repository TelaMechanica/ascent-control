"""Build the shared startup kit from the reviewed native files and launcher."""
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
import json

SHARED = {
    'gui_run.native.sh': 'fa6968282c7e80835f079beceed6f5b793ea0bd2754ed5a10bd8408ad02d9eef',
    'libascent_native_qt_overlay.so': '98937757b2017602be22f140f3df3b6baf54ec37812436505d7ed4ea4f483373',
    'libascent_native_uart_tap.so': '00b050f4e5d3b71423ddc8cb2cb3ef4cd76ce1c039d5eccfed6e7fa6e3ec9381',
    'uart-launch.sh': '1ac2f1dd52f7be9313896195ee8105c2686ae45ffefe9ff34cb5a01944ec23b7',
    'ui-launch.sh': '9ab8d5f8fad620ee87eae2438872b08ca78b42886a8962cd52136192c079adb7',
}
UI = 'abcdc5cda766206174c1a9a9d30bf2861f21a64a19ae4b6b7b03d54464848c0d'


def build(reference, supervisor, output):
    files = {name: (reference / name).read_bytes() for name in SHARED}
    if any(sha256(files[name]).hexdigest() != pin for name, pin in SHARED.items()):
        raise ValueError('Unverified shared input')
    # The firmware program is selected by its original launcher, working
    # directory and command. Keep the monitored fallback and payload checks.
    ui = b''.join(line for line in files['ui-launch.sh'].splitlines(keepends=True)
                  if not line.startswith(b'[ "$(sha256sum ./GlassesUI '))
    if sha256(ui).hexdigest() != UI:
        raise ValueError('Unexpected UI launcher')
    files['ui-launch.sh'] = ui
    files['native-start.sh'] = supervisor.read_bytes()
    pins = {name: sha256(data).hexdigest() for name, data in sorted(files.items())}
    manifest = {'files': pins, 'schema': 'ascent.widgets.classic-startup.v1'}
    files['manifest.json'] = (json.dumps(manifest, indent=2, sort_keys=True) + '\n').encode()
    files['payload.sha256'] = ''.join(f'{pin}  {name}\n' for name, pin in pins.items()).encode()
    with ZipFile(output, 'x') as archive:
        for name, data in sorted(files.items()):
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = (0o100755 if name.endswith('.sh') else 0o100644) << 16
            archive.writestr(info, data, compress_type=ZIP_DEFLATED)
    return {**{name: sha256(data).hexdigest() for name, data in sorted(files.items())},
            output.name: sha256(output.read_bytes()).hexdigest()}


if __name__ == '__main__':
    from argparse import ArgumentParser
    parser = ArgumentParser(description=__doc__)
    for name in ('reference', 'supervisor', 'output'):
        parser.add_argument(name, type=Path)
    print(json.dumps(build(**vars(parser.parse_args())), indent=2))
