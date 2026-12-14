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
