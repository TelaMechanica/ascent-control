import pytest

from ascent_core import tracker_bench


def test_prepare_combined_package_already_in_library_without_overwrite(tmp_path, monkeypatch):
    name = 'reviewed-unified.zip'
    (tmp_path / name).write_bytes(b'outer')
    def package(_folder, actual, _pins, _budget):
        assert actual == name
        return b'outer', {'id': 'picker'}, {'reviewed-desktop.zip': b'desktop', 'reviewed-receiver.zip': b'receiver'}
    monkeypatch.setattr(tracker_bench, '_package', package)
    roots = {'library': tmp_path}
    assert tracker_bench.import_candidate(roots, tmp_path, 'library', name, {}) is True
    assert (tmp_path / name).read_bytes() == b'outer'
    assert (tmp_path / 'reviewed-desktop.zip').read_bytes() == b'desktop'
    assert (tmp_path / 'reviewed-receiver.zip').read_bytes() == b'receiver'
    assert tracker_bench.import_candidate(roots, tmp_path, 'library', name, {}) is False


def test_prepare_conflict_refuses_before_publishing_any_component(tmp_path, monkeypatch):
    (tmp_path / 'reviewed-unified.zip').write_bytes(b'outer')
    (tmp_path / 'conflict.zip').write_bytes(b'original')
    monkeypatch.setattr(tracker_bench, '_package', lambda *_args, **_kwargs:
        (b'outer', {'id': 'picker'}, {'new.zip': b'new', 'conflict.zip': b'different'}))
    with pytest.raises(FileExistsError):
        tracker_bench.import_candidate({'library': tmp_path}, tmp_path, 'library', 'reviewed-unified.zip', {})
    assert not (tmp_path / 'new.zip').exists()
    assert (tmp_path / 'conflict.zip').read_bytes() == b'original'


def test_library_source_is_not_a_generic_copy_operation(tmp_path, monkeypatch):
    (tmp_path / 'preview.zip').write_bytes(b'preview')
    monkeypatch.setattr(tracker_bench, '_package', lambda *_args, **_kwargs: (b'preview', {}, None))
    with pytest.raises(ValueError, match='reviewed combined package'):
        tracker_bench.import_candidate({'library': tmp_path}, tmp_path, 'library', 'preview.zip', {})
