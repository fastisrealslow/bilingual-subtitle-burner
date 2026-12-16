"""Regression-only failures must not strand transcribed production sources."""
from copy import deepcopy
import sys
from pathlib import Path
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan/fc'))
import index as fc


def test_backlog_finds_old_source_without_downloading_every_artifact(monkeypatch):
    state,entry,run,calls=evidence(monkeypatch,changed='linyuan/caption_lines.py')
    entry.update(failed=True,last_error='完整词句无法放入两行',source_url='https://example.com/mother')
    run.update(display_title='中文源出片 · mother',updated_at='2026-10-01T00:00:00Z')
    original=fc.gh
    def api(method,path,*a,**k):
        if '/workflows/' in path:
            assert 'status=failure&per_page=100&page=1' in path
            return dict(workflow_runs=[run])
        return original(method,path,*a,**k)
    monkeypatch.setattr(fc,'gh',api)
    assert fc._recover_rule_backlog(state,{'mother':entry})==1
    assert not entry['failed'] and entry['source_check_run_id']==run['id']
    assert entry['quality_retries']==1
    entry['failed']=True
    assert fc._recover_rule_backlog(state,{'mother':entry})==0


@pytest.mark.parametrize('reason,changed',[
    ('独立文字识别疑点审核不可用：invalid evidence','linyuan/transcript_audit.py'),
    ('观点审核服务未提供可对照的实际原文证据：观点证据包含采访者提问','linyuan/editorial_evidence.py'),
    ('封面生成/人物/角标复检失败：现场原画封面存在黑色填充边','linyuan/cover_scene_geometry.py'),
])
def test_source_bound_service_repairs_reach_older_than_recent_producer_window(monkeypatch,reason,changed):
    state,entry,run,_=evidence(monkeypatch,changed=changed)
    entry.update(failed=True,last_error=reason,source_url='https://example.com/mother')
    run.update(display_title='中文源出片 · mother',updated_at='2026-10-01T00:00:00Z')
    original=fc.gh
    def api(method,path,*args,**kwargs):
        if '/workflows/' in path:return dict(workflow_runs=[run])
        return original(method,path,*args,**kwargs)
    monkeypatch.setattr(fc,'gh',api)
    assert fc._recover_rule_backlog(state,{'mother':entry})==1
    assert entry['source_check_run_id']==run['id'] and entry['quality_retries']==1
    entry['failed']=True
    assert fc._recover_rule_backlog(state,{'mother':entry})==0


def evidence(monkeypatch, changed='linyuan/produce_cn.py', failed_step=None):
    now = 1789264800
    monkeypatch.setattr(fc.time, 'time', lambda: now)
    candidate = dict(slug='mother', ts=now-3600, reprocessing_quality=True,
                     quality_retries=1, source_check_run_id=100)
    state = dict(dispatched=[candidate], published={}, rejected=[])
    run = dict(id=101, conclusion='failure', head_sha='old',
               created_at=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(candidate['ts']-10)))
    calls = []
    def gh(method, path, *args, **kwargs):
        calls.append(path)
        assert method == 'GET'
        if path.endswith('/jobs'):
            return dict(jobs=[dict(steps=[dict(conclusion='failure', name=failed_step or
                'CPU离线ASR与完整观点规则回归（失败不进入实产）')])])
        assert path == '/compare/old...main'
        return dict(files=[dict(filename=changed,patch=(
            '+ native_plan=selected_native_clean_plan(source)\n+ cw=copywrite(source)\n+ make_ass(cues)'
            if changed=='linyuan/produce_cn.py' else None))])
    monkeypatch.setattr(fc, 'gh', gh)
    monkeypatch.setattr(fc, 'save_state', lambda st: None)
    monkeypatch.setattr(fc, 'log_event', lambda *args: None)
    return state, candidate, run, calls


