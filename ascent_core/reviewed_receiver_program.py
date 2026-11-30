"""Run a reviewed widget's receiver adapter without sharing host credentials."""

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Thread
import time
from zipfile import BadZipFile, ZipFile

from .service_access import AccessDenied
from .widget_catalog_io import open_folder
from .widget_sdk import MAX_ARCHIVE_BYTES


_MAX_MESSAGE = 96 * 1024
_MAX_COMMANDS = 16
_ENV_KEYS = frozenset({'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'TMPDIR'})

_WORKER = """
import importlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path.cwd() / "host"))

class Transport:
    def run(self, command, timeout):
        print(json.dumps({"command": command, "timeout": timeout}), flush=True)
        message = sys.stdin.buffer.readline(98305)
        if not message or len(message) > 98304:
            raise OSError("Receiver program response unavailable")
        return json.loads(message)

module = importlib.import_module(sys.argv[1])
try:
    result = getattr(module, sys.argv[2])(SimpleNamespace(transport=Transport()))
except (OSError, ValueError) as error:
    result = {"ok": False, "reason": getattr(error, "code", "WIDGET_PROGRAM_UNCONFIRMED"),
              "effects": "POSSIBLE_PARTIAL"}
print(json.dumps({"result": result}), flush=True)
"""


@dataclass(frozen=True)
class ReceiverProgram:
    archive_digest: str
    files: tuple[str, ...]
    module: str
    function: str
    command_timeouts: dict[str, int]


def read_provider_archive(library, filename):
    with open_folder(library) as folder:
        return folder.read(filename, folder.stat(filename), MAX_ARCHIVE_BYTES)


def remember_provider_archive(library, store, filename, digest):
    archive = read_provider_archive(library, filename)
    if sha256(archive).hexdigest() != digest:
        raise AccessDenied('WIDGET_PROVIDER_ARCHIVE_UNVERIFIED')
    store.mkdir(parents=True, exist_ok=True)
    target = store / filename
    with NamedTemporaryFile(dir=store, prefix='.widget-provider-', delete=False) as temporary:
        try:
            temporary.write(archive)
            temporary.close()
            os.replace(temporary.name, target)
        finally:
            if os.path.exists(temporary.name):
                os.unlink(temporary.name)


def provider_archive_root(library, store, filename):
    if (library / filename).is_file() or not (store / filename).is_file():
        return library
    return store


def run_receiver_program(archive, program, execute):
    """Keep the receiver session in the host. Reject any unreviewed command."""
    if (not isinstance(archive, bytes) or len(archive) > MAX_ARCHIVE_BYTES
            or sha256(archive).hexdigest() != program.archive_digest):
        raise AccessDenied('WIDGET_PROVIDER_ARCHIVE_UNVERIFIED')
    with TemporaryDirectory(prefix='ascent-widget-operation-') as directory:
        root = Path(directory)
        try:
            with ZipFile(BytesIO(archive)) as bundle:
                for name in program.files:
                    path = root / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(bundle.read(name))
        except (BadZipFile, KeyError):
            raise AccessDenied('WIDGET_PROVIDER_FILES_MISSING') from None
        env = {name: value for name, value in os.environ.items() if name.upper() in _ENV_KEYS}
        with subprocess.Popen(
            [sys.executable, '-I', '-B', '-c', _WORKER, program.module, program.function],
            cwd=root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        ) as process:
            try:
                result = _exchange(process, program.command_timeouts, execute)
                try:
                    exited = process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    raise AccessDenied('WIDGET_PROGRAM_UNCONFIRMED') from None
                if exited != 0:
                    raise AccessDenied('WIDGET_PROGRAM_UNCONFIRMED')
                return result
            finally:
                process.stdin.close()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def _exchange(process, allowed_commands, execute):
    deadline = time.monotonic() + 120
    for sent in range(_MAX_COMMANDS + 1):
        pending = Queue(maxsize=1)

        def next_message():
            try:
                pending.put(process.stdout.readline(_MAX_MESSAGE + 1))
            except (OSError, ValueError):
                pending.put(b'')

        Thread(target=next_message, daemon=True).start()
        try:
            raw = pending.get(timeout=max(0, deadline - time.monotonic()))
            if not raw or len(raw) > _MAX_MESSAGE or not raw.endswith(b'\n'):
                raise ValueError('Incomplete receiver program message')
            message = json.loads(raw)
        except (Empty, ValueError, RecursionError):
            raise AccessDenied('WIDGET_PROGRAM_UNCONFIRMED') from None
        if isinstance(message, dict) and set(message) == {'result'} and isinstance(message['result'], dict):
            return message['result']
        if not isinstance(message, dict) or set(message) != {'command', 'timeout'}:
            raise AccessDenied('WIDGET_PROGRAM_UNCONFIRMED')
        if sent == _MAX_COMMANDS:
            raise AccessDenied('WIDGET_PROGRAM_UNCONFIRMED')
        command, timeout = message['command'], message['timeout']
        if not isinstance(command, str) or type(timeout) is not int:
            raise AccessDenied('WIDGET_PROGRAM_COMMAND_UNAPPROVED')
        try:
            digest = sha256(command.encode()).hexdigest()
        except UnicodeEncodeError:
            raise AccessDenied('WIDGET_PROGRAM_COMMAND_UNAPPROVED') from None
        if allowed_commands.get(digest) != timeout:
            raise AccessDenied('WIDGET_PROGRAM_COMMAND_UNAPPROVED')
        reply = json.dumps(execute(command, timeout)).encode() + b'\n'
        if len(reply) > _MAX_MESSAGE or time.monotonic() > deadline:
            raise AccessDenied('WIDGET_PROGRAM_UNCONFIRMED')
        try:
            process.stdin.write(reply)
            process.stdin.flush()
        except OSError:
            raise AccessDenied('WIDGET_PROGRAM_UNCONFIRMED') from None
    raise AccessDenied('WIDGET_PROGRAM_UNCONFIRMED')
