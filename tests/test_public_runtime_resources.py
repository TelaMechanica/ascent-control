"""Runtime file dependencies include workers launched outside Python imports."""
import ast
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_runtime_script_references_are_explicit_package_inputs():
    profile = json.loads((ROOT / 'release/public-payload.json').read_text())
    shipped = {Path(entry['target']).name for entry in profile['files']}
    required = set()
    for source in (ROOT / 'runtime').glob('*.py'):
        for node in ast.walk(ast.parse(source.read_bytes())):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if re.fullmatch(r'[A-Za-z][A-Za-z0-9_.-]*\.(?:py|ps1)', node.value):
                    required.add(node.value)
    assert 'windows_device_inventory.py' in required
    assert required <= shipped, 'Unpackaged script references: ' + repr(sorted(required - shipped))


def test_inventory_worker_runs_as_an_actual_child_process():
    result = subprocess.run([sys.executable, '-I', str(ROOT / 'runtime/windows_device_inventory.py'),
                             r'VID_1D(6[B-F]|7[0-9A-F]|8[0-4])'],
                            capture_output=True, text=True, timeout=15)
    if sys.platform == 'win32':
        assert result.returncode == 0, result.stderr
        doc = json.loads(result.stdout)
        assert doc['supported'] is True and doc['platform'] == 'Windows'
        assert isinstance(doc['usb'], list) and isinstance(doc['network'], list)
    else:
        assert result.returncode == 3
        assert 'requires Windows' in result.stderr


def test_mandatory_embedded_runtime_files_have_pins():
    profile = json.loads((ROOT / 'release/public-payload.json').read_text())
    assert {'python.exe', 'pythonw.exe', 'python312.zip', 'python312._pth'} <= set(profile['dependencies']['pyembed'])
    assert {'bin/gstreamer-1.0-0.dll', 'bin/gstvideo-1.0-0.dll', 'licenses/LGPL-2.1.txt'} <= set(profile['dependencies']['gstreamer'])


def test_reviewed_payload_targets_are_in_the_desktop_publish_inventory():
    import xml.etree.ElementTree as ET
    profile=json.loads((ROOT/'release/public-payload.json').read_text())
    links=set()
    for file in ('src/Ascent.Desktop/Ascent.Desktop.csproj','release/PublicRuntimeInputs.props'):
        for entry in ET.parse(ROOT/file).iter('Content'):
            link=entry.findtext('Link')
            if link:links.add(link.replace(chr(92),'/'))
    required={row['target'] for row in profile['files']}
    assert required <= links, 'Reviewed files omitted from desktop publish: '+repr(sorted(required-links))


def test_public_build_sources_cover_payload_and_match_checkout():
    profile = json.loads((ROOT / 'release/public-payload.json').read_text())
    sources = profile['source_files']
    for entry in profile['files']:
        assert sources.get(entry['source']) == entry['sha256'], entry['source']
    for name, digest in sources.items():
        path = ROOT / name
        assert path.is_file(), name
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest, name


def test_public_msi_verifier_rejects_backend_version_drift(tmp_path):
    from tools.verify_public_build import verify

    release = tmp_path / 'release'
    release.mkdir()
    profile = json.loads((ROOT / 'release/public-payload.json').read_text())
    profile['version'] = '0.43.64'
    (release / 'public-payload.json').write_text(json.dumps(profile))
    (release / 'dependencies.json').write_bytes((ROOT / 'release/dependencies.json').read_bytes())
    with pytest.raises(ValueError, match='Backend version differs'):
        verify(ROOT, tmp_path, 'source')


def test_vrx_max_hf_uses_its_own_approved_render():
    import sys

    sys.path.insert(0, str(ROOT / 'runtime'))
    try:
        from dev_harness import device_image_for_name, device_image_provenance
        from device_naming import display_name
    finally:
        sys.path.pop(0)

    hf = '/assets/devices/Ascent_VRX_MAX_HF.png'
    assert device_image_provenance('Ascent_VRX_Max_HF') == {
        'image': hf, 'exact': True, 'depicts': None}
    assert device_image_for_name('Ascent_VRX_Max_WF') == '/assets/devices/Ascent_VRX_MAX_WF.png'
    assert device_image_for_name('Ascent_VRX_Max') == '/assets/devices/Ascent_VRXMAX.png'
    assert device_image_for_name('Ascent_VRX_Max_XF') is None
    assert display_name('Ascent_VRX_max_HF') == 'Ascent VRX MAX HF'
    assert display_name('Ascent_VRX_Max_WF') == 'Ascent VRX MAX WF'
    assert display_name('Ascent_VRX_MAX_19_2_4') == 'Ascent VRX MAX'


def test_windows_camera_receipt_covers_both_workflows(tmp_path):
    from tools.stage_public_inputs import stage_camera_qualification

    records = json.loads((ROOT / 'release/dependencies.json').read_bytes())
    receipt = (ROOT / 'release/windows-camera-qualification.json').read_bytes()
    proof = json.loads(receipt)
    for mode in ('targets', 'paired_targets'):
        for model in ('z8', 'z40', 'hub'):
            result = proof[mode][model]
            assert result['passed'] is True
            assert result['image_bytes'] > 0
            for field in ['image_sha256', 'application_sha256'] + (
                    ['manifest_sha256'] if mode == 'paired_targets' else []):
                assert re.fullmatch('[0-9a-f]{64}', result[field])

    # A stale receipt must fail before either archive metadata file is replaced.
    directory = tmp_path / 'native_builder/windows-x64'
    directory.mkdir(parents=True)
    manifest = directory / 'manifest.json'
    manifest.write_text(json.dumps({'helper': 'tool', 'files': {'tool': proof['helper_sha256']}}))
    original = manifest.read_bytes()
    with pytest.raises(ValueError, match='metadata differs'):
        stage_camera_qualification(ROOT, tmp_path, records)
    assert manifest.read_bytes() == original
    assert not (directory / 'qualification.json').exists()

    import shutil
    shutil.copytree(ROOT / 'firmware/mode_a', tmp_path / 'firmware/mode_a',
                    ignore=shutil.ignore_patterns('__pycache__'))
    (tmp_path / 'runtime').mkdir()
    for name in proof['runtime_files']:
        shutil.copyfile(ROOT / 'runtime' / name, tmp_path / 'runtime' / name)
    (tmp_path / 'release').mkdir()
    path = tmp_path / 'release/windows-camera-qualification.json'
    proof['paired_targets']['hub']['passed'] = False
    path.write_text(json.dumps(proof))
    with pytest.raises(ValueError, match='Incomplete'):
        stage_camera_qualification(tmp_path, tmp_path, records)
    path.write_bytes(receipt)
    (tmp_path / 'firmware/mode_a/extra.py').touch()
    with pytest.raises(ValueError, match='does not cover'):
        stage_camera_qualification(tmp_path, tmp_path, records)
