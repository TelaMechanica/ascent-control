import hashlib
from functools import reduce
from operator import xor
from pathlib import Path
import shutil
import struct
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'runtime'))
from front_panel_firmware import verify_image


def test_front_panel_transfer_and_display_setup():
    if not shutil.which('node'):
        pytest.skip('Node is not installed')
    subprocess.run(['node', 'tests/nightwitch_front_panel_render.cjs'],
                   cwd=Path(__file__).resolve().parents[1], check=True, timeout=90)


def image(tag=b"NW5D-DEFAULT-V1"):
    header = bytearray(24)
    header[0:2] = bytes([0xe9, 1])
    header[12] = 9
    header[23] = 1
    segment = tag.ljust(16, b"\0") + bytes([0, 2, 3, 4, 0])
    data = header + struct.pack('<II', 0x3ffb0000, len(segment)) + segment
    data.extend(bytes(15 - len(data) % 16))
    data.append(reduce(xor, segment, 0xef))
    return data + hashlib.sha256(data).digest()


def test_single_image_checks():
    data = image()
    assert verify_image(data, "default") == 48
    with pytest.raises(ValueError):
        verify_image(data, "tracker")
    for position in (0, 12, 28, 48, -33, -1):
        damaged = data.copy()
        damaged[position] ^= 128
        if position != -1:
            damaged[-32:] = hashlib.sha256(damaged[:-32]).digest()
        with pytest.raises(ValueError):
            verify_image(damaged, "default")


def test_inspect_build_reads_bindings_and_rejects_changed_application(monkeypatch):
    import front_panel_firmware as firmware
    template = image()
    monkeypatch.setattr(firmware, "_reviewed_template", lambda mode: bytes(template))
    modified = template.copy()
    modified[48] = 4
    modified[-33] ^= 4
    modified[-32:] = hashlib.sha256(modified[:-32]).digest()
    assert firmware.inspect_build(modified, "default") == {
        "up": "network", "down": "wifi", "left": "mode", "right": "network", "center": "none"}
    modified[4] ^= 1
    modified[-32:] = hashlib.sha256(modified[:-32]).digest()
    assert verify_image(modified, "default") == 48
    with pytest.raises(ValueError, match="differs from the reviewed"):
        firmware.inspect_build(modified, "default")


def test_tracker_partner_is_explicit_and_private(tmp_path, monkeypatch):
    import front_panel_firmware as fw
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    monkeypatch.setattr(fw.local_settings, 'save_root', lambda: tmp_path)
    payload = b'NW5D-TRACKER-V1\0' + bytes([1, 2, 3, 4, 5]) + fw.PARTNER_TAG + bytes(6)
    template = image()[:24] + struct.pack('<II', 0x3ffb0000, len(payload)) + payload
    template.extend(bytes(15 - len(template) % 16))
    template.append(reduce(xor, payload, 0xef))
    template = bytes(template + hashlib.sha256(template).digest())
    monkeypatch.setattr(fw, '_reviewed_template', lambda mode: template)
    peer = bytes([2, 3, 4, 5, 6, 7]).hex(':').upper()
    paired = fw.build('tracker', partner=peer)
    assert paired['partner'] == peer
    written = Path(paired['path']).read_bytes()
    assert bytes.fromhex('020304050607') in written
    assert fw.inspect_build(written, 'tracker', partner=peer) == paired['bindings']
    with pytest.raises(ValueError):
        fw.inspect_build(written, 'tracker', partner=bytes([2, 3, 4, 5, 6, 8]).hex(':').upper())
    with pytest.raises(ValueError):
        fw.inspect_build(written, 'tracker')
    unpaired = Path(fw.build('tracker')['path']).read_bytes()
    assert unpaired == template
    assert fw.inspect_build(unpaired, 'tracker') == paired['bindings']
    assert bytes.fromhex('020304050607') not in unpaired
    for bad in (bytes([1, 2, 3, 4, 5, 6]).hex(':').upper(), bytes([0, 0, 0, 0, 0, 0]).hex(':').upper(), bytes([255, 255, 255, 255, 255, 255]).hex(':').upper(), 'invalid', b'bad'):
        with pytest.raises(ValueError):
            fw.build('tracker', partner=bad)
    with pytest.raises(ValueError):
        fw._partner_bytes('default', peer)


