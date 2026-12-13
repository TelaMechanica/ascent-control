"""Check both candidate binaries against the actual media used to build them."""
import argparse
from pathlib import Path
import re
import struct


def words(header, symbol):
    body = header.split(symbol, 1)[1].split('=', 1)[1].split(';', 1)[0]
    values = list(map(int, re.findall(r'\d+', body)))
    return struct.pack(f'<{len(values)}H', *values)


def verify(c01, c02, pool, tracker):
    apps = [c01.read_bytes(), c02.read_bytes()]
    art = (tracker / 'IdleArt.h').read_text()
    title = (tracker / 'TrackerIntro.h').read_bytes()
    for name, payload, expected in [
        ('C01 video', pool.read_bytes(), [1, 0]),
        ('C02 title', bytes(int(x, 16) for x in re.findall(rb'0x(..)', title)), [0, 1]),
        ('C02 rest', words(art, 'idleRest'), [0, 1]),
        ('C02 patches', words(art, 'idlePatchWords'), [0, 1]),
    ]:
        counts = [app.count(payload) for app in apps]
        if counts != expected:
            raise ValueError(f'{name} occurrences {counts}, expected {expected}')
        print(name, len(payload), counts)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('c01', 'c02', 'pool', 'tracker'):
        parser.add_argument(arg, type=Path)
    verify(**vars(parser.parse_args()))
