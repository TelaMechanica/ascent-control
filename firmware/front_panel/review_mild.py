"""Export a single minute of C01 idle from the same bank as a supplied build."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import tempfile

from build import TRACKER_REPOSITORY, NIGHTWITCH_REPOSITORY
from review import decode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tracker', type=Path, default=TRACKER_REPOSITORY)
    parser.add_argument('--nightwitch', type=Path, default=NIGHTWITCH_REPOSITORY)
    parser.add_argument('image', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        pixels, parts, report = decode(root, 'C01', args)
        pool = (root/'C01/assets/video.bin').read_bytes()
        if args.image.read_bytes().count(pool) != 1:
            raise ValueError('Candidate does not contain the staged C01 bank')
    ids = {action['id'] for action in report['actions']}
    if ids != {1,2,3,4,5,6,7,9,12,13} or report['idleFrames'] != 1500:
        raise ValueError('Expected ten distinct Gen 1 slots')
    if any(t['changedPixels'] for t in report['transitions']):
        raise ValueError('Idle endpoints differ')
    idle = pixels[parts[3]['a']*160*80*3:]
    subprocess.run(['ffmpeg', '-v', 'error', '-n', '-f', 'rawvideo', '-s', '160x80',
                    '-pixel_format', 'rgb24', '-framerate', '25', '-i', 'pipe:0',
                    '-vf', 'scale=960:480:flags=neighbor', '-an', '-c:v', 'libx264',
                    '-crf', '12', '-pix_fmt', 'yuv420p', '-movflags', '+faststart',
                    args.output], input=idle, check=True)
    print('Matching transitions', len(report['transitions']))
    print('Native', hashlib.sha256(idle).hexdigest())
    print('Review', hashlib.sha256(args.output.read_bytes()).hexdigest())


if __name__ == '__main__':
    main()
