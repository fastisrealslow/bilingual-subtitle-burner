"""Derive bounded, expiring preferences from the channel's own matched receipts."""
from datetime import datetime
import json
from pathlib import Path
import re
from statistics import median

from source_priority import reader_features, beijing_date

DAY = 86400


def _stamp(value):
    try:
        when = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return int(when.timestamp()) if when.tzinfo else 0
    except (AttributeError, TypeError, ValueError, OverflowError, OSError):
        return 0


def _number(value):
    return type(value) in (int, float) and 0 <= value < 1e12


def _samples(rows, receipts, now, creator=False):
    matched = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        bv = row.get('bvid')
        part = receipts.get(bv)
        if not part or not part.get('title') or row.get('title') != part['title']:
            continue
        if creator:
            if not all(type(row.get(k)) is int and 0 < row[k] <= 10000
                       for k in ('early_exit_bps','completion_bps','thumbnail_ctr_bps')):
                continue
            if not (_number(row.get('plays')) and row['plays'] > 0
                    and _number(row.get('new_follows')) and row['new_follows'] <= row['plays']):
                continue
        else:
            if row.get('window') != 72 or not all(_number(row.get(k))
                    for k in ('play','age_hours','observed_at','pubdate')):
                continue
            if not (72 <= row['age_hours'] <= 84 and row['observed_at'] <= now
                    and 72*3600 <= row['observed_at']-row['pubdate'] <= 84*3600
                    and abs(row['pubdate']-part['ts']) < DAY):
                continue
        if bv not in matched or row.get('observed_at',0) < matched[bv][0].get('observed_at',0):
            matched[bv] = (row, reader_features(part), part.get('source_sha256') or bv)
    return list(matched.values())


def _groups(sample, key):
    # Do not infer anything from unknown styles or unmeasured openings.
    family = key.split('/')[0] + '/'
    cohort = [r for r in sample if any(k.startswith(family) for k in r[1])]
    a = [r for r in cohort if key in r[1]]
    b = [r for r in cohort if key not in r[1]]
    if min(len(a),len(b)) < 5 or min(len({r[2] for r in g}) for g in (a,b)) < 3:
        return None
    return a,b


def _medians(groups, field):
    return [median(r[0][field] for r in group) for group in groups]


def _follow_rate(group):
    # Drop the strongest single conversion source before rewarding a group.
    total = sum(r[0]['plays'] for r in group)
    follows = sum(r[0]['new_follows'] for r in group)
    if total < 1000:
        return None
    best = max(group, key=lambda r:r[0]['new_follows'])[0]
    left = total-best['plays']
    if left < 500:
        return None
    return (follows*1000/total, (follows-best['new_follows'])*1000/left)


def decision_review(rows, receipts, now):
    """Descriptive only. This comparison never adds a scheduling weight."""
    from title_rewrite import decision_context
    groups = {'context_choice': [], 'other': []}
    seen = set()
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not isinstance(row.get('bvid'), str):
            continue
        bv = row['bvid']
        part = receipts.get(bv)
        if not part or bv in seen or not part.get('title') or part['title'] != row.get('title'):
            continue
        at, pub = row.get('observed_at'), row.get('pubdate')
        if not (_number(pub) and _number(at) and at <= now and abs(pub-part['ts']) < DAY
                and 7*DAY <= at-pub < 8*DAY and _number(row.get('plays')) and row['plays']
                and _number(row.get('new_follows')) and row['new_follows'] <= row['plays']):
            continue
        seen.add(bv)
        groups['context_choice' if decision_context(part['title']) else 'other'].append(row)
    def summarize(group):
        plays = sum(r['plays'] for r in group)
        followers = sum(r['new_follows'] for r in group)
        watch = [r['average_watch_seconds'] for r in group
                 if _number(r.get('average_watch_seconds')) and r['average_watch_seconds'] > 0]
        return dict(videos=len(group), plays=plays, direct_follows=followers,
                    per_video=round(followers/len(group), 3) if group else None,
                    per_1000=round(followers*1000/plays, 3) if plays else None,
                    watch_samples=len(watch), median_average_watch_seconds=median(watch) if watch else None)
    return {label: summarize(group) for label,group in groups.items()}


