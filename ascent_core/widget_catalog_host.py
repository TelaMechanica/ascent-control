"""Single-worker trusted-host catalog observations; no activation or installation."""
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from secrets import token_hex
from threading import RLock, Thread
from time import monotonic

from .widget_sdk import PROFILE_READ
from .widget_catalog import read_declarative_view, scan_folder

MAX_RESULT_BYTES = 256 * 1024
SCAN_DELAY_SECONDS = 5.0
_FIELDS = {'schema', 'status', 'complete', 'entries', 'scanned_entries',
           'ignored_entries', 'read_only', 'registration_performed',
           'activation_performed', 'installation_checked'}


class CatalogCoordinator:
    """The host supplies one fixed folder. Requests cannot replace it.

    One daemon worker and at most one coalesced rerun are retained. Close
    invalidates results; it does not claim to preempt a blocked filesystem call.
    """
    def __init__(self, folder, *, scanner=None, clock=monotonic):
        self._folder = Path(folder)
        self._scanner = scanner or scan_folder
        self._clock = clock
        self._lock = RLock()
        self._generation = 0
        self._running = False
        self._queued = False
        self._closed = False
        self._encoded = None
        self._observed_at = None
        self._started = None
        self._error = None
        self._thread = None

    @property
    def folder(self):
        return self._folder

    def request_scan(self):
        with self._lock:
            if self._closed:
                return self.document()
            self._generation += 1
            self._encoded = None
            self._observed_at = None
            self._error = None
            if self._running:
                self._queued = True
                return self.document()
            self._running = True
            self._started = self._clock()
            worker = Thread(target=self._work, daemon=True, name='AscentWidgetCatalog')
            self._thread = worker
            try:
                worker.start()
            except RuntimeError:
                self._running = False
                self._error = 'CATALOG_SCAN_START_FAILED'
            return self.document()

    @staticmethod
    def _freeze(report):
        if (not isinstance(report, dict) or set(report) != _FIELDS or
                report['schema'] != 'ascent.widget_catalog.v0' or
                report['read_only'] is not True or
                report['registration_performed'] is not False or
                report['activation_performed'] is not False or
                report['installation_checked'] is not False):
            raise ValueError('Unexpected catalog observation')
        encoded = json.dumps(report, allow_nan=False, separators=(',', ':'))
        if len(encoded.encode('utf-8')) > MAX_RESULT_BYTES:
            raise ValueError('Catalog observation exceeds limit')
        return encoded

    def _work(self):
        while True:
            with self._lock:
                if self._closed:
                    self._running = False
                    return
                generation = self._generation
                self._queued = False
                self._started = self._clock()
            encoded = error = None
            try:
                encoded = self._freeze(self._scanner(self._folder))
            except Exception:
                error = 'CATALOG_SCAN_FAILED'
            observed = datetime.now(timezone.utc).isoformat()
            with self._lock:
                if self._closed:
                    self._running = False
                    return
                if generation == self._generation:
                    self._encoded = encoded
                    self._observed_at = observed if encoded is not None else None
                    self._error = error
                    self._running = False
                    return
                # New requests collapse to one latest generation. Never publish
                # the old result while the replacement scan is still pending.

    def document(self):
        with self._lock:
            if self._closed:
                phase = 'CLOSED'
            elif self._running:
                phase = ('SCAN_DELAYED' if self._started is not None and
                         self._clock() - self._started >= SCAN_DELAY_SECONDS else 'SCANNING')
            elif self._error:
                phase = 'FAILED'
            elif self._encoded is not None:
                phase = 'COMPLETE'
            else:
                phase = 'NOT_STARTED'
            return {'schema': 'ascent.widget_catalog_host.v0', 'phase': phase,
                    'generation': self._generation, 'scan_in_progress': self._running,
                    'rescan_queued': self._queued and not self._closed,
                    'observed_at': self._observed_at if not self._closed else None,
                    'result': json.loads(self._encoded) if self._encoded is not None and not self._closed else None,
                    'error': self._error, 'registration_performed': False,
                    'activation_performed': False, 'installation_checked': False}

    def close(self):
        with self._lock:
            self._closed = True
            self._generation += 1
            self._queued = False
            self._encoded = None
            self._observed_at = None


