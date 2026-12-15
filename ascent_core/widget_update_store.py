"""Retain authenticated official packages separately from the runnable widget library.

The calling host supplies its own directory, bundled catalog and independently
approved publisher. A package can never select these inputs. Retention is not
activation. Always recheck the selected snapshot before handing bytes to an adapter.
"""
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
import sqlite3

from .widget_catalog_signature import authenticate
from .widget_release_catalog import MAX_TRACKER_BYTES, validate_catalog, verify_package
from .widget_sdk import PackageInvalid


class UpdateStore:
    def __init__(self, directory, *, baseline, fingerprint, keygen):
        validate_catalog(baseline)
        self.path = Path(directory).absolute() / 'official-widget-updates-v1.sqlite3'
        self.baseline = baseline
        self.fingerprint = fingerprint
        self.keygen = keygen

    @contextmanager
    def _transaction(self, write):
        path = self.path
        if (getattr(path.parent, 'is_junction', lambda: False)()
                or not path.parent.is_dir() or path.parent.is_symlink() or path.is_symlink()
                or (path.exists() and not path.is_file())):
            raise PackageInvalid('Invalid widget update storage')
        try:
            mode = 'rwc' if write else 'rw'
            with closing(sqlite3.connect(path.as_uri() + '?mode=' + mode,
                                         uri=True, isolation_level=None, timeout=5)) as db:
                db.execute('PRAGMA trusted_schema=OFF')
                db.execute('PRAGMA synchronous=FULL')
                db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_TRACKER_BYTES + 8192)
                db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
                if write and not db.execute('SELECT 1 FROM sqlite_master LIMIT 1').fetchone():
                    db.execute('CREATE TABLE accepted (id INTEGER PRIMARY KEY CHECK(id=1), '
                               'catalog BLOB NOT NULL, signature BLOB NOT NULL, publisher BLOB NOT NULL)')
                    db.execute('CREATE TABLE packages (name TEXT PRIMARY KEY, data BLOB NOT NULL)')
                yield db
                db.commit()
        except sqlite3.Error as exc:
            raise PackageInvalid('Widget update storage unavailable or damaged') from exc

    def _verify(self, raw, signature, publisher):
        return authenticate(raw, signature, publisher, fingerprint=self.fingerprint, keygen=self.keygen)

    def _current(self, db):
        row = db.execute('SELECT catalog, signature, publisher FROM accepted WHERE id=1').fetchone()
        if row is None:
            if db.execute('SELECT 1 FROM packages LIMIT 1').fetchone():
                raise PackageInvalid('Missing retained catalog')
            return self.baseline
        raw = row[0]
        verified = self._verify(*row)
        # A newer installed host may have advanced the bundled floor. Both
        # catalogs must describe one immutable release history.
        if verified['sequence'] < validate_catalog(self.baseline)['sequence']:
            validate_catalog(self.baseline, previous=raw)
            return self.baseline
        validate_catalog(raw, previous=self.baseline)
        return raw

    def retain(self, catalog, signature, publisher, name, package):
        """Advance the catalog and preserve an exact ZIP in one crash-safe transaction."""
        self._verify(catalog, signature, publisher)
        entry = verify_package(catalog, name, package, previous=self.baseline)
        with self._transaction(True) as db:
            validate_catalog(catalog, previous=self._current(db))
            prior = db.execute('SELECT data FROM packages WHERE name=?', (name,)).fetchone()
            if prior is None:
                db.execute('INSERT INTO packages VALUES (?,?)', (name, package))
            elif prior[0] != package:
                raise PackageInvalid('Stored package differs from verified release')
            db.execute('INSERT OR REPLACE INTO accepted VALUES (1,?,?,?)',
                       (catalog, signature, publisher))
        return entry

    def packages(self):
        """Only return retained packages. A catalog may advertise additional releases."""
        with self._transaction(False) as db:
            raw = self._current(db)
            names = {name for name, in db.execute('SELECT name FROM packages')}
            rows = [entry for entry in validate_catalog(raw)['releases']
                    if entry['package']['name'] in names]
            if len(rows) != len(names):
                raise PackageInvalid('Unlisted stored package')
            return rows

    def snapshot(self, name, expected_sha256):
        """Return the verified catalog and bytes for one exact user selection."""
        with self._transaction(False) as db:
            raw = self._current(db)
            item = db.execute('SELECT data FROM packages WHERE name=?', (name,)).fetchone()
            if not item or type(item[0]) is not bytes or sha256(item[0]).hexdigest() != expected_sha256:
                raise PackageInvalid('Selected widget package missing or changed')
            verify_package(raw, name, item[0])
            return raw, item[0]


