"""Pack only C01 opening, wait, release and compatible idle clips."""
from pathlib import Path
import argparse
import hashlib
import json
import re

def prepare(base, output):
    index = json.loads((base / 'index.json').read_text())
    all_video = (base / 'video.bin').read_bytes()
    clips = [all_video[offset:offset + length] for offset, length in index['clips']]
    if hashlib.sha256(clips[0]).hexdigest() != 'f2f919da8bad33897fecd7372102900eb3e16fa20bc97e34da9bd9451f19d789':
        raise ValueError('Unexpected base opening in panel bank')
    if len(clips) != 27 or len(index["frames"]) != 27:
        raise ValueError("Unexpected panel bank layout")
    clips[0] = (base / 'default-intro.m1v').read_bytes()
    frame_counts = index['frames'].copy()
    # Keep stable IDs for loading and menus while excluding unselected video.
    # The ten selected actions share the same neutral endpoint.
    selected = {0, 1, 2, 3, 4, 5, 6, 7, 9, 12, 13, 25, 26}
    for i in range(len(clips)):
        if i not in selected:
            clips[i] = clips[1]
            frame_counts[i] = frame_counts[1]
    pool = bytearray()
    seen = {}
    segments = []
    entries = []
    max_copy = 0
    for clip in clips:
        first = len(segments)
        # Large clips stay directly addressable in flash. Small clips can use shared pictures.
        pieces = re.split(b'(?=\x00\x00\x01\x00)', clip) if len(clip) <= 53000 else [clip]
        for piece in filter(None, pieces):
            offset = seen.get(piece)
            if offset is None:
                offset = len(pool)
                pool.extend(piece)
                seen[piece] = offset
            if len(segments) > first and sum(segments[-1]) == offset:
                segments[-1][1] += len(piece)
            else:
                segments.append([offset, len(piece)])
        count = len(segments) - first
        assert b''.join(pool[o:o+n] for o, n in segments[first:]) == clip
        if count > 1:
            max_copy = max(max_copy, len(clip))
        entries.append((first, count))

    def table(rows):
        return '{' + ','.join('{%d,%d}' % tuple(row) for row in rows) + '}'
    output.mkdir(parents=True, exist_ok=True)
    (output / 'video.bin').write_bytes(pool)
    (output / 'ClipIndex.h').write_text(
        '#pragma once\n#include <stdint.h>\n'
        'struct Segment { uint32_t offset, size; };\n'
        'struct Clip { uint16_t first, count; };\n'
        f'constexpr Segment segments[]={table(segments)};\n'
        f'constexpr Clip clips[]={table(entries)};\n'
        f'constexpr unsigned clipScratchBytes={max_copy};\n'
        + 'constexpr unsigned clipFrames[]={' + ','.join(map(str, frame_counts)) + '};\n')
    print(f'{len(clips)} clips, {len(pool)} stored bytes, {len(segments)} segments, {max_copy} scratch bytes')
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('base', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    prepare(args.base, args.output)
