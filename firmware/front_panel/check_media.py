"""Compile the staged decoder and exercise the single-costume media banks on a host."""
import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from build import HERE, TRACKER_REPOSITORY, NIGHTWITCH_REPOSITORY, stage
from verify_costumes import verify


def check(args):
    with TemporaryDirectory() as temp:
        root = Path(temp)
        for costume, test in [('C01', 'test_packed_idle'), ('C02', 'test_c02_media')]:
            work = root / costume
            work.mkdir()
            sketch, video = stage(work, costume, args.tracker, args.nightwitch)
            if args.images and (args.images / (costume + '.bin')).read_bytes().count(video) != 1:
                raise ValueError('Expected one copy of the selected opening or media pool')
            if (sketch / ('C02Media.h' if costume == 'C01' else 'C01Media.h')).exists():
                raise ValueError('Unselected media adapter present')
            obj = work / 'decoder.o'
            subprocess.run(['gcc', '-O2', '-c', sketch/'Decoder.c', '-o', obj], check=True)
            exe = work / test
            subprocess.run(['g++', '-std=c++17', '-O2', '-I', work, '-I', sketch,
                            HERE/(test+'.cpp'), obj, '-lm', '-o', exe], check=True)
            command = [exe, work/'assets/video.bin'] if costume == 'C01' else [exe]
            result = subprocess.run(command, check=True, stdout=subprocess.PIPE)
            if costume == 'C02' and len(result.stdout) != 90*160*80*3:
                raise ValueError('Unexpected C02 opening length')
            print(costume, 'native decoder and media checks passed')
        if args.images:
            verify(args.images/'C01.bin', args.images/'C02.bin',
                   root/'C01/assets/video.bin', root/'C02/max_idle')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tracker', type=Path, default=TRACKER_REPOSITORY)
    parser.add_argument('--nightwitch', type=Path, default=NIGHTWITCH_REPOSITORY)
    parser.add_argument('--images', type=Path)
    check(parser.parse_args())