def configure_mapster_updates(directory):
    _configure_updates(directory, 'mapster')


def configure_picker_updates(directory):
    _configure_updates(directory, 'picker')


def configure_tracker_updates(directory):
    _configure_updates(directory, 'tracker')


def configure_netrunner_updates(directory):
    _configure_updates(directory, 'netrunner')


# The first-generation startup and lifecycle scripts must remain unchanged.
PICKER_KIT_WORKERS = {
    'receiver/classic-picker-lifecycle.sh': '4e0c496aac3130faf821d692f67f878c09df1e43b555c1bec6e62016df62d23f',
    'receiver/stage-classic-startup.sh': '4026e175db2c9e3ddc16efdd655044ae839e569f2689258564f816ec3e5a0321',
}


# The startup generator imports these modules on the host outside the view.
NETRUNNER_BOOT_FILES = {
    'host/netrunner_persist.py': 'b12b4fb23a5805ed058f22c1b9c63668b8abf2bb9d76c4ab2dbc11655fc666bd',
    'host/netrunner.py': 'dbd84647102f14e7e58f2754a60e11ab0072c7c303afb61cf4d3c26f85e16a8b',
    'host/netrunner_pro.py': 'ae13dc554ceb9f1259bad332dd4ea8a83aad6823ce54aeaa69c14ec01ecddc81',
}


def _configure_updates(directory, widget):
    """Read operator policy outside the widget library before the server starts.

    Missing policy leaves bundled adapters untouched. Neither the ZIP nor the
    retained database can opt in, supply the verifier or approve an executable.
    """
    import os
    from .tracker_bench import station_catalog
    from .widget_sdk import _json

    policy = directory / f'reviewed-{widget}-v1.json'
    try:
        with policy.open('rb') as stream:
            raw = stream.read(16385)
    except FileNotFoundError:
        return
    if len(raw) > 16384 or policy.is_symlink() or not policy.is_file():
        raise PackageInvalid('Invalid widget policy file')
    settings = _json(raw)
    if type(settings) is not dict or set(settings) != {'fingerprint', 'packages'}:
        raise PackageInvalid('Invalid widget update policy')
    verifier = (Path(os.environ.get('SystemRoot', '')) / 'System32/OpenSSH/ssh-keygen.exe'
                if os.name == 'nt' else Path('/usr/bin/ssh-keygen'))
    store = UpdateStore(directory, baseline=station_catalog(),
                        fingerprint=settings['fingerprint'], keygen=verifier)
    if widget == 'tracker':
        _activate_tracker(store, settings['packages'])
    else:
        _activate(store, settings['packages'], widget)


def _pending_reviews(store, approved, widget):
    """Reverify every retained approval, including releases the host now bundles."""
    from . import tracker_bench as bench

    bundled = {row['package']['name']: row for row in validate_catalog(store.baseline)['releases']
               if row['widget'] == widget}
    catalog = bench._active_catalog
    for name, digest in approved.items():
        raw, package = store.snapshot(name, digest)
        if catalog is not None and catalog != raw:
            raise PackageInvalid('Catalog changed during startup')
        catalog = raw
        row = verify_package(raw, name, package, previous=store.baseline)
        if row['widget'] != widget:
            raise PackageInvalid('Approval belongs to a different widget')
        if row == bundled.get(name):
            # An exact bundled row already has a host adapter. Keep its ZIP
            # available for rollback without registering its provider twice.
            continue
        yield raw, name, digest, package, row


