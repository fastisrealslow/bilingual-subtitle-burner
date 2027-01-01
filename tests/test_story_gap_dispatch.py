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
    monkeypatch.setattr(fc,'dispatch_handler',lambda e, *, field_nominations=None:dict(week_reserve=dict(priority_shortfall=2,
        covered=26,target=28,priority_covered=12,priority_target=14,shortfall=2),
        experiment_supply=dict(status='stalled')))
    monkeypatch.setattr(flow,'recover',lambda full_scan: [] if full_scan else ['new'])
    r=runner.main()['dispatch_result']
    assert r['experiment_supply']['unread_story_jobs']==['new']
    assert r['dispatched']==1 and r['experiment_supply']['status']=='replenishing'


@pytest.mark.parametrize('status,expected',[
    ('healthy',True),('wrong_run',False),('ordinary',False),('stale',False),
    ('minor',False),('wrong_event',False),('private',False),('other_branch',False)])
def test_early_wakeup_requires_a_current_real_shortfall(monkeypatch,status,expected):
    monkeypatch.setenv('GITHUB_EVENT_NAME','pull_request' if status=='wrong_event' else 'workflow_dispatch')
    monkeypatch.setenv('GITHUB_REF','refs/heads/lab' if status=='other_branch' else 'refs/heads/main')
    monkeypatch.setenv('METERED_BACKGROUND','true' if status=='private' else 'false')
    row={'slug':'valid','production_dispatch_run_id':123,
         'editorial_profile':'baseline' if status=='ordinary' else fc.experiment.TREATMENT}
    monkeypatch.setattr(fc,'load_state',lambda:{'dispatched':[row]})
    monkeypatch.setattr(fc,'source_inventory',lambda s:dict(inventory_fresh=status!='stale',
        week_reserve=dict(priority_shortfall=6 if status=='minor' else 12,full=False)))
    assert runner.large_field_gap_after_production('125' if status=='wrong_run' else '123') is expected


