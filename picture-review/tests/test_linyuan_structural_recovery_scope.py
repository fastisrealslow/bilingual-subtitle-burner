"""Title edits must not restart an unchanged NoStructuralCandidate source."""
from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan/fc'))
import index as F


@pytest.fixture
def case(monkeypatch):
    candidate=dict(slug='source',failed=True,source_quality_rejected=True,
        source_url='https://www.bilibili.com/video/BVexample',ts=1,
        source_check_attempts=2,quality_retries=1,
        last_error='原文中未找到满足20秒且起止边界明确的连续候选；需核对边界或换源，重复模型请求无助于恢复')
    state=dict(dispatched=[candidate],published={},daily_publish=dict(count=4))
    run=dict(id=123,conclusion='failure',head_sha='old',updated_at='2026-10-22T21:57:47Z')
    changes=[];writes=[]
    def gh(method,path):
        assert method=='GET' and path=='/compare/old...main'
        return dict(files=changes)
    monkeypatch.setattr(F,'gh',gh)
    monkeypatch.setattr(F,'save_state',lambda s:writes.append(deepcopy(s)))
    monkeypatch.setattr(F,'log_event',lambda *a:None)
    return state,candidate,run,changes,writes


@pytest.mark.parametrize('filename,patch',[
    ('linyuan/title_rewrite.py','+ def story_literal_candidates(selection):'),
    ('linyuan/title_rewrite.py','+ def lifetime_holding_hedge_error(title):'),
    ('linyuan/publishing_experiment.py','+ def personal_detail_error(detail):'),
    ('linyuan/produce_cn.py','+ cw=copywrite(cues)'),
    ('linyuan/produce_cn.py','+ title_policy=title_rewrite.VERSION'),
    ('linyuan/produce_cn.py','+ story_selection=choose_stories(cues)'),
    ('linyuan/produce_cn.py','+ # fix source_selection later'),
    ('linyuan/produce_cn.py',None),
])
def test_nonstructural_code_cannot_reopen_empty_candidate_failure(case,filename,patch):
    state,candidate,run,changes,writes=case
    changes.append(dict(filename=filename,patch=patch))
    assert not F._recover_changed_production_rule(state,candidate,run)
    assert candidate['failed'] and candidate['source_quality_rejected']
    assert candidate['source_check_attempts']==2 and candidate['quality_retries']==1
    assert not candidate['automatic_rule_recoveries'] and not writes


@pytest.mark.parametrize('filename,patch',[
    ('linyuan/source_selection.py','+ def speech_opening(text):'),
    ('linyuan/produce_cn.py','+ source_picks=source_selection.select(cues)'),
])
def test_real_structural_repair_keeps_once_only_recovery_and_lifetime_history(case,filename,patch):
    state,candidate,run,changes,writes=case
    changes.append(dict(filename=filename,patch=patch))
    before=deepcopy(state['daily_publish'])
    assert F._recover_changed_production_rule(state,candidate,run)
    assert 'automatic-source-context-v10' in candidate['automatic_rule_recoveries']
    assert not candidate['failed'] and candidate['source_check_attempts']==2
    assert candidate['quality_retries']==1 and state['daily_publish']==before
    candidate['failed']=True
    # The same source_selection patch may also match its existing v41 case;
    # leave that historical case consumed to verify this repair creates no new budget.
    candidate['automatic_rule_recoveries'].setdefault('medium-source-opening-v41',dict(run_id=1))
    assert not F._recover_changed_production_rule(state,candidate,run)
    assert len(writes)==1


def test_real_title_failure_remains_recoverable_after_title_repair(case):
    state,candidate,run,changes,writes=case
    candidate['last_error']='标题文案待重试：保留原话限定条件'
    changes.append(dict(filename='linyuan/title_rewrite.py',patch='+ def lifetime_holding_hedge_error(title):'))
    assert F._recover_changed_production_rule(state,candidate,run)
    assert candidate['source_check_attempts']==2 and len(writes)==1


