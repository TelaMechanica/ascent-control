"""Real canonical-store writes: staging isolation, failure cleanup and durability."""
from pathlib import Path
import json
import multiprocessing
import os
import stat
import sys
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'runtime'))
import widget_layout_store as store
import caddx_widget_config as wc

@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(store.local_settings, 'config_root', lambda: tmp_path)
    return store.store_path()

def layout(name='custom-1920x1080'):
    return wc.Layout(display_profile=name, widgets=[])

def test_sync_and_replace_order_uses_complete_same_directory_document(isolated, monkeypatch):
    store.save(layout('old'));original=isolated.read_bytes();events=[]
    real_sync,real_replace=os.fsync,os.replace
    def sync(fd):
        events.append('directory_sync' if stat.S_ISDIR(os.fstat(fd).st_mode) else 'file_sync')
        real_sync(fd)
    def replace(source,target):
        assert Path(source).parent==isolated.parent and Path(source)!=isolated
        assert isolated.read_bytes()==original
        assert json.loads(Path(source).read_bytes())['display_profile']=='new'
        events.append('replace');real_replace(source,target)
    monkeypatch.setattr(store.os,'fsync',sync);monkeypatch.setattr(store.os,'replace',replace)
    result=store.save(layout('new'))
    assert result==json.loads(isolated.read_bytes())
    assert events==(['file_sync','replace'] if os.name=='nt' else ['file_sync','replace','directory_sync'])
    assert not list(isolated.parent.glob('*.tmp'))

@pytest.mark.parametrize('failure',['file_sync','replace'])
def test_failure_before_replace_preserves_original_and_cleans_own_temp(isolated,monkeypatch,failure):
    store.save(layout('old'));original=isolated.read_bytes()
    def fail(*args):raise OSError('injected failure')
    monkeypatch.setattr(store.os, 'fsync' if failure=='file_sync' else 'replace', fail)
    with pytest.raises(OSError):store.save(layout('new'))
    assert isolated.read_bytes()==original
    assert not list(isolated.parent.glob('*.tmp'))

@pytest.mark.skipif(os.name=='nt',reason='Directory fsync is POSIX-specific')
def test_directory_sync_failure_reports_replaced_but_durability_unknown(isolated,monkeypatch):
    store.save(layout('old'));real_sync=os.fsync
    def sync(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):raise OSError('directory sync failed')
        real_sync(fd)
    monkeypatch.setattr(store.os,'fsync',sync)
    with pytest.raises(store.LayoutStoreError) as error:store.save(layout('new'))
    assert error.value.code=='LAYOUT_DURABILITY_UNKNOWN'
    assert error.value.evidence=={'replaced':True,'durability':'unknown'}
    assert json.loads(isolated.read_bytes())['display_profile']=='new'
    assert not list(isolated.parent.glob('*.tmp'))

def test_preexisting_temp_evidence_is_not_overwritten_or_removed(isolated):
    orphan=isolated.with_suffix('.json.tmp');orphan.write_bytes(b'preserved evidence')
    store.save(layout())
    assert orphan.read_bytes()==b'preserved evidence'
    assert json.loads(isolated.read_bytes())['schema']==store.SCHEMA

def _writer(root,name,barrier,results):
    store.local_settings.config_root=lambda:Path(root)
    real_replace=store.os.replace
    def coordinated(source,target):
        results.put(('staged',str(source),json.loads(Path(source).read_bytes())['display_profile']))
        barrier.wait(timeout=15)
        real_replace(source,target)
    store.os.replace=coordinated
    try:
        store.save(layout(name));results.put(('done',name))
    except Exception as exc:results.put(('failed',name,type(exc).__name__))

def test_two_processes_have_distinct_staging_files_and_complete_replacements(isolated):
    ctx=multiprocessing.get_context('spawn');barrier=ctx.Barrier(2);results=ctx.Queue()
    processes=[ctx.Process(target=_writer,args=(str(isolated.parent),name,barrier,results)) for name in ['writer-a','writer-b']]
    try:
        for process in processes:process.start()
        records=[results.get(timeout=25) for _ in range(4)]
        for process in processes:process.join(timeout=10)
        assert all(process.exitcode==0 for process in processes)
        staged=[row for row in records if row[0]=='staged']
        assert len(staged)==2 and len({row[1] for row in staged})==2
        assert {row[1] for row in records if row[0]=='done'}=={'writer-a','writer-b'}
        assert json.loads(isolated.read_bytes())['display_profile'] in {'writer-a','writer-b'}
        assert not list(isolated.parent.glob('*.tmp'))
    finally:
        for process in processes:
            if process.is_alive():process.terminate();process.join()
        results.close()