def test_finished_job_has_only_one_replacement(monkeypatch,tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(fc,'TOKEN','test')
    for name,value in dict(GITHUB_REF='refs/heads/main',GITHUB_EVENT_NAME='workflow_dispatch',
                           FINISHED_PRODUCTION_RUN='123',METERED_BACKGROUND='false').items():
        monkeypatch.setenv(name,value)
    monkeypatch.setattr(fc,'log_event',lambda *a:None)
    monkeypatch.setattr(fc,'flush_logs',lambda:None)
    monkeypatch.setattr(runner,'large_field_gap_after_production',lambda _:True)
    def dispatch(event, *, field_nominations=None):
        assert event['_refill_count']==1
        return dict(week_reserve=dict(priority_shortfall=11,covered=17,target=28,
                    priority_covered=3,priority_target=14,shortfall=11),
                    experiment_supply=dict(status='replenishing'))
    monkeypatch.setattr(fc,'dispatch_handler',dispatch)
    monkeypatch.setattr(flow,'recover',lambda full_scan,max_jobs:['new'] if full_scan and max_jobs==1 else [])
    assert runner.main()['dispatch_result']['dispatched']==1


def test_producer_explicitly_wakes_after_inventory_and_only_on_main():
    import yaml
    root=Path(__file__).resolve().parents[1]
    steps=yaml.safe_load((root/'.github/workflows/linyuan-produce-cn.yml').read_text())['jobs']['produce']['steps']
    index=next(i for i,s in enumerate(steps) if 'gh workflow run linyuan-dispatch-runner.yml' in s.get('run',''))
    step=steps[index]
    assert index>next(i for i,s in enumerate(steps) if 'gh workflow run linyuan-source-inventory.yml' in s.get('run',''))
    assert 'finished_production_run="$GITHUB_RUN_ID"' in step['run']
    assert "inputs.editorial_profile == 'field-story-v1'" in step['if']
    assert "github.ref == 'refs/heads/main'" in step['if'] and '!inputs.auto_publish' in step['if']
    assert step['continue-on-error'] is True


def test_verified_readback_is_only_a_new_request_and_never_overwrites_history(example,monkeypatch):
    row,state,runs,original,find=example
    monkeypatch.setattr(fc,'publisher_code_is_current',lambda:True)
    calls=[]
    monkeypatch.setattr(fc,'gh',lambda m,p,x:calls.append(x['inputs']))
    monkeypatch.setattr(fc,'_save_production_receipt',lambda *a:None)
    monkeypatch.setattr(flow,'snapshot',lambda:(state,{},[],dict(landscape=0,portrait=1),1))
    slug,=flow.submit(find())
    old=state['dispatched'][-1]
    old.update(production_dispatch_run_id=66,failed=True)
    saved=deepcopy(old)
    marker={'version':1,'edit':{'original':'和','replacement':'合'}}
    item=(old,row,marker)
    retry,=flow.submit_correction(item)
    assert slug!=retry and retry.startswith('ly-story-gap-')
    assert old==saved
    gap=state['dispatched'][-1]['archive_gap']
    assert gap['retry_of']==slug and gap['correction']==marker
    assert gap['picks']==old['archive_gap']['picks']
    assert calls[-1]['auto_publish']=='false' and calls[-1]['recovery_run_id']=='66'
    assert flow.submit_correction(item)==[] and len(calls)==2


@pytest.mark.parametrize('stale',['parent','inflight','published','stock','empty'])
def test_late_arrivals_block_readback_repeat(example,monkeypatch,stale):
    parent,state,runs,original,find=example
    old=dict(parent,slug='ly-story-gap-test',archive_gap={'version':1},failed=True,
             experiment_mother_sha256='e'*64,production_dispatch_run_id=66)
    state['dispatched'].append(old)
    active=[dict(display_title='中文源出片 · '+old['slug'])] if stale=='inflight' else []
    stock={'artifacts':[dict(slug=old['slug'],parts=[dict(status='verified')])]} if stale=='stock' else {}
    monkeypatch.setattr(flow,'snapshot',lambda:(state,stock,active,dict(landscape=1),1))
    monkeypatch.setattr(fc,'publisher_code_is_current',lambda:True)
    monkeypatch.setattr(fc,'gh',lambda *a:pytest.fail('must not dispatch'))
    if stale=='parent':parent['failed']=True
    if stale=='published':state['published'][old['slug']]={'bvid':'already'}
    assert not flow.submit_correction((old,parent,{} if stale=='empty' else {'version':1}))


def test_final_scan_page_wraps_instead_of_leaving_idle_seats(example,monkeypatch):
    parent,state,runs,original,find=example
    now=(int(time.time()//3600)*2+1)*1800
    parent['ts']=now-7200
    state['dispatched']+=[dict(parent,slug='b',ts=now-7300),dict(parent,slug='c',ts=now-7400)]
    monkeypatch.setattr(flow,'related',lambda *a:[parent])
    candidates=list(flow.discover(state,{},runs,now=now,fetch=lambda *_:original,limit=2))
    assert [o[0]['slug'] for o in candidates]==['a']


@pytest.mark.parametrize('case',['eligible','used','full','active','published','new_version','other_source',
                                  'not_terminal','wrong_pick','other_reason','no_slot','mixed'])
def test_measured_review_only_replays_bound_zero_delivery_once(example,monkeypatch,case):
    parent,state,_,report,_=example
    state['published']={'history':dict(bvid='BV-old')}
    cues=report['cues']
    item=dict(start=0,end=0)
    sha=fc.experiment.digest(cues)
    row=dict(parent,slug='ly-story-gap-old',experiment_mother_sha256='e'*64,
        experiment_parent_slug=parent['slug'],recovery_origin_run_id=10,production_dispatch_run_id=11,
        archive_gap=dict(version=1,transcript_sha256=sha,picks=[item]),output_layout='landscape')
    state['dispatched'].append(row)
    reason='整段取景预检：源 2.02s，原始画面不足以保留完整人脸及头顶余量'
    rejected=dict(category='framing',part=1,reason=reason,retryable=False)
    report['batch_report'].update(slug=row['slug'],accepted=0,accepted_finals=[],retryable=False,rejected=[rejected])
    report['story_selection']=dict(requested_profile=fc.experiment.TREATMENT,candidates=[item],
        selected=[dict(item,story_selection=dict(transcript_sha256=fc.experiment.digest('故事')))],
        transcript_sha256=sha,selection_completed=True,unresolved=[])
    stock=dict(artifacts=[])
    active=[]
    if case=='used':stock['artifacts']=[dict(slug=row['slug'],parts=[dict(status='verified')])]
    if case=='active':active.append(dict(display_title='中文源出片 · '+row['slug']))
    if case=='published':state['published'][row['slug']]={}
    if case=='new_version':row['gap_review_revision']=1
    if case=='other_source':report['batch_report']['source_context']['source_sha256']='d'*64
    if case=='not_terminal':report['batch_report']['retryable']=True
    if case=='mixed':report['batch_report']['accepted_finals']=['file']
    if case=='wrong_pick':report['story_selection']['candidates']=[]
    if case=='other_reason':rejected.update(category='asr_transcript',reason='需要核实金额')
    def api(method,path,*args,**kwargs):
        if method=='GET':
            return dict(id=11,conclusion='failure',head_branch='main',status='completed',
                display_title='中文源出片 · '+row['slug'],path='.github/workflows/'+fc.WF_PRODUCE)
        assert method=='POST' and args[0]['inputs']['auto_publish']=='false'
        return {}
    monkeypatch.setattr(fc,'gh',api)
    monkeypatch.setattr(fc,'_save_production_receipt',lambda *a:None)
    monkeypatch.setattr(fc,'run_with_lease',lambda lease,f:f())
    monkeypatch.setattr(fc,'load_state',lambda:state)
    monkeypatch.setattr(fc,'publisher_code_is_current',lambda:True)
    monkeypatch.setattr(flow,'download',lambda *a:report)
    monkeypatch.setattr(flow,'snapshot',lambda **k:None if case=='full' else
                        (state,stock,active,dict(landscape=int(case!='no_slot'),portrait=1),1))
    assert len(flow.review_legacy(1))==int(case=='eligible')
    assert not flow.review_legacy(1)


@pytest.mark.parametrize('case,limit',[('fresh',2),('last',1),('busy',0),('one',1),('minor',0),
                                       ('short',0),('stale',0),('private',0),('branch',0),('completion',1),('inventory',2),('foreign',0)])
def test_ordinary_retries_leave_a_chance_for_real_field_deficit(monkeypatch,case,limit):
    for k,v in dict(FIELD_RESERVE_FIRST='1',METERED_BACKGROUND='true' if case=='private' else 'false',
                    GITHUB_REPOSITORY=fc.REPO,GITHUB_EVENT_NAME='workflow_dispatch',
                    GITHUB_REF='other' if case=='branch' else 'refs/heads/main').items():
        monkeypatch.setenv(k,v)
    if case in ('inventory','foreign'):
        monkeypatch.delenv('FIELD_RESERVE_FIRST',raising=False)
        repo=fc.REPO if case=='inventory' else 'other/project'
        monkeypatch.setenv('GITHUB_WORKFLOW_REF',repo+'/.github/workflows/linyuan-source-inventory.yml@refs/heads/main')
    monkeypatch.setattr(fc.fc_cost_policy,'ALIYUN_FC_ENABLED',False)
    monkeypatch.setattr(fc,'load_state',lambda:dict(dispatched=[
        dict(slug='0',editorial_profile=fc.experiment.TREATMENT if case=='one' else 'baseline')]))
    monkeypatch.setattr(fc,'source_inventory',lambda s:dict(inventory_fresh=case!='stale',
        week_reserve=dict(priority_shortfall=6 if case=='minor' else 23),
        ordinary_ready=dict(portrait=3 if case=='short' else 8)))
    count={'last':5,'busy':6}.get(case,2)
    monkeypatch.setattr(fc,'gh',lambda m,p,**kw:dict(workflow_runs=[
        dict(display_title='中文源出片 · '+str(i)) for i in range(count if 'queued' in p else 0)]))
    monkeypatch.setattr(flow,'recover',lambda full_scan,max_jobs:list(range(max_jobs)))
    assert runner.field_first(dict(_refill_count=1) if case=='completion' else {})==list(range(limit))


def test_collection_page_is_bound_to_report_and_original_bv_restrictions(example,tmp_path):
    row,_,_,original,find=example
    url='https://www.bilibili.com/video/BV1234567890?p=2'
    row.update(source_url=url,source='bilibili_collection')
    original['batch_report']['source_context']['source_url']=url
    assert find()[0][0]['source_url']==url
    path=tmp_path/'page.zip'
    with zipfile.ZipFile(path,'w') as z:
        z.writestr('batch_report.json',json.dumps(original['batch_report']))
        z.writestr('_tmp/story_selection.json','{}')
        z.writestr('_tmp/cues_raw.json','[]')
    assert flow.read_report(path,row)['batch_report']['source_context']['source_url']==url
    with pytest.raises(ValueError):
        flow.read_report(path,dict(row,source_url=url[:-1]+'3'))
    assert not flow.allowed(row,[dict(bvid='BV1234567890',no_reprint=1)],set())
    for suffix in ('?p=0','?p=2&p=3','?p=3#jump','?p=-1','?p=2&x=1','?p=2/'):
        assert not flow.allowed(dict(row,source_url=url.split('?')[0]+suffix),[],set())


def test_extra_distinct_mothers_only_for_large_public_shortage(monkeypatch):
    n=flow.MAX_RECOVERIES
    for key,value in dict(GITHUB_REPOSITORY=fc.REPO,GITHUB_REF='refs/heads/main',
                          METERED_BACKGROUND='false').items():
        monkeypatch.setenv(key,value)
    plan=dict(planning_days=fc.inventory_targets.FIELD_DAYS,priority_shortfall=4*n)
    assert flow.daily_limit(plan)==2*n
    assert flow.daily_limit(dict(plan,priority_shortfall=n+1))==n+1
    assert flow.daily_limit(dict(plan,priority_shortfall=n))==n
    assert flow.daily_limit(dict(plan,planning_days=7))==n
    monkeypatch.setenv('METERED_BACKGROUND','true')
    assert flow.daily_limit(plan)==n


def test_spend_report_reads_on_open_sources_first(example):
    row,state,runs,original,_=example
    def add(slug,seconds,url):
        state['dispatched'].append(dict(row,slug=slug,ts=row['ts']-seconds,source_url=url))
        runs[slug]=dict(runs['a'],display_title='中文源出片 · '+slug)
    add('old',86400,'https://m.weibo.cn/detail/999')
    add('retry',30,row['source_url'])
    state['dispatched'][-1]['archive_gap']={'version':1}
    add('active',300,'https://m.weibo.cn/detail/777')
    runs['active']['status']='in_progress'
    reads=[]
    list(flow.discover(state,{},runs,now=time.time(),fetch=lambda e,r:reads.append(e['slug'])))
    assert reads==['old']


def test_deploy_scans_once_before_ordinary_admission(monkeypatch,tmp_path):
    monkeypatch.chdir(tmp_path)
    for k,v in dict(GITHUB_REPOSITORY=fc.REPO,GITHUB_REF='refs/heads/main',GITHUB_EVENT_NAME='push',
                    FIELD_RESERVE_FIRST='1',METERED_BACKGROUND='false').items():
        monkeypatch.setenv(k,v)
    monkeypatch.delenv('FINISHED_PRODUCTION_RUN',raising=False)
    monkeypatch.setattr(fc,'TOKEN','test')
    monkeypatch.setattr(fc.fc_cost_policy,'ALIYUN_FC_ENABLED',False)
    monkeypatch.setattr(fc,'log_event',lambda *a:None)
    monkeypatch.setattr(fc,'flush_logs',lambda:None)
    monkeypatch.setattr(fc,'load_state',lambda:dict(dispatched=[]))
    summary=tmp_path/'summary.md'
    monkeypatch.setenv('GITHUB_STEP_SUMMARY',str(summary))
    plan=dict(priority_shortfall=22,priority_covered=6,priority_target=28,
              target=56,covered=34,shortfall=22,planning_days=14)
    monkeypatch.setattr(fc,'source_inventory',lambda s:dict(inventory_fresh=True,
        week_reserve=plan,ordinary_ready=dict(portrait=10)))
    monkeypatch.setattr(fc,'gh',lambda *a,**kw:dict(workflow_runs=[]))
    calls=[]
    monkeypatch.setattr(flow,'recover',lambda full_scan,max_jobs=None:calls.append((full_scan,max_jobs)) or [])
    def ordinary(event, *, field_nominations=None):
        assert field_nominations is runner.runner_field_nominations
        assert '_archive_pass_done' not in event
        calls.append('ordinary')
        return dict(week_reserve=plan,experiment_supply=dict(status='replenishing'))
    monkeypatch.setattr(fc,'dispatch_handler',ordinary)
    monkeypatch.setattr(__import__('archived_story_dispatch'),'recover',lambda:None)
    runner.main()
    assert calls==[(True,2),'ordinary']
    assert '滚动排期覆盖 34/56' in summary.read_text()
