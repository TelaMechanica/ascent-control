"""Admission and embedded read isolation for the reviewed Mapster package."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
import json
from threading import Event, Lock
from urllib.request import ProxyHandler, Request, build_opener
from zipfile import ZipFile

import pytest

from ascent_core import mapster_lifecycle, mapster_status, reviewed_views, tracker_bench


PACKAGE = 'ascent-mapster-1.2.3.zip'
SETTINGS_DESKTOP, DESKTOP = mapster_lifecycle.MAPSTER_MAX_PROVIDERS[-2:]
RECEIVER = mapster_lifecycle.MAPSTER_MAX_RECEIVER_ARCHIVE


def test_mapster_release_pins_agree():
    for version, digest in mapster_lifecycle.providers().items():
        spec = tracker_bench.UNIFIED_WIDGET_SPECS[f"ascent-mapster-{version}.zip"]
        assert spec[3] in mapster_lifecycle.MAPSTER_MAX_PROVIDERS
        assert spec[2].digest == digest
    newer = tracker_bench.UNIFIED_WIDGET_SPECS['ascent-mapster-1.2.4.zip']
    assert newer == ('mapster', '1.2.4', reviewed_views.REVIEWS[SETTINGS_DESKTOP], SETTINGS_DESKTOP, RECEIVER)
    assert newer[2].receiver_page and newer[2].digest == mapster_lifecycle._SETTINGS_PROVIDER
    spec = tracker_bench.UNIFIED_WIDGET_SPECS[PACKAGE]
    assert spec == ('mapster', '1.2.3', reviewed_views.REVIEWS[DESKTOP], DESKTOP, RECEIVER)
    assert spec[2].receiver_page and spec[2].digest == mapster_lifecycle._PROVIDER
    assert tracker_bench.RECEIVER_BUNDLES[RECEIVER] == ('mapster', '1.2.3', mapster_lifecycle._RECEIVER)


@pytest.fixture
def components(monkeypatch):
    desktop, receiver = b'fixture desktop', b'fixture receiver'
    monitor = replace(reviewed_views.LIBRARY_ACTIONS_MAPSTER, digest=sha256(desktop).hexdigest())
    monkeypatch.setitem(tracker_bench.UNIFIED_WIDGET_SPECS, PACKAGE,
                        ('mapster', '1.2.3', monitor, DESKTOP, RECEIVER))
    monkeypatch.setitem(tracker_bench.RECEIVER_BUNDLES, RECEIVER,
                        ('mapster', '1.2.3', sha256(receiver).hexdigest()))
    manifest = {'schema': 'ascent.widget.package.v1', 'id': 'mapster', 'version': '1.2.3'}
    return {DESKTOP: desktop, RECEIVER: receiver,
            'widget-package.json': json.dumps(manifest, sort_keys=True).encode()}


def write_package(root, components):
    with ZipFile(root / PACKAGE, 'w') as archive:
        for name, data in components.items():
            archive.writestr(name, data)


def test_combined_release_only_is_read_only_and_import_is_repeatable(tmp_path, components):
    write_package(tmp_path, components)
    assert mapster_status.mapster_max_provider(tmp_path) == components[DESKTOP]
    assert mapster_status.mapster_max_receiver_package(tmp_path) == components[RECEIVER]
    assert list(tmp_path.iterdir()) == [tmp_path / PACKAGE]
    target = tmp_path / 'library'
    args = ({'downloads': tmp_path}, target, 'downloads', PACKAGE, {})
    assert tracker_bench.import_candidate(*args)
    assert not tracker_bench.import_candidate(*args)
    assert {p.name for p in target.iterdir()} == {DESKTOP, RECEIVER, PACKAGE}
    with pytest.raises(FileNotFoundError):
        tracker_bench.reviewed_unified_component(tmp_path, 'picker', (DESKTOP,))


@pytest.mark.parametrize('name', [DESKTOP, RECEIVER, 'widget-package.json', 'unknown.zip'])
def test_tampering_either_component_rejects_entire_package(tmp_path, components, name):
    components[name] = b'changed'
    write_package(tmp_path, components)
    for function in (mapster_status.mapster_max_provider, mapster_status.mapster_max_receiver_package):
        with pytest.raises(ValueError):
            function(tmp_path)
    assert not mapster_status.mapster_max_package_available(tmp_path)
    assert not tracker_bench.discover({'downloads': tmp_path}, {})


@pytest.mark.parametrize('operation', ['CATALOG', 'STATUS'])
def test_binding_and_mapster_reads_serialize_during_overlap(monkeypatch, operation):
    # Simulate a binding request that has not yet released the guard when
    # its client sends the next request. Keep writes fail-fast.
    entered, release, waiting = Event(), Event(), Event()
    guard = Lock()

    class ObservedLock:
        def acquire(self, **kwargs):
            if guard.locked():
                waiting.set()
            return guard.acquire(**kwargs)

        def release(self):
            guard.release()

    def binding():
        entered.set()
        assert release.wait(3)
        return {}

    monkeypatch.setattr(reviewed_views, 'Lock', ObservedLock)
    broker = reviewed_views._NetRunnerNetwork(
        lambda: {}, mapster_binding=binding, mapster_catalog=lambda: {'maps': []})
    try:
        def read(name):
            key = 'ASCENT_NETRUNNER_NETWORK_URL' if name == 'STATUS' else 'ASCENT_MAPSTER_' + name + '_URL'
            request = Request(broker.env[key],
                              headers={'X-Ascent-Widget-Read': broker.env['ASCENT_NETRUNNER_NETWORK_TOKEN']})
            with build_opener(ProxyHandler({})).open(request, timeout=4) as response:
                return json.load(response)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(read, 'BINDING')
            assert entered.wait(2)
            second = pool.submit(read, operation)
            assert waiting.wait(2)
            release.set()
            assert first.result() == {}
            assert second.result() == ({'maps': []} if operation == 'CATALOG' else {})
    finally:
        release.set()
        broker.close()


def test_dataset_timeout_survives_broker_without_exposing_private_errors():
    from urllib.error import HTTPError

    def deploy(body, check):
        check()
        raise reviewed_views.AccessDenied(reason)

    broker = reviewed_views._NetRunnerNetwork(lambda: {}, mapster_deploy=deploy)
    try:
        request = Request(broker.env['ASCENT_MAPSTER_DEPLOY_URL'], data=b'{}', headers={
            'X-Ascent-Widget-Read': broker.env['ASCENT_NETRUNNER_NETWORK_TOKEN'],
            'Content-Type': 'application/json'})
        client = build_opener(ProxyHandler({}))
        reason = 'CONNECT_TIMED_OUT'
        with client.open(request, timeout=4) as response:
            assert json.load(response) == {'ok': False, 'error': reason}
        reason = 'sensitive diagnostic'
        with pytest.raises(HTTPError) as failure:
            client.open(request, timeout=4)
        assert failure.value.code == 409
        assert reason.encode() not in failure.value.read()
    finally:
        broker.close()
