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


def build(reference, supervisor, output, *, startup_version='1.2.10'):
    if startup_version not in ('1.2.10', '1.2.11', '1.2.12'):
        raise ValueError('Unknown shared startup version')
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
    if startup_version == '1.2.12':
        # Separate private inputs. Do not repurpose the original reference
        # files, as those reproduce 1.2.10 and 1.2.11 for recovery.
        for name, pin in {
            'libascent_native_qt_overlay.so': '38e8e407c6e865db2150a75196c47f4f480b23295ff6391cc775e6e52af2a851',
            'ui-launch.sh': '892ca05206a1d6b421450f64510b31d3633ca84d6b2f1682d9e0f5a5b6fba540',
        }.items():
            data = (reference / 'display' / name).read_bytes()
            if sha256(data).hexdigest() != pin:
                raise ValueError('Unexpected display input')
            files[name] = data
    if startup_version in ('1.2.11', '1.2.12'):
        # The shared host already recognizes this Ground build. Its passive
        # observer must select the same build without admitting unknown ones.
        old = b'1abc70673b05110c79833d85e9e066193f4c10f962c18e26805f1fe88699ae19'
        current = b'28d82894a1e11f3ae59b69b1ee6d53e975bce725e0283c25e55269c620a7b99d'
        launcher = files['uart-launch.sh'].replace(old + b'|', old + b'|' + current + b'|', 1)
        if sha256(launcher).hexdigest() != '7f11572a2ff9bf8b5d813a22c0ec9e14b6223e6a1d78c8428bc9a699f564940c':
            raise ValueError('Unexpected observer launcher')
        files['uart-launch.sh'] = launcher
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
    parser.add_argument('--startup-version', choices=('1.2.10', '1.2.11', '1.2.12'), default='1.2.10')
    print(json.dumps(build(**vars(parser.parse_args())), indent=2))
