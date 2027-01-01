"""Regressions from the Sep 16 log: repeated retries and 279-hour ghost jobs."""
import sys
from pathlib import Path
from datetime import datetime, timezone
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import production_status as status
import source_supply

NOW = 1789531200


def test_week_plan_reports_actual_shortfall_without_counting_future_jobs():
    p=status.supply_plan(0, NOW)
    assert p['minimum_week_shortfall']==14 and p['preferred_week_shortfall']==21
    assert p['reserve_shortfall']==status.fc.TARGET_READY_RESERVE
    assert len(p['dates'])==7 and p['includes_unfinished_production'] is False
    assert p['requires_publish_time_revalidation'] is True
    assert status.supply_plan(None,NOW)['minimum_week_shortfall'] is None


def test_plan_counts_existing_stock_once_and_keeps_unknown_unknown():
    assert status.supply_plan(12,NOW)['minimum_week_shortfall']==2
    result=status.build(dict(dispatched=[],published={}),{}, {},NOW)
    assert result['continuity']['plan']['verified_stock_snapshot'] is None


def run(slug='mother', id=101, result='success', state='completed', ts=NOW-30):
    stamp = datetime.fromtimestamp(ts, timezone.utc).isoformat()
    return dict(id=id, display_title='中文源出片 · '+slug, status=state, conclusion=result,
                created_at=stamp, updated_at=stamp, html_url=f'https://github.com/example/runs/{id}')


def entry(**kwargs):
    return dict(slug='mother', ts=NOW-100, production_rules_version=status.fc.PRODUCTION_RULES_VERSION, **kwargs)


def state(row):
    return dict(dispatched=[row], published={})


def inventory(parts):
    return dict(updated_at=NOW, quality_gate_version=status.fc.QUALITY_GATE_VERSION,
                editorial_policy_version=status.fc.editorial.VERSION,
                artifacts=[dict(slug='mother', artifact_id=55, parts=parts)])


def test_nine_retry_rows_have_one_terminal_state_even_if_history_is_unordered():
    rows=[dict(slug='ly-0906-12a951', ts=i) for i in range(8)]
    latest=dict(slug='ly-0906-12a951', ts=9, failed=True, last_error='素材质量门禁未通过')
    result=status.build(dict(dispatched=[latest]+rows, published={}), {}, {}, NOW)
    assert len(result['tasks']) == 1
    assert result['tasks'][0]['status'] == 'failed'
    assert result['tasks'][0]['history_count'] == 9


def test_paused_partial_old_batch_is_never_a_stuck_production():
    row=dict(slug='ly-0904-f47739', ts=NOW-279*3600, published_parts=1, parts_total=2)
    s=state(row);s['published'][row['slug']]=dict(parts_total=2, bvid='BVexisting')
    assert status.classify(row,s,{},run(slug=row['slug']),NOW)[0] == 'paused'


def test_success_does_not_claim_inspected_or_publishable_stock():
    e=entry()
    assert status.classify(e,state(e),{},run(),NOW)[0] == 'awaiting_validation'


def test_verified_full_is_reserved_not_stuck(monkeypatch):
    e=entry(weekly_full_week='2026-W38')
    p=dict(index=0,status='verified',content_type='full_interview',render_mode='crop_delogo')
    monkeypatch.setattr(status.fc,'inventory_publication_error',lambda *a:None)
    assert status.classify(e,state(e),inventory([p]),run(),NOW)[0] == 'reserved'
    old=inventory([p]);old['updated_at']=NOW-4*3600
    assert status.classify(e,state(e),old,run(),NOW)[0] == 'awaiting_validation'


def test_audio_card_is_not_reported_as_ready_under_live_only_policy(monkeypatch):
    e=entry()
    monkeypatch.setattr(status.fc,'inventory_publication_error',lambda *a:None)
    assert status.classify(e,state(e),inventory([dict(index=0,status='verified',render_mode='audio_card')]),run(),NOW)[0] == 'excluded'


def test_real_0911_weekly_batch_explains_rejected_full_despite_two_valid_clips():
    e=entry(weekly_full_week='2026-W37')
    parts=[dict(index=i,status='verified',render_mode='crop_delogo') for i in range(2)]
    parts.append(dict(index=2,status='rejected',content_type='full_interview',reason='缺少真人局部动作证明'))
    result=status.classify(e,state(e),inventory(parts),run(),NOW)
    assert result[0]=='validation_failed' and '真人局部动作证明' in result[1]


