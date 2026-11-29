"""Host-only loopback views admitted by exact public-source archive digests."""

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
from queue import Empty, Queue
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from zipfile import ZipFile

from .widget_catalog_io import open_folder


@dataclass(frozen=True)
class Review:
    widget: str
    revision: str
    digest: str
    files: tuple[str, ...]

    @property
    def build(self):
        return self.revision[:7]


_SERVER = 'host/widget_server.py'
_COMMON = (_SERVER, 'host/local_settings.py', 'widget/index.html')
_PICKER = Review(
    'picker', 'e37f654dbacb2ad2076068d9a7492f241e762cb6',
    'aee5ee56aa12af98dbdd6efac29a1eb4938df330bbb86c58837bfa4c87bd358c',
    _COMMON + ('cells_projection.py', 'picker_projection.py', 'widget/picker.css',
               'widget/picker.js', 'widget/picker_status.js') +
    tuple('host/' + name + '.py' for name in (
        'caddx_picker', 'caddx_picker_device', 'caddx_picker_link',
        'caddx_picker_runtime', 'caddx_relay_qos', 'picker_app', 'picker_backend',
        'picker_claim', 'picker_claim_op', 'picker_deploy', 'picker_store',
        'widget_picker_maintenance')),
)
_NETRUNNER = Review(
    'netrunner', 'ebd26a00890a6528a4f153f839ddd63594395a4a',
    '09c92367b8b03ce41c228bc7540475c3651e4966334bb914d842584cdfffca98',
    _COMMON + ('widget/netrunner.css', 'widget/netrunner.js') +
    tuple('host/' + name + '.py' for name in (
        'netrunner', 'netrunner_channels', 'netrunner_handoff', 'netrunner_host',
        'netrunner_observation', 'netrunner_persist', 'netrunner_pro')),
)
REVIEWS = {
    f'ascent-{entry.widget}-bench-{entry.build}.zip': entry
    for entry in (_PICKER, _NETRUNNER)
}
MAX_VIEW_BYTES = 256 * 1024
_INHERITED_ENV = frozenset({'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'TMPDIR'})


def verify_view(data, review):
    if sha256(data).hexdigest() != review.digest:
        raise ValueError('Reviewed desktop archive digest differs')


class RunningView:
    def __init__(self, data, review, config_root):
        self.process = None
        self.directory = TemporaryDirectory(prefix='ascent-reviewed-view-')
        try:
            root = Path(self.directory.name).resolve()
            with ZipFile(BytesIO(data)) as bundle:
                for name in review.files:
                    target = root / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(bundle.read(name))
            # No receiver, SSH settings or desktop secrets cross this boundary.
            env = {key: value for key, value in os.environ.items() if key.upper() in _INHERITED_ENV}
            env['LOCALAPPDATA'] = str(config_root.absolute())
            self.process = subprocess.Popen(
                [sys.executable, '-I', '-B', str(root / _SERVER), '--parent-pipe'],
                cwd=root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            line = Queue(maxsize=1)

            def read_announcement():
                try:
                    line.put(self.process.stdout.readline(128))
                except (OSError, ValueError, AttributeError):
                    line.put(b'')

            Thread(target=read_announcement, daemon=True).start()
            try:
                match = re.fullmatch(rb'http://127\.0\.0\.1:(\d{1,5})/\r?\n', line.get(timeout=6))
            except Empty:
                match = None
            if not match or not 0 < int(match[1]) <= 65535 or self.process.poll() is not None:
                raise OSError('Reviewed desktop view did not announce a loopback address')
            self.url = f'http://127.0.0.1:{int(match[1])}/'
        except Exception:
            self.close()
            raise

    def close(self):
        if self.process is not None:
            self.process.stdin.close()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
            self.process.stdout.close()
        self.directory.cleanup()


class ReviewedViews:
    """Own only runtimes in REVIEWS and stop them with the desktop host."""

    def __init__(self):
        self._lock = Lock()
        self._running = {}
        self._closed = False

    def status(self):
        with self._lock:
            return [{'id': REVIEWS[name].widget, 'name': name, 'build': REVIEWS[name].build,
                     'url': view.url} for name, view in self._running.items()
                    if view.process.poll() is None]

    def load(self, library, config_root, name):
        review = REVIEWS.get(name)
        if review is None:
            raise ValueError('Unknown reviewed desktop view')
        with open_folder(library) as folder:
            data = folder.read(name, folder.stat(name), MAX_VIEW_BYTES)
        verify_view(data, review)
        with self._lock:
            if self._closed:
                raise OSError('Desktop widget host is closed')
            current = self._running.get(name)
            if current is not None and current.process.poll() is None:
                return
            if current is not None:
                self._running.pop(name).close()
            self._running[name] = RunningView(data, review, config_root)

    def unload(self, name):
        with self._lock:
            view = self._running.pop(name, None)
            if view is not None:
                view.close()

    def close(self):
        with self._lock:
            self._closed = True
            views, self._running = self._running, {}
            for view in views.values():
                view.close()