def build(state, stats, metrics, now):
    receipts = {r['bvid']:r for batch in state.get('published',{}).values()
                for r in batch.get('parts',[]) if r.get('status') == 'published'
                and re.fullmatch(r'BV[A-Za-z0-9]{10}', str(r.get('bvid','')))
                and _number(r.get('ts')) and r['ts'] <= now and (beijing_date(now)-beijing_date(r['ts'])).days < 30}
    measured = _stamp(stats.get('generated_at'))
    observed = _stamp(metrics.get('observed_at'))
    views = []
    creator = []
    if stats.get('up_name') == '园来滚雪球' and 0 <= now-measured <= 3*DAY:
        views = _samples(stats['packaging_observations']['samples'], receipts, now)
    if metrics.get('source') == 'bilibili_creator_archive_diagnose' and 0 <= now-observed <= 3*DAY:
        creator = _samples(metrics['videos'], {k:v for k,v in receipts.items()
                           if observed-v['ts'] >= DAY}, now, True)
    result = dict(version=1, generated_at=int(now), views_at=measured, creator_at=observed,
                  samples_72h=len(views), creator_samples=len(creator), weights={}, comparisons={})
    if metrics.get('source') == 'bilibili_creator_archive_diagnose' and 0 <= now-observed <= 3*DAY:
        result['decision_168_192h'] = decision_review(metrics.get('week_one'), receipts, now)
    for key in sorted({k for _,features,_ in views+creator for k in features}):
        comparable = _groups(views,key)
        same = _groups(creator,key)
        evidence = {}
        bonus = 0
        if comparable:
            a,b = _medians(comparable,'play')
            evidence.update(views_n=list(map(len,comparable)), median_views=[a,b])
            if b > 0 and a >= b*1.25:
                bonus += 1
            elif b > 0 and a <= b*.75:
                bonus -= 1
        if same:
            click,exit_,end = [_medians(same,k) for k in
                                ('thumbnail_ctr_bps','early_exit_bps','completion_bps')]
            rates = [_follow_rate(g) for g in same]
            evidence.update(creator_n=list(map(len,same)), click_bps=click,
                            exit_bps=exit_, end_bps=end, follows_per_1k=rates)
            # Longer clips naturally have lower completion. Only compare the
            # latter when actual watch time does not compensate for it.
            watch = (_medians(same,'average_watch_seconds')
                     if all(_number(r[0].get('average_watch_seconds')) for g in same for r in g)
                     else None)
            evidence['watch_seconds'] = watch
            if exit_[0] >= exit_[1]+300 or (end[0] < end[1]-500 and watch and watch[0] <= watch[1]):
                # Attractive packaging must not outweigh early abandonment.
                bonus = min(0,bonus)-1
            elif (all(rates) and rates[0][0] > rates[1][0]+.3
                  and rates[0][1] > rates[1][1]+.3):
                bonus += 1
            elif key.startswith('cover/') and click[0] >= click[1]*1.15 and exit_[0]<=exit_[1]:
                bonus += 1
        if evidence:
            result['comparisons'][key] = evidence
        if bonus and key != 'topic/other':
            result['weights'][key] = max(-2,min(2,bonus))
    return result


def current(state, now, site=None):
    base = site or Path(__file__).resolve().parents[1]/'site'
    def read(name):
        try:
            data = json.loads((base/name).read_text())
            return data if isinstance(data,dict) else {}
        except (OSError,ValueError):
            return {}
    try:
        return build(state,read('stats.json'),read('creator_metrics.json'),now)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        print('Audience metrics unavailable, retaining editorial order:',type(exc).__name__)
        return {}