def test_processed_noncontiguous_parts_cannot_become_ready_again(monkeypatch):
    e=entry(published_parts=1,processed_part_indices=[2],parts_total=3)
    s=state(e);s['published']['mother']=dict(parts_total=3)
    parts=[dict(index=i,status='verified') for i in (0,2)]
    parts.append(dict(index=1,status='rejected',reason='原字幕污染'))
    monkeypatch.setattr(status.fc,'inventory_publication_error',lambda *a:None)
    assert status.classify(e,s,inventory(parts),run(),NOW)[0] == 'validation_failed'
    e['processed_part_indices']=[1,2]
    assert status.classify(e,s,inventory(parts),run(),NOW)[0] == 'complete'


def test_single_published_receipt_needs_no_dispatch_progress_flag():
    e=entry();s=state(e);s['published']['mother']=dict(bvid='BVdone',parts_total=1)
    assert status.classify(e,s,{},run(state='in_progress'),NOW)[0] == 'complete'


def test_actual_active_run_beats_old_failed_flag_but_not_explicit_pause():
    e=entry(failed=True)
    assert status.classify(e,state(e),{},run(state='in_progress',result=None),NOW)[0] == 'running'


def test_recovery_intent_is_not_overridden_by_previous_failure():
    e=entry(source_check_retry_after=NOW-1)
    assert status.classify(e,state(e),{},run(ts=NOW-3600,result='failure'),NOW)[0] == 'retry_queued'


def test_old_missing_evidence_is_unknown_not_running_or_failed():
    e=entry();e['ts']=NOW-279*3600
    assert status.classify(e,state(e),{},None,NOW)[0] == 'unknown'


def test_backfill_older_run_then_cache_it_without_repeating_history_scan():
    e=entry();e['ts']=NOW-86400
    calls=[]
    page1=[run(slug='unrelated'+str(i),id=200+i) for i in range(100)]
    def api(path):
        calls.append(path)
        return dict(workflow_runs=page1 if path.endswith('&page=1') else [run(ts=NOW-86300)])
    runs=status.collect_runs(state(e),api)
    assert runs['mother']['id']==101 and len(calls)==2
    calls.clear()
    status.collect_runs(state(e),api,dict(runs=runs))
    assert len(calls)==1


def test_unavailable_actions_does_not_replace_snapshot_with_empty_queue():
    def unavailable(path):raise RuntimeError('temporary network error')
    with pytest.raises(RuntimeError):status.collect_runs(state(entry()),unavailable)


def test_exact_old_run_recovers_delivery_beyond_recent_artifact_pages():
    recent=[dict(name='editorial-unrelated',id=i) for i in range(100)]
    delivery=dict(name='deliver-mother',id=55,expired=False)
    expired=dict(name='deliver-mother',id=56,expired=True)
    calls=[]
    def api(path):
        calls.append(path)
        return dict(artifacts=[delivery,expired] if '/runs/101/' in path else recent)
    found=source_supply.find_deliveries({'mother':entry()},api,{'mother':run()})
    assert found=={'mother':delivery}
    assert calls[-1]=='actions/runs/101/artifacts'


def test_failed_partial_batch_can_still_have_real_delivery():
    delivery=dict(name='deliver-mother',id=55,expired=False)
    def api(path):return dict(artifacts=[delivery] if '/runs/' in path else [])
    assert source_supply.find_deliveries({'mother':entry()},api,{'mother':run(result='failure')})['mother']==delivery


def test_real_repaired_delivery_with_lower_id_supersedes_older_broken_bundle():
    import source_supply
    old=dict(name='deliver-mother',id=11596726870,expired=False,created_at='2026-10-09T05:05:21Z')
    repaired=dict(old,id=11596294311,created_at='2026-10-09T05:17:21Z')
    def api(path):return dict(artifacts=[old,repaired])
    assert source_supply.find_deliveries({'mother':entry()},api,{})['mother']==repaired


def test_repaired_delivery_creation_order_wins_even_across_index_pages():
    import source_supply
    old=dict(name='deliver-mother',id=200,expired=False,created_at='2026-10-09T05:05:21Z')
    repaired=dict(old,id=100,created_at='2026-10-09T05:17:21Z')
    def api(path):
        return dict(artifacts=[old]+[dict(name='unrelated',id=i) for i in range(99)]
                    if path.endswith('page=1') else [repaired])
    assert source_supply.find_deliveries({'mother':entry()},api,{})['mother']==repaired


@pytest.mark.parametrize('portrait,landscape,days,weekly,reserve', [
    (4,17,1,17,6), (0,21,0,21,10), (21,7,7,0,0), (12,0,0,16,2),
])
def test_real_daily_slot_mix_cannot_be_covered_by_wrong_format_stock(portrait,landscape,days,weekly,reserve):
    stock=dict(daily_mix_usable=portrait+landscape,verified_portrait=portrait,verified_landscape=landscape)
    inv=inventory([]);inv['inventory']=stock
    result=status.build(dict(dispatched=[],published={}),inv,{},NOW)['continuity']
    p=result['plan']
    assert p['daily_by_layout']==dict(portrait=3,landscape=1)
    assert p['full_schedule_days']==days and p['required_week_shortfall']==weekly
    assert p['reserve_shortfall']==reserve
    assert result['status']==('at_risk' if days<1 or reserve else 'covered')
    assert p['includes_unfinished_production'] is False


