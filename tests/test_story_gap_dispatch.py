"""New source admission must never authorize a historical title or publication."""
import json
from pathlib import Path
import sys
import time
import zipfile
from copy import deepcopy

import pytest

sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'linyuan/fc')]
import story_gap_dispatch as flow
import dispatch_on_runner as runner

fc=flow.fc


@pytest.fixture
def example(monkeypatch):
    row=dict(slug='a',ts=time.time()-3601,source_url='https://m.weibo.cn/detail/123',
             source='weibo_video',author='访谈',editorial_profile=fc.experiment.TREATMENT)
    state=dict(dispatched=[row],published={})
    runs={'a':dict(id=10,status='completed',conclusion='failure',display_title='中文源出片 · a')}
    source=dict(source_url=row['source_url'],source_sha256='e'*64,passed=True,duration_sec=1800)
    original=dict(batch_report=dict(slug='a',source_context=source),cues=[dict(text='故事')])
    picks=[dict(start=0,end=0)]
    monkeypatch.setattr(flow,'catalog',lambda:([],set()))
    monkeypatch.setattr(flow,'proposals',lambda *a:picks)
    monkeypatch.setattr(flow,'fingerprint',lambda *a:{'transcript_ngrams':list(range(20))})
    def find():
        return list(flow.discover(state,{},runs,now=time.time(),fetch=lambda *_:original))
    return row,state,runs,original,find


@pytest.mark.parametrize('field,value',[
    ('source_quality_rejected',True),('failed',True),('archive_gap',{'version':1}),
    ('weekly_full_week','9999-W01'),('author','园园滚雪球'),('source_check_retry_after',1),
    ('editorial_profile','baseline'),('source_url','https://unrelated.invalid/123'),
    ('production_dispatch_run_id',42)])
def test_blocked_sources(example,field,value):
    row,*_,find=example
    row[field]=value
    assert not find()


def test_missing_sibling_or_hold_fails_closed(example,monkeypatch):
    row,state,runs,original,find=example
    assert len(find())==1
    state['dispatched'].append(dict(row,slug='b',failed=True))
    assert not find()
    state['dispatched'].pop()
    monkeypatch.setattr(flow,'catalog',lambda:([],{'123'}))
    assert not find()


def test_evidence_bound_to_source_and_slug(example,tmp_path):
    row,_,_,original,_=example
    path=tmp_path/'batch.zip'
    with zipfile.ZipFile(path,'w') as z:
        z.writestr('batch_report.json',json.dumps(original['batch_report']))
        z.writestr('_tmp/story_selection.json','{}')
        z.writestr('_tmp/cues_raw.json','[]')
    assert flow.read_report(path,row)['batch_report']['slug']=='a'
    with pytest.raises(ValueError):flow.read_report(path,dict(row,source_url='bad'))
    with pytest.raises(ValueError):flow.read_report(path,dict(row,slug='other'))


def test_revalidate_inside_lease_and_send_only_once(example,monkeypatch):
    row,state,_,original,find=example
    options=find()
    calls=[]
    active=[]
    monkeypatch.setattr(flow,'snapshot',lambda:(state,{},active,dict(landscape=1,portrait=1),2))
    monkeypatch.setattr(fc,'publisher_code_is_current',lambda:True)
    monkeypatch.setattr(fc,'gh',lambda method,path,data:calls.append(data['inputs']))
    monkeypatch.setattr(fc,'_save_production_receipt',lambda *a:None)
    active.append({'display_title':'中文源出片 · a'})
    assert flow.submit(options)==[]
    active.clear()
    old=deepcopy(row)
    result=flow.submit(options)
    assert len(result)==1 and result[0].startswith('ly-story-gap-')
    assert state['dispatched'][0]==old
    child=state['dispatched'][-1]
    assert child['archive_gap']['transcript_sha256']==fc.experiment.digest(original['cues'])
    assert child['experiment_mother_sha256']=='e'*64
    assert calls[0]['auto_publish']=='false' and calls[0]['include_full']=='false'
    assert calls[0]['recovery_run_id']=='10'
    assert flow.submit(options)==[] and len(calls)==1


@pytest.mark.parametrize('blocked',['full','stale','active','quota','ordinary'])
def test_capacity(monkeypatch,blocked):
    rows=[dict(slug=str(i),ts=time.time(),archive_gap={'version':1}) for i in range(flow.MAX_RECOVERIES)] if blocked=='quota' else []
    monkeypatch.setattr(fc,'load_state',lambda:{'dispatched':rows})
    monkeypatch.setattr(fc,'gh',lambda method,path,**kw:
        b'{}' if '/contents/' in path else {'workflow_runs':[{}]*3 if blocked=='active' else []})
    monkeypatch.setattr(fc,'source_inventory',lambda *args:dict(inventory_fresh=blocked!='stale',
        ordinary_ready={'portrait':0 if blocked=='ordinary' else 12},
        week_reserve={'priority_shortfall':0 if blocked=='full' else 3}))
    monkeypatch.setattr(fc,'treatment_replenishment_deficits',lambda *a:dict(portrait=3,landscape=0))
    assert flow.snapshot() is None


@pytest.mark.parametrize('event',['schedule','workflow_run'])
def test_runner_recovery_updates_receipt(monkeypatch,tmp_path,event):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(fc,'TOKEN','test')
    for name,value in dict(GITHUB_REF='refs/heads/main',GITHUB_EVENT_NAME=event,
                           METERED_BACKGROUND='false').items():monkeypatch.setenv(name,value)
    monkeypatch.setattr(fc,'log_event',lambda *a:None)
    monkeypatch.setattr(fc,'flush_logs',lambda:None)
    monkeypatch.setattr(fc,'dispatch_handler',lambda e:dict(week_reserve=dict(priority_shortfall=2,
        covered=26,target=28,priority_covered=12,priority_target=14,shortfall=2),
        experiment_supply=dict(status='stalled')))
    monkeypatch.setattr(flow,'recover',lambda full_scan: [] if full_scan else ['new'])
    r=runner.main()['dispatch_result']
    assert r['experiment_supply']['unread_story_jobs']==['new']
    assert r['dispatched']==1 and r['experiment_supply']['status']=='replenishing'
