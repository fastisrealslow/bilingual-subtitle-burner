"""Read-only reconciliation of dispatch history, Actions and inspected stock.

This is a public status projection, never a new source of publishing permission.
Historical dispatch rows and publication receipts remain untouched.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
import argparse
import json
from pathlib import Path
import sys
import time
import inventory_targets

sys.path.insert(0, str(Path(__file__).parent / 'fc'))
import index as fc

STATUS_PATH = Path(__file__).resolve().parents[1] / 'site/production_status.json'
RUN_FIELDS = ('id', 'status', 'conclusion', 'created_at', 'updated_at',
              'run_started_at', 'html_url', 'run_number', 'display_title')
ACTIVE = {'queued', 'in_progress', 'waiting', 'pending', 'requested'}
DAILY_MINIMUM = 2
DAILY_PREFERRED = 3


def supply_plan(usable, now, stock=None):
    """Conservative planning evidence, not reservations or upload permission.

    Production/candidates never count. Even today's verified stock must be
    rechecked at publication (expiry, dedup and portrait/landscape constraints).
    """
    today = datetime.fromtimestamp(now, timezone(timedelta(hours=8))).date()
    plan=dict(daily_minimum=DAILY_MINIMUM, daily_preferred=DAILY_PREFERRED,
        planning_days=7, verified_stock_snapshot=usable,
        minimum_week_shortfall=(None if usable is None else max(0, 7*DAILY_MINIMUM-usable)),
        preferred_week_shortfall=(None if usable is None else max(0, 7*DAILY_PREFERRED-usable)),
        reserve_shortfall=(None if usable is None else max(0, fc.TARGET_READY_RESERVE-usable)),
        dates=[str(today+timedelta(days=i)) for i in range(7)],
        requires_publish_time_revalidation=True, includes_unfinished_production=False)
    if stock is None:
        return plan
    needs=dict(portrait=sum(h!=fc.LANDSCAPE_HOUR for h in fc.PUBLISH_HOURS),
               landscape=sum(h==fc.LANDSCAPE_HOUR for h in fc.PUBLISH_HOURS))
    available={k:stock.get('verified_'+k) for k in needs}
    valid=(usable is not None and sum(needs.values())==fc.MAX_PUBLISH_PER_DAY
        and all(type(v) is int and v>=0 for v in available.values())
        and sum(available.values())==usable)
    reserves=dict(portrait=fc.TARGET_PORTRAIT_RESERVE,landscape=fc.TARGET_LANDSCAPE_RESERVE)
    weekly={k:max(0,7*needs[k]-available[k]) for k in needs} if valid else None
    missing={k:max(0,reserves[k]-available[k]) for k in needs} if valid else None
    plan.update(version=2,daily_target=fc.MAX_PUBLISH_PER_DAY,daily_by_layout=needs,
        verified_by_layout=available if valid else None,
        full_schedule_days=min(available[k]//v for k,v in needs.items() if v) if valid else None,
        required_week_shortfall=sum(weekly.values()) if valid else None,
        required_week_shortfall_by_layout=weekly,
        reserve_targets_by_layout=reserves,
        reserve_shortfall_by_layout=missing,
        reserve_shortfall=sum(missing.values()) if valid else None)
    return plan


def timestamp(value):
    if not value:
        return 0
    return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()


def remaining(entry, state):
    pub = state.get('published', {}).get(entry['slug']) or {}
    total = int(pub.get('parts_total') or entry.get('parts_total') or 0)
    if pub and total <= 1:
        return False
    if total:
        return bool(set(range(total)) - fc.processed_part_indices(entry))
    return not pub


def entry_signature(entry):
    """Let the page reject a projection superseded by a newer FC state write."""
    return {k: entry.get(k) for k in ('ts', 'failed', 'published_parts',
            'processed_part_indices', 'source_check_retry_after', 'weekly_full_week')}


def collect_runs(state, api, previous=None, max_pages=10):
    """Refresh active runs and backfill unresolved older jobs with bounded paging.

    Cache only terminal runs. An API failure raises; it must never manufacture
    an empty running queue or turn last hour's running job into a terminal job.
    """
    latest = {e['slug']: e for e in fc._latest_dispatches(state)}
    cached = (previous or {}).get('runs', {})
    runs = {s: r for s, r in cached.items()
            if s in latest and r.get('status') == 'completed'}
    targets = {s: e for s, e in latest.items() if remaining(e, state)
               and not e.get('failed') and s not in fc.REVIEW_PAUSED_SLUGS}
    seen = set()
    for page in range(1, max_pages + 1):
        rows = api(f'actions/workflows/{fc.WF_PRODUCE}/runs?per_page=100&page={page}').get('workflow_runs', [])
        for run in rows:
            slug = str(run.get('display_title') or '').partition(' · ')[2].strip()
            if slug not in latest or slug in seen:
                continue
            seen.add(slug)
            runs[slug] = {k: run.get(k) for k in RUN_FIELDS}
        if not rows or len(rows) < 100:
            break
        oldest = min(timestamp(r['created_at']) for r in rows)
        # A recent dispatch missing from page one cannot be on an older page.
        unresolved = [e for s, e in targets.items() if s not in runs
                      and float(e.get('ts') or 0) < oldest]
        if not unresolved:
            break
    # A previously active run older than the first page still gets a real read.
    for slug, run in cached.items():
        if slug in latest and slug not in seen and run.get('status') in ACTIVE:
            current = api(f"actions/runs/{run['id']}")
            runs[slug] = {k: current.get(k) for k in RUN_FIELDS}
    return runs


def classify(entry, state, inventory, run, now):
    slug = entry['slug']
    if not remaining(entry, state):
        return 'complete', '本批次已处理完毕'
    if slug in fc.REVIEW_PAUSED_SLUGS:
        return 'paused', '已暂停发布：此前画面或字幕验收未通过，保留历史记录'
    # Recovery changes ts before the new run is created. Old completed evidence
    # must not override this new intent; an actual active run remains authoritative.
    current_run = run and timestamp(run.get('updated_at')) >= float(entry.get('ts') or 0) - 60
    if current_run and run.get('status') in ACTIVE:
        return ('running', '正在出片') if run['status'] == 'in_progress' else ('queued', 'Actions 排队中')
    if entry.get('source_check_retry_after') and not entry.get('failed'):
        return 'retry_queued', '等待自动恢复调度（受并发和横屏库存配额约束）'
    if entry.get('failed'):
        return 'failed', entry.get('last_error') or '素材验收未通过'
    records = [r for r in inventory.get('artifacts', []) if r.get('slug') == slug]
    available = [r for r in records if fc.inventory_record_current(r, now)]
    if records and not available:
        return 'unknown', '已验收成片文件过期或不可用，不计入储备，等待恢复'
    records = available
    parts = [p for r in records for p in r.get('parts', [])
             if int(p.get('index', -1)) not in fc.processed_part_indices(entry)]
    fresh = (now - float(inventory.get('updated_at') or 0) < 3 * 3600
             and inventory.get('quality_gate_version') == fc.QUALITY_GATE_VERSION
             and inventory.get('editorial_policy_version') == fc.editorial.VERSION)
    if parts and fresh:
        # A weekly mother can contain accepted short clips and a rejected full
        # interview. Explain the full interview's failure, not a vague exclusion.
        eligible_parts = [p for p in parts if not entry.get('weekly_full_week')
                          or p.get('content_type') == 'full_interview']
        if not eligible_parts:
            return 'excluded', '完整访谈发布位尚无完整成片，现有切片不计入该发布位'
        verified = [p for p in eligible_parts if p.get('status') == 'verified']
        usable = [p for p in verified if not fc.inventory_publication_error(p, entry, state)
                  and not fc.daily_mix_error(p, state.get('daily_publish') or {})
                  and (not entry.get('weekly_full_week') or p.get('content_type') == 'full_interview')]
        if usable:
            if (entry.get('editorial_profile')==fc.experiment.TREATMENT
                    and not any(fc.experiment.actual_profile(p)==fc.experiment.TREATMENT for p in usable)):
                return 'experiment_fallback', f'实验未达标；{len(usable)} 条常规成片可补位，不计入实验库存'
            if entry.get('weekly_full_week'):
                return 'reserved', '成片已验收，保留在周日 21:00 完整访谈发布位'
            return 'ready', f'{len(usable)} 条成片已验收，等待发布时段及配额'
        if verified:
            return 'excluded', '已有成片，但剩余片段受去重或发布规则限制'
        return 'validation_failed', '成片复验未通过：' + str(eligible_parts[0].get('reason') or '无可发布片段')
    if records and not parts and fc.processed_part_indices(entry):
        return 'complete', '库存内的成片已全部处理'
    if current_run and run.get('status') == 'completed':
        if run.get('conclusion') == 'success':
            return 'awaiting_validation', '生产已完成，等待实际成片复验；尚不计入可发布库存'
        return 'interrupted', '运行已结束：' + str(run.get('conclusion') or '结果未知')
    if entry.get('production_rules_version') != fc.PRODUCTION_RULES_VERSION:
        return 'obsolete', '历史旧标准任务，尚未通过当前成片验收'
    if now - float(entry.get('ts') or 0) < 15 * 60:
        return 'awaiting_run', '已提交调度，等待 Actions 运行记录'
    return 'unknown', '未找到本次调度的运行或合格成片证据，需核对；不计为生产中'


def recent_story_supply(state, inventory, ready, tasks, now):
    """Current unconsumed deliveries from the last 24h of story requests.

    Bind to the live production run, not a prior delivery for the same slug.
    Admission intent and production success are not editorial proof.
    """
    indexed={t['slug']:t for t in tasks}
    parts={}
    for record in inventory.get('artifacts',[]):
        if type(record.get('run_id')) is not int:
            continue
        for part in record.get('parts',[]):
            key=(record.get('artifact_id'),part.get('index'),part.get('sha256'))
            if (key not in ready or not key[2] or part.get('status')!='verified'
                    or part.get('render_mode')=='audio_card' or part.get('content_type')=='full_interview'
                    or not fc.automatic_cover_policy_current(part,now)):
                continue
            parts.setdefault((record['slug'],record['run_id']),{})[key[2]]=(
                fc.experiment.actual_profile(part)==fc.experiment.TREATMENT)
    rows=[]
    for entry in fc._latest_dispatches(state):
        ts=entry.get('ts')
        if (entry.get('editorial_profile')!=fc.experiment.TREATMENT
                or type(ts) not in (float,int) or not now-86400<ts<=now):
            continue
        slug=entry['slug']
        task=indexed.get(slug,{})
        run=entry.get('production_dispatch_run_id')
        if type(run) is not int or run<=0:
            if timestamp(task.get('run_started_at')) < ts-60:
                continue
            run=task.get('run_id')
        if type(run) is not int or run<=0:
            continue
        valid=parts.get((slug,run),{})
        kind='unread' if entry.get('archive_gap') else ('reuse' if entry.get('experiment_parent_slug') else 'source')
        phase=task.get('status') if task.get('run_id')==run else 'awaiting_run'
        rows.append(dict(run_id=run,ts=ts,kind=kind,status=phase,
                         story=sum(valid.values()),regular=len(valid)-sum(valid.values())))
    return sorted(rows,key=lambda r:r['ts'],reverse=True)


def story_supply_lines(rows):
    if not rows:
        return []
    labels={'source':'长片选题','reuse':'历史重选','unread':'未审片段'}
    status={'running':'制作中','queued':'排队中','retry_queued':'待恢复',
            'awaiting_validation':'待复验','failed':'未通过','interrupted':'未完成',
            'complete':'已处理','paused':'暂停','awaiting_run':'待回执'}
    lines=['','## 近 24 小时现场补库','',
        f"共 {len(rows)} 个任务，目前仍可排期的现场故事 **{sum(t['story'] for t in rows)} 条**，常规稿 **{sum(t['regular'] for t in rows)} 条**。",
        '按最近派单时间统计，已发、重复、过期和待复验成片不计入。下表展示最近 20 个任务。',
        '','| 北京时间 | 任务 | 进度 | 现场故事 | 常规稿 |','|---|---|---|---:|---:|']
    for t in rows[:20]:
        run=t['run_id']
        url=f'https://github.com/fastisrealslow/bilingual-subtitle-burner/actions/runs/{run}'
        stamp=datetime.fromtimestamp(t['ts'],timezone(timedelta(hours=8))).strftime('%m-%d %H:%M')
        phase='可排期' if t['story'] or t['regular'] else status.get(t['status'],'暂无可排期成片')
        lines.append(f"| {stamp} | [{labels[t['kind']]}]({url}) | {phase} | {t['story']} | {t['regular']} |")
    return lines


def build(state, inventory, runs, now=None,seed_count=None):
    now = int(time.time() if now is None else now)
    counts = Counter(e.get('slug') for e in state.get('dispatched', []))
    tasks = []
    for entry in fc._latest_dispatches(state):
        slug = entry['slug']
        run = runs.get(slug) or {}
        status, detail = classify(entry, state, inventory, run, now)
        tasks.append(dict(slug=slug, status=status, detail=detail,
                          signature=entry_signature(entry), history_count=counts[slug],
                          run_id=run.get('id'), run_url=run.get('html_url'),
                          run_started_at=run.get('run_started_at'),
                          run_updated_at=run.get('updated_at')))
    ready=set()
    inspected=fc.source_inventory(state,inventory,ready_parts=ready)
    # A receipt may have arrived after the inventory was generated. Use the
    # same live unconsumed files and rolling matching as the scheduler.
    week=inspected.get('week_reserve')
    stock=inspected if week else inventory.get('inventory') or {}
    admission=inventory.get('source_admission') or {}
    fresh=(now-float(inventory.get('updated_at') or 0)<3*3600
           and inventory.get('quality_gate_version')==fc.QUALITY_GATE_VERSION
           and inventory.get('editorial_policy_version')==fc.editorial.VERSION)
    usable=int(stock.get('daily_mix_usable') or 0)
    activity=sum(t['status'] in {'running','queued','retry_queued','awaiting_validation'} for t in tasks)
    plan=supply_plan(usable if fresh else None,now,stock)
    continuity=dict(daily_target=fc.MAX_PUBLISH_PER_DAY,reserve_target=fc.TARGET_READY_RESERVE,
        verified_daily_stock=usable if fresh else None,active_or_recovering_sources=activity,
        waiting_candidates=admission.get('candidate_count'),
        status=('unknown' if not fresh else 'stockout' if usable==0 else
                'unknown' if plan['full_schedule_days'] is None else
                'at_risk' if plan['full_schedule_days']<1 or plan['reserve_shortfall'] else 'covered'),
        quality_gates_relaxed=False,
        plan=plan)
    if week and fresh:
        continuity['recent_story_supply']=recent_story_supply(state,inventory,ready,tasks,now)
        continuity.update(week_reserve=week,reserve_target=week['target'],
            status='covered' if week['full'] else 'stockout' if not usable else 'at_risk')
        # Keep v2 layout estimates for historical snapshots only. They cannot
        # represent a dialogue that is eligible for more than one type of slot.
        continuity['plan']=dict(version=3,planning_days=week['target']//fc.MAX_PUBLISH_PER_DAY,daily_target=fc.MAX_PUBLISH_PER_DAY,
            required_week_shortfall=week['shortfall'],reserve_shortfall=week['shortfall'],
            includes_unfinished_production=False,requires_publish_time_revalidation=True)
    experiment_stock=dict(portrait=0,landscape=0) if fresh else None
    if fresh:
        latest={e['slug']:e for e in fc._latest_dispatches(state)}
        seen=set()
        for record in inventory.get('artifacts',[]):
            entry=latest.get(record.get('slug'))
            if not entry or entry.get('failed') or not fc.inventory_record_current(record,now):continue
            for part in record.get('parts',[]):
                if (part.get('status')!='verified' or int(part['index']) in fc.processed_part_indices(entry)
                        or fc.experiment.actual_profile(part)!=fc.experiment.TREATMENT
                        or fc.inventory_publication_error(part,entry,state)):continue
                sha=part.get('sha256') or (part.get('fingerprints') or {}).get('sha256')
                if sha in seen:continue
                seen.add(sha);experiment_stock['landscape' if fc.is_landscape(part) else 'portrait']+=1
    experiment_status=fc.experiment.operational_status(state,experiment_stock,now)
    continuity['normal_stock_status']=continuity['status']
    requirement=experiment_status.get('daily_requirement') or {}
    delivery_unstable=(requirement.get('active') and
        (requirement.get('gap_by_now',0)>0 or requirement.get('stable_7_complete_days') is False))
    if (continuity['status']=='covered' and experiment_status.get('active')
            and (experiment_status.get('status')!='ready' or delivery_unstable)):
        continuity['status']='at_risk'
        continuity['alert']=(experiment_status.get('alert') or
            ('daily_delivery_not_yet_stable' if delivery_unstable else 'experiment_status_unconfirmed'))
    return dict(version=1, updated_at=now, inventory_updated_at=inventory.get('updated_at'),
                backlog=inventory_targets.progress(inspected,seed_count),
                continuity=continuity,
                publishing_experiment=experiment_status,
                source_admission=inventory.get('source_admission'),
                inventory=inventory.get('inventory'),
                counts=dict(Counter(t['status'] for t in tasks)), tasks=tasks, runs=runs)


def week_summary(snapshot):
    """A small, self-contained stock view for repositories without Pages."""
    data=snapshot['continuity']
    week=data.get('week_reserve')
    def local(ts):
        return datetime.fromtimestamp(ts,timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M')
    days=week['target']//data['daily_target'] if week else fc.week_reserve.DAYS
    lines=[f'# 林园未来 {days} 天待发库存','',f"更新于北京时间 {local(snapshot['updated_at'])}。"]
    if not week:
        lines+=['','库存待复核，暂时不能计算覆盖情况。']
    else:
        regular=week['target']-week['priority_target']
        ready=week['covered']-week['priority_covered']
        lines+=[f"库存核验于 {local(snapshot['inventory_updated_at'])}。超过三小时请以最新复核为准。",
            '',f"合格日常成片 **{data['verified_daily_stock']} 条**。每天 {data['daily_target']} 个档位，从下一次未完成的发布开始算。",
            '', '| 档位 | 需要 | 可覆盖 | 还缺 |','|---|---:|---:|---:|',
            f"| 常规和周日专档 | {regular} | {ready} | {regular-ready} |",
            f"| 现场故事和对谈 | {week['priority_target']} | {week['priority_covered']} | {week['priority_shortfall']} |",
            f"| **合计** | **{week['target']}** | **{week['covered']}** | **{week['shortfall']}** |",
            '', f'库存已覆盖 {days} 天，暂停新派单。' if week['full'] else '自动补库按缺口派单，受合格素材和可用并发限制。',
            '', '一条成片只算一次。排队中、制作中、尚未通过核验的任务均不计入。正式发布前会再次核验。']
        slots=week.get('slots') or []
        if len(slots)==week['target']:
            labels={'afternoon':'现场故事','evening':'现场对话或故事','weekly':'周日专档','ordinary':'常规稿'}
            gap=next((s for s in slots if not s['covered']),None)
            if gap:
                lines[5:5]=[f"按当前库存，首个缺口在 **{gap['slot']}:00**（{labels[gap['kind']]}）。",'']
            days={}
            for s in slots:
                date,hour=s['slot'].split()
                days.setdefault(date,{})[int(hour)]='有稿' if s['covered'] else '**缺稿**'
            hours=fc.week_reserve.HOURS
            lines+=['','## 各档库存覆盖','',
                '按北京时间排列。横线表示该时段不在本轮计算范围内。这里只显示可用库存，发布结果以回执为准。','',
                '| 日期 | '+' | '.join(f'{hour}:00' for hour in hours)+' |',
                '|---|'+'---:|'*len(hours)]
            for date,periods in days.items():
                lines.append('| '+date+' | '+' | '.join(periods.get(hour,'—') for hour in hours)+' |')
        lines+=story_supply_lines(data.get('recent_story_supply'))
    lines+=['','[查看自动补库记录](https://github.com/fastisrealslow/bilingual-subtitle-burner/actions/workflows/linyuan-dispatch-runner.yml)']
    return '\n'.join(lines)+'\n'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path, default=STATUS_PATH)
    args = parser.parse_args()
    from source_supply import api, INVENTORY
    state = fc.load_state()
    if not state.get('dispatched'):
        raise SystemExit('调度状态不可用，保留上一份状态快照')
    previous = json.loads(args.out.read_text()) if args.out.exists() else {}
    runs = collect_runs(state, api, previous)
    inventory = json.loads(INVENTORY.read_text()) if INVENTORY.exists() else {}
    # Catch-up may have dispatched sources since the inventory was inspected.
    # Recompute the waiting pool from current state instead of displaying those
    # same sources as both waiting and running.
    payload = json.loads((Path(__file__).parent / 'dashboard/data.json').read_text())
    items = payload if isinstance(payload, list) else payload.get('items', [])
    inventory['source_admission'] = fc.source_admission_audit(items, state)
    from seed_campaign import census
    result = build(state, inventory, runs,seed_count=census()['total'])
    # A read-only KPI, never a publication permission or an inventory count.
    try:
        from mother_yield import catalogue_durations, summarize
        report = summarize(state, inventory, result, catalogue_durations())
        result['long_mother_clip_mix_7d'] = dict(report['long_mother_clip_mix'],
            window=report['window'], mother_min_seconds=report['long_threshold_seconds'],
            unclassified_sources=report['cohort']['attempted_duration_unknown'])
    except Exception as exc:
        # Missing catalogue evidence must not erase the inventory snapshot.
        result['long_mother_clip_mix_7d'] = dict(unavailable=type(exc).__name__)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.out.with_suffix('.tmp')
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    tmp.replace(args.out)
    if args.out==STATUS_PATH:
        STATUS_PATH.with_name('weekly-stock.md').write_text(week_summary(result),encoding='utf-8')
    print(json.dumps(dict(updated_at=result['updated_at'], counts=result['counts']), ensure_ascii=False))


if __name__ == '__main__':
    main()
