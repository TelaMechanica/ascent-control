"""First-party release approval and isolation from the standard visual SDK."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from ascent_core import vision_registry as standard
from tools import compose_managed_input as build
from vision_samples import HEADER, digest, encode, sample


def kit(root, *, switches=True, fault=''):
    release, entry, package = sample(fault=fault)
    item = dict(entry=entry, worker_sha256=release.worker_sha256, worker_bytes=release.worker_bytes)
    if switches:
        item['aux_channels'] = [8, 11]
    approval = encode(dict(schema='ascent.vision.approval.v1', label='OUTLINE', releases=[item]))
    # Parser markers only. These files are never run or linked.
    contents = {'worker': HEADER, 'approval.json': approval, 'visionctl': HEADER + b'host',
                'library/' + release.name: package, 'include/reader.h': b'/* reader */',
                'liboutline_input.a': b'!<arch>\n' + bytes(64)}
    doc = dict(abi=2, firmware='19.2.17', profiles=['vrx.max.wf', 'vrx.max.hf'],
               input='managed-side-crsf', manager='visionctl', physical_qualification=False,
               version=release.version, source=entry['provider']['revision'], ac='a'*40,
               files={k: digest(v) for k, v in contents.items()})
    for path, data in contents.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(data)
    return doc


def save(root, doc):
    raw = encode(doc)
    (root / 'build.json').write_bytes(raw)
    return digest(raw)


@pytest.mark.parametrize('age', [80, 40])
def test_prebuilt_manager_display_age(tmp_path, age):
    src, out = tmp_path / 'host', tmp_path / 'stage'
    doc = kit(src)
    path = src / 'approval.json'
    raw = encode(dict(json.loads(path.read_bytes()), frame_age_ms=age))
    path.write_bytes(raw)
    doc['files']['approval.json'] = digest(raw)
    approved = save(src, doc)
    if age == 80:
        assert build.compose(src, approved, out)['approved'] == approved
    else:
        with pytest.raises(ValueError, match='Custom display age'):
            build.compose(src, approved, out)
        assert not out.exists()


def test_reviewed_sdk_command(tmp_path):
    src, out = tmp_path / 'host', tmp_path / 'stage'
    doc = kit(src)
    approved = save(src, doc)
    (src / 'unlisted').write_bytes(b'never stage this')
    script = Path(build.__file__).resolve()
    result = subprocess.run([sys.executable, '-I', '-B', script, src, out, '--reviewed-sha256', approved],
                            cwd=tmp_path, check=True, capture_output=True, timeout=45)
    report = json.loads(result.stdout)
    assert report == json.loads((out / 'receipt.json').read_bytes())
    assert report['approved'] == approved and report['widget'] == 'outline'
    assert report['requires_original_input_owner'] and report['requires_display_owner']
    assert report['physical_qualification'] is False
    assert not (out / 'unlisted').exists()
    for name, sha in doc['files'].items():
        assert digest((out / name).read_bytes()) == sha
    for name, sha in report['registered'].items():
        assert digest((out / 'desktop' / name).read_bytes()) == sha
    assert not standard.RELEASES and not getattr(standard, 'MANAGED_INPUTS', ())
    with pytest.raises(ValueError):
        build.compose(src, approved, out)
    with pytest.raises(ValueError):
        build.compose(src, approved, src / 'output')


@pytest.mark.parametrize('change', [dict(abi=True), dict(abi=2.0), dict(firmware='19.2.14'),
                                    dict(physical_qualification=0), dict(physical_qualification=True),
                                    dict(profiles=['vrx.max.wf']), dict(source='b'*40), dict(ac='short'),
                                    dict(input='custom'), dict(extra=True), dict(version='1.0.0')])
def test_bad_receipt(tmp_path, change):
    src, out = tmp_path / 'host', tmp_path / 'out'
    approved = save(src, {**kit(src), **change})
    with pytest.raises(ValueError):
        build.compose(src, approved, out)
    assert not out.exists()


@pytest.mark.parametrize('fault', ['digest', 'worker', 'library', 'host', 'archive', 'header', 'linked',
                                   'traversal', 'switch', 'profile', 'missing', 'duplicate'])
def test_incomplete_stage_is_never_published(tmp_path, fault):
    src, out = tmp_path / 'host', tmp_path / 'out'
    doc = kit(src, switches=fault != 'switch', fault='substituted' if fault == 'profile' else '')
    files = doc['files']
    if fault == 'missing':
        del files['liboutline_input.a']
    if fault == 'traversal':
        files['include/../other.h'] = '1'*64
    if fault == 'linked':
        path = src / 'include/reader.h'
        path.rename(tmp_path / 'data')
        path.symlink_to(tmp_path / 'data')
    if fault in ('host', 'archive'):
        path = 'visionctl' if fault == 'host' else 'liboutline_input.a'
        (src / path).write_bytes(b'wrong type')
        files[path] = digest(b'wrong type')
    if fault in ('worker', 'library', 'header'):
        key = {'worker': 'worker', 'library': next(n for n in files if n.startswith('library/')),
               'header': 'include/reader.h'}[fault]
        (src / key).write_bytes(b'changed')
    approved = save(src, doc)
    if fault == 'duplicate':
        data = b'{"abi":2,' + encode(doc)[1:]
        (src / 'build.json').write_bytes(data)
        approved = digest(data)
    if fault == 'digest':
        approved = 'f' * 64
    with pytest.raises((ValueError, subprocess.CalledProcessError)):
        build.compose(src, approved, out)
    assert not out.exists()
