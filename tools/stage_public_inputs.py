"""Stage exact public release inputs without private source or installed AC."""
from pathlib import Path, PurePosixPath
import argparse, hashlib, io, json, os, shutil, stat, urllib.request, zipfile


def digest(path):
    result=hashlib.sha256()
    with Path(path).open('rb') as source:
        while block:=source.read(1024*1024):result.update(block)
    return result.hexdigest()


def safe_name(name):
    parts=PurePosixPath(name)
    if not name or '\\' in name or ':' in name or '\x00' in name or parts.is_absolute() or str(parts)!=name or any(p in ('.','..') for p in name.split('/')):
        raise ValueError('Unsafe release input path')
    return name


def acquire(record, supplied, cache):
    path=Path(supplied) if supplied else cache/record['name']
    if not path.exists():
        if supplied:raise ValueError('Specified release archive is absent')
        cache.mkdir(parents=True,exist_ok=True)
        with urllib.request.urlopen(record['url'],timeout=90) as response,path.open('xb') as output:
            total=0
            while block:=response.read(1024*1024):
                total+=len(block)
                if total>record['bytes']:raise ValueError('Release archive exceeds its pinned size')
                output.write(block)
    if path.is_symlink() or path.stat().st_size!=record['bytes'] or digest(path)!=record['sha256']:
        raise ValueError('Release archive differs from its pinned identity')
    return path


def plain_parents(path, root):
    current=path.parent
    while True:
        if current.exists():
            info=current.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&0x400 or not stat.S_ISDIR(info.st_mode):
                raise ValueError('Release input parent is not an ordinary directory')
        if current==root:break
        current=current.parent


def unpack(archive, record, output):
    output=output.resolve();output.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(archive) as bundle:
        entries=[n for n in bundle.namelist() if not n.endswith('/')]
        if len(entries)!=len(set(entries)) or set(entries)!=set(record['files']):raise ValueError('Release archive inventory differs')
        for name in entries:
            safe_name(name)
            if name.split('/')[0] not in {'native_builder','camera_support','sources','licenses'}:raise ValueError('Unexpected release input role')
            meta=bundle.getinfo(name);wanted=record['files'][name]
            if meta.file_size!=wanted['bytes'] or stat.S_ISLNK(meta.external_attr>>16):raise ValueError('Unsafe release archive entry')
            dest=output.joinpath(*name.split('/'));plain_parents(dest,output)
            if os.path.lexists(dest):
                info=dest.lstat()
                if not stat.S_ISREG(info.st_mode) or getattr(info,'st_file_attributes',0)&0x400 or digest(dest)!=wanted['sha256']:raise ValueError('Existing staged input differs; preserve it and use a fresh build tree')
                continue
            dest.parent.mkdir(parents=True,exist_ok=True)
            with bundle.open(name) as source,dest.open('xb') as target:shutil.copyfileobj(source,target)
            if digest(dest)!=wanted['sha256']:raise ValueError('Extracted release input hash differs')


def stage_max_uart2(record, supplied, cache, output):
    """Pull one immutable UART mirror from an exact, already public bundle."""
    archive = acquire(record, supplied, cache)
    name = 'service/max-uart2-v1/libascent_uart_mirror_tap.so'
    if set(record['files']) != {name}:
        raise ValueError('Unexpected UART dependency inventory')
    pin = record['files'][name]
    with zipfile.ZipFile(archive) as outer:
        variant = outer.read('variants/max.zip')
    with zipfile.ZipFile(io.BytesIO(variant)) as inner:
        payload = inner.read('payload/libascent_uart_mirror_tap.so')
    if len(payload) != pin['bytes'] or hashlib.sha256(payload).hexdigest() != pin['sha256']:
        raise ValueError('UART mirror differs from the reviewed asset')
    target = output / name
    plain_parents(target, output)
    if os.path.lexists(target):
        if target.is_symlink() or not target.is_file() or digest(target) != pin['sha256']:
            raise ValueError('Existing UART mirror differs')
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open('xb') as stream:
        stream.write(payload)