@pytest.mark.parametrize('reason',[
    '来源角标无法避开且保留完整人脸',
    '字幕时间重叠到零长度',
    '标题文案待重试：保留重试',
])
@pytest.mark.parametrize('patch_text',[
    # Actual PR171 operations: same audit moved into the existing copy gate.
    '-    if automatic_only():\n-        from transcript_audit import review as audit_transcript\n'
    '+            if automatic_only():\n+                from transcript_audit import review as audit_transcript\n'
    '+                audit=audit_transcript(text,speaker,model,call,path)\n'
    '+                argument_review={**argument_review,"transcript_audit":audit}',
    '+    # improve live_crop / title_policy / subtitle_proof later',
    '',None,
])
def test_audit_reordering_cannot_reopen_unchanged_producer_gates(monkeypatch,reason,patch_text):
    state,entry,run,_=evidence(monkeypatch)
    entry.update(failed=True,last_error=reason,source_url='https://example.com/mother',source_check_attempts=2)
    run['updated_at']='2026-10-08T14:45:00Z'
    monkeypatch.setattr(fc,'gh',lambda *a,**k:dict(files=[dict(filename='linyuan/produce_cn.py',patch=patch_text)]))
    assert not fc._recover_changed_production_rule(state,entry,run)
    assert entry['failed'] and entry['source_check_attempts']==2 and entry['quality_retries']==1
    assert not entry['automatic_rule_recoveries']


@pytest.mark.parametrize('reason,patch_text,expected',[
    ('来源角标无法避开且保留完整人脸','+ clean_vf=refine_native_crop(source)','visual-preflight-v2'),
    ('字幕时间重叠到零长度','+ subtitle_source=caption_entries(cues)','caption-source-clock-v5'),
    ('标题文案待重试：保留重试','+ cw=copywrite(cues)','automatic-source-context-v10'),
])
def test_actual_relevant_operation_delta_still_allows_one_recovery(monkeypatch,reason,patch_text,expected):
    state,entry,run,_=evidence(monkeypatch)
    entry.update(failed=True,last_error=reason,source_url='https://example.com/mother',source_check_attempts=2)
    run['updated_at']='2026-10-08T14:45:00Z'
    monkeypatch.setattr(fc,'gh',lambda *a,**k:dict(files=[dict(filename='linyuan/produce_cn.py',patch=patch_text)]))
    assert fc._recover_changed_production_rule(state,entry,run)
    assert expected in entry['automatic_rule_recoveries']
    assert entry['source_check_attempts']==2 and entry['quality_retries']==1
    entry['failed']=True
    assert not fc._recover_changed_production_rule(state,entry,run)


def test_medium_opening_fix_reopens_v40_failure_once_after_prior_recovery(monkeypatch):
    state,entry,run,calls=evidence(monkeypatch,changed='linyuan/source_selection.py')
    entry.update(failed=True,last_error='原文中未找到满足20秒且起止边界明确的连续候选',
        source_url='https://example.com/mother',source_check_attempts=2,
        automatic_rule_recoveries={'automatic-source-context-v10':{'run_id':99}})
    run['updated_at']='2026-10-08T14:45:00Z'
    assert fc._recover_changed_production_rule(state,entry,run)
    assert 'medium-source-opening-v41' in entry['automatic_rule_recoveries']
    assert entry['automatic_rule_recoveries']['automatic-source-context-v10']=={'run_id':99}
    assert entry['source_check_attempts']==2 and entry['quality_retries']==1
    entry['failed']=True
    assert not fc._recover_changed_production_rule(state,entry,run)


