"""Compile a single-costume panel candidate."""
from pathlib import Path
import argparse
import hashlib
import re
import shutil
import subprocess
import json
import sys

from prepare_returns import prepare

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'tools'))
from panel_image_privacy import check_panel_image

BOARD = 'esp32:esp32:esp32s3:FlashMode=dio,FlashSize=8M,PartitionScheme=default_8MB,PSRAM=disabled'
CLI = '/mnt/c/Program Files/Arduino IDE/resources/app/lib/backend/resources/arduino-cli.exe'
CAPACITY = 1852688

def win(path):
    return subprocess.check_output(['wslpath','-w',str(path)],text=True).strip()

# Historical header and bridge pins live in the frozen private panel inputs.
WORKSPACE = HERE.parents[2]
if WORKSPACE.name == 'tasks':
    WORKSPACE = WORKSPACE.parent
TRACKER_REPOSITORY = WORKSPACE / 'projects' / 'panel-inputs'
NIGHTWITCH_REPOSITORY = WORKSPACE / 'tasks' / 'nightwitch-panel-1'
# Fetch private Nightwitch refs/heads/canon and refs/heads/feature/live-menu-wipes-r613.
INTRO_BLOB = 'e8b084f6d6337240ef69030f1ff19f173071136d'  # canon runtime/default.m1v
DECODER_REVISION = '0fbe9d5293044850cee74ddf5ba70201821b9571'
TRACKER_REVISION = '1dabde1f82c218816436b87bf9773b0b3a4c6270'


def tracker_headers(repository, sketch, library):
    # Read committed inputs only, independent of the active Tracker checkout.
    library.mkdir()
    for folder, target, files in (
        ('max_panel', sketch, ('TrackerRadio.h', 'TrackerReport.h', 'StationMslMenu.h',
                               'Joystick.h', 'PanelFields.h')),
        ('MatcWire', library, ('MatcChoice.h', 'MatcChoiceNvs.h', 'MatcFrame.h', 'MatcPanel.h',
                               'MatcSourceList.h', 'MatcWire.h', 'library.properties')),
    ):
        for name in files:
            blob = f'{TRACKER_REVISION}:firmware/{folder}/{name}'
            (target/name).write_bytes(subprocess.check_output(['git','-C',str(repository),'show',blob]))


def blob(repo, revision, name):
    return subprocess.check_output(['git', '-C', str(repo), 'cat-file', 'blob', revision+':'+name])


def decoder(nightwitch, sketch):
    data = blob(nightwitch, DECODER_REVISION, 'panel/max_idle/pl_mpeg.h')
    if hashlib.sha256(data).hexdigest() != '847f0fa3f5526efed1e5417bbd5e42d3112f621c3c6e8b03476d0374d195201e':
        raise ValueError('Unexpected decoder revision')
    (sketch/'pl_mpeg.h').write_bytes(data)