def stage_pyserial(root, cache):
    """Only the Windows serial backend and its license are shipped."""
    revision = '0e7634747568547b8a7f9fd0c48ed74f16af4b23'
    archive = acquire({
        'name': f'pyserial-{revision}.zip',
        'url': f'https://codeload.github.com/pyserial/pyserial/zip/{revision}',
        'bytes': 206709,
        'sha256': '66cd47a9f498e532d6461006939295117afdfcb89c7e71b1f153c755f1c7d55b',
    }, None, cache)
    pins = json.loads((root/'release/public-payload.json').read_bytes())['dependencies']['pyembed']
    with zipfile.ZipFile(archive) as source:
        for name in ('__init__.py', 'serialutil.py', 'serialwin32.py', 'win32.py', 'LICENSE.txt'):
            relative = 'serial/' + name
            data = source.read(f'pyserial-{revision}/' + (name if name == 'LICENSE.txt' else relative))
            if hashlib.sha256(data).hexdigest() != pins[relative]:
                raise ValueError('Unexpected serial dependency content')
            target = root/'pyembed'/relative
            plain_parents(target, root)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_symlink() or (target.exists() and digest(target) != pins[relative]):
                raise ValueError('Unexpected staged serial dependency')
            if not target.exists():
                with target.open('xb') as output:
                    output.write(data)


def stage_camera_qualification(root, output, records):
    """Bind unchanged archive tools to the separately reviewed Windows job receipt."""
    directory = output / 'native_builder/windows-x64'
    qualification = root / 'release/windows-camera-qualification.json'
    data = qualification.read_bytes()
    proof = json.loads(data)
    manifest_path = directory / 'manifest.json'
    manifest = json.loads(manifest_path.read_bytes())
    scripts = {p.name: digest(p) for p in (root / 'firmware/mode_a').glob('*.py')}
    runtime = {name: digest(root / 'runtime' / name) for name in (
        'firmware_builder.py', 'firmware_camera_support.py', 'firmware_native_backend.py',
        'caddx_firmware_variant.py', 'caddx_firmware_upgrade.py')}
    if (proof['schema'] != 'ascent.firmware.native_qualification.v1'
            or proof['platform'] != 'win32' or proof['builder_files'] != scripts
            or proof['runtime_files'] != runtime
            or proof['camera_archive_sha256'] != records['camera']['sha256']
            or proof['helper_sha256'] != manifest['files'][manifest['helper']]
            or proof['archive_sha256'] != records['native']['sha256']):
        raise ValueError('Windows camera qualification does not cover these inputs')
    for mode in ('targets', 'paired_targets'):
        if any(proof[mode][target]['passed'] is not True for target in ('z8', 'z40', 'hub')):
            raise ValueError('Incomplete Windows camera qualification')
    manifest['builder_files'] = scripts
    manifest['files']['qualification.json'] = hashlib.sha256(data).hexdigest()
    encoded = (json.dumps(manifest, sort_keys=True, indent=2) + '\n').encode()
    for name, content in [('qualification.json', data), ('manifest.json', encoded)]:
        pin = records['qualified_metadata'][name]
        if len(content) != pin['bytes'] or hashlib.sha256(content).hexdigest() != pin['sha256']:
            raise ValueError('Windows camera metadata differs from release pins')
    # Only the two metadata files in the fresh, verified extraction are superseded.
    (directory / 'qualification.json').write_bytes(data)
    manifest_path.write_bytes(encoded)


def stage(root, native=None, camera=None, cache=None, max_uart2=None):
    root=Path(root).resolve();records=json.loads((root/'release/dependencies.json').read_text())
    cache=Path(cache) if cache else root/'.stage/downloads'
    stage_pyserial(root, cache)
    output=root/'runtime/device_tools'
    for key,supplied in [('native',native),('camera',camera)]:unpack(acquire(records[key],supplied,cache),records[key],output)
    stage_max_uart2(records['max_uart2'], max_uart2, cache, output)
    scripts=root/'firmware/mode_a';staged=output/'mode_a';staged.mkdir(exist_ok=True)
    stage_camera_qualification(root, output, records)
    native_manifest=json.loads((output/'native_builder/windows-x64/manifest.json').read_text())
    actual={p.name:digest(p) for p in scripts.glob('*.py')}
    if actual!=native_manifest['builder_files']:raise ValueError('Public camera source differs from qualified scripts')
    for name,wanted in actual.items():
        target=staged/name
        if target.exists():
            if target.is_symlink() or digest(target)!=wanted:raise ValueError('Staged camera source differs')
        else:shutil.copy2(scripts/name,target)
    return {'native_tools':'verified','camera_files':19,'source_images_required':False,'wsl_required':False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--native-archive',type=Path)
    parser.add_argument('--camera-archive',type=Path)
    parser.add_argument('--max-uart2-archive',type=Path)
    parser.add_argument('--cache',type=Path)
    args=parser.parse_args()
    print(json.dumps(stage(args.root,args.native_archive,args.camera_archive,args.cache,args.max_uart2_archive)))


if __name__=='__main__':main()
