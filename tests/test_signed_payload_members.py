from io import BytesIO
from zipfile import ZipFile
import pytest
from ascent_core import widget_release, tracker_bench


def zipped(*pairs):
    output = BytesIO()
    with ZipFile(output, "w") as z:
        for name, data in pairs:
            z.writestr(name, data)
    return output.getvalue()


@pytest.mark.parametrize("extra", ["payload/unexpected", "payload/OK", "PAYLOAD/ok", "doc/../x"])
def test_exact_names(extra):
    package = zipped(("payload/ok", b"1"), (extra, b"2"))
    with pytest.raises(ValueError):
        widget_release.payload_digests(package, names={"ok"})


def test_expanded_limit_includes_metadata(monkeypatch):
    package = zipped(("payload/ok", b"1"), ("manifest.json", b"x" * 2048))
    import zipfile
    bio = BytesIO()
    with ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("payload/ok", b"1")
        z.writestr("manifest.json", b"x" * 2048)
    assert len(bio.getvalue()) < 1024 < len(package)
    monkeypatch.setattr(widget_release, "_MAX_PAYLOAD_BYTES", 1024)
    with pytest.raises(ValueError):
        widget_release.payload_digests(bio.getvalue(), names={"ok"})


def test_ambiguous_profile_rejected():
    files = zipped(("payload/ok", b"1"))
    variants = zipped(("variants/max.zip", files), ("variants/MAX.zip", files))
    outer = zipped(("bundle.zip", variants))
    with pytest.raises(ValueError):
        tracker_bench.extract_receiver_payload(outer, "bundle.zip", "variants/max.zip", {"ok"})


def test_same_version_different_widgets_keeps_mapster_payload(monkeypatch):
    from ascent_core import mapster_lifecycle as life
    version = "1.2.15"
    row = dict(widget="mapster", bundle_name="new.zip", bundle_sha256="a" * 64,
               members={}, files={"ascent_map_engine": "b" * 64}, component_version="1.2.8")
    monkeypatch.setattr(tracker_bench, "PAYLOAD_UPDATES", {
        ("mapster", version): row, ("picker", version): dict(widget="picker"),
    })
    assert life.receiver_release(version)[0] == "new.zip"


@pytest.mark.parametrize('fault', ['profile', 'version', 'extra', 'channels', 'none'])
def test_netrunner_receiver_variant_keeps_its_own_profile(fault):
    from hashlib import sha256
    import json
    files = {'ascent_wifi_channels': b'channels', 'wpa_cli': b'cli', 'wpa_supplicant': b'old'}
    base = dict(files={n: sha256(b).hexdigest() for n, b in files.items()}, startup_sha256='a' * 64)
    files['wpa_supplicant'] = b'new'
    if fault == 'channels':
        files['ascent_wifi_channels'] = b'other'
    descriptor = dict(package_id='netrunner', version='2.10.12' if fault == 'version' else '2.10.13',
                      kind='widget', family='netrunner', requires_product='ascent-control')
    data = [('package.json', json.dumps(descriptor).encode()),
            ('receiver-profile.json', json.dumps(dict(profile='max' if fault == 'profile' else 'pro')).encode()),
            *(('payload/' + n, v) for n, v in files.items())]
    if fault == 'extra':
        data.append(('unreviewed', b'ignored'))

    def pin():
        return tracker_bench.netrunner_payload_pin(zipped(*data), base, profile='pro', version='2.10.13')

    if fault != 'none':
        with pytest.raises(ValueError):
            pin()
    else:
        result = pin()
        assert result['profile'] == 'pro-18.21.10'
        assert result['files']['wpa_supplicant'] == sha256(b'new').hexdigest()
        assert result['startup_sha256'] == base['startup_sha256']


def test_netrunner_signed_component_keeps_bundled_receipt_and_pro_pin(monkeypatch):
    from ascent_core import reviewed_views
    baseline = 'ascent-netrunner-2.10.12.zip'
    latest = 'ascent-netrunner-2.10.13.zip'
    profile = 'pro-18.21.10'
    pin = dict(version='2.10.1', files={'wpa_cli': 'a' * 64}, startup_sha256='b' * 64)
    pins = {'netrunner-pro-2.10.1': pin}
    _, prior = tracker_bench.netrunner_pairs(profile, pins)
    monkeypatch.setitem(tracker_bench.UNIFIED_WIDGET_SPECS, latest,
                        ('netrunner', '2.10.13', reviewed_views.OBSERVED_AP_NETRUNNER, 'fixture', 'new.zip'))
    monkeypatch.setitem(tracker_bench.RECEIVER_BUNDLES, 'new.zip', ('netrunner', '2.10.13', 'd' * 64))
    new = dict(pin, version='2.10.13', files={'wpa_cli': 'c' * 64}, profile=profile)
    payload = dict(component_version='2.10.13', profiles={'netrunner-pro-2.10.13': new})
    monkeypatch.setitem(tracker_bench.PAYLOAD_UPDATES, ('netrunner', '2.10.13'), payload)
    _, pairs = tracker_bench.netrunner_pairs(profile, tracker_bench.signed_netrunner_pins(pins))
    assert pairs[baseline] == prior[baseline]
    assert pairs[latest].files == new['files']
    assert pairs[latest].digest != pairs[baseline].digest