def test_actual_progressing_prefix_failure_reopens_once_and_preserves_lifetime_counters(monkeypatch):
    state,entry,run,_=evidence(monkeypatch,changed='linyuan/ci_fetch_bilibili.py')
    entry.update(failed=True,last_error='取源未完成：RuntimeError: 所有 CDN 镜像下载失败：CDN前缀核对响应截断，保留断点',
        source_url='https://www.bilibili.com/video/BV1RJ411Q7Ki',source_check_attempts=2,
        automatic_rule_recoveries={'medium-source-opening-v41':{'run_id':99}})
    run.update(display_title='中文源出片 · mother',updated_at='2026-10-01T00:00:00Z')
    original=fc.gh
    def api(method,path,*args,**kwargs):
        if '/workflows/' in path:return dict(workflow_runs=[run])
        return original(method,path,*args,**kwargs)
    monkeypatch.setattr(fc,'gh',api)
    assert fc._recover_rule_backlog(state,{'mother':entry})==1
    assert not entry['failed'] and entry['source_check_attempts']==2
    assert entry['automatic_rule_recoveries']['medium-source-opening-v41']=={'run_id':99}
    assert 'download-prefix-progress-v3' in entry['automatic_rule_recoveries']
    assert 'source_check_run_id' not in entry, 'No ASR exists for a download-only failure'
    assert entry['quality_retries']==1
    entry['failed']=True
    assert fc._recover_rule_backlog(state,{'mother':entry})==0


@pytest.mark.parametrize('reason',[
    '独立文字识别疑点审核不可用：invalid evidence',
    '原始ASR存在影响理解的疑点，禁止猜改后发布：normal metaphor'])
def test_transcript_model_recovery_replays_original_evidence_only_once(monkeypatch,reason):
    state,entry,run,calls=evidence(monkeypatch,changed='linyuan/transcript_audit.py')
    entry.update(failed=True,last_error=reason,source_url='https://example.com/mother',
        source_check_attempts=2,automatic_rule_recoveries={'automatic-source-context-v10':{'run_id':99}})
    run['updated_at']='2026-10-08T14:45:00Z'
    assert fc._recover_changed_production_rule(state,entry,run)
    assert entry['source_check_run_id']==run['id']
    assert entry['source_check_attempts']==2 and entry['quality_retries']==1
    assert 'transcript-review-model-v3' in entry['automatic_rule_recoveries']
    if reason.startswith('独立文字识别疑点审核不可用'):
        assert 'transcript-valid-negatives-v4' in entry['automatic_rule_recoveries']
    entry['failed']=True
    assert not fc._recover_changed_production_rule(state,entry,run)


def test_current_transcript_service_repair_reopens_after_legacy_repair_once(monkeypatch):
    state,entry,run,_=evidence(monkeypatch,changed='linyuan/transcript_audit.py')
    entry.update(failed=True,last_error='独立文字识别疑点审核不可用：invalid evidence',
        source_url='https://example.com/mother',source_check_attempts=2,
        automatic_rule_recoveries={'transcript-review-model-v3':{'run_id':99}})
    run['updated_at']='2026-10-08T14:45:00Z'
    assert fc._recover_changed_production_rule(state,entry,run)
    assert entry['automatic_rule_recoveries']['transcript-review-model-v3']=={'run_id':99}
    assert 'transcript-valid-negatives-v4' in entry['automatic_rule_recoveries']
    assert entry['source_check_attempts']==2 and entry['quality_retries']==1
    entry['failed']=True
    assert not fc._recover_changed_production_rule(state,entry,run)


def test_cover_repair_does_not_cascade_into_caption_recovery(monkeypatch):
    state,entry,run,_=evidence(monkeypatch,changed='linyuan/presentation.py')
    entry.update(failed=True,last_error='封面生成/人物/角标复检失败：完整词句无法放入两行；必须先重新分段',
        source_url='https://example.com/mother')
    run['updated_at']='2026-10-08T14:45:00Z'
    assert fc._recover_changed_production_rule(state,entry,run)
    assert 'feed-cover-three-lines-v1' in entry['automatic_rule_recoveries']
    entry['failed']=True
    assert not fc._recover_changed_production_rule(state,entry,run)