@pytest.mark.parametrize('stock',[dict(daily_mix_usable=21),
    dict(daily_mix_usable=21,verified_portrait=4,verified_landscape=20),
    dict(daily_mix_usable=21,verified_portrait='4',verified_landscape=17)])
def test_missing_or_inconsistent_layout_counts_never_prove_daily_coverage(stock):
    inv=inventory([]);inv['inventory']=stock
    result=status.build(dict(dispatched=[],published={}),inv,{},NOW)['continuity']
    assert result['status']=='unknown' and result['plan']['full_schedule_days'] is None


def test_stale_layout_snapshot_is_unknown_even_with_large_stock():
    inv=inventory([]);inv['updated_at']=NOW-4*3600
    inv['inventory']=dict(daily_mix_usable=28,verified_portrait=21,verified_landscape=7)
    result=status.build(dict(dispatched=[],published={}),inv,{},NOW)['continuity']
    assert result['status']=='unknown' and result['plan']['full_schedule_days'] is None


def test_week_summary_uses_distinct_slots_and_handles_missing_evidence():
    snapshot=dict(updated_at=NOW,inventory_updated_at=NOW-60,continuity={})
    assert '待复核' in status.week_summary(snapshot)
    snapshot['continuity']=dict(daily_target=4,verified_daily_stock=22,
        week_reserve=dict(target=28,priority_target=14,priority_covered=3,priority_shortfall=11,
                          covered=17,shortfall=11,full=False))
    view=status.week_summary(snapshot)
    assert '| 常规和周日专档 | 14 | 14 | 0 |' in view
    assert '| 现场故事和对谈 | 14 | 3 | 11 |' in view
    assert '**17**' in view and '**28**' in view and '暂停新派单' not in view


def test_supply_count_requires_exact_current_run_and_verified_usable_file(monkeypatch):
    f=status.fc
    monkeypatch.setattr(f.experiment,'actual_profile',lambda p:p['actual'])
    monkeypatch.setattr(f,'automatic_cover_policy_current',lambda p,now:p.get('cover_ok',True))
    state=dict(dispatched=[dict(slug='job',ts=NOW-60,archive_gap={'version':1},
        production_dispatch_run_id=21,editorial_profile=f.experiment.TREATMENT)])
    proof=dict(status='verified',actual=f.experiment.TREATMENT)
    parts=[dict(proof,index=i,sha256=str(i)) for i in range(7)]
    parts[1].update(actual='baseline')
    parts[2].update(cover_ok=False)
    parts[3].update(content_type='full_interview')
    parts[4].update(render_mode='audio_card')
    parts[5].update(status='rejected')
    ready={(10,i,str(i)) for i in range(6)}
    rec=dict(artifact_id=10,run_id=21,slug='job',parts=parts)
    tasks=[dict(slug='job',run_id=21,status='available')]
    def report():
        return status.recent_story_supply(state,dict(artifacts=[rec]),ready,tasks,NOW)
    row,=report()
    assert (row['kind'],row['story'],row['regular'])==('unread',1,1)
    assert 'actions/runs/21' in '\n'.join(status.story_supply_lines([row]))
    rec.update(run_id=20)
    assert report()[0]['story']==report()[0]['regular']==0
    state['dispatched'][0]['ts']=NOW-86400
    assert report()==[]


def test_supply_never_counts_a_queued_job_as_stock():
    t=dict(slug='job',ts=NOW,editorial_profile=status.fc.experiment.TREATMENT,
           production_dispatch_run_id=33)
    r,=status.recent_story_supply(dict(dispatched=[t]),{},set(),[],NOW)
    assert (r['story'],r['regular'],r['status'])==(0,0,'awaiting_run')


def test_next_uncovered_slot_uses_beijing_time_and_actual_horizon():
    from week_reserve import plan, BEIJING
    from datetime import datetime
    now=datetime(2027,1,1,17,tzinfo=BEIJING).timestamp()
    row=dict(sha256='1'*64,landscape=False,treatment=True,dialogue=False,full=False)
    w=plan([row],now,lambda stamp:stamp<now,today_remaining=1)
    data=dict(daily_target=4,verified_daily_stock=1,week_reserve=w)
    view=status.week_summary(dict(updated_at=now,inventory_updated_at=now,continuity=data))
    assert '首个缺口在 **2027-01-02 10:00**（常规稿）' in view
    assert '| 2027-01-01 | — | — | — | 有稿 |' in view
    assert '| 2027-01-15 | **缺稿** | **缺稿** | **缺稿** | — |' in view
    assert view.count('**缺稿**')==55
