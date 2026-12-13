#!/usr/bin/env bash
# Build a review-only loop from the approved reclining drawing.
set -euo pipefail
src=$(cd "$(dirname "$0")" && pwd)
key=${1:?Supply the approved C01 or C02 recline}
out=${2:?Supply a fresh MP4 output path}
test ! -e "$out"
mode=()
case "$(sha256sum < "$key" | cut -d' ' -f1)" in
  4c8e832230135188acaf2e4f53ee042754b103fea7d18f9b9746493d52e2d21a) ;;
  c31ba3d40c866258b6463aaafb9ca11d73da3a65a12ac14e2e25e9181c7cca19) mode=(mild);;
  *) exit 2;;
esac
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
g++ -O2 -std=c++17 -Wall -Wextra -Werror "$src/wild_tap.cpp" $(pkg-config --cflags --libs cairo) -o "$tmp/draw"
"$tmp/draw" "$key" "${mode[@]}" | ffmpeg -v error -f rawvideo -s 1774x887 -pixel_format bgr0 -framerate 25 -i - \
    -vf 'scale=160:80:flags=area,format=rgb24' -f rawvideo "$tmp/native"
python3 - "$tmp/native" "${mode[@]}" <<'PY'
import hashlib, sys
import numpy as np
f = np.memmap(sys.argv[1], dtype='uint8', mode='r+').reshape(140,80,160,3)
f &= np.array([248,252,248], dtype=np.uint8)
changed = (f != f[0]).any(axis=3)
assert not changed[:12].any() and not changed[-12:].any()
assert changed[:,65:76,30:46].any() and changed[:,25:30,30:44].any()
changed[:,64:77,28:47] = False
if len(sys.argv)==3:
    assert changed[:,5:40,14:47].sum(axis=(1,2)).max()>220
    changed[:,0:43,10:50] = False
else:
    changed[:,23:31,28:45] = False
assert not changed.any(), 'Unexpected movement outside face and free hand'
print('Native frames',hashlib.sha256(f).hexdigest())
f.flush()
PY
ffmpeg -v error -n -f rawvideo -s 160x80 -pixel_format rgb24 -framerate 25 -i "$tmp/native" \
    -vf 'scale=960:480:flags=neighbor' -an -c:v libx264 -crf 12 -pix_fmt yuv420p -movflags +faststart "$out"
sha256sum "$out"