def test_keynote_proposal_cannot_reopen_an_existing_title_failure(case):
    state,candidate,run,changes,writes=case
    candidate['last_error']='标题文案待重试：未确认嘉宾原话归属'
    changes.extend([
        dict(filename='linyuan/produce_cn.py',patch='+ source_picks=keynote_review["picks"]'),
        dict(filename='linyuan/keynote_proposals.py',patch='+def propose(cues,source_report,call,path):')])
    assert not F._recover_changed_production_rule(state,candidate,run)
    assert candidate['failed'] and candidate['source_check_attempts']==2 and not writes


def keynote_delta(changes):
    changes.append(dict(filename='linyuan/produce_cn.py',patch='\n'.join([
        "+        if (not source_picks and automatic_only() and editorial.CONTENT_POLICY=='reference_v1'",
        "+                source_picks=keynote_review['picks']",
        "+                diagnostics['keynote_proposal_count']=len(source_picks)"])))


def source_evidence(candidate,run,duration):
    candidate['production_failure_summary']=dict(slug=candidate['slug'],run_id=run['id'],
        artifact_id=456,accepted=0,source_context=dict(passed=True,
            source_url=candidate['source_url'],source_sha256='a'*64,
            duration_sec=duration,resolution=dict(width=1920,height=1080)))


@pytest.mark.parametrize('duration',[46.66,96.27,899.99,5400.01,None,True,float('nan')])
def test_actual_long_only_delta_cannot_reopen_short_or_unknown_source(case,duration):
    state,candidate,run,changes,writes=case
    keynote_delta(changes);source_evidence(candidate,run,duration)
    assert not F._recover_changed_production_rule(state,candidate,run)
    assert candidate['failed'] and candidate['source_check_attempts']==2 and not writes
    assert not candidate['automatic_rule_recoveries']


@pytest.mark.parametrize('duration',[900,1253.63,1635.6,5400])
def test_real_long_only_delta_needs_matching_measured_source_and_keeps_history(case,duration):
    state,candidate,run,changes,writes=case
    keynote_delta(changes);source_evidence(candidate,run,duration)
    assert F._recover_changed_production_rule(state,candidate,run)
    assert candidate['source_check_attempts']==2 and candidate['quality_retries']==1
    candidate['failed']=True
    assert not F._recover_changed_production_rule(state,candidate,run)
    assert len(writes)==1


@pytest.mark.parametrize('change',[
    lambda s:s.update(run_id=999),lambda s:s.update(slug='other'),
    lambda s:s.update(accepted=False),lambda s:s.update(artifact_id=0),
    lambda s:s.update(source_context=None),
    lambda s:s['source_context'].update(passed=False),
    lambda s:s['source_context'].update(source_sha256='invalid'),
    lambda s:s['source_context'].update(source_url='https://www.bilibili.com/video/BVdifferent'),
])
def test_keynote_recovery_rejects_unbound_source_context(case,change):
    state,candidate,run,changes,writes=case
    keynote_delta(changes);source_evidence(candidate,run,1253.63)
    change(candidate['production_failure_summary'])
    assert not F._recover_changed_production_rule(state,candidate,run)
    assert candidate['failed'] and not writes


def test_old_zero_candidate_report_without_measured_context_is_not_a_long_source(case):
    state,candidate,run,changes,writes=case
    keynote_delta(changes)
    assert not F._recover_changed_production_rule(state,candidate,run)
    assert candidate['failed'] and not writes


def test_impossible_t_scene_is_not_recovered_by_proposer_it_will_skip(case):
    state,candidate,run,changes,writes=case
    keynote_delta(changes);source_evidence(candidate,run,1635.6)
    candidate['editorial_profile']='field-story-v1'
    candidate['production_failure_summary']['source_context']['resolution']=dict(width=854,height=480)
    assert not F._recover_changed_production_rule(state,candidate,run)
    assert candidate['failed'] and not writes


