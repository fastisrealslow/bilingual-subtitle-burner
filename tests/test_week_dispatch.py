"""Exercise normal Actions admission with a verified weekly plan."""
from pathlib import Path
import copy
import pytest
import yaml

from test_linyuan_experiment_duration_probe import F, candidate, dispatch_env
from test_linyuan_reserve_integrity import reserve
from test_week_reserve import NOW, stock
import catchup_from_inventory as catchup
import archived_story_dispatch as archive

ROOT=Path(__file__).resolve().parents[1]


def weekly(monkeypatch,kinds):
    monkeypatch.setattr(F.time,'time',lambda:NOW)
    ordinary=dict(portrait=kinds.count('P'),landscape=kinds.count('L'))
    treatment=dict(portrait=kinds.count('T'),landscape=kinds.count('W'))
    current=dict(inventory_fresh=True,ordinary_ready=ordinary,experiment_ready=treatment,
                 week_reserve=stock(kinds),daily_mix_usable=len(kinds),publishable_now=0)
    monkeypatch.setattr(F,'source_inventory',lambda *a:current)
    return current


def test_integrated_counter_uses_expiry_and_current_ledger(monkeypatch):
    st,payload=reserve('p'*28+'l'*28,monkeypatch)
    payload['updated_at']=NOW
    monkeypatch.setattr(F.time,'time',lambda:NOW)
    monkeypatch.setattr(F,'inventory_publication_error',lambda *a:None)
    monkeypatch.setattr(F,'automatic_cover_policy_current',lambda *a:True)
    monkeypatch.setattr(F.experiment,'actual_profile',lambda p:
                        F.experiment.TREATMENT if F.is_landscape(p) else F.experiment.BASELINE)
    assert F.source_inventory(st,payload)['week_reserve']['full']
    st['daily_publish']=dict(date='2026-12-29',count=2,published_hours=[10,14])
    payload['artifacts'][-1]['expires_at']='2026-12-29T18:01:00+08:00'
    current=F.source_inventory(st,payload)
    assert current['week_reserve']['covered']==55
    assert current['week_reserve']['slots'][0]['slot']=='2026-12-29 16'
    assert current['week_reserve']['priority_shortfall']==1
    payload['updated_at']-=3*3600
    assert 'week_reserve' not in F.source_inventory(st,payload)


def test_full_stops_probes_repairs_and_archive_but_not_due_publication(monkeypatch,dispatch_env):
    state,candidates,posts,runs=dispatch_env
    current=weekly(monkeypatch,'P'*28+'W'*28)
    candidates.append(candidate(1,1800))
    monkeypatch.setattr(F,'gh',lambda *a,**kw:pytest.fail('No source requests on a full week'))
    monkeypatch.setattr(F,'pending_rule_recovery',lambda *a:True)
    state['dispatched'].append(dict(slug='old',source_check_retry_after=1))
    assert F._dispatch_admitted(dict(execution_backend='github'))['reserve_full']
    assert not archive.capacity(current,state,set(),NOW)
    assert not catchup.inventory_action(state,current)
    current['publishable_now']=1
    assert catchup.inventory_action(state,current)=='publish-catchup'


def test_only_field_open_no_unrelated_retries_or_ordinary_refill(monkeypatch,dispatch_env):
    state,candidates,posts,runs=dispatch_env
    current=weekly(monkeypatch,'P'*33+'W'*27)
    initial=copy.deepcopy(current)
    state['dispatched'].append(dict(slug='old',source_url='https://weibo.com/99',
        source_check_retry_after=1,output_layout='auto',ts=1))
    monkeypatch.setattr(F,'pending_rule_recovery',lambda *_:True)
    candidates.extend([candidate(1,100),candidate(2,1800),candidate(3,1800)])
    result=F._dispatch_admitted(dict(execution_backend='github'))
    assert len(posts)==result['dispatched']==1 and posts[0]['editorial_profile']==F.experiment.TREATMENT
    assert posts[0]['auto_publish']=='false'
    assert current==initial and result['week_reserve']['shortfall']==1


def test_only_remaining_job_queued_pauses_without_calling_it_full(monkeypatch,dispatch_env):
    state,candidates,posts,runs=dispatch_env
    current=weekly(monkeypatch,'P'*27+'W'*28)
    state['dispatched'].append(dict(slug='normal',ts=1,output_layout='auto'))
    runs.append(dict(status='queued',display_title='中文源出片 · normal'))
    candidates.append(candidate(2,100))
    result=F._dispatch_admitted(dict(execution_backend='github'))
    assert result['waiting_for_active_sources'] and not posts
    assert current['week_reserve']['covered']==55 and not current['week_reserve']['full']
    runs.clear()
    assert F._dispatch_admitted(dict(execution_backend='github'))['dispatched']==1


