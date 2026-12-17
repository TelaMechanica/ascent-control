"""Exercise the startup probe with actual subprocess stdin handling."""
from contextlib import contextmanager
import os
import sys
from types import SimpleNamespace

import pytest

from ascent_core.picker_unload import CLASSIC_STARTUP_PAYLOADS
from ascent_core.receiver_ssh import ReadinessSsh


@pytest.mark.parametrize("version", ["1.2.10", "1.2.11", "1.2.12", None])
def test_classic_startup_probe_uses_real_subprocess_stdin(monkeypatch, version):
    digest = next((key for key, value in CLASSIC_STARTUP_PAYLOADS.items()
                   if value == version), "0" * 64)
    transport = ReadinessSsh(channel=None)
    enrollment = SimpleNamespace(target=None, host_public_key=None, credential=None,
                                 check=lambda: None)

    @contextmanager
    def local_process(*args, **kwargs):
        # Replace SSH only. The production subprocess must accept stdin and
        # parse the same footer as the receiver. No shell commands are run.
        script = ("import sys; assert sys.stdin.buffer.read() == b''; "
                  "assert 'payload.sha256' in sys.argv[1]; "
                  f"sys.stdout.buffer.write(b'{digest}  payload.sha256\\n\\n__AC_WIDGET_RC__0\\n')")
        yield [sys.executable, "-c", script], os.environ.copy()

    monkeypatch.setattr(transport, "_authenticated_args", local_process)
    assert transport._classic_startup_version(enrollment, "0" * 8 + "-0000-0000-0000-" + "0" * 12) == version