def test_transcript_model_recovery_cannot_restart_unrelated_low_resolution(monkeypatch):
    state,entry,run,calls=evidence(monkeypatch,changed='linyuan/transcript_audit.py')
    entry.update(failed=True,last_error='真人动态区短边不足480',source_url='https://example.com/mother')
    run['updated_at']='2026-10-08T14:45:00Z'
    assert not fc._recover_changed_production_rule(state,entry,run)
    assert calls==[]


@pytest.mark.parametrize('patch_text',[
    '@@ -324 +324 @@\n+        id: asr_prepare',
    '@@ -495 +496 @@\n+          PRODUCTION_JOB_STATUS: ${{ job.status }}',
    '',None])
def test_unrelated_or_unproven_workflow_change_cannot_spend_asr_retry(monkeypatch,patch_text):
    state,entry,run,_=evidence(monkeypatch)
    entry.update(failed=True,last_error='原始ASR存在影响理解的疑点，禁止猜改后发布：实体错字',
        source_url='https://example.com/mother',source_check_attempts=2)
    run['updated_at']='2026-10-08T14:45:00Z'
    monkeypatch.setattr(fc,'gh',lambda *a,**k:dict(files=[dict(
        filename='.github/workflows/linyuan-produce-cn.yml',patch=patch_text)]))
    assert not fc._recover_changed_production_rule(state,entry,run)
    assert entry['failed'] and entry['source_check_attempts']==2
    assert not entry['automatic_rule_recoveries']


def test_actual_text_model_change_still_allows_one_bounded_recovery(monkeypatch):
    state,entry,run,_=evidence(monkeypatch)
    entry.update(failed=True,last_error='原始ASR存在影响理解的疑点，禁止猜改后发布：实体错字',
        source_url='https://example.com/mother',source_check_attempts=2)
    run['updated_at']='2026-10-08T14:45:00Z'
    monkeypatch.setattr(fc,'gh',lambda *a,**k:dict(files=[dict(
        filename='.github/workflows/linyuan-produce-cn.yml',
        patch="-  RUN_TEXT_MODEL: old\n+  RUN_TEXT_MODEL: new")]))
    assert fc._recover_changed_production_rule(state,entry,run)
    assert entry['source_check_attempts']==2
    entry['failed']=True
    assert not fc._recover_changed_production_rule(state,entry,run)


def test_copywriter_change_alone_does_not_repair_host_claim_ranges(monkeypatch):
    state,entry,run,_=evidence(monkeypatch,changed='linyuan/produce_cn.py')
    entry.update(failed=True,last_error='观点审核服务未提供可对照的实际原文证据：观点证据包含采访者提问',
        source_url='https://example.com/mother')
    run['updated_at']='2026-10-08T14:45:00Z'
    assert not fc._recover_changed_production_rule(state,entry,run)


def test_concessive_title_repair_reopens_attribution_failure_only_once(monkeypatch):
    state,entry,run,calls=evidence(monkeypatch,changed='linyuan/title_rewrite.py')
    entry.update(failed=True,last_error='标题文案待重试：未确认嘉宾原话归属，不能用全文摘句代替标题审核',
        source_url='https://example.com/mother',source_check_attempts=2,
        automatic_rule_recoveries={'automatic-source-context-v10':{'run_id':99}})
    run['updated_at']='2026-10-08T14:45:00Z'
    assert fc._recover_changed_production_rule(state,entry,run)
    assert 'concessive-guest-answer-v1' in entry['automatic_rule_recoveries']
    assert entry['source_check_run_id']==run['id'] and entry['source_check_attempts']==2
    entry['failed']=True
    assert not fc._recover_changed_production_rule(state,entry,run)


