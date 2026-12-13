"""Exercise desktop manager isolation with digest-pinned, synthetic HTTP applications.

The actual ReviewedViews and TrackerView managers start separate loopback children.
These tests cover process, configuration-root and package isolation on the desktop.
Receiver operation and real widget-specific settings need separate qualification.
"""
from http.client import HTTPConnection
from urllib.parse import urlsplit
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import sys
from zipfile import ZipFile

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'runtime'))
import ascent_core.reviewed_views as rv          # noqa: E402
from ascent_core import tracker_bench             # noqa: E402

_SERVER_SRC = """
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import os
import sys
from uuid import uuid4

POST_HANDLERS = {}
def main():
    family = 'WIDGET_FAMILY'
    root = Path(sys.argv[1]).parent if family == 'tracker' else Path(os.environ['LOCALAPPDATA'])
    root.mkdir(parents=True, exist_ok=True)
    config = root / (family + '.fixture')
    if not config.exists():
        config.write_text(family + '-' + uuid4().hex)

    class Page(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(config.read_bytes())

    with HTTPServer(('127.0.0.1', 0), Page) as server:
        print('http://127.0.0.1:%d/' % server.server_port, flush=True)
        server.serve_forever()
"""
_TRACKER_SERVER_SRC = _SERVER_SRC.replace('WIDGET_FAMILY', 'tracker') + '\nmain()\n'
_MAP_SERVICE_SRC = (
    "class ReceiverRequired(Exception):\n"
    "    def __init__(self, *a, code=None, **k):\n"
    "        super().__init__(*a)\n"
)


def _reviewed_key(widget):
    return next(k for k, v in rv.REVIEWS.items() if v.widget == widget)


def _build_reviewed(widget):
    """A synthetic reviewed archive for a widget family, carrying real server code."""
    review = rv.REVIEWS[_reviewed_key(widget)]
    buffer = BytesIO()
    with ZipFile(buffer, 'w') as archive:
        for name in review.files:
            if name == 'host/widget_server.py':
                archive.writestr(name, _SERVER_SRC.replace("WIDGET_FAMILY", widget))
            elif name == 'host/map_service.py':
                archive.writestr(name, _MAP_SERVICE_SRC)
            else:
                archive.writestr(name, 'fixture')
    return review, buffer.getvalue()


class _Desktop:
    """Both real managers + a library dir, with synthetic packages pinned into the
    real digest tables so production verification runs."""

    def __init__(self, monkeypatch, tmp_path):
        self.tmp = tmp_path
        self.library = tmp_path / 'library'
        self.config = tmp_path / 'config'
        self.library.mkdir()
        self.config.mkdir()
        self.views = rv.ReviewedViews()
        self.tracker = tracker_bench.TrackerView()
        self._keys = {}
        for widget in ('mapster', 'netrunner'):
            review, data = _build_reviewed(widget)
            key = _reviewed_key(widget)
            (self.library / key).write_bytes(data)
            # Pin the synthetic bytes into REVIEWS so verify_view() really matches.
            import dataclasses
            monkeypatch.setitem(rv.REVIEWS, key,
                                dataclasses.replace(review, digest=sha256(data).hexdigest()))
            self._keys[widget] = key
        # Tracker bundle, pinned into the real BUNDLES digest table.
        self._tracker_name = tracker_bench.FILENAME
        tbuf = BytesIO()
        with ZipFile(tbuf, 'w') as archive:
            for entry in tracker_bench.VIEW_FILES:
                archive.writestr(entry, _TRACKER_SERVER_SRC
                                 if entry == 'host/widget_server.py' else 'fixture')
        (self.library / self._tracker_name).write_bytes(tbuf.getvalue())
        monkeypatch.setitem(tracker_bench.BUNDLES, self._tracker_name,
                            ('test', sha256(tbuf.getvalue()).hexdigest()))

    # -- Mapster / NetRunner via ReviewedViews --
    def load_reviewed(self, widget, **kwargs):
        self.views.load(self.library, self.config, self._keys[widget], **kwargs)

    def reviewed_running(self):
        return {entry['id'] for entry in self.views.status()}

    def reviewed_process(self, widget):
        for name, view in self.views._running.items():
            if rv.REVIEWS[name].widget == widget:
                return view.process
        return None

    # -- Tracker via TrackerView --
    def load_tracker(self):
        return self.tracker.open(self.library, self.tmp / 'tracker-status.json', self._tracker_name)

    def tracker_loaded(self):
        return self.tracker.status().get('loaded', False)

    def tracker_process(self):
        return self.tracker._process

    def page(self, family):
        if family == 'tracker':
            url = self.tracker.status()['url']
        else:
            url = next(x['url'] for x in self.views.status() if x['id'] == family)
        address = urlsplit(url)
        assert address.hostname == '127.0.0.1'
        connection = HTTPConnection(address.hostname, address.port, timeout=3)
        try:
            connection.request('GET', '/')
            response = connection.getresponse()
            assert response.status == 200
            value = response.read().decode()
            assert value.startswith(family + '-')
            return value
        finally:
            connection.close()

    def isolate(self, family):
        packages = dict(self._keys, tracker=self._tracker_name)
        for key, filename in packages.items():
            if key != family:
                (self.library / filename).unlink()
        assert list(self.library.iterdir()) == [self.library / packages[family]]

    def close(self):
        try:
            self.tracker.close()
        finally:
            self.views.close()