@pytest.mark.parametrize('duration,eligible',[(59.9,False),(60,True),(814.05,True),
                                               (900,False),(None,False),(True,False)])
def test_medium_proposal_only_reopens_newly_eligible_sources(case,duration,eligible,monkeypatch):
    monkeypatch.setattr(F.editorial,"CONTENT_POLICY","reference_v1")
    state,candidate,run,changes,writes=case
    source_evidence(candidate,run,duration)
    changes.append(dict(filename='linyuan/keynote_proposals.py',
        patch="+    MEDIUM_SOURCE_MIN_SECONDS = 60"))
    assert F._recover_changed_production_rule(state,candidate,run) is eligible
    assert len(writes)==int(eligible)
    if eligible:
        assert 'medium-keynote-v1' in candidate['automatic_rule_recoveries']
        candidate['failed']=True
        assert not F._recover_changed_production_rule(state,candidate,run)


@pytest.mark.parametrize('mutation', ['matched','short','wrong_run','already_accepted','wrong_url',
                                      'missing_digest','version_only','different_error','published'])
def test_cross_chunk_ownership_retry_is_source_and_code_bound(case,mutation):
    state,candidate,run,changes,writes=case
    source_evidence(candidate,run,30 if mutation=='short' else 32.96)
    candidate['last_error']='字幕逐字时间倒退或重叠'
    summary=candidate['production_failure_summary']
    if mutation=='wrong_run':summary['run_id']+=1
    if mutation=='already_accepted':summary['accepted']=1
    if mutation=='wrong_url':summary['source_context']['source_url']='https://www.bilibili.com/video/BVother'
    if mutation=='missing_digest':summary['source_context'].pop('source_sha256')
    if mutation=='different_error':candidate['last_error']='字幕分屏未完成'
    if mutation=='published':state['published'][candidate['slug']]={'bvid':'BVpublished'}
    patch='+WORD_OWNERSHIP_VERSION = 2026121201'
    if mutation!='version_only':
        patch+='\n+        elif match := matching_word_seam(left, right, seam):'
    changes.append(dict(filename='linyuan/qwen_asr_evidence.py',patch=patch))
    assert F._recover_changed_production_rule(state,candidate,run) is (mutation=='matched')
    assert len(writes)==int(mutation=='matched')
    if mutation=='matched':
        assert candidate['source_check_run_id']==run['id']
        assert 'caption-overlap-ownership-v1' in candidate['automatic_rule_recoveries']
        candidate.update(failed=True,ts=1)
        assert not F._recover_changed_production_rule(state,candidate,run)


@pytest.mark.parametrize('state_kind',['active','queued','ready','full','published','expired',
    'old_run','different_digest','low_resolution','untrusted_asset','prior_success','burst','one_left','refill','busy_alias'])
