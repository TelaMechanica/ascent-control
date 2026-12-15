"""Goal lock: one-touch INITIAL enrollment on a brand-new, factory-fresh unit, for
each supported family -- Ascent VRX (Classic), Ascent VRX Pro, Ascent VRX Max.

"Factory fresh" means the receiver holds no managed key yet: the trusted-host probe
reports not-trusted, so the orchestrator must NOT take the already-enrolled reverify
shortcut. It must run first access, install the key, and then prove it with the
authenticated verify that is the only trust-writing path. This is exactly the
behaviour the December-14 consolidation regression broke and the operator required
restored across the three families; it is also what the removed firmware-attempt gate
would otherwise have blocked on an unlisted factory version.

These drive the real dev_harness wiring via the shared doubles in
test_service_mode_activate, so a regression anywhere in that path (retry removal,
firmware designation drop, or a re-introduced attempt gate) turns this red.
"""
import pytest

# Import the autouse fixture too. Keep test audit data outside the runtime tree.
from test_service_mode_activate import _isolate_service_mode_audit, _wire


# (label, target, install platform) -- exact catalog identifiers, factory versions.
FAMILIES = [
    ("Ascent VRX (Classic) 19.2.17",
     {"device_id": "fresh-classic", "device_name": "Ascent_G_Gnd_19_2_17",
      "firmware": "Ascent_G_Gnd_19_2_17"}, "gnd485"),
    ("Ascent VRX (Classic) 19.2.14",
     {"device_id": "fresh-classic14", "device_name": "Ascent_G_Gnd_19_2_14",
      "firmware": "Ascent_G_Gnd_19_2_14"}, "gnd485"),
    ("Ascent VRX Pro 18.21.10",
     {"device_id": "fresh-pro", "device_name": "Ascent_VRX_Pro",
      "firmware": "Ascent_VRX_Pro_18_21_10"}, "max"),
    ("Ascent VRX Max WF 19.2.14",
     {"device_id": "fresh-maxwf14", "device_name": "Ascent_VRX_max_WF",
      "firmware": "Ascent_VRX_Max_19_2_14"}, "max"),
    ("Ascent VRX Max WF 19.2.17",
     {"device_id": "fresh-maxwf17", "device_name": "Ascent_VRX_max_WF",
      "firmware": "Ascent_VRX_Max_19_2_17"}, "max"),
    ("Ascent VRX Max HF 18.21.7",
     {"device_id": "fresh-maxhf", "device_name": "Ascent_VRX_max_HF",
      "firmware": "Ascent_VRX_Max_18_21_7"}, "max"),
    ("Ascent VRX Max HF 19.2.17",
     {"device_id": "fresh-maxhf17", "device_name": "Ascent_VRX_max_HF",
      "firmware": "Ascent_VRX_Max_19_2_17"}, "max"),
]


@pytest.mark.parametrize("label,target,platform",
                         FAMILIES, ids=[f[0] for f in FAMILIES])
def test_factory_fresh_unit_completes_initial_enrollment(monkeypatch, label, target, platform):
    import dev_harness as app
    # trusted=False -> factory fresh: no managed key present, so no reverify shortcut.
    svc, log = _wire(monkeypatch, target=target, trusted=False,
                     install_result={"ok": True, "installed": 1,
                                     "platform": platform, "detail": "installed"})
    result = app.local_service_activate({})

    assert result["ok"] is True, label                       # one-touch succeeded
    assert any(e[0] == "install_key" for e in log), label    # INITIAL enrollment ran
    assert svc.verify_token is not None, label               # authenticated verify ran
    assert svc.records, label                                 # trust was recorded (only via verify)


def test_factory_fresh_does_not_take_the_reverify_shortcut(monkeypatch):
    # The guard the operator named: a factory-fresh unit must not have saved-key
    # verification substituted for initial enrollment. With no trust present, the
    # key IS installed (contrast: an already-enrolled unit skips install_key).
    import dev_harness as app
    svc, log = _wire(monkeypatch,
                     target={"device_id": "fresh", "device_name": "Ascent_VRX_max_WF",
                             "firmware": "Ascent_VRX_Max_19_2_17"},
                     trusted=False)
    result = app.local_service_activate({})
    assert result["ok"] is True
    assert any(e[0] == "install_key" for e in log)   # installed, not merely reverified


def test_production_first_access_requests_bounded_retries(monkeypatch):
    # The caller-side half of the first-access retry: the cmd-114 handshake is
    # intermittent, so the production activation MUST ask install_key to re-attempt a
    # NO_RESPONSE silence (attempts > 1). Restoring only the install_key loop without
    # this wiring left one-touch single-shot ("green only randomly"). This locks the
    # wiring so the gap cannot silently return.
    import dev_harness as app
    from ascent_core import first_access as fa
    captured = {}

    def _install(**kw):
        captured["attempts"] = kw.get("attempts")
        return {"ok": True, "installed": 1, "platform": "gnd485", "detail": "installed"}

    _wire(monkeypatch,
          target={"device_id": "classic", "device_name": "Ascent_VRX",
                  "firmware": "Ascent_G_Gnd_19_2_17"},
          trusted=False)
    monkeypatch.setattr(fa, "install_key", _install)   # override the _wire double
    app.local_service_activate({})

    assert app._FIRST_ACCESS_ATTEMPTS > 1
    assert captured.get("attempts") == app._FIRST_ACCESS_ATTEMPTS


def test_factory_fresh_host_mints_the_managed_credential_during_activation(monkeypatch):
    # "Brand new factory fresh" also means a first-ever setup where the HOST holds no
    # managed key yet. One-touch must mint it in-flight (generate_windows_credential)
    # rather than refuse -- so a fresh laptop + fresh receiver activates in one press.
    import dev_harness as app

    class _FreshStore:
        def __init__(self):
            self.present = False      # fresh host: nothing yet
        def status(self):
            return {"credential_present": self.present}
        def load(self):
            return type("K", (), {"public_key": "ssh-ed25519 AAAAMINTED fresh"})()

    store = _FreshStore()
    minted = []

    def _generate(s, key_type=None):
        minted.append(key_type)
        s.present = True              # minting makes it present, as the real call does

    svc, log = _wire(monkeypatch,
                     target={"device_id": "fresh-host", "device_name": "Ascent_VRX_max_WF",
                             "firmware": "Ascent_VRX_Max_19_2_17"},
                     trusted=False)
    monkeypatch.setattr(app, "_selected_service_credential", lambda kind: store)
    monkeypatch.setattr(app, "generate_windows_credential", _generate)

    result = app.local_service_activate({})
    assert result["ok"] is True
    assert minted, "a fresh host must mint the managed credential during one-touch"
    assert any(e[0] == "install_key" for e in log)   # then install + verify as usual
    assert svc.verify_token is not None
