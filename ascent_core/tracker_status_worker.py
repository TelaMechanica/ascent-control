"""Bounded Tracker observation. Runs on the receiver and validates again on the host."""
import json
import math
import os
from pathlib import Path
import re
import stat
import time

ROOT = Path('/usrdata/ascent/widgets/tracker')
RUNTIME = Path('/tmp/ascent-tracker')
LIMIT = 256 * 1024


def sources(doc, now):
    if not isinstance(doc, dict):
        raise ValueError()
    stamp = doc.get('observed_at')
    if type(stamp) not in (float, int) or abs(stamp) > 1e12 or not math.isfinite(stamp):
        raise ValueError()
    age = now - stamp
    if not 0 <= age <= 5:
        return 'stale', []
    if doc.get('schema') == 'ascent.tracker.waiting-for-clock.v1':
        return 'waiting_for_clock', []
    rows = doc.get('sources')
    if doc.get('schema') != 'ascent.tracker.sources.v1' or not isinstance(rows, list) or len(rows) > 100:
        raise ValueError()
    seen, output = set(), []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError()
        key, name, protocol, elapsed = (row.get(k) for k in ('id', 'name', 'protocol', 'last_seen_seconds'))
        if (type(key) is not int or not 1 <= key <= 0xffffffff or key in seen or
                not isinstance(name, str) or len(name) > 128 or protocol not in ('cot', 'mav', 'crsf') or
                type(elapsed) is not int or not 0 <= elapsed < 90):
            raise ValueError()
        seen.add(key)
        if elapsed + int(age) < 90:
            output.append(dict(id=key, name=name, protocol=protocol, last_seen_seconds=elapsed + int(age)))
    return 'observed', output


def panel_summary(data):
    if 'status_only' in data:
        item = data['status_only']
        if type(item['ready']) is not bool or type(item['linked']) is not bool or (item['linked'] and not item['ready']):
            raise ValueError()
        return dict(pairing='unknown', linked=item['linked'] if item['ready'] else None)
    saved = data['saved_state']
    if (saved not in ('absent', 'valid', 'unavailable') or (saved == 'valid') != bool(data['saved'])
            or type(data['linked']) is not bool or (data['linked'] and not data['effective'])):
        raise ValueError()
    return dict(pairing='configured' if data['effective'] else
                {'valid': 'saved', 'absent': 'none', 'unavailable': 'unknown'}[saved], linked=data['linked'])


def panel():
    import sys
    unknown = dict(pairing='unknown', linked=None)
    try:
        if not (RUNTIME / 'panel-reply.sock').is_socket():
            return unknown
        host = (ROOT / 'station-settings/current/host').resolve(strict=True)
        if not host.is_relative_to(ROOT) or (host / 'panel_station.py').is_symlink():
            return unknown
        sys.path.append(str(host))
        import panel_station
        if hasattr(panel_station, 'read_pairing'):
            return panel_summary(panel_station.read_pairing())
        if hasattr(panel_station, 'read_panel_status'):
            return panel_summary({'status_only': panel_station.read_panel_status()})
        return dict(pairing='legacy', linked=None)
    except Exception:
        # Optional radio readback must never suppress the independent source list.
        return unknown


def bounded(path, limit):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError()
    with path.open('rb') as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError()
    return data


def observe():
    if ROOT.resolve() != ROOT or RUNTIME.resolve() != RUNTIME:
        raise ValueError()
    pid = bounded(RUNTIME / 'bridge.pid', 16).strip()
    if not re.fullmatch(rb'[1-9][0-9]{0,7}', pid):
        raise ValueError()
    proc = Path('/proc') / pid.decode()
    def check():
        if ((proc / 'exe').resolve(strict=True) != ROOT / 'python/bin/python3.11' or
                os.fsencode(ROOT / 'host/receiver_ingress.py') not in bounded(proc / 'cmdline', 8192).split(b'\0')):
            raise ValueError()
    check()
    result = panel()
    try:
        doc = json.loads(bounded(RUNTIME / 'status.json', LIMIT))
        result['state'], result['sources'] = sources(doc, time.time())
    except (OSError, ValueError, RecursionError):
        result.update(state='unavailable', sources=[])
    check()
    return result


def validate(result):
    if (not isinstance(result, dict) or set(result) != {'state', 'sources', 'pairing', 'linked'} or
            result['state'] not in ('observed', 'waiting_for_clock', 'unavailable', 'stale') or
            result['pairing'] not in ('unknown', 'legacy', 'none', 'saved', 'configured') or
            (result['linked'] is not None and type(result['linked']) is not bool) or
            (result['pairing'] == 'legacy' and result['linked'] is not None) or
            (result['linked'] and result['pairing'] in ('none', 'saved')) or
            (result['state'] != 'observed' and result['sources'] != [])):
        raise ValueError()
    _, rows = sources(dict(schema='ascent.tracker.sources.v1', observed_at=0, sources=result['sources']), 0)
    return dict(result, sources=rows, ok=True)


if __name__ == '__main__':
    print(json.dumps(observe(), allow_nan=False))