@pytest.fixture
def desktop(monkeypatch, tmp_path):
    workspace = _Desktop(monkeypatch, tmp_path)
    try:
        yield workspace
    finally:
        workspace.close()


def test_mapster_runs_with_the_other_two_absent(desktop):
    desktop.isolate('mapster')
    desktop.load_reviewed('mapster')
    assert desktop.reviewed_running() == {'mapster'}
    assert desktop.tracker_loaded() is False
    assert desktop.reviewed_process('mapster').poll() is None   # a live desktop subprocess
    desktop.page('mapster')


def test_netrunner_runs_with_the_other_two_absent(desktop):
    desktop.isolate('netrunner')
    desktop.load_reviewed('netrunner')
    assert desktop.reviewed_running() == {'netrunner'}
    assert desktop.tracker_loaded() is False
    assert desktop.reviewed_process('netrunner').poll() is None
    desktop.page('netrunner')


def test_tracker_runs_with_the_other_two_absent(desktop):
    desktop.isolate('tracker')
    url = desktop.load_tracker()
    assert url and desktop.tracker_loaded() is True
    assert desktop.reviewed_running() == set()                  # ReviewedViews empty
    assert desktop.tracker_process().poll() is None             # a live desktop subprocess
    desktop.page('tracker')


def test_all_three_run_simultaneously(desktop):
    desktop.load_reviewed('mapster')
    desktop.load_reviewed('netrunner')
    desktop.load_tracker()
    assert desktop.reviewed_running() == {'mapster', 'netrunner'}
    assert desktop.tracker_loaded() is True
    assert desktop.reviewed_process('mapster').poll() is None
    assert desktop.reviewed_process('netrunner').poll() is None
    assert desktop.tracker_process().poll() is None


def test_unloading_netrunner_leaves_mapster_and_tracker_running(desktop):
    desktop.load_reviewed('mapster')
    desktop.load_reviewed('netrunner')
    desktop.load_tracker()
    mapster_proc = desktop.reviewed_process('mapster')
    tracker_proc = desktop.tracker_process()
    desktop.views.unload(desktop._keys['netrunner'])
    assert desktop.reviewed_running() == {'mapster'}
    assert desktop.tracker_loaded() is True
    # survivors are the SAME processes (same pid), never signalled
    assert desktop.reviewed_process('mapster') is mapster_proc and mapster_proc.poll() is None
    assert desktop.tracker_process() is tracker_proc and tracker_proc.poll() is None


def test_unloading_tracker_leaves_mapster_and_netrunner_running(desktop):
    desktop.load_reviewed('mapster')
    desktop.load_reviewed('netrunner')
    desktop.load_tracker()
    mapster_pid = desktop.reviewed_process('mapster').pid
    netrunner_pid = desktop.reviewed_process('netrunner').pid
    desktop.tracker.unload()
    assert desktop.tracker_loaded() is False
    assert desktop.reviewed_running() == {'mapster', 'netrunner'}
    assert desktop.reviewed_process('mapster').pid == mapster_pid
    assert desktop.reviewed_process('netrunner').pid == netrunner_pid