def test_code_fix_recovers_stranded_mother_once_without_inventing_asr_evidence(monkeypatch):
    state, entry, run, calls = evidence(monkeypatch)
    assert fc._recover_preflight_failure(state, entry, run, [])
    assert entry['source_check_retry_after'] < time.time()
    assert entry['failure_stage'] == 'workflow-preflight'
    assert 'source_check_run_id' not in entry
    assert not entry.get('failed') and state['rejected'] == []
    assert not fc._recover_preflight_failure(state, entry, run, [])
    assert len(calls) == 2


@pytest.mark.parametrize('field,value', [
    ('failed', True), ('reprocessing_quality', False),
    ('source_check_attempts', 2), ('ts', 1789264800),
])
def test_rejected_active_or_exhausted_sources_are_not_restarted(monkeypatch, field, value):
    state, entry, run, calls = evidence(monkeypatch)
    entry[field] = value
    assert not fc._recover_preflight_failure(state, entry, run, [])
    assert calls == []


@pytest.mark.parametrize('kind', ['deliver-', 'production-reject-', 'source-reject-'])
def test_actual_delivery_or_media_verdict_wins_over_preflight_recovery(monkeypatch, kind):
    state, entry, run, calls = evidence(monkeypatch)
    assert not fc._recover_preflight_failure(state, entry, run, [dict(name=kind+'mother')])
    assert calls == []


def test_log_only_updates_and_real_render_failures_do_not_retry(monkeypatch):
    state, entry, run, calls = evidence(monkeypatch, changed='linyuan/.automation/fc_state.json')
    before = deepcopy(entry)
    assert not fc._recover_preflight_failure(state, entry, run, [])
    assert entry == before
    state, entry, run, calls = evidence(monkeypatch, failed_step='出片')
    assert not fc._recover_preflight_failure(state, entry, run, [])
    assert len(calls) == 1


def test_newer_success_prevents_old_failure_from_reentering_retry_queue(monkeypatch):
    state, entry, run, calls = evidence(monkeypatch)
    run.update(display_title='中文源出片 · mother')
    newer = dict(run, id=102, conclusion='success')
    def gh(method, path, *args, **kwargs):
        if '/workflows/' in path:
            return dict(workflow_runs=[newer, run])
        assert path.endswith('/artifacts')
        return dict(artifacts=[])
    monkeypatch.setattr(fc, 'gh', gh)
    assert fc._collect_source_rejections(state) == 0
    assert 'source_check_retry_after' not in entry


def test_weekly_reserved_clips_do_not_masquerade_as_daily_inventory(monkeypatch):
    # Isolate the weekly quota from the independently tested media contract.
    monkeypatch.setattr(fc,'automatic_cover_policy_current',lambda part,now:True)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
    import source_supply
    parts = [dict(index=0, status='verified', render_mode='live_video_card'),
             dict(index=1, status='verified', render_mode='live_video_card', content_type='full_interview')]
    state = dict(dispatched=[dict(slug='mother', weekly_full_week='2026-W37')])
    records = [dict(slug='mother', parts=parts)]
    assert source_supply.inventory_counts(records, state)['verified_live'] == 1
    assert fc.source_inventory(state, dict(artifacts=records, updated_at=time.time(),
        quality_gate_version=fc.QUALITY_GATE_VERSION,
        editorial_policy_version=fc.editorial.VERSION))['verified_live'] == 1


def test_inspected_stock_title_failure_reuses_its_real_evidence_after_exact_fix(monkeypatch):
    state,entry,run,calls=evidence(monkeypatch,changed='linyuan/stock_upgrade_plan.py',failed_step='出片')
    entry['slug']='ly-0910-interview-clean-v4-wide0911v2'
    run['id']=34741749753
    assert fc._recover_preflight_failure(state,entry,run,[])
    assert entry['failure_stage']=='stock-title'
    assert entry['source_check_run_id']==34741749753
    assert not fc._recover_preflight_failure(state,entry,run,[])