def test_separate_opportunities_for_ordinary_and_evening(monkeypatch,dispatch_env):
    state,candidates,posts,runs=dispatch_env
    weekly(monkeypatch,'P'*27+'W'*27)
    candidates.extend([candidate(1,1800),candidate(2,100),candidate(3,100)])
    assert F._dispatch_admitted(dict(execution_backend='github'))['dispatched']==2
    assert sum(p.get('editorial_profile')==F.experiment.TREATMENT for p in posts)==1


def test_timer_and_active_workflows_do_not_require_aliyun_credentials():
    work=ROOT/'.github/workflows'
    for name in ('linyuan-source-inventory','linyuan-dispatch-runner','linyuan-publish-runner'):
        raw=(work/(name+'.yml')).read_text()
        assert 'secrets.ALIYUN' not in raw
        doc=yaml.safe_load(raw)
        assert doc.get('on',doc.get(True))['schedule']
    gate=yaml.safe_load((work/'fc-production-deploy.yml').read_text())['jobs']['release-policy']['if']
    assert "github.event_name == 'workflow_dispatch'" in gate and "ALLOW_LEGACY_FC_DEPLOY == '1'" in gate


def test_real_regular_and_field_receipts_wake_one_throttled_refresh(monkeypatch):
    calls=[]
    monkeypatch.setattr(F.time,'time',lambda:NOW)
    monkeypatch.setattr(F,'save_state',lambda *_:None)
    monkeypatch.setattr(F,'log_event',lambda *_:None)
    monkeypatch.setattr(F,'gh',lambda method,path,*a,**kw:calls.append(path))
    state={}
    receipt=F.experiment.production_assignment(NOW,'2026-12-29 10')
    assert F.refresh_after_experiment_publication(state,receipt)
    assert not F.refresh_after_experiment_publication(state,receipt)
    assert not F.refresh_after_experiment_publication({},dict(receipt,slot_number=2))
    assert F.refresh_after_experiment_publication({},F.experiment.production_assignment(NOW,'2026-12-29 14'))
    assert calls==['/actions/workflows/linyuan-source-inventory.yml/dispatches']*2


def test_ordinary_dispatch_cannot_hide_field_source_gap(monkeypatch,dispatch_env):
    state,items,posts,runs=dispatch_env
    weekly(monkeypatch,'P'*11+'W'*3)
    items.append(candidate(5,90))
    sent=[]
    gh=F.gh
    def route(method,path,*a,**kw):
        if path.endswith('linyuan-monitor.yml/dispatches'):
            sent.append(path)
            return {}
        return gh(method,path,*a,**kw)
    monkeypatch.setattr(F,'gh',route)
    result=F._dispatch_admitted(dict(execution_backend='github'))
    assert len(posts)==1 and len(sent)==1 and result['week_reserve']['priority_shortfall']==25
    items.clear()
    F._dispatch_admitted(dict(execution_backend='github'))
    assert len(sent)==1


@pytest.mark.parametrize('ref,expected',[('refs/heads/main',1),('refs/heads/dev',0)])
def test_real_main_wakeups_can_recover_when_no_field_job_started(monkeypatch,tmp_path,ref,expected):
    import dispatch_on_runner as runner
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('GITHUB_EVENT_NAME','workflow_dispatch')
    monkeypatch.setenv('GITHUB_REF',ref)
    monkeypatch.setenv('METERED_BACKGROUND','false')
    monkeypatch.delenv('GITHUB_STEP_SUMMARY',raising=False)
    monkeypatch.setattr(F,'TOKEN','test')
    monkeypatch.setattr(F,'log_event',lambda *a:None)
    monkeypatch.setattr(F,'flush_logs',lambda:None)
    monkeypatch.setattr(F,'dispatch_handler',lambda event, *, field_nominations=None:dict(dispatched=0,week_reserve=stock('P'*28+'W'*10),
                                                              experiment_supply=dict(status='ready')))
    visits=[]
    import story_gap_dispatch
    scans=[]
    monkeypatch.setattr(story_gap_dispatch,'recover',lambda full_scan:scans.append(full_scan))
    monkeypatch.setattr(archive,'recover',lambda:visits.append(1))
    assert runner.main()['completed'] and len(visits)==expected
    assert scans==[True]*expected