def stage(work, costume, tracker, nightwitch):
    if costume not in ('C01','C02'):
        raise ValueError('Unsupported costume')
    sketch = work/'max_idle'
    sketch.mkdir()
    sources = HERE/'max_idle'
    expected = set('''
        BootGate.h BuildReceipt.h C01Media.h C02Media.h Decoder.c Decoder.h
        DisplayLines.h OptionsStore.h PanelOptions.h FactoryRequest.h JoystickProfile.h MenuFont.h NicWire.h PanelDisplay.h
        PanelActions.h PanelMenus.h PanelPairing.h PairingRadio.h PanelStatus.h StatusWire.h Timeline.h TrackerProvider.h
        Wordmark.h max_idle.ino
    '''.split())
    if {p.name for p in sources.iterdir()} != expected:
        raise ValueError('Shared sketch file list changed')
    for source in sorted(sources.iterdir()):
        if source.is_symlink() or not source.is_file() or source.suffix not in ('.ino','.c','.h'):
            raise ValueError('Unexpected sketch input '+source.name)
        if source.name in ('C01Media.h','C02Media.h') and source.name != costume+'Media.h':
            continue
        shutil.copy2(source, sketch)
    decoder(nightwitch, sketch)
    tracker_headers(tracker, sketch, work/'MatcWire')

    (sketch/'SelectedMedia.h').write_text(f'#include "{costume}Media.h"\n')
    if costume=='C02':
        # Pinned Tracker media digests. Consume artwork only, never its application.

        for name,digest in {
            'TrackerIntro':'fa7d33e3ba495974deae6d9e6eb2046873b9f00ed448cec64e58b6a9e4db07fd',
            'TrackerTitle':'d8595aae911da5eb93407e9a2decaa2332cd225fa8aba2347404112e97f291df',
            'TrackerPortrait':'786f0361ef52403d41d7f414d3d510bcd8b40f548bdedab01933c722cfd3b72c',
            'IdleArt':'d7aa017282ebd6134807912b0446982e5bef5f6fea58f2447953441aafc73005',
            'MaxPanelIdle':'7351fed1ca5e1553269b95633951899bc8771d2f5bc4bcfebd5db2d606ab69d4',
        }.items():
            data=blob(tracker, TRACKER_REVISION, 'firmware/max_panel/'+name+'.h')
            if hashlib.sha256(data).hexdigest()!=digest:
                raise ValueError('Unexpected C02 asset '+name)
            (sketch/(name+'.h')).write_bytes(data)
        video=bytes(int(x,16) for x in re.findall(rb'0x(..)',(sketch/'TrackerIntro.h').read_bytes()))
    else:
        base=work/'bank'
        base.mkdir()
        for name in ('index.json','video.bin'):
            (base/name).write_bytes(blob(nightwitch, DECODER_REVISION,
                'artifacts/max-panel-standalone-r6.4/assets/'+name))
        intro = subprocess.check_output(['git', '-C', str(nightwitch), 'cat-file', 'blob', INTRO_BLOB])
        if hashlib.sha256(intro).hexdigest() != '9fc6bd0ad1a05e47afa91cc3daabe1572ff5c084e888bb28019a7a6d82417f2d':
            raise ValueError('C01 opening failed verification')
        (base/'default-intro.m1v').write_bytes(intro)
        (sketch/'Rest.h').write_bytes(blob(nightwitch,DECODER_REVISION,'panel/max_idle/Rest.h'))
        assets=prepare(base,work/'assets')
        shutil.copy2(assets/'ClipIndex.h',sketch)
        video=(assets/'video.bin').read_bytes()
        with (sketch/'VideoData.h').open('w') as f:
            f.write('static const uint8_t videoData[] = {\n')
            for pos in range(0,len(video),64):
                f.write(','.join(map(str,video[pos:pos+64]))+',\n')
            f.write('};\n')
    return sketch, video


def main(nightwitch, costume, output, tracker, arduino_root):
    root = arduino_root.resolve(strict=True)
    config = root / 'arduino-cli.yaml'
    directories = json.loads(config.read_text(encoding='utf-8'))['directories']
    for name in ('data', 'downloads', 'user'):
        expected = (root / name).resolve(strict=True)
        if expected.parent != root or directories[name] != win(expected):
            raise ValueError('Use a dedicated Arduino directory for each toolchain input')
    work = root / 'stage'
    work.mkdir()
    sketch, video = stage(work, costume, tracker, nightwitch)
    subprocess.run([CLI,'compile','--config-file',win(config),'--fqbn',BOARD,'--library',win(work/'MatcWire'),'--build-path',win(work/'build'),
                    '--output-dir',win(work/'out'),win(sketch)],cwd=work,check=True)
    app=(work/'out/max_idle.ino.bin').read_bytes()
    if len(app)<240 or app[0]!=233 or app[12:14]!=b'\x09\x00' or app[23]!=1:
        raise ValueError('Unexpected ESP32-S3 image format')
    if hashlib.sha256(app[:-32]).digest()!=app[-32:] or len(app)>CAPACITY:
        raise ValueError('Invalid image digest or panel capacity exceeded')
    elf = (work/'build/max_idle.ino.elf').read_bytes()
    if app[176:208] != hashlib.sha256(elf).digest() or app.count(video)!=1:
        raise ValueError('Firmware does not match the ELF or selected media')
    check_panel_image(app)
    out=output
    if out.exists():
        if out.read_bytes()!=app:
            raise FileExistsError('Refusing to replace a different panel build')
    else:
        with out.open('xb') as f:f.write(app)
    print(len(app),hashlib.sha256(app).hexdigest(),out,flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--nightwitch',type=Path,default=NIGHTWITCH_REPOSITORY)
    parser.add_argument('--costume',choices=['C01','C02'],default='C01')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--tracker',type=Path,default=TRACKER_REPOSITORY)
    parser.add_argument('--arduino-root',type=Path,default=Path('/mnt/c/Temp/ACPanel'))
    args=parser.parse_args()
    main(args.nightwitch,args.costume,args.output,args.tracker,args.arduino_root)