def test_stock_title_recovery_rejects_unrelated_code_changes(monkeypatch):
    state,entry,run,calls=evidence(monkeypatch,changed='linyuan/title_rewrite.py',failed_step='出片')
    entry['slug']='ly-0910-interview-clean-v4-wide0911v2'
    run['id']=34741749753
    assert not fc._recover_preflight_failure(state,entry,run,[])


def test_exact_native_interview_bug_gets_one_repair_without_resetting_retry_history(monkeypatch):
    state,entry,run,calls=evidence(monkeypatch,changed='linyuan/produce_cn.py',failed_step='出片')
    entry.update(slug='ly-0910-interview-clean-v4-wide0911v2',source_check_attempts=2)
    run['id']=34743799382
    assert fc._recover_preflight_failure(state,entry,run,[])
    assert entry['failure_stage']=='native-interview' and entry['source_check_attempts']==2
    assert entry['source_check_run_id']==34743799382
    assert not fc._recover_preflight_failure(state,entry,run,[])


def test_running_same_slug_is_never_redispatched_or_deleted(monkeypatch):
    calls=[]
    def gh(method,path,*args,**kwargs):
        calls.append((method,path))
        assert method=='GET'
        return dict(workflow_runs=[dict(display_title='中文源出片 · mother')])
    monkeypatch.setattr(fc,'gh',gh)
    assert not fc._request_quality_reprocess({},dict(slug='mother'),'mother','标题是关键词目录',123)
    assert len(calls)==2


@pytest.mark.parametrize('slug',['reserve','ly-parity-v3-14-0905'])
def test_automatic_quality_retry_does_not_inherit_manual_choices(monkeypatch,slug):
    sent=[]
    def gh(method,path,*args,**kwargs):
        if method=='GET':return {'workflow_runs':[]}
        sent.append(args[0]);return {}
    monkeypatch.setattr(fc,'gh',gh)
    monkeypatch.setattr(fc,'save_state',lambda s:None)
    monkeypatch.setattr(fc,'log_event',lambda *a:None)
    monkeypatch.setattr(fc,'publisher_code_is_current',lambda:True)
    entry=dict(slug=slug,source_url='https://example.com/video',selected_parts='1,3',reviewed_parts='7')
    assert fc._request_quality_reprocess({'dispatched':[entry]},entry,slug,'字幕运行超时')
    assert not {'selected_parts','reviewed_parts','target_parts','include_full'}.intersection(sent[0]['inputs'])
    assert entry['selected_parts']=='1,3' and entry['reviewed_parts']=='7'
    assert sent[0]['inputs']['auto_publish']=='false'


def test_old_publisher_does_not_spend_retries_reproducing_newer_validators_outputs(monkeypatch):
    calls=[]
    monkeypatch.setattr(fc,'gh',lambda method,path,*a,**k: calls.append(method) or {'workflow_runs':[]})
    monkeypatch.setattr(fc,'save_state',lambda s:None)
    monkeypatch.setattr(fc,'publisher_code_is_current',lambda:False)
    entry=dict(slug='reserve',source_url='https://www.bilibili.com/video/BV1hj411X7BL')
    assert not fc._request_quality_reprocess({},entry,'reserve','缺少新版间歇角标复核',10320556114)
    assert all(method=='GET' for method in calls)
    assert 'quality_retries' not in entry and not entry.get('failed')
    assert '等待新版核验' in entry['quality_failure']


def test_publisher_revision_is_compared_to_actual_running_file(monkeypatch):
    current=Path(fc.__file__).read_bytes()
    monkeypatch.setattr(fc,'gh',lambda *a,**k:current)
    assert fc.publisher_code_is_current()
    monkeypatch.setattr(fc,'gh',lambda *a,**k:current+b'\n# newer publisher')
    assert not fc.publisher_code_is_current()


