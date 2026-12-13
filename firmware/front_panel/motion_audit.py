"""Inspect exact RGB565 playback without making a judgment about art approval."""
import hashlib
import numpy as np


def audit(raw, segments):
    frames = np.frombuffer(raw, dtype=np.uint8).reshape((-1, 80, 160, 3))
    pixels = frames & np.array([248, 252, 248], dtype=np.uint8)
    seen = {}
    clips = []
    parts = []
    ids = set()
    offset = 0
    start = 0
    for clip, length in segments:
        if clip in ids or length <= 0 or start + length > len(frames):
            raise ValueError('Invalid clip boundaries')
        ids.add(clip)
        block = pixels[start:start+length]
        start += length
        label = {0:'Opening',25:'Wait',26:'Release'}.get(clip)
        if label is None:
            digest = hashlib.sha256(block).hexdigest()
            if digest in seen:
                seen[digest]['aliases'].append(clip)
                continue
            label = f'Idle {clip:02}'
            delta = np.abs(np.diff(block.astype(np.int16), axis=0)).sum(axis=(1,2,3))
            peak = int(delta.argmax()+1) if len(delta) else 0
            seen[digest] = dict(id=clip, aliases=[], sha256=digest, peak=peak,
                                peakChange=int(delta.max()) if peak else 0,
                                movingFrames=int(np.count_nonzero(delta)))
        parts.append(dict(label=label, a=offset, b=offset+length))
        clips.append(block)
        offset += length
    if start != len(frames) or not seen or [p['label'] for p in parts[:3]] != ['Opening','Wait','Release']:
        raise ValueError('Expected opening, wait, release and idle actions')
    actions = list(seen.values())
    transitions = []
    for i, tail in enumerate(clips[3:]):
        for j, head in enumerate(clips[3:]):
            change = np.abs(tail[-1].astype(np.int16)-head[0])
            transitions.append(dict(source=actions[i]['id'], target=actions[j]['id'],
                                    changedPixels=int(np.any(change, axis=2).sum()),
                                    change=int(change.sum())))
    return np.concatenate(clips).tobytes(), parts, dict(actions=actions, transitions=transitions,
        idleFrames=offset-parts[3]['a'])
