"""Verify media inside an AC+ publish against the sibling panel and canon checkouts.

Run on a Unix host with gcc and g++ using the publish directory as the argument.
The probe reads the actual packed clip tables. No device or firmware writes.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
TASKS = HERE.parents[1]
CLIPS = {'default': (0, 90), 'default-wait': (25, 80), 'default-release': (26, 47),
         'default-idle': (1, 150), 'tracker': (0, 90)}
PIXELS = 160 * 80 * 3


def unique(data, part):
    offset = data.find(part)
    if offset < 0 or data.find(part, offset + 1) >= 0:
        raise ValueError('Missing or ambiguous firmware section')
    return offset


def unpack_default(image, first_clip):
    # ESP32 little endian arrays in the MAX Default build, ClipIndex.h.
    pool = unique(image, first_clip)
    lengths = [90] + [150]*9 + [190] + [150]*14 + [80, 47, 85, 75, 315]
    table = unique(image, struct.pack('<30I', *lengths))
    clips = table + 30 * 4
    segments = clips + 30 * 4
    result = {}
    for name, (number, frames) in CLIPS.items():
        if name == 'tracker':
            continue
        if lengths[number] != frames:
            raise ValueError(name)
        first, count = struct.unpack_from('<HH', image, clips + 4*number)
        if not count or first + count > 203:
            raise ValueError('Invalid segment range')
        parts = []
        for i in range(first, first + count):
            offset, size = struct.unpack_from('<II', image, segments + 8*i)
            if not size or pool + offset + size > table:
                raise ValueError('Invalid media offset')
            parts.append(image[pool + offset:pool + offset + size])
        result[name] = b''.join(parts)
    return result


def compile_probe(build, mode):
    tracker = mode == 'tracker'
    # Reuse the product sketch and its fixed private inputs for both probes.
    import sys
    sys.path.insert(0, str(HERE.parent/'firmware/front_panel'))
    from build import stage, TRACKER_REPOSITORY, NIGHTWITCH_REPOSITORY
    work = build / (mode + '-probe')
    work.mkdir()
    source, _ = stage(work, 'C02' if tracker else 'C01', TRACKER_REPOSITORY, NIGHTWITCH_REPOSITORY)
    obj = build / 'decoder.o'
    exe = build / mode
    subprocess.run(['gcc', '-O2', '-c', source/'Decoder.c', '-o', obj], check=True)
    subprocess.run(['g++', '-std=c++17', '-O2', '-I', source, '-D'+mode.upper(),
                    HERE/'panel_playback.cpp', obj, '-lm', '-o', exe], check=True)
    return exe


def subtitle(rgb):
    return b''.join(rgb[(y*160+94)*3:(y*160+140)*3] for y in range(59,70))


def personalized(fw, mode):
    action = 'network' if mode == 'default' else 'previous'
    peer = None if mode == 'default' else bytes([2, 3, 4, 5, 6, 7]).hex(':').upper()
    with tempfile.TemporaryDirectory() as folder, \
            patch.object(fw.local_settings, 'save_root', return_value=Path(folder)), \
            patch.object(fw.local_settings, 'config_root', return_value=Path(folder)):
        if mode == 'default':
            fw.local_settings.set_panel_assignment(mode, 'up', action)
        result = fw.build(mode, partner=peer)
        assert result['bindings']['up'] == action
        image = fw.transfer_image(mode, result['sha256'], partner=peer)
        assert image != fw._reviewed_template(mode)
        return image


def check_transitions(pictures):
    opening = pictures['default']
    wait, release, idle = (pictures['default-' + key] for key in ('wait', 'release', 'idle'))
    # Allow compression noise at the separate opening and neutral wait encodes.
    assert sum(abs(x-y) for x, y in zip(opening[-1], wait[0])) < 3 * PIXELS
    assert wait[0] == wait[-1] == release[0]
    assert wait[22] != wait[0]
    for index, frame in enumerate(wait):
        if index <= 9 or index >= 39:  # Timeline.h neutralTitle
            assert sum(abs(x-y) for x, y in zip(frame, release[0])) < 3 * PIXELS, index
    assert idle[0] == idle[-1]
    # Only the top right wordmark and signal bars change at the idle cut.
    assert release[-1] != idle[0]
    for y in range(80):
        region = slice(y*480, y*480 + (96 if y < 22 else 160)*3)
        assert release[-1][region] == idle[0][region], y

    tracker = pictures['tracker']
    # Pin the reviewed TRACKER bitmap including the background around the letters.
    expected = 'a291f39a0451aa9fd2ee7cc3a781d755c7831e955f5d657be46df6e6c648f4ae'
    for index, frame in enumerate(tracker[:170]):
        assert hashlib.sha256(subtitle(frame)).hexdigest() == expected, index
    assert tracker[89] == tracker[90] == tracker[169] == tracker[170]
    assert tracker[113] != tracker[90]
    assert 0 < sum(tracker[186]) < sum(tracker[170])
    assert not any(tracker[-1])


def verify(publish):
    import sys
    sys.path.insert(0, str(publish/'runtime'))
    import front_panel_firmware as fw
    assert Path(fw.__file__).resolve().parent == (publish/'runtime').resolve()
    canon = TASKS/'nightwitch-canon/runtime'
    manifest = json.loads((canon/'manifest.json').read_text())['clips']
    files = {}
    for name, (_, frames) in CLIPS.items():
        row = manifest[name]
        assert (row['width'],row['height'],row['fps'],row['frames']) == (160,80,25,frames)
        files[name] = (canon/row['file']).read_bytes()
        assert hashlib.sha256(files[name]).hexdigest() == row['sha256']
    default, tracker = (personalized(fw, mode) for mode in ('default','tracker'))
    assert files['default'] not in tracker and files['tracker'] not in default
    packed = unpack_default(default, files['default'])
    start = unique(tracker, files['tracker'])
    packed['tracker'] = tracker[start:start+len(files['tracker'])]
    pictures = {}
    with tempfile.TemporaryDirectory() as folder:
        probes = {mode: compile_probe(Path(folder), mode) for mode in ('default','tracker')}
        for name, (number, frames) in CLIPS.items():
            assert packed[name] == files[name], name
            exe = probes[name.split('-')[0]]
            rgb = subprocess.run([exe, str(number), str(frames)], input=packed[name],
                                 stdout=subprocess.PIPE, check=True).stdout
            assert len(rgb) == PIXELS*(frames + (113 if name=='tracker' else 0))
            pictures[name] = [rgb[i:i+PIXELS] for i in range(0,len(rgb),PIXELS)]
            print(name, frames, hashlib.sha256(rgb).hexdigest())
    check_transitions(pictures)
    return pictures


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Assertions required')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('publish', type=Path)
    verify(parser.parse_args().publish)
    print('Default transitions and Tracker subtitle, blink and fade passed')