def test_actual_recovered_zero_batch_has_one_idle_slot_and_no_double_dispatch(case,monkeypatch,state_kind):
    state,e,run,changes,writes=case
    monkeypatch.setattr(F.editorial,'CONTENT_POLICY','reference_v1')
    monkeypatch.setattr(F.time,'time',lambda:10000)
    source_evidence(e,run,897.42)
    summary=e['production_failure_summary']
    ctx=summary['source_context']
    ctx['resolution'].update(short_edge=720)
    e.update(source='bilibili_search',output_layout='landscape',title='林园访谈')
    changes.append(dict(filename='linyuan/keynote_proposals.py',patch='+MEDIUM_SOURCE_MIN_SECONDS = 60'))
    assert F._recover_changed_production_rule(state,e,run)
    state.update(rejected=[],pending_retry=[],recent_context_probe_date='1970-01-01')
    if state_kind=='old_run':summary['run_id']=99
    if state_kind=='different_digest':ctx['source_sha256']='unbound'
    if state_kind=='low_resolution':ctx['resolution']['short_edge']=480
    if state_kind=='untrusted_asset':e['asset_url']='https://example.org/other'
    if state_kind=='prior_success':summary['accepted']=1
    if state_kind=='published':state['published'][e['slug']]={'bvid':'BVpublished'}
    if state_kind in ('burst','one_left','refill','busy_alias'):
        for n in range(9):
            other=deepcopy(e)
            other['slug']=f'alias-{n}'
            other['source_url']+=str(n)
            report=other['production_failure_summary']
            report['slug']=other['slug']
            report['source_context'].update(source_url=other['source_url'],
                source_sha256=ctx['source_sha256'] if n==0 else f'{n:064x}')
            state['dispatched'].append(other)
    stock=dict(inventory_fresh=state_kind!='expired',verified_portrait=20,verified_landscape=20,
        daily_mix_usable=40,experiment_ready=dict(portrait=3,landscape=3))
    monkeypatch.setattr(F,'load_state',lambda:state)
    monkeypatch.setattr(F,'source_inventory',lambda *a,**kw:stock)
    monkeypatch.setattr(F,'_collect_source_rejections',lambda *a:0)
    monkeypatch.setattr(F,'obsolete_review_candidates',lambda *a:[])
    monkeypatch.setattr(F.experiment,'production_deficits',lambda *a:dict(portrait=0,landscape=0))
    def pick(items,state,limit,audit):
        audit.update(records=0,candidate_count=0)
        return []
    monkeypatch.setattr(F,'pick',pick)
    sends=[]
    def api(method,path,body=None,**kwargs):
        if method=='POST':
            if path.endswith(F.WF_PRODUCE+'/dispatches'):sends.append(body['inputs'])
            return {}
        if 'runs?' in path:
            busy=[]
            if 'status=in_progress' in path:
                if state_kind=='one_left':busy=[dict(display_title='中文源出片 · other')]*5
                if state_kind=='busy_alias':busy=[dict(display_title='中文源出片 · alias-0')]
            if state_kind=='full':busy=[dict(display_title='中文源出片 · other')]*6
            if ((state_kind=='active' and 'status=in_progress' in path) or
                    (state_kind=='queued' and 'status=queued' in path)):
                busy=[dict(display_title='中文源出片 · '+e['slug'])]
            return dict(workflow_runs=busy)
        if F.DATA_JSON in path:return b'[]'
        if F.SOURCE_INVENTORY_KEY in path:return b'{}'
        return {}
    monkeypatch.setattr(F,'gh',api)
    if state_kind in ('burst','one_left','refill','busy_alias'):
        event=dict(execution_backend='github')
        if state_kind=='refill':event['_refill_count']=2
        F._dispatch_admitted(event)
        slugs={row['slug'] for row in sends}
        assert len(slugs)==len(sends)==dict(burst=6,one_left=1,refill=2,busy_alias=5)[state_kind]
        assert len(slugs & {'alias-0',e['slug']})<=int(state_kind!='busy_alias')
        assert all(row['auto_publish']=='false' for row in sends)
        return
    F._dispatch_admitted({'execution_backend':'github'})
    F._dispatch_admitted({'execution_backend':'github'})
    assert len(sends)==int(state_kind=='ready')
    if sends:
        assert sends[0]['recovery_run_id']=='123' and sends[0]['auto_publish']=='false'


@pytest.mark.parametrize('problem',['none','artifact','wrong_run','wrong_branch','different_slug',
    'successful','already_used','updated_proposer','unknown_proposer','missing_proof','size','spent'])
