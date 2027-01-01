"""Moving hourly coordination must not remove recovery or domestic uploads."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace as NS

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'linyuan/fc'), str(ROOT / 'linyuan')]
import index as fc
import dispatch_on_runner as runner
import catchup_from_inventory as catchup
import verify_production as verify
from test_linyuan_experiment_duration_probe import dispatch_env


@pytest.mark.parametrize('layout',['landscape','portrait'])
def test_spoken_retry_keeps_the_receipt_and_never_posts_directly(monkeypatch,dispatch_env,layout):
    from test_week_dispatch import weekly
    from test_week_reserve import NOW
    from spoken_recovery import REVISION,enabled,discovery_only
    state,_,posts,runs=dispatch_env
    weekly(monkeypatch,'P'*16+'W'+'T')
    revision=REVISION-1
    sha='a'*64
    slug='ly-spoken-'+fc.experiment.digest([revision,sha])[:16]
    origin='https://m.weibo.cn/detail/12345678912345'
    state['published']={'previous':{'bvids':['BV12test1234']}}
    row=dict(slug=slug,source_url=origin,ts=NOW-1200,source='weibo',output_layout=layout,
             editorial_profile=fc.experiment.TREATMENT,source_check_retry_after=NOW-1,
             spoken_discovery_only=True,spoken_recovery_revision=revision,
             experiment_mother_sha256=sha,source_check_run_id=111,production_dispatch_run_id=111)
    state['dispatched'].append(row)
    result=fc._dispatch_admitted(dict(execution_backend='github'))
    assert result['dispatched']==len(posts)==1
    task=posts[0]
    assert task['slug']==slug and task['source']==origin and task['recovery_run_id']=='111'
    assert task['auto_publish']=='false' and task['editorial_profile']==fc.experiment.TREATMENT
    assert not task.get('selected_parts') and not task.get('reviewed_parts')
    assert enabled(state,slug,dict(passed=True,source_sha256=sha),origin)
    assert discovery_only(state,slug) and not row.get('source_check_retry_after')
    runs.append(dict(status='queued',display_title='中文源出片 · '+slug))
    fc._dispatch_admitted(dict(execution_backend='github'))
    assert len(posts)==1


def test_successful_main_deploy_rechecks_normal_admission_without_waiting_for_full_inventory_scan():
    doc = yaml.safe_load((ROOT / '.github/workflows/linyuan-dispatch-runner.yml').read_text())
    events = doc.get('on', doc.get(True))
    assert events['workflow_run'] == {'workflows': ['FC production deploy'], 'types': ['completed']}
    assert events['workflow_dispatch']['inputs']['finished_production_run']['required'] is False
    assert events['schedule'] == [{'cron': '7,37 * * * *'}]
    job = doc['jobs']['dispatch']
    guard = job['if']
    assert "github.event_name != 'workflow_run' ||" in guard
    assert "github.event.workflow_run.conclusion == 'success'" in guard
    assert "github.event.workflow_run.head_branch == 'main'" in guard
    assert 'github.event.workflow_run.head_repository.full_name == github.repository' in guard
    assert doc['concurrency'] == {'group': 'linyuan-dispatch-runner', 'cancel-in-progress': False}
    checkout = next(s for s in job['steps'] if s.get('uses', '').startswith('actions/checkout@'))
    assert checkout['with']['ref'] == 'main'
    assert job['timeout-minutes'] == 35
    assert next(s for s in job['steps'] if s.get('run', '').endswith('dispatch_on_runner.py'))['run'] == 'python -u linyuan/fc/dispatch_on_runner.py'


@pytest.mark.parametrize('page,video,domestic', [
    ('https://www.bilibili.com/video/BVtest', '', False),
    ('https://weibo.com/123', 'https://cdn.invalid/video', False),
    ('https://news.qq.com/rain/a/test', '', True),
    ('https://news.qq.com/rain/a/test', 'https://cdn.invalid/video', True),
    ('https://example.invalid/interview', 'https://cdn.invalid/video', True),
    ('https://example.invalid/interview', '', False),
])
def test_original_domestic_download_routes_are_preserved(page, video, domestic):
    assert fc.dispatch_requires_mainland(dict(page_url=page, video_url=video)) is domestic


def test_runner_defers_domestic_source_without_downloading_or_rejecting_it(monkeypatch):
    state = dict(dispatched=[], published={}, pending_retry=[], rejected=[])
    candidate = dict(page_url='https://news.qq.com/rain/a/test', video_url='', key='mother')
    stock = dict(inventory_fresh=True, verified_portrait=0, verified_landscape=0,
                 daily_mix_usable=0)
    monkeypatch.setattr(fc, 'load_state', lambda: state)
    monkeypatch.setattr(fc, '_collect_source_rejections', lambda _: 0)
    monkeypatch.setattr(fc, 'source_inventory', lambda *a: stock)
    monkeypatch.setattr(fc, 'staging_release_id', lambda: 1)
    monkeypatch.setattr(fc, 'obsolete_review_candidates', lambda *a: [])
    monkeypatch.setattr(fc, 'gh', lambda method, path, **kw:
        b'[]' if fc.DATA_JSON in path else b'{}' if fc.SOURCE_INVENTORY_KEY in path
        else dict(workflow_runs=[]))
    def pick(items, st, limit, audit):
        audit.update(records=1, candidate_count=1)
        return [candidate]
    monkeypatch.setattr(fc, 'pick', pick)
    def forbidden(*a, **kw):
        raise AssertionError('Runner must not download/reject/mark this domestic source')
    for name in ('download', 'tencent_resolve_url', 'save_state', '_record_failure'):
        monkeypatch.setattr(fc, name, forbidden)
    assert fc._dispatch_admitted({'execution_backend': 'github'}) == {
        'dispatched': 0, 'requires_mainland_transfer': True}
    assert 'slug' not in candidate and state['dispatched'] == [] and state['rejected'] == []


@pytest.fixture
def runner_env(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(fc, 'TOKEN', 'test')
    monkeypatch.setattr(fc, 'log_event', lambda *a: None)
    monkeypatch.setattr(fc, 'flush_logs', lambda: None)
    def forbidden(*a, **kw):
        raise AssertionError('Unexpected paid FC invocation')
    monkeypatch.setattr(catchup, 'run_inventory_task', forbidden)
    return tmp_path


@pytest.mark.parametrize('repo,ref,metered,expected',[
    (fc.REPO,'refs/heads/main','false',True),
    ('other/repo','refs/heads/main','false',False),
    (fc.REPO,'refs/heads/lab','false',False),
    (fc.REPO,'refs/heads/main','true',False),
])
def test_only_trusted_runner_supplies_field_nominations(monkeypatch, runner_env,
                                                       repo, ref, metered, expected):
    for key,value in dict(GITHUB_REPOSITORY=repo,GITHUB_REF=ref,
                          METERED_BACKGROUND=metered,GITHUB_EVENT_NAME='schedule').items():
        monkeypatch.setenv(key,value)
    monkeypatch.delenv('FINISHED_PRODUCTION_RUN',raising=False)
    monkeypatch.setattr(runner,'field_first',lambda event:[])
    monkeypatch.setattr(fc.fc_cost_policy,'ALIYUN_FC_ENABLED',False)
    import private_supply
    monkeypatch.setattr(private_supply,'allowed',lambda *args:True)
    captured=[]
    def dispatch(event, *, field_nominations=None):
        assert event['execution_backend']=='github'
        assert not callable(event.get('field_nominations'))
        captured.append(field_nominations)
        return dict(dispatched=0)
    monkeypatch.setattr(fc,'dispatch_handler',dispatch)
    assert runner.main()['completed']
    assert captured == [runner.runner_field_nominations if expected else None]


def test_field_nominations_is_forwarded_inside_existing_dispatch_lease(monkeypatch):
    callback=runner.runner_field_nominations
    calls=[]
    def admitted(event,context,*,field_nominations=None):
        calls.append((event,context,field_nominations))
        return {'dispatched':0}
    monkeypatch.setattr(fc,'_dispatch_admitted',admitted)
    def lease(name,operation):
        assert name=='dispatch' and not calls
        return operation()
    monkeypatch.setattr(fc,'run_with_lease',lease)
    event={'execution_backend':'github'}
    assert fc.dispatch_handler(event, field_nominations=callback)=={'dispatched':0}
    assert calls==[(event,None,callback)]


def test_default_runner_never_touches_fc_even_for_transfer(monkeypatch,runner_env):
    assert not fc.fc_cost_policy.ALIYUN_FC_ENABLED
    monkeypatch.setattr(fc,'dispatch_handler',lambda event:dict(dispatched=1,requires_mainland_transfer=True))
    monkeypatch.setattr(runner,'retire_timer',lambda:pytest.fail('No cloud control-plane reads'))
    receipt=runner.main()
    assert receipt['completed'] and receipt['mainland_deferred']
    assert receipt['dispatch_result']['dispatched']==1


def test_empty_runner_check_retires_timer_without_fc_invocation(monkeypatch, runner_env):
    monkeypatch.setattr(fc.fc_cost_policy,'ALIYUN_FC_ENABLED',True)
    sequence = []
    def dispatch(event):
        assert event == {'execution_backend': 'github'}
        sequence.append('admission')
        return dict(dispatched=0, attempted=0)
    monkeypatch.setattr(fc, 'dispatch_handler', dispatch)
    monkeypatch.setattr(runner, 'retire_timer', lambda: sequence.append('retire') or {})
    assert runner.main()['completed'] is True
    assert sequence == ['admission', 'retire']


@pytest.mark.parametrize('result', [{'admission_busy': 1}, {'inventory_unavailable': 1}])
def test_unproven_runner_keeps_original_timer(monkeypatch, runner_env, result):
    monkeypatch.setattr(fc, 'dispatch_handler', lambda _: result)
    monkeypatch.setattr(runner, 'retire_timer', lambda: pytest.fail('Do not retire yet'))
    receipt = runner.main()
    assert not receipt['completed'] and receipt['migration_deferred']


def test_runner_error_keeps_original_timer_and_failure_receipt(monkeypatch, runner_env):
    def fail(_): raise ConnectionError('GitHub unavailable')
    monkeypatch.setattr(fc, 'dispatch_handler', fail)
    monkeypatch.setattr(runner, 'retire_timer', lambda: pytest.fail('Do not retire on error'))
    with pytest.raises(ConnectionError): runner.main()
    assert not json.loads(Path('github-dispatch-receipt.json').read_text())['completed']


@pytest.mark.parametrize('status', ['Succeeded', 'Running', 'Failed'])
def test_domestic_transfer_uses_fc_only_after_local_dispatch_returns(monkeypatch, runner_env, status):
    monkeypatch.setattr(fc.fc_cost_policy,'ALIYUN_FC_ENABLED',True)
    sequence = []
    monkeypatch.setattr(fc, 'dispatch_handler', lambda _: sequence.append('local-return') or
                        dict(dispatched=1, requires_mainland_transfer=True))
    def remote(action):
        assert action == 'dispatch-source-inventory' and sequence == ['local-return']
        sequence.append('fc-transfer')
        return 'same-task-id', NS(status=status, return_payload='{"dispatched":1}')
    monkeypatch.setattr(catchup, 'run_inventory_task', remote)
    monkeypatch.setattr(runner, 'retire_timer', lambda: sequence.append('retire') or {})
    if status == 'Succeeded':
        assert runner.main()['completed']
        assert sequence == ['local-return', 'fc-transfer', 'retire']
    else:
        with pytest.raises(RuntimeError, match='unresolved'): runner.main()
        assert sequence == ['local-return', 'fc-transfer']
        receipt = json.loads(Path('github-dispatch-receipt.json').read_text())
        assert receipt['domestic_transfer']['task_id'] == 'same-task-id'


class TimerClient:
    def __init__(self, dispatch_enabled=True, publish_enabled=True):
        self.writes = []
        self.triggers = {}
        for name, cron, enabled in [('dispatch', '0 37 * * * *', dispatch_enabled),
                                   ('publish', '0 0 2,6,8,13 * * *', publish_enabled)]:
            self.triggers[name] = NS(trigger_name=name, trigger_type='timer', qualifier='LATEST',
                trigger_config=json.dumps(dict(cronExpression=cron, enable=enabled,
                                               payload=json.dumps(dict(triggerName=name)))))

    def list_triggers_with_options(self, *args):
        return NS(body=NS(triggers=list(self.triggers.values())))

    def update_trigger_with_options(self, function, name, request, headers, runtime):
        self.writes.append(name)
        self.triggers[name].trigger_config = request.body.trigger_config
        if getattr(request.body, 'qualifier', None):
            self.triggers[name].qualifier = request.body.qualifier


MODELS = NS(ListTriggersRequest=NS, UpdateTriggerRequest=NS, UpdateTriggerInput=NS)


def test_migration_only_disables_dispatch_and_is_idempotent():
    client = TimerClient()
    publish = client.triggers['publish'].trigger_config
    runner.retire_hourly_timer(client, 'fc', MODELS, NS())
    runner.retire_hourly_timer(client, 'fc', MODELS, NS())
    assert client.writes == ['dispatch']
    assert client.triggers['publish'].trigger_config == publish


def test_broken_publication_schedule_blocks_retirement():
    client = TimerClient(publish_enabled=False)
    with pytest.raises(RuntimeError, match='daily four'):
        runner.retire_hourly_timer(client, 'fc', MODELS, NS())
    assert client.writes == []


@pytest.mark.parametrize('enabled', [True, False])
def test_later_deployment_preserves_dispatch_migration_state(enabled,monkeypatch):
    import fc_cost_policy
    monkeypatch.setattr(fc_cost_policy,"RUNNER_PUBLISH_ENABLED",False)
    client = TimerClient(dispatch_enabled=enabled)
    proof = verify.configure_timers(client, 'fc', MODELS, NS())
    configs = {row['name']: row['config'] for row in proof}
    assert configs['dispatch']['enable'] is enabled
    assert configs['publish']['enable'] is True
    assert configs['publish']['cronExpression'] == '0 0 2,6,8,13 * * *'


@pytest.mark.parametrize('target,need_domestic', [(1,False),(2,True)])
def test_domestic_head_does_not_block_later_runner_compatible_source(monkeypatch,target,need_domestic):
    state=dict(dispatched=[],published={},pending_retry=[],rejected=[])
    blocked=dict(page_url='https://news.qq.com/rain/a/source',video_url='',key='domestic')
    direct=dict(page_url='https://www.bilibili.com/video/BVsource',video_url='',key='direct',
                title='林园完整访谈',video_id='BVsource',source='bilibili')
    stock=dict(inventory_fresh=True,verified_portrait=0,verified_landscape=0,daily_mix_usable=0)
    calls=[]
    monkeypatch.setattr(fc,'load_state',lambda:state)
    monkeypatch.setattr(fc,'_collect_source_rejections',lambda _:0)
    monkeypatch.setattr(fc,'source_inventory',lambda *a:stock)
    monkeypatch.setattr(fc,'reserve_deficits',lambda _:dict(landscape=0,portrait=2))
    monkeypatch.setattr(fc,'landscape_admission_deficit',lambda *a:0)
    monkeypatch.setattr(fc,'staging_release_id',lambda:1)
    monkeypatch.setattr(fc,'obsolete_review_candidates',lambda *a:[])
    monkeypatch.setattr(fc,'weekly_full_request',lambda *a:None)
    monkeypatch.setattr(fc,'save_state',lambda _:None)
    monkeypatch.setattr(fc,'log_event',lambda *a:None)
    monkeypatch.setattr(fc,'_process_retries',lambda _:None)
    def gh(method,path,*args,**kwargs):
        if method=='POST':calls.append(args[0]);return {}
        if fc.DATA_JSON in path:return b'[]'
        if fc.SOURCE_INVENTORY_KEY in path:return b'{}'
        return dict(workflow_runs=[])
    monkeypatch.setattr(fc,'gh',gh)
    def pick(items,st,limit,audit):
        audit.update(records=2,candidate_count=2);return [blocked,direct]
    monkeypatch.setattr(fc,'pick',pick)
    for name in ('download','tencent_resolve_url','upload_asset','_record_failure'):
        monkeypatch.setattr(fc,name,lambda *a:pytest.fail('No media download or source rejection'))
    result=fc._dispatch_admitted(dict(execution_backend='github',_refill_count=target))
    assert result['dispatched']==1
    assert bool(result.get('requires_mainland_transfer')) is need_domestic
    assert len(calls)==1 and calls[0]['inputs']['source']==direct['page_url']
    assert 'slug' not in blocked and state['rejected']==[]
    assert [x['key'] for x in state['dispatched']]==['direct']


def test_billing_failure_receipt_distinguishes_account_from_bad_footage(monkeypatch,runner_env):
    monkeypatch.setattr(fc.fc_cost_policy,'ALIYUN_FC_ENABLED',True)
    monkeypatch.setattr(fc,'dispatch_handler',lambda _:dict(dispatched=1,requires_mainland_transfer=True))
    def debt(_):raise RuntimeError('AccessDenied 403: Current user is in debt.')
    monkeypatch.setattr(catchup,'run_inventory_task',debt)
    monkeypatch.setattr(runner,'retire_timer',lambda:pytest.fail('Do not alter timers on billing failure'))
    with pytest.raises(RuntimeError,match='in debt'):runner.main()
    receipt=json.loads(Path('github-dispatch-receipt.json').read_text())
    assert receipt['dispatch_result']['dispatched']==1 and receipt['completed'] is False
    assert receipt['failure']['category']=='cloud_account_billing'
    assert receipt['failure']['material_rejected'] is False
    assert receipt['failure']['retryable_without_external_change'] is False