def _activate_tracker(store, approved):
    # Accept independently versioned station payloads for the existing Home adapter.
    from . import tracker_bench as bench, tracker_payload, tracker_station as station
    if (type(approved) is not dict or not 1 <= len(approved) <= 32
            or store.baseline != bench.station_catalog() or
            any(v not in (bench.DUAL_VERSION, bench.OPTIONAL_VERSION) for v in station.EXTRA_INVENTORIES)):
        raise PackageInvalid('Invalid Tracker activation request')
    inventories, packages, pins, profiles = {}, {}, {}, {}
    settings = {station.PACKAGED.current, station.recovery._CURRENT}
    trees = {station.PACKAGED.tree, station.recovery._TREE}
    for bundled in station.EXTRA_INVENTORIES.values():
        settings.add(bundled.current)
        trees.add(bundled.tree)
    for catalog, name, digest, data, entry in _pending_reviews(store, approved, 'tracker'):
        version = entry['version']
        provider = entry['provider']
        if (entry['widget'] != 'tracker' or name in bench.BUNDLES
                or bench.station_version_key(version) <= bench.station_version_key(bench.STATION_VERSION)
                or provider['name'] != bench.STATUS_DESKTOP_BUNDLE
                or provider['sha256'] != bench.BUNDLES[bench.STATUS_DESKTOP_BUNDLE][1]):
            raise PackageInvalid('Incompatible Tracker Home adapter')
        package = tracker_payload.prepare(catalog, name, data, profile='vrx.max.wf')
        inventory = package.inventory
        if inventory.current in settings or inventory.tree in trees:
            raise PackageInvalid('Ambiguous Tracker station identity')
        settings.add(inventory.current)
        trees.add(inventory.tree)
        profiles[version] = package.profiles
        inventories[version] = inventory
        packages[version] = name
        pins[name] = (version, digest)
    if not inventories:
        return
    # Server has not started. Publish only once every reviewed ZIP passes.
    bench.BUNDLES = {**bench.BUNDLES, **pins}
    bench.STATION_PACKAGES = {**bench.STATION_PACKAGES, **packages}
    bench.HOME_PROVIDERS = (*bench.HOME_PROVIDERS, *pins)
    station.EXTRA_INVENTORIES = {**station.EXTRA_INVENTORIES, **inventories}
    station.EXTRA_PROFILES = {**station.EXTRA_PROFILES, **profiles}
    bench._active_catalog = catalog


def activate_mapster_updates(store, approved):
    _activate(store, approved, 'mapster')