def open_catalog_folder(folder, *, opener=None, platform=os.name):
    """Trusted host action for its captured folder; never an HTTP path broker.

    Only the final Widgets directory may be created, under an existing ordinary
    parent. Production opening uses the Windows explore operation. Package files
    and views are never opened. Tests supply an owned opener, not a shell command.
    """
    if platform != 'nt':
        return {'ok': False, 'error': 'FOLDER_OPEN_UNSUPPORTED'}
    from .widget_catalog_io import open_folder
    folder = Path(folder)
    if not folder.is_absolute() or folder.name != 'Widgets':
        return {'ok': False, 'error': 'FOLDER_OPEN_REFUSED'}
    try:
        with open_folder(folder.parent):
            folder.mkdir(exist_ok=True)
            with open_folder(folder) as selected:
                selected.check()
                if opener is None:
                    os.startfile(str(folder), 'explore')
                else:
                    opener(folder)
        return {'ok': True, 'open_requested': True}
    except (OSError, ValueError, NotImplementedError):
        return {'ok': False, 'error': 'FOLDER_OPEN_REFUSED'}


class DeclarativeViews:
    """Session-local declarative SDK views loaded from an exact library snapshot."""

    def __init__(self):
        self._lock = RLock()
        self._views = {}
        self._profile_grants = {}
        self._selection = None
        self._closed = False

    def _reset_access(self, view):
        self._profile_grants.pop(view['id'], None)
        view['access'] = {'operation': PROFILE_READ, 'revision': token_hex(16), 'granted': False}

    def revoke_profiles(self):
        with self._lock:
            for view in self._views.values():
                if 'access' in view:
                    self._reset_access(view)

    def status(self, *, selection=None):
        with self._lock:
            if selection is not None and self._selection != selection:
                self.revoke_profiles()
                self._selection = selection
            return deepcopy(list(self._views.values()))

    def profile_action(self, library, request, observe, current_selection):
        """A fixed host adapter owns the operation. Never call an author-supplied handler."""
        if (set(request) != {'id', 'sha256', 'operation', 'revision', 'action'}
                or not all(type(v) is str for v in request.values())
                or request['operation'] != PROFILE_READ
                or request['action'] not in ('grant', 'read', 'revoke')):
            raise ValueError('Invalid profile request')
        identity, action = request['id'], request['action']
        with self._lock:
            view = self._views.get(identity)
            if (not view or self._closed or view['sha256'] != request['sha256']
                    or view.get('access', {}).get('revision') != request['revision']):
                raise ValueError('Inactive widget or stale permission request')
            if action == 'revoke':
                self._reset_access(view)
                return {'access': dict(view['access'])}
            prior = self._profile_grants.get(identity)
            if (prior is None) != (action == 'grant') or self._selection is None:
                raise ValueError('Explicit grant required')
            selection = self._selection

        def check():
            with self._lock:
                if (self._closed or self._views.get(identity) is not view
                        or view['access']['revision'] != request['revision']
                        or selection != self._selection or selection != current_selection()):
                    raise ValueError('Grant invalidated')

        # Do not hold the view lock during I/O. Revocation can cancel a pending result.
        try:
            check()
            read_declarative_view(library, view['name'], view['sha256'])
            check()
            scope, profile = observe(selection, prior, check)
            read_declarative_view(library, view['name'], view['sha256'])
            with self._lock:
                check()
                self._profile_grants[identity] = scope
                if action == 'grant':
                    view['access'] = {'operation': PROFILE_READ, 'revision': token_hex(16), 'granted': True}
                return {'access': dict(view['access']), 'profile': profile}
        except Exception:
            with self._lock:
                if self._views.get(identity) is view and view['access']['revision'] == request['revision']:
                    self._reset_access(view)
            raise

    def load(self, library, name, expected, *, previous=None):
        package = read_declarative_view(library, name, expected)
        with self._lock:
            if self._closed:
                raise ValueError('Widget session is closed')
            identity = package['id']
            if identity in self._views:
                active = self._views[identity]
                if active['name'] == name and active['sha256'] == expected:
                    return
                if previous != active['sha256']:
                    raise ValueError('Active widget version changed')
            elif previous is not None:
                raise ValueError('Expected active widget is missing')
            elif len(self._views) >= 16:
                raise ValueError('Too many loaded widget views')
            self._views[identity] = {
                'id': identity, 'name': name, 'sha256': expected,
                'version': package['version'], 'display_name': package['display_name'],
                'text': package['text'],
                **({'form': package['form']} if 'form' in package else {}),
            }
            self._profile_grants.pop(identity, None)
            if package.get('operation') == PROFILE_READ:
                self._reset_access(self._views[identity])

    def unload(self, identity, expected):
        if not isinstance(identity, str) or not isinstance(expected, str):
            raise ValueError('Invalid declarative view selection')
        with self._lock:
            view = self._views.get(identity)
            if self._closed or view is None or view['sha256'] != expected:
                raise ValueError('Widget view changed since discovery')
            self._profile_grants.pop(identity, None)
            del self._views[identity]

    def close(self):
        with self._lock:
            self._closed = True
            self._profile_grants.clear()
            self._views.clear()
