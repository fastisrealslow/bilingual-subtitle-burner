from pathlib import Path
import sys
from threading import Barrier,Lock
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import source_supply as supply


def test_prefetch_orders_actual_files_keeps_cache_and_isolates_transfer_failure(monkeypatch):
    found={str(i):dict(id=i) for i in range(9)}
    old={1:{},6:{}}
    seen=[];folders=[];results=[]
    barrier=Barrier(3,timeout=8)
    lock=Lock()
    def download(identifier,path,attempts):
        assert attempts==2
        with lock:
            seen.append(identifier)
            folders.append(path.parent)
        if identifier in (0,2,3):barrier.wait()
        path.write_text(str(identifier))
        if identifier==2:raise ValueError('corrupt ZIP')
    monkeypatch.setattr(supply.fc,'download_reviewed_zip',download)
    for slug,a,path,ready in supply.inventory_downloads(found,old,4):
        if a['id'] in old:
            assert path is ready is None
            results.append((slug,'cached'))
        elif a['id']==2:
            with pytest.raises(ValueError):ready.result()
        else:
            ready.result()
            assert path.read_text()==slug
            results.append((slug,'verified transfer'))
    assert sorted(seen)==[0,2,3,4] and len(set(folders))==4
    assert results==[('0','verified transfer'),('1','cached'),('3','verified transfer'),
                     ('4','verified transfer'),('6','cached')]
    assert not any(f.exists() for f in folders)


def test_zero_budget_only_reuses_present_exact_id(monkeypatch):
    monkeypatch.setattr(supply.fc,'download_reviewed_zip',lambda *a,**k:pytest.fail('download'))
    assert list(supply.inventory_downloads({'one':{'id':1},'two':{'id':2}},{2:{},3:{}},0))==[
        ('two',{'id':2},None,None)]