def _activate(store, approved, widget):
    """Register a fixed snapshot of reviewed first-party updates at startup only."""
    from dataclasses import replace
    from io import BytesIO
    from zipfile import ZipFile
    from . import mapster_lifecycle as life, reviewed_views as views, tracker_bench as bench
    from .widget_sdk import _archive_names, _json

    from . import picker_unload as picker

    if widget == 'mapster':
        current = life.VRX_VERSION
        receiver = dict(name=life.MAPSTER_MAX_RECEIVER_ARCHIVE,
                        version=life.VERSION, sha256=life._RECEIVER)
        template = views.SETTINGS_MAPSTER
        installed = life._EXTRA_PROVIDERS
        extras = {'host/requirements.txt', 'docs/mapster-widget.md', 'receiver/install-max.sh',
                  'receiver/S99zascent', 'receiver/ascent-start.sh'}
        protected = {}
    elif widget == 'picker':
        current = picker.CLASSIC_VERSION
        receiver = dict(name=picker.PICKER_MAX_BUNDLE, version=picker.PICKER_RELEASE.component_version,
                        sha256=picker.PICKER_RELEASE.bundle_sha256)
        template = views.PORTABLE_PICKER
        installed = picker.EXTRA_RELEASES
        extras = {'host/requirements.txt', 'docs/picker-widget.md', 'docs/qualification-and-host-integration.md',
                  'receiver/package-bundle.py', 'receiver/install-pro.sh', 'receiver/package-max.py',
                  'receiver/build-classic.py', 'receiver/picker-start.sh', 'receiver/package-classic.py',
                  'receiver/build-max.sh'}
        protected = picker.WORKER_DIGESTS
    elif widget == 'netrunner':
        template = views.OBSERVED_AP_NETRUNNER
        _, current, _, name = bench._netrunner_provider_release(template)
        _, component, digest = bench.RECEIVER_BUNDLES[name]
        receiver = dict(name=name, version=component, sha256=digest)
        installed = bench._netrunner_updates
        extras = {'vrx/netrunner_runtime/RUN_TESTS.sh', 'receiver/package-max.py',
                  'receiver/build-max.sh', 'host/requirements.txt', 'README.md',
                  'docs/netrunner-widget.md', 'vrx/netrunner_runtime/netrunner_handoff.c',
                  'receiver/UPSTREAM.md', 'vrx/netrunner_runtime/netrunner_handoff.h',
                  'docs/qualification-and-host-integration.md',
                  'vrx/netrunner_runtime/tests/handoff_test.c', 'receiver/probe.c'}
        protected = NETRUNNER_BOOT_FILES
    else:
        raise PackageInvalid('Unknown receiver adapter')
    if (type(approved) is not dict or not 1 <= len(approved) <= 32
            or store.baseline != bench.station_catalog() or installed):
        raise PackageInvalid('Invalid widget activation request')
    additions = {}
    reviews = {}
    kits = set()
    providers = {}
    for catalog, name, digest, package, row in _pending_reviews(store, approved, widget):
        version = row['version']
        provider = row['provider']
        desktop = provider['name']
        bundle = row['bundle']
        if (row['widget'] != widget or name in bench.UNIFIED_WIDGETS
                or tuple(map(int, version.split('.'))) <= tuple(map(int, current.split('.')))
                or bundle != receiver or desktop in views.REVIEWS or desktop in reviews
                or any(r.digest == provider['sha256'] for r in views.REVIEWS.values())
                or provider['sha256'] in providers.values()):
            raise PackageInvalid('Incompatible release or ambiguous desktop identity')
        review = replace(template, revision=provider['revision'], digest=provider['sha256'])
        extra_files, fixed_files = extras, protected
        with ZipFile(BytesIO(package)) as outer:
            data = outer.read(desktop)
            if widget in ('picker', 'mapster') and len(outer.infolist()) > 3:
                kits.add(name)
            if widget == 'picker' and name in kits:
                # The two additional workers belong only to the reviewed kit.
                # A batch may also contain an earlier provider without a support kit.
                extra_files = extras | PICKER_KIT_WORKERS.keys()
                fixed_files = {**protected, **PICKER_KIT_WORKERS}
        if len(data) > views.MAX_VIEW_BYTES:
            raise PackageInvalid('Oversize widget desktop')
        with ZipFile(BytesIO(data)) as archive:
            # Keep the ordinary SDK archive limit unchanged. This provider has
            # a larger, exact inventory and only review.files can be launched.
            expected = set(review.files) | extra_files
            manifest = widget + '-bundle.json'
            files = _archive_names(archive, max_expanded_bytes=bench.MAX_CONSOLIDATED_BYTES,
                                   max_files=len(expected) + 1)
            hashes = _json(archive.read(manifest))['files']
            if (type(hashes) is not dict or set(files) != set(hashes) | {manifest}
                    or set(hashes) != expected
                    or any(hashes.get(path) != pin for path, pin in fixed_files.items())
                    or any(sha256(archive.read(path)).hexdigest() != expected
                           for path, expected in hashes.items())):
                raise PackageInvalid('Widget desktop inventory differs')
        additions[name] = (widget, version, review, desktop, bundle['name'])
        reviews[desktop] = review
        providers[version] = review.digest

    if not additions:
        return
    # No server threads exist yet. Publish only after every snapshot validates.
    bench.UNIFIED_WIDGET_SPECS = {**bench.UNIFIED_WIDGET_SPECS, **additions}
    bench.UNIFIED_WIDGETS = frozenset(bench.UNIFIED_WIDGET_SPECS)
    bench._signed_kits = bench._signed_kits.union(kits)
    views.REVIEWS = {**views.REVIEWS, **reviews}
    if widget == 'mapster':
        views.MAPSTER_PROVIDERS = (*reviews.values(), *views.MAPSTER_PROVIDERS)
        life._EXTRA_PROVIDERS = providers
    elif widget == 'netrunner':
        newest = sorted(additions.values(), key=lambda spec: tuple(map(int, spec[1].split('.'))),
                        reverse=True)
        ordered = [spec[2] for spec in newest]
        views.PROFILE_NETRUNNERS = (*ordered, *views.PROFILE_NETRUNNERS)
        views.RUNTIME_NETRUNNERS = (*ordered, *views.RUNTIME_NETRUNNERS)
        bench._netrunner_updates = frozenset(additions)
    else:
        views.RUNTIME_PICKERS = (*reviews.values(), *views.RUNTIME_PICKERS)
        picker.EXTRA_RELEASES = {v: replace(picker.PICKER_RELEASE, version=v, provider_sha256=h)
                                 for v, h in providers.items()}
    bench._active_catalog = catalog
