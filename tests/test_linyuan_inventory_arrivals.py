import json
from pathlib import Path
import subprocess
import sys
import time

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import inventory_arrivals as follow
from inventory_arrivals import supply


@pytest.fixture
def review(tmp_path,monkeypatch):
    monkeypatch.setattr(supply,'INVENTORY',tmp_path/'stock.json')
    monkeypatch.setattr(supply.production_status,'STATUS_PATH',tmp_path/'status.json')
    supply.production_status.STATUS_PATH.write_text('original')
    data=dict(inventory={'publishable_now':0},artifacts=[{'artifact_id':41}])
    supply.INVENTORY.write_text(json.dumps(data))
    monkeypatch.setattr(supply.fc,'load_state',lambda:dict(published={}))
    monkeypatch.setattr(supply.fc,'source_inventory',lambda state,x:x['inventory'])
    item=dict(id=42,name='deliver-ly-daily-new',created_at='2026-04-02T10:10:00Z')
    monkeypatch.setattr(supply,'api',lambda path:dict(artifacts=[item]))
    start=follow.datetime.fromisoformat('2026-04-02T10:00:00+00:00').timestamp()
    monkeypatch.setattr(time,'time',lambda:start+3500)
    return start,item,data


@pytest.mark.parametrize('change',[dict(expired=True),dict(id=41),dict(name='review-report'),
                                   dict(created_at='2026-04-02T09:59:59Z')])
def test_ignore_cached_old_missing_or_non_delivery(review,change):
    start,item,data=review
    item.update(change)
    assert follow.refresh(start,[],run=None)=='no_arrivals'


def test_one_rescan_preserves_normal_gates_and_pinned_runs(review):
    start,item,data=review
    calls=[]
    args=['--cover-replay-run','900']
    def run(cmd,**opts):
        assert opts==dict(check=True,timeout=720)
        calls.append(cmd)
    assert follow.refresh(start,args,run=run)=='rechecked'
    assert calls==[[sys.executable,supply.__file__,'--max-new','12',*args]]
    assert json.loads(supply.INVENTORY.read_text())==data


def test_on_timeout_commit_only_completed_first_pass(review):
    start,item,data=review
    def run(*a,**kw):
        supply.INVENTORY.write_text('partial')
        supply.production_status.STATUS_PATH.write_text('new')
        raise subprocess.TimeoutExpired('audit',720)
    with pytest.raises(subprocess.TimeoutExpired):
        follow.refresh(start,[],run=run)
    assert json.loads(supply.INVENTORY.read_text())==data
    assert supply.production_status.STATUS_PATH.read_text()=='original'


def test_do_not_delay_due_slot_or_overrun_budget(review,monkeypatch):
    start,item,data=review
    assert follow.refresh(start-2000,[],run=None)=='next_cycle'
    monkeypatch.setattr(supply.fc,'source_inventory',lambda *a:dict(publishable_now=1))
    assert follow.refresh(start,[],run=None)=='ready_now'
    data['inventory']['publishable_now']=1
    supply.INVENTORY.write_text(json.dumps(data))
    monkeypatch.setattr(supply,'api',None)
    assert follow.refresh(start,[],run=None)=='ready_now'