def test_consumed_exact_native_bug_verdict_can_recover_once_with_history(monkeypatch):
    state,entry,run,calls=evidence(monkeypatch,changed='linyuan/produce_cn.py',failed_step='出片')
    reason='真人取景源区域仅272x202像素，超过2倍放大上限，疑似远景小头像'
    entry.update(slug='ly-0910-interview-clean-v4-wide0911v2',source_check_attempts=2,
                 failed=True,source_quality_rejected=True,
                 failure_stage='editorial-or-render',last_error=reason)
    state['rejected']=[dict(slug=entry['slug'],error=reason)]
    history=deepcopy(state['rejected'])
    run['id']=34743799382
    assert fc._recover_preflight_failure(state,entry,run,[])
    assert not entry['failed'] and not entry['source_quality_rejected']
    assert entry['recovered_render_failure']['reason']==reason
    assert entry['source_check_attempts']==2 and state['rejected']==history
    assert not fc._recover_preflight_failure(state,entry,run,[])


@pytest.mark.parametrize('reason',['角标未清理','原素材清晰度不足'])
def test_exact_native_run_does_not_reopen_other_quality_verdicts(monkeypatch,reason):
    state,entry,run,calls=evidence(monkeypatch,changed='linyuan/produce_cn.py',failed_step='出片')
    entry.update(slug='ly-0910-interview-clean-v4-wide0911v2',source_check_attempts=2,
                 failed=True,source_quality_rejected=True,
                 failure_stage='editorial-or-render',last_error=reason)
    run['id']=34743799382
    assert not fc._recover_preflight_failure(state,entry,run,[])
    assert entry['failed'] and calls==[]


def test_source_fetch_retry_survives_empty_old_cache_without_resetting_history(monkeypatch):
    state,entry,run,calls=evidence(monkeypatch)
    entry.update(reprocessing_quality=False,source_check_attempts=1)
    def checked(method,path,*a,**kw):
        if path.endswith('/jobs'):
            return dict(jobs=[dict(steps=[dict(name='素材质量门禁',conclusion='success'),
                dict(name='复用同源失败任务的已完成证据',conclusion='failure')])])
        return dict(files=[dict(filename='linyuan/restore_production_evidence.py')])
    monkeypatch.setattr(fc,'gh',checked)
    assert fc._recover_preflight_failure(state,entry,run,[])
    assert entry['source_check_run_id']==run['id'] and entry['source_check_attempts']==1
    assert entry['failure_stage']=='cache-recovery' and not entry.get('failed')
    assert not fc._recover_preflight_failure(state,entry,run,[])


def test_cache_recovery_does_not_retry_after_failed_source_gate(monkeypatch):
    state,entry,run,calls=evidence(monkeypatch)
    entry.update(reprocessing_quality=False,source_check_attempts=1)
    monkeypatch.setattr(fc,'gh',lambda *a,**kw:dict(jobs=[dict(steps=[
        dict(name='素材质量门禁',conclusion='failure'),
        dict(name='复用同源失败任务的已完成证据',conclusion='failure')])]))
    assert not fc._recover_preflight_failure(state,entry,run,[])


@pytest.mark.parametrize('code',[401,403,422,503])
def test_unavailable_old_comparison_cannot_reopen_source_or_stop_other_admission(monkeypatch,code):
    import urllib.error
    state,entry,run,calls=evidence(monkeypatch,changed='linyuan/caption_lines.py')
    entry.update(failed=True,last_error='完整词句无法放入两行',source_url='https://example.com/mother')
    before=deepcopy(entry)
    def api(method,path,*args,**kwargs):
        assert method=='GET' and path=='/compare/old...main'
        raise urllib.error.HTTPError('https://api.github.test/compare',code,'unavailable',{},None)
    monkeypatch.setattr(fc,'gh',api)
    if code==422:
        assert not fc._recover_changed_production_rule(state,entry,run)
    else:
        with pytest.raises(urllib.error.HTTPError):fc._recover_changed_production_rule(state,entry,run)
    assert entry['failed'] is True and entry['quality_retries']==before['quality_retries']
    assert not entry.get('automatic_rule_recoveries')