def test_transfer_uses_exact_current_build(tmp_path, monkeypatch):
    import front_panel_firmware as fw
    monkeypatch.setattr(fw.local_settings, 'save_root', lambda: tmp_path)
    monkeypatch.setattr(fw, '_reviewed_template', lambda mode: bytes(image()))
    built = fw.build('default')
    path = Path(built['path'])
    assert fw.transfer_image('default',built['sha256']) == path.read_bytes()
    with pytest.raises(ValueError):
        fw.transfer_image('../default',built['sha256'])
    with pytest.raises(ValueError):
        fw.transfer_image('default',built['sha256'][:16]+'0'*48)
    monkeypatch.setattr(fw.local_settings,'front_panel_profiles',lambda: {'default':{'bindings':{}}})
    with pytest.raises(ValueError,match='settings changed'):
        fw.transfer_image('default',built['sha256'])
    path.write_bytes(b'bad')
    with pytest.raises(ValueError,match='changed after build'):
        fw.transfer_image('default',built['sha256'])


def test_shared_candidate_cannot_cross_costume_or_transfer(tmp_path, monkeypatch):
    import front_panel_firmware as fw
    monkeypatch.setattr(fw.local_settings, "PANEL_COSTUMES", ("C01", "C02"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    template = image(b"NW5D-SHARED-V1")
    monkeypatch.setitem(fw._CANDIDATES, "C02", hashlib.sha256(template).hexdigest())
    (tmp_path / "C02.bin").write_bytes(template)
    fw.local_settings.set_panel_costume("C02")
    fw.local_settings.set_panel_assignment("default", "up", "network")
    monkeypatch.setattr(fw, "_SHARED_DIR", tmp_path)
    bindings = fw.local_settings.shared_panel_profile()["bindings"]
    receipt = fw.preview_shared("C02", bindings)
    result = fw.selected_candidate(tmp_path)
    assert receipt["sha256"] == hashlib.sha256(result).hexdigest()
    with pytest.raises(ValueError):
        fw.transfer_image("preview", receipt["sha256"])
    with pytest.raises(ValueError, match="settings changed"):
        fw.preview_shared("C01", bindings)
    fw.local_settings.set_shared_panel_button("up", "none")
    with pytest.raises(ValueError, match="settings changed"):
        fw.preview_shared("C02", bindings)
    assert result[fw.verify_image(result, "shared")] == 4
    with pytest.raises(ValueError):
        fw.transfer_image("C02", hashlib.sha256(result).hexdigest())
    with pytest.raises(ValueError):
        fw.personalize_candidate(template, "C01", {})
    with pytest.raises(ValueError):
        fw.personalize_candidate(template, "C02", fw.local_settings.front_panel_profiles()["tracker"]["bindings"])
    fw.local_settings.set_nightwitch_enabled(False)
    with pytest.raises(ValueError):
        fw.selected_candidate(tmp_path)


@pytest.mark.parametrize("costume", ["C01", "C02"])
def test_private_shared_candidate_round_trip(costume, tmp_path, monkeypatch):
    """Set NIGHTWITCH_CANDIDATE_DIR to test the actual two private builds."""
    import os
    import front_panel_firmware as fw
    directory = os.environ.get("NIGHTWITCH_CANDIDATE_DIR")
    if not directory:
        pytest.skip("Private panel candidates unavailable")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    fw.local_settings.set_panel_costume(costume)
    actions = ("tracker.source", "wifi", "netrunner.ip", "mode", "tracker.elevation")
    for button, action in zip(fw.local_settings.PANEL_BUTTONS, actions):
        fw.local_settings.set_shared_panel_button(button, action)
    original = (Path(directory) / (costume + ".bin")).read_bytes()
    monkeypatch.setattr(fw, "_SHARED_DIR", Path(directory))
    receipt = fw.preview_shared(costume, fw.local_settings.shared_panel_profile()["bindings"])
    result = fw.selected_candidate(directory)
    assert receipt["sha256"] == hashlib.sha256(result).hexdigest()
    offset = fw.verify_image(result, "shared")
    assert not receipt["deployable"]
    with pytest.raises(ValueError, match="review only"):
        fw.shared_transfer_image(costume, receipt["sha256"])
    monkeypatch.setitem(fw._RELEASED_TEMPLATES, costume, fw._CANDIDATES[costume])
    assert fw.shared_transfer_image(costume, receipt["sha256"]) == result
    partner = fw._partner_offset(result)
    assert result[partner:partner + 6] == original[partner:partner + 6] == bytes(6)
    if costume == "C01":
        assert result == original
        assert result[offset:offset + 5] == bytes([0, 2, 3, 4, 0])
        historical = fw.personalize_candidate(original, costume, fw.local_settings.shared_panel_profile()["bindings"])
        assert historical[offset:offset + 5] == bytes([6, 2, 11, 3, 10])
        with pytest.raises(ValueError):
            fw.shared_transfer_image(costume, hashlib.sha256(historical).hexdigest())
    else:
        assert result[offset:offset + 5] == bytes([6, 2, 11, 3, 10])
    assert result[:offset] == original[:offset]
    assert result[offset + 5:-33] == original[offset + 5:-33]
    wrong = "C02" if costume == "C01" else "C01"
    with pytest.raises(ValueError, match="revision"):
        fw.personalize_candidate(original, wrong, fw.local_settings.front_panel_profiles()["default"]["bindings"])


def test_default_edit_preserves_legacy_recovery_actions(tmp_path, monkeypatch):
    import front_panel_firmware as fw
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    settings = fw.local_settings
    original = fw._legacy_bindings("tracker")
    settings.set_panel_assignment("default", "up", "network")
    assert fw._legacy_bindings("tracker") == original
    custom = dict(original, up="next", down="previous")
    doc = settings.load()
    doc["panel_assignments"]["tracker"] = custom
    settings._write(doc)
    settings.set_panel_assignment("default", "right", "mode")
    assert fw._legacy_bindings("tracker") == custom


def test_panel_settings_release_pin_tracks_fixed_c01_application(monkeypatch):
    import front_panel_firmware as fw
    template = bytes(image(b'NW5D-SHARED-V1'))
    bindings = dict(up='tracker.source',down='wifi',left='mode',right='network',center='tracker.elevation')
    digest = hashlib.sha256(template).hexdigest()
    monkeypatch.setattr(fw, '_CANDIDATES', {'C01': digest})
    monkeypatch.setattr(fw, '_RELEASED_TEMPLATES', {})
    with pytest.raises(ValueError):
        fw.panel_options_release_pin(template, 'C01', '1.18.4', bindings)
    monkeypatch.setattr(fw, '_RELEASED_TEMPLATES', {'C01':digest})
    with pytest.raises(ValueError):
        fw.panel_options_release_pin(template, 'C01', 'unknown', bindings)
    with pytest.raises(ValueError):
        fw.panel_options_release_pin(template[:-1], 'C01', '1.18.4', bindings)
    with pytest.raises(ValueError):
        fw.panel_options_release_pin(template, 'C01', '1.18.4', dict(bindings,up='invalid'))
    built = fw.personalize_candidate(template, 'C01', bindings)
    pin = fw.panel_options_release_pin(template, 'C01', '1.18.4', bindings)
    assert pin == ('C01', '1.18.4', hashlib.sha256(template[:-32]).hexdigest())
    assert pin[2] != hashlib.sha256(built[:-32]).hexdigest()
    assert fw.panel_options_release_pin(template, 'C01', '1.18.5', dict(bindings,up='none'))[2] == pin[2]
    assert pin[2] != digest and pin[2] != hashlib.sha256(built).hexdigest()


def test_c01_choices_survive_preview_and_change_without_a_new_image(tmp_path, monkeypatch):
    import front_panel_firmware as fw
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    template = bytes(image(b'NW5D-SHARED-V1'))
    digest = hashlib.sha256(template).hexdigest()
    monkeypatch.setattr(fw, '_CANDIDATES', {'C01':digest})
    monkeypatch.setattr(fw, '_RELEASED_TEMPLATES', {'C01':digest})
    monkeypatch.setattr(fw, '_SHARED_DIR', tmp_path)
    (tmp_path/'C01.bin').write_bytes(template)
    settings = fw.local_settings
    settings.set_panel_costume('C01')
    before = settings.shared_panel_profile()['bindings']
    for action in ('tracker.source','netrunner.ip','none'):
        settings.set_shared_panel_button('up',action)
        draft = settings.shared_panel_profile()['bindings']
        receipt = fw.preview_shared('C01', draft)
        assert receipt['bindings']['up'] == action
        assert receipt['sha256'] == digest and receipt['deployable']
        assert fw.shared_transfer_image('C01',digest) == template
        assert settings.shared_panel_profile()['bindings'] == draft
        if draft != before:
            with pytest.raises(ValueError,match='changed'):
                fw.preview_shared('C01',before)


def test_c01_test_package_requires_edition_opt_in_and_exact_template(tmp_path, monkeypatch):
    from ascent_core import service_receiver as receiver
    image = tmp_path / 'runtime/panel-templates/C01.bin'
    image.parent.mkdir(parents=True)
    image.write_bytes(b'x' * 1132976)
    digest = hashlib.sha256(image.read_bytes()).hexdigest()
    marker = tmp_path / 'ascent_c01_test.txt'
    edition = tmp_path / 'ascent_edition.txt'
    edition.write_bytes(b'acplus')
    monkeypatch.setattr(receiver, '_C01_TEMPLATE', digest)
    assert not receiver._c01_test_package(tmp_path)
    marker.write_bytes(digest.encode())
    assert receiver._c01_test_package(tmp_path)
    edition.write_bytes(b'ac')
    assert not receiver._c01_test_package(tmp_path)
    edition.write_bytes(b'acplus')
    image.write_bytes(b'y' * 1132976)
    assert not receiver._c01_test_package(tmp_path)