def test_recovery_outside_first_thousand_requires_actual_old_and_deployed_files(case,monkeypatch,problem):
    state,e,run,changes,writes=case
    monkeypatch.setattr(F.editorial,'CONTENT_POLICY','reference_v1')
    e.update(production_rules_version=F.PRODUCTION_RULES_VERSION,
             failure_evidence=dict(run_id=123,retained=True,artifact_id=456,name='production-reject-source'))
    run.update(head_sha='a'*40,head_branch='main',display_title='中文源出片 · source',
               path='.github/workflows/'+F.WF_PRODUCE,status='completed')
    source_evidence(e,run,106.86)
    ctx=e['production_failure_summary']['source_context']
    ctx['resolution']['short_edge']=1080
    if problem=='size':ctx['resolution']['short_edge']=480
    if problem=='artifact':e['failure_evidence']['artifact_id']=455
    if problem=='missing_proof':e.pop('failure_evidence')
    if problem=='wrong_run':run['id']=125
    if problem=='wrong_branch':run['head_branch']='experiment'
    if problem=='different_slug':run['display_title']='中文源出片 · unrelated'
    if problem=='successful':run['conclusion']='success'
    if problem=='already_used':state['published']['other']=dict(parts=[dict(source_sha256='a'*64)])
    if problem=='spent':e['automatic_rule_recoveries']={'medium-keynote-v1':dict(run_id=123)}
    def get(method,path,*a,**kw):
        assert method=='GET'
        if path.startswith('/actions/workflows/'):return dict(workflow_runs=[])
        if path=='/actions/runs/123':return run
        if path.startswith('/contents/linyuan/keynote_proposals.py?ref='):
            sha=F.MEDIUM_PROPOSER if path.endswith('=main') else F.LONG_ONLY_PROPOSER
            if problem=='updated_proposer' and path.endswith('=main'):sha='b'*40
            if problem=='unknown_proposer' and not path.endswith('=main'):sha='c'*40
            return dict(type='file',path='linyuan/keynote_proposals.py',sha=sha)
        if path.startswith('/compare/'):
            assert problem in ('unknown_proposer','updated_proposer')
            raise F.urllib.error.HTTPError(path,422,'comparison too large',None,None)
        raise AssertionError(path)
    monkeypatch.setattr(F,'gh',get)
    monkeypatch.setattr(F,'_verified_recovery_runs',lambda *a:[])
    assert F._recover_rule_backlog(state,{'source':e})==int(problem=='none')
    assert e['failed']==(problem!='none')
    if problem=='none':
        proof=e['automatic_rule_recoveries']['medium-keynote-v1']
        assert proof['previous_blob']==F.LONG_ONLY_PROPOSER and proof['current_blob']==F.MEDIUM_PROPOSER
        assert e['source_check_run_id']==123 and e['source_check_attempts']==2
        assert not F._historical_medium_runs(state,{'source':e})


