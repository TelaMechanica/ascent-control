"""Bounded retry of INITIAL_ACCESS acquisition in first_access.install_key.

The cmd 114 handshake inside the operator's sealed first-access tool is
intermittent: it can return an inconclusive silence (NO_RESPONSE) on a receiver
that accepts it moments later (a bench unit has needed several attempts). install_key
re-runs the SAME proven mechanism a bounded number of times on that silence ONLY.
Every other outcome is conclusive and must stop at once. `attempts=1` must be
exactly the former single-shot behaviour.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'runtime'))

from ascent_core import first_access as fa  # noqa: E402
from ascent_core import service_gate2 as g2  # noqa: E402

# A well-formed single-line public key, so as_key_list()/validate_public_key() pass
# without the test needing a real session.
KEY = ("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGm0cKf4Qq3h2Z7tQe9p0n3Q5kVxY7fL2mWcB1dE8aF"
       " ascent-managed")
TARGET = {"device_name": "Ascent_VRX", "firmware": "Ascent_G_Gnd_19_2_14"}


class _Mech:
    """A stand-in mechanism that returns scripted outcomes and counts its calls.

    The last scripted outcome repeats, so a short script models "keeps returning
    the same silence". `session` stays None: these tests stop before the install
    steps, which is enough to prove the loop's control flow.
    """

    def __init__(self, outcomes):
        self._outcomes = list(outcomes)
        self.calls = 0
        self.session = None

    def __call__(self, target):
        self.calls += 1
        return dict(self._outcomes[min(self.calls - 1, len(self._outcomes) - 1)])


def _run(monkeypatch, outcomes, **kw):
    mech = _Mech(outcomes)
    monkeypatch.setattr(fa._session, "make_mechanism", lambda *a, **k: mech)
    res = fa.install_key(
        target=dict(TARGET), public_key=KEY, tool_path="unused-tool",
        serial_port="COM9", listen_addr="192.168.3.103",
        sleep=lambda *_: None, **kw)
    return mech, res


def test_default_is_a_single_attempt(monkeypatch):
    # attempts defaults to 1: a NO_RESPONSE is returned immediately, not retried,
    # and no attempts bookkeeping leaks into the former single-shot contract.
    mech, res = _run(monkeypatch, [{"result": g2.RESULT_NO_RESPONSE,
                                    "detail": "no callback"}])
    assert mech.calls == 1
    assert res["ok"] is False
    assert res["stage"] == "first_access"
    assert "attempts" not in res


def test_silence_is_retried_up_to_the_bound(monkeypatch):
    # Three NO_RESPONSEs with attempts=3: the mechanism is re-run three times and
    # the failure records how many attempts were spent.
    mech, res = _run(monkeypatch, [{"result": g2.RESULT_NO_RESPONSE}], attempts=3)
    assert mech.calls == 3
    assert res["ok"] is False
    assert res["result"] == g2.RESULT_NO_RESPONSE
    assert res["attempts"] == 3


def test_access_stops_the_retry_loop(monkeypatch):
    # Two silences then ACCESS: the loop stops on ACCESS (not on exhausting the
    # bound) and proceeds past access acquisition. uid0 is absent here, so it lands
    # at the privilege stage -- which proves it left the retry loop at ACCESS rather
    # than retrying a fourth time.
    mech, res = _run(monkeypatch, [
        {"result": g2.RESULT_NO_RESPONSE},
        {"result": g2.RESULT_NO_RESPONSE},
        {"result": g2.RESULT_ACCESS},  # uid0 missing -> privilege not confirmed
    ], attempts=5)
    assert mech.calls == 3
    assert res["ok"] is False
    assert res["stage"] == "privilege"


def test_conclusive_refusal_is_not_retried(monkeypatch):
    # A device refusal / host-side block is conclusive: retrying is pointless and
    # wrong, so it stops on the first attempt even with a generous bound.
    for conclusive in (g2.RESULT_NO_ROUTE, g2.RESULT_MECHANISM_REJECTED,
                       g2.RESULT_NOT_IMPLEMENTED):
        mech, res = _run(monkeypatch, [{"result": conclusive, "detail": "x"}],
                         attempts=3)
        assert mech.calls == 1, conclusive
        assert res["ok"] is False


def test_silence_then_conclusive_stops_at_the_conclusive_outcome(monkeypatch):
    # One silence, then a conclusive refusal: the loop retries the silence once and
    # then stops the moment the outcome is no longer a silence.
    mech, res = _run(monkeypatch, [
        {"result": g2.RESULT_NO_RESPONSE},
        {"result": g2.RESULT_MECHANISM_REJECTED, "detail": "device refused"},
    ], attempts=3)
    assert mech.calls == 2
    assert res["ok"] is False
    assert res["result"] == g2.RESULT_MECHANISM_REJECTED


def test_retry_announces_each_re_attempt(monkeypatch):
    # When a progress sink is supplied, each re-attempt is announced so the panel
    # shows motion instead of a bare "WORKING" during a multi-attempt run.
    lines = []
    mech, res = _run(monkeypatch, [{"result": g2.RESULT_NO_RESPONSE}],
                     attempts=3, on_line=lambda n, t: lines.append(t))
    assert mech.calls == 3
    # Two re-attempts announced (before attempts 2 and 3), not before the first.
    assert sum("re-attempting" in t for t in lines) == 2
