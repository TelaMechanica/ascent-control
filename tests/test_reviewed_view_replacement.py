from hashlib import sha256
from threading import Event
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from ascent_core import reviewed_views as views


@pytest.fixture
def candidates(tmp_path, monkeypatch):
    entries = {'old.zip': ('mapster', b'old'), 'new.zip': ('mapster', b'new'),
               'other.zip': ('picker', b'other')}
    reviews = {}
    for name, (widget, data) in entries.items():
        (tmp_path / name).write_bytes(data)
        reviews[name] = views.Review(widget, name, sha256(data).hexdigest(), ())
    monkeypatch.setattr(views, 'REVIEWS', reviews)
    created = []

    class FakeView:
        def __init__(self, data, review, _root, *, admission, binding=None, **_kwargs):
            assert not admission.is_set()
            if data == b'fail':
                raise OSError('fixture startup failure')
            self.process = self
            self.binding = binding
            self.admission = admission
            self.url = 'http://127.0.0.1:1234/'
            self.closed = self.retired = self.busy = False
            self.held = False
            created.append(self)

        def poll(self): return None
        def try_quiesce(self):
            self.held = not self.busy
            return self.held
        def cancel_quiesce(self): self.held = False
        def finish_retire(self):
            assert self.held
            self.retired, self.held = True, False
        def close(self): self.closed = True

    monkeypatch.setattr(views, 'RunningView', FakeView)
    return tmp_path, reviews, created


def test_new_revision_swaps_only_same_widget(candidates):
    root, _, created = candidates
    owner = views.ReviewedViews()
    owner.load(root, root, 'old.zip')
    owner.load(root, root, 'other.zip')
    old, other = created
    owner.load(root, root, 'new.zip')
    new = created[-1]
    assert old.closed and old.retired and new.admission.is_set()
    assert not other.closed
    assert {entry['name'] for entry in owner.status()} == {'new.zip', 'other.zip'}
    owner.close()


def test_failed_start_or_busy_old_view_preserves_old(candidates):
    root, reviews, created = candidates
    owner = views.ReviewedViews()
    owner.load(root, root, 'old.zip')
    old = created[-1]
    (root / 'new.zip').write_bytes(b'fail')
    reviews['new.zip'] = views.Review('mapster', 'failed', sha256(b'fail').hexdigest(), ())
    with pytest.raises(OSError, match='startup failure'):
        owner.load(root, root, 'new.zip')
    assert owner.status()[0]['name'] == 'old.zip' and not old.closed
    (root / 'new.zip').write_bytes(b'new')
    reviews['new.zip'] = views.Review('mapster', 'new', sha256(b'new').hexdigest(), ())
    old.busy = True
    with pytest.raises(OSError, match='busy'):
        owner.load(root, root, 'new.zip')
    assert created[-1].closed and not created[-1].admission.is_set()
    assert owner.status()[0]['name'] == 'old.zip' and not old.closed
    owner.close()


def test_busy_second_legacy_view_releases_first_without_revoking(candidates):
    root, reviews, created = candidates
    owner = views.ReviewedViews()
    owner.load(root, root, 'old.zip')
    old = created[-1]
    # Model duplicate same-widget views left by a previous version of the app.
    reviews['legacy.zip'] = views.Review('mapster', 'legacy', sha256(b'legacy').hexdigest(), ())
    legacy = type(old)(b'legacy', reviews['legacy.zip'], root, admission=Event())
    legacy.admission.set()
    legacy.busy = True
    owner._running['legacy.zip'] = legacy
    with pytest.raises(OSError, match='busy'):
        owner.load(root, root, 'new.zip')
    assert not old.held and not old.retired and not old.closed
    assert not legacy.retired and not legacy.closed
    assert created[-1].closed
    owner.close()


def test_staged_broker_refuses_calls_until_admitted():
    gate = Event()
    calls = []
    bridge = views._NetRunnerNetwork(lambda: calls.append('read') or {'ok': True}, admission=gate)
    request = Request(bridge.env['ASCENT_NETRUNNER_NETWORK_URL'],
                      headers={'X-Ascent-Widget-Read': bridge.env['ASCENT_NETRUNNER_NETWORK_TOKEN']})
    try:
        with pytest.raises(HTTPError) as error:
            urlopen(request, timeout=2)
        assert error.value.code == 409 and calls == []
        gate.set()
        with urlopen(request, timeout=2) as response:
            assert response.status == 200
        assert calls == ['read']
        # The response headers can arrive just before the server releases the
        # request guard. Quiescing may correctly refuse that in-flight request;
        # wait for its bounded completion instead of racing the worker thread.
        deadline = monotonic() + 2
        while not bridge.try_quiesce():
            assert monotonic() < deadline
            sleep(0.01)
        bridge.finish_retire()
        with pytest.raises(HTTPError) as error:
            urlopen(request, timeout=2)
        assert error.value.code in (403, 409)
        assert calls == ['read']
    finally:
        bridge.close()


def test_inflight_receiver_callback_prevents_retirement():
    from concurrent.futures import ThreadPoolExecutor

    entered, release = Event(), Event()
    def read():
        entered.set()
        assert release.wait(3)
        return {'ok': True}
    bridge = views._NetRunnerNetwork(read)
    request = Request(bridge.env['ASCENT_NETRUNNER_NETWORK_URL'],
                      headers={'X-Ascent-Widget-Read': bridge.env['ASCENT_NETRUNNER_NETWORK_TOKEN']})
    try:
        with ThreadPoolExecutor() as executor:
            future = executor.submit(urlopen, request, timeout=4)
            assert entered.wait(2)
            assert bridge.try_quiesce() is False
            release.set()
            with future.result(timeout=2) as response:
                assert response.status == 200
        assert bridge.try_quiesce() is True
        bridge.cancel_quiesce()
    finally:
        release.set()
        bridge.close()