@pytest.mark.parametrize('mode', ['short','picture','asr','duplicate','unknown','old_file','accepted','spent','duration','off_profile','foreign','no_evidence','wrong_stage','mixed','stale'])
def test_recover_verified_original_windows_once(case,monkeypatch,mode):
    state,e,run,changes,writes=case
    monkeypatch.setattr(F.editorial,'CONTENT_POLICY','reference_v1')
    e.update(production_rules_version=F.PRODUCTION_RULES_VERSION,editorial_profile='baseline',
        failure_evidence=dict(run_id=123,retained=True,artifact_id=456,name='production-reject-source'))
    run.update(head_sha='a'*40,head_branch='main',display_title='中文源出片 · source',
               path='.github/workflows/'+F.WF_PRODUCE,status='completed')
    source_evidence(e,run,35.9 if mode=='short' else 146.02)
    r=e['production_failure_summary']
    c=r['source_context']
    c['resolution']['short_edge']=1080
    if mode!='short':
        e['last_error']={'asr':'原始ASR存在影响理解的疑点，禁止猜改后发布：[{"quote":"测试"}]',
            'duplicate':'与已发布内容文字指纹重复：转写片段重合 47%（BV1）'}.get(mode,'整段取景预检：源 6.00s，来源角标覆盖必须保留的人脸或头顶区域')
    r['failures']=[dict(stage='editorial-selection' if mode=='short' else 'part-quality',reason=e['last_error'])]
    if mode=='duration':c['duration_sec']=35
    if mode=='unknown':r['failures'][0]['reason']='unknown'
    if mode=='accepted':r['accepted']=1
    if mode=='spent':e['automatic_rule_recoveries']={F.WINDOW_RULE:dict(run_id=123)}
    if mode=='off_profile':e['editorial_profile']='field-story-v1'
    if mode=='foreign':c['source_url']+='other'
    if mode=='no_evidence':e.pop('failure_evidence')
    if mode=='wrong_stage':r['failures'][0]['stage']='model-error'
    if mode=='mixed':r['failures'].append(dict(stage='part-quality',reason='人声不符'))
    if mode=='stale':e['ts']=1900000000
    def get(method,path):
        assert method=='GET'
        if path.startswith('/actions/workflows/'):return dict(workflow_runs=[])
        if path=='/actions/runs/123':return run
        if path.startswith('/contents/linyuan/keynote_proposals.py?ref='):
            old='b'*40 if mode=='old_file' else F.PRE_WINDOW_PROPOSER
            return dict(type='file',path='linyuan/keynote_proposals.py',
                        sha=F.MEDIUM_PROPOSER if path.endswith('=main') else old)
        raise AssertionError(path)
    monkeypatch.setattr(F,'gh',get)
    monkeypatch.setattr(F,'_verified_recovery_runs',lambda *a:[])
    success=mode in ('short','picture','asr','duplicate')
    assert F._recover_rule_backlog(state,{'source':e})==int(success)
    assert e['failed']==(not success)
    if success:
        assert F.pending_rule_recovery(e)
        assert not F._historical_medium_runs(state,{'source':e})
        e['automatic_rule_recoveries'][F.WINDOW_RULE]['current_blob']=F.FIRST_WINDOW_PROPOSER
        assert F.pending_rule_recovery(e)
        e['automatic_rule_recoveries'][F.WINDOW_RULE]['current_blob']='d'*40
        assert not F.pending_rule_recovery(e)


@pytest.mark.parametrize('ready,expected',[(5,1),(6,0),(0,3)])
def test_history_budget_counts_ready_distinct_sources_only(case,monkeypatch,ready,expected):
    state,e,run,changes,writes=case
    monkeypatch.setattr(F.editorial,'CONTENT_POLICY','reference_v1')
    monkeypatch.setattr(F.time,'time',lambda:10000)
    state['dispatched']=[]
    def row(n):
        item=deepcopy(e)
        item.update(slug='test-'+str(n),source_url=e['source_url']+str(n),
                    production_rules_version=F.PRODUCTION_RULES_VERSION)
        source_evidence(item,dict(id=n),106.86)
        ctx=item['production_failure_summary']['source_context']
        ctx.update(source_sha256=f'{n:064x}')
        ctx['resolution']['short_edge']=1080
        item['failure_evidence']=dict(run_id=n,retained=True,artifact_id=456,
                                      name='production-reject-'+item['slug'])
        state['dispatched'].append(item)
        return item
    for n in range(1,12):
        x=row(n)
        x.update(failed=False,source_quality_rejected=False,source_check_retry_after=9999,
            source_check_run_id=n,recovery_origin_run_id=n,
            automatic_rule_recoveries={'medium-keynote-v1':dict(run_id=n,ts=9999)})
        ctx=x['production_failure_summary']['source_context']
        if n==ready+1 and ready:ctx['source_sha256']=f'{1:064x}'
        elif n>ready:ctx['resolution']['short_edge']=480
    targets=[row(n) for n in range(20,24)]
    calls=[]
    def get(method,path):
        assert method=='GET' and path.startswith('/actions/runs/')
        n=int(path.rsplit('/',1)[-1])
        calls.append(n)
        return dict(run,id=n,head_sha='a'*40,head_branch='main',
                    display_title='中文源出片 · test-'+str(n),
                    path='.github/workflows/'+F.WF_PRODUCE,status='completed')
    monkeypatch.setattr(F,'gh',get)
    runs=F._historical_medium_runs(state,{x['slug']:x for x in targets})
    assert len(runs)==len(calls)==expected
    assert not writes and all(x['failed'] for x in targets)
