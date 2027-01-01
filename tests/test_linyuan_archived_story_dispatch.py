import json
from pathlib import Path
import sys
import zipfile
import pytest

sys.path[:0]=[str(Path(__file__).resolve().parents[1]/p) for p in ('linyuan/fc','linyuan')]
import archived_story_dispatch as archive
import dispatch_on_runner as runner

fc=archive.fc
stock=dict(ordinary_ready=dict(portrait=4,landscape=0),experiment_ready=dict(landscape=0,portrait=0),inventory_fresh=True)
parent=dict(slug='old',source_url='https://m.weibo.cn/detail/1234',editorial_profile=fc.experiment.TREATMENT)


def test_capacity_never_takes_over_normal_slots(monkeypatch):
    monkeypatch.setattr(fc.experiment,'production_preparing',lambda:True)
    assert archive.capacity(stock,{'dispatched':[]},set(),100)
    for portrait,wide in ((0,3),(4,0),(3,1),(1,1),(2,2),(0,5),(8,6),(6,7),(7,7),(13,14)):
        low=stock|dict(experiment_ready=dict(portrait=portrait,landscape=wide))
        assert archive.capacity(low,{'dispatched':[]},set(),100)
    for change in (dict(inventory_fresh=False),dict(ordinary_ready={'landscape':3,'portrait':0}),dict(experiment_ready={'landscape':14,'portrait':14}),dict(experiment_ready={'portrait':2})):
        assert not archive.capacity(stock|change,{'dispatched':[]},set(),100)
    assert not archive.capacity(stock,{'dispatched':[parent]}, {'old'},100)
    assert not archive.capacity(stock,{'dispatched':[]},set(range(fc.MAX_ACTIVE_SOURCES)),100)
    rows=[dict(slug=str(i),ts=99,archive_event_revision=1) for i in range(2)]
    assert not archive.capacity(stock,{'dispatched':rows},set(),100)


def test_digest_and_report_must_belong_to_original(monkeypatch,tmp_path):
    path=tmp_path/'e.zip'
    monkeypatch.setattr(archive,'additional',lambda *_:[{'start':2,'end':5}])
    cues=[{'text':'原话'}]
    with zipfile.ZipFile(path,'w') as z:
        z.writestr('batch_report.json',json.dumps(dict(slug='old',source_context=dict(passed=True,
            source_sha256='a'*64,source_url=parent['source_url'],duration_sec=1300))))
        z.writestr('_tmp/cues_raw.json',json.dumps(cues))
        z.writestr('_tmp/story_selection.json',json.dumps(dict(requested_profile=fc.experiment.TREATMENT,
            selection_completed=True,candidates=[{}],transcript_sha256=fc.experiment.digest(cues))))
    assert archive.evidence(path,parent,'a'*64)
    assert not archive.evidence(path,parent,'b'*64)
    assert not archive.evidence(path,parent|dict(slug='new'),'a'*64)
    assert not archive.evidence(path,parent|dict(source_url='other'),'a'*64)


def test_no_repeat_or_restricted_source(monkeypatch):
    part=dict(source_sha256='b'*64,cover_style='scene',status='verified')
    rec=dict(slug='old',source_url=parent['source_url'],run_id=1,parts=[part])
    monkeypatch.setattr(fc,'inventory_publication_error',lambda *_:None)
    monkeypatch.setattr(fc,'retained_person_cover',lambda *_:True)
    def options(row,extra=()):
        return list(archive.eligible_archive(dict(dispatched=[row,*extra]),dict(artifacts=[rec]),[]))
    assert len(options(parent))==1
    for key in ('failed','uploading','source_quality_rejected','weekly_full_week'):
        assert not options(parent|{key:True})
    assert not options(parent,[dict(slug='new',experiment_parent_slug='old',experiment_mother_sha256='b'*64)])
    monkeypatch.setattr(archive,'restriction',lambda *_:'blocked')
    assert not options(parent)


@pytest.mark.parametrize('event_kind',['schedule','workflow_run'])
@pytest.mark.parametrize('job',[None,'ly-story-123'])
def test_runner_only_recovers_stalled_after_normal_admission(monkeypatch,tmp_path,job,event_kind):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('GITHUB_EVENT_NAME',event_kind)
    monkeypatch.setenv('METERED_BACKGROUND','false')
    monkeypatch.setattr(fc,'TOKEN','test')
    monkeypatch.setattr(fc,'flush_logs',lambda:None)
    monkeypatch.setattr(fc,'log_event',lambda *_:None)
    order=[]
    def normal(event):
        order.append('normal')
        return dict(dispatched=1,experiment_supply=dict(status='stalled'))
    monkeypatch.setattr(fc,'dispatch_handler',normal)
    monkeypatch.setattr(archive,'recover',lambda:order.append('archive') or job)
    monkeypatch.setattr(runner,'retire_timer',lambda:{})
    if job:
        result=runner.main()['dispatch_result']
        assert result['dispatched']==2 and result['experiment_supply']['archive_event_job']==job
    else:
        with pytest.raises(runner.ExperimentSupplyStalled):runner.main()
    assert order==['normal','archive']



def test_shared_pool_counts_distinct_actual_deliveries():
    reserve=fc.inventory_targets.field_reserve
    actual=stock|dict(experiment_ready=dict(portrait=0,landscape=5),dialogue_ready=5,dialogue_only_ready=0)
    assert reserve(actual)==dict(target_days=14,complete_days=2,distinct=5,shortfall=23,afternoon_shortfall=9,low=True)
    mixed=actual|dict(experiment_ready=dict(portrait=12,landscape=14),dialogue_only_ready=2)
    assert reserve(mixed)['complete_days']==14 and not reserve(mixed)['low']
    short=mixed|dict(experiment_ready=dict(portrait=13,landscape=13))
    assert reserve(short)['afternoon_shortfall']==1 and reserve(short)['shortfall']==0
    for key in (dict(dialogue_only_ready=5),dict(dialogue_only_ready=True),dict(inventory_fresh=False),
                dict(daily_mix_usable=99)):
        assert reserve(mixed|key) is None


@pytest.mark.parametrize('status,low,expected',[('ready',True,1),('ready',False,0),('replenishing',True,0)])
def test_proactive_archive_when_week_low(monkeypatch,tmp_path,status,low,expected):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('GITHUB_EVENT_NAME','schedule')
    monkeypatch.setenv('METERED_BACKGROUND','false')
    monkeypatch.setattr(fc,'TOKEN','test')
    monkeypatch.setattr(fc,'flush_logs',lambda:None)
    monkeypatch.setattr(fc,'log_event',lambda *_:None)
    monkeypatch.setattr(fc,'dispatch_handler',lambda _:dict(dispatched=0,experiment_supply=dict(status=status),
                                                           field_reserve=dict(low=low)))
    visited=[]
    monkeypatch.setattr(archive,'recover',lambda:visited.append(True))
    monkeypatch.setattr(runner,'retire_timer',lambda:{})
    assert runner.main()['completed'] and len(visited)==expected


def test_runner_stops_on_missing_production_receipt(monkeypatch,tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('METERED_BACKGROUND','false')
    monkeypatch.setattr(fc,'TOKEN','test')
    monkeypatch.setattr(fc,'flush_logs',lambda:None)
    monkeypatch.setattr(fc,'log_event',lambda *_:None)
    monkeypatch.setattr(fc,'dispatch_handler',lambda _:dict(production_receipt_unconfirmed=1))
    monkeypatch.setattr(runner,'retire_timer',lambda:pytest.fail('retired before receipt'))
    with pytest.raises(RuntimeError,match='receipt unconfirmed'):
        runner.main()
