"""Build one offline review file from the actual staged media and firmware candidates."""
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import base64
import hashlib
import json
import subprocess
from build import HERE, stage, TRACKER_REPOSITORY, NIGHTWITCH_REPOSITORY
from verify_costumes import verify
from motion_audit import audit


def decode(root, costume, args):
    work = root / costume
    work.mkdir()
    sketch, _ = stage(work, costume, args.tracker, args.nightwitch)
    obj = work / 'decoder.o'
    exe = work / 'render'
    subprocess.run(['gcc','-O2','-c',sketch/'Decoder.c','-o',obj],check=True)
    subprocess.run(['g++','-O2','-std=c++17','-I',sketch,HERE/'review.cpp',obj,'-o',exe],check=True)
    result = subprocess.run([exe],capture_output=True,check=True)
    segments = [tuple(map(int,line.split())) for line in result.stderr.decode().splitlines()]
    return audit(result.stdout, segments)


def render(root, costume, args):
    pixels, parts, report = decode(root, costume, args)
    if parts[-1]['b'] > 1792:
        raise ValueError('Review atlas capacity exceeded')
    print(costume, json.dumps(report))
    atlas = subprocess.run(['ffmpeg','-loglevel','error','-f','rawvideo','-pixel_format','rgb24',
                            '-video_size','160x80','-i','pipe:0','-vf','tile=32x56','-frames:v','1',
                            '-c:v','png','-f','image2pipe','pipe:1'],input=pixels,
                           stdout=subprocess.PIPE,check=True).stdout
    digest = hashlib.sha256((args.images/(costume+'.bin')).read_bytes()).hexdigest()
    return dict(parts=parts,audit=report,hash=digest,src='data:image/png;base64,'+base64.b64encode(atlas).decode())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tracker',type=Path,default=TRACKER_REPOSITORY)
    parser.add_argument('--nightwitch',type=Path,default=NIGHTWITCH_REPOSITORY)
    parser.add_argument('--images',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        banks = [render(root,c,args) for c in ('C01','C02')]
        verify(args.images/'C01.bin',args.images/'C02.bin',root/'C01/assets/video.bin',root/'C02/max_idle')
        html = (HERE/'review.html').read_text().replace('__BANKS__',json.dumps(banks))
        with args.output.open('x', encoding='utf-8') as stream:
            stream.write(html)
