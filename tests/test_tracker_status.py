from pathlib import Path

import pytest

from ascent_core import tracker_inventory as inventory, tracker_status_worker as worker


def test_source_age_uses_receiver_clock_and_drops_expired_tracks():
    assert Path(worker.__file__).stat().st_size <= 8192
    rows = [dict(id=i+1, name='Fixture', protocol=p, last_seen_seconds=i)
            for i, p in enumerate(('cot', 'crsf', 'mav'))]
    doc = dict(schema='ascent.tracker.sources.v1', observed_at=1000, sources=rows)
    state, items = worker.sources(doc, 1002)
    assert state == 'observed' and [r['last_seen_seconds'] for r in items] == [2, 3, 4]
    rows[0]['last_seen_seconds'] = 89
    assert len(worker.sources(doc, 1002)[1]) == 2
    assert worker.sources(doc, 1006) == ('stale', [])
    assert worker.sources(doc, 999) == ('stale', [])
    assert worker.sources(dict(doc, sources=[]), 1000) == ('observed', [])
    assert worker.sources(dict(doc, schema='ascent.tracker.waiting-for-clock.v1'), 1000) == ('waiting_for_clock', [])
    with pytest.raises(ValueError):
        worker.sources(dict(doc, sources=rows*2), 1000)


def test_saved_is_not_live_and_legacy_does_not_claim_link_loss():
    peer = dict(saved_state='valid', saved='fixture', effective=None, linked=False)
    assert worker.panel_summary(peer) == {'pairing': 'saved', 'linked': False}
    assert worker.panel_summary(dict(peer, effective='fixture', linked=True))['linked'] is True
    with pytest.raises(ValueError):
        worker.panel_summary(dict(peer, linked=True))
    assert worker.panel_summary(dict(status_only=dict(ready=False, linked=False)))['linked'] is None
    result = dict(pairing='legacy', linked=None, state='observed', sources=[])
    assert worker.validate(result)['ok']
    for changes in (dict(linked=True), dict(state='other'), dict(extra=1), dict(linked=1)):
        with pytest.raises(ValueError):
            worker.validate(dict(result, **changes))


def test_status_projection_strips_unrequested_data():
    row = dict(id=1, name='Fixture', protocol='cot', last_seen_seconds=0, position='private')
    result = dict(pairing='unknown', linked=None, state='observed', sources=[row])
    assert 'position' not in worker.validate(result)['sources'][0]
    for key, value in [('protocol','invalid'), ('name','a'*129), ('id',True), ('last_seen_seconds',-1)]:
        with pytest.raises(ValueError):
            worker.validate(dict(result, sources=[dict(row, **{key:value})]))


def test_receiver_inventory_requires_all_digests_and_separates_startup():
    files = ''.join(f'{digest}  {name}\n' for name, digest in inventory.LEGACY.items())
    def read(output):
        return inventory.classify({'rc': 0, 'stdout': output})
    assert read('absent\n') == {'state':'absent'}
    assert read(files+'off running\n') == dict(legacy=True, startup=False, state='running')
    assert read(files+'on unavailable\n') == dict(legacy=True, startup=True, state='runtime_unavailable')
    for broken in (files[1:], files+'extra\n', '', files.replace('uart-session','other')):
        assert read(broken+'on running\n') == {'state':'unknown'}