def test_reloading_mapster_leaves_netrunner_and_tracker_untouched(desktop):
    desktop.load_reviewed('mapster')
    desktop.load_reviewed('netrunner')
    desktop.load_tracker()
    netrunner_proc = desktop.reviewed_process('netrunner')
    tracker_proc = desktop.tracker_process()
    desktop.views.unload(desktop._keys['mapster'])
    desktop.load_reviewed('mapster')                            # reload only mapster
    assert desktop.reviewed_running() == {'mapster', 'netrunner'}
    assert desktop.tracker_loaded() is True
    assert desktop.reviewed_process('netrunner') is netrunner_proc and netrunner_proc.poll() is None
    assert desktop.tracker_process() is tracker_proc and tracker_proc.poll() is None


def test_missing_optional_integration_degrades_only_netrunner(desktop):
    # NetRunner loaded without its optional receiver network (binding/network absent)
    # still runs as a desktop view; the other widgets are unaffected.
    desktop.load_reviewed('netrunner', binding=None, netrunner_network=None)
    desktop.load_reviewed('mapster')
    desktop.load_tracker()
    assert desktop.reviewed_running() == {'netrunner', 'mapster'}
    assert desktop.tracker_loaded() is True
    netrunner_view = next(v for n, v in desktop.views._running.items()
                          if rv.REVIEWS[n].widget == 'netrunner')
    assert netrunner_view.network is None                       # the optional network is absent
    assert netrunner_view.process.poll() is None                # but the widget still runs
    assert desktop.reviewed_process('mapster').poll() is None   # neighbour unaffected


def test_tracker_has_a_desktop_lifecycle_distinct_from_reviewed_views(desktop):
    # Corrects the earlier mistake: Tracker is a real desktop widget on 178f434 via
    # tracker_bench.TrackerView, a SEPARATE manager from ReviewedViews. (Desktop
    # scope; physical receiver isolation is a separate, untested qualification.)
    assert isinstance(desktop.tracker, tracker_bench.TrackerView)
    desktop.load_tracker()
    assert desktop.tracker_loaded() is True
    assert 'tracker' not in {rv.REVIEWS[n].widget for n in desktop.views._running}


def test_each_reload_preserves_settings_and_live_siblings(desktop):
    families = ('mapster', 'netrunner', 'tracker')

    def process(family):
        return desktop.tracker_process() if family == 'tracker' else desktop.reviewed_process(family)

    def load(family):
        if family == 'tracker':
            desktop.load_tracker()
        else:
            desktop.load_reviewed(family)

    for family in families:
        load(family)
    expected = {key: desktop.page(key) for key in families}
    for family in families:
        prior = {key: process(key) for key in families}
        if family == 'tracker':
            desktop.tracker.unload()
        else:
            desktop.views.unload(desktop._keys[family])
        assert prior[family].poll() is not None
        for peer in families:
            if peer != family:
                assert process(peer) is prior[peer]
                assert desktop.page(peer) == expected[peer]
        load(family)
        assert process(family) is not prior[family]
        for peer in families:
            assert desktop.page(peer) == expected[peer]
            if peer != family:
                assert process(peer) is prior[peer]


def test_receiver_page_discovery_and_boot_are_owned_by_the_host(desktop, monkeypatch):
    from dataclasses import replace
    from ascent_core.service_access import ReceiverBinding

    desktop.isolate('mapster')
    name = desktop._keys['mapster']
    [legacy] = tracker_bench.discover({'library': desktop.library}, {})
    assert 'receiver_page' not in legacy
    monkeypatch.setitem(rv.REVIEWS, name, replace(rv.REVIEWS[name], receiver_page=True))
    [current] = tracker_bench.discover({'library': desktop.library}, {})
    assert current['receiver_page'] is True
    boot = '12345678-1234-1234-1234-123456789abc'
    receiver = {'device_id': 'fixture'}
    desktop.load_reviewed('mapster', binding=(ReceiverBinding(3, 'fixture', 'attached'), receiver, boot))
    [view] = desktop.views.status()
    assert (view['receiver'], view['receiver_boot_id'], view['selection_epoch']) == (receiver, boot, 3)
    desktop.load_reviewed('mapster')
    [offline] = desktop.views.status()
    assert not {'receiver', 'receiver_boot_id', 'selection_epoch'}.intersection(offline)
    (desktop.library / name).write_bytes(b'changed')
    assert tracker_bench.discover({'library': desktop.library}, {}) == []
