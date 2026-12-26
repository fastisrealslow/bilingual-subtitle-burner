"""Bounded supply recovery, only after normal GitHub admission reports no stories."""
import json
import re
import tempfile
import time
import zipfile
from pathlib import Path

import index as fc
from source_admission_guard import restriction
from story_event_proposals import additional


def eligible_archive(state, stock, seeds):
    latest = {x['slug']: x for x in fc._latest_dispatches(state)}
    blocked = {x.get('experiment_mother_sha256') for x in latest.values()
               if x.get('experiment_parent_slug')}
    for rec in stock.get('artifacts', []):
        slug = rec['slug']
        parent = latest.get(slug)
        if (not parent or parent.get('editorial_profile') != fc.experiment.TREATMENT
                or slug in state.get('published', {}) or slug in fc.REVIEW_PAUSED_SLUGS
                or any(parent.get(k) for k in ('experiment_parent_slug','uploading','failed',
                        'source_quality_rejected','source_check_retry_after','weekly_full_week'))
                or parent.get('author') in fc.COMPETITOR_AUTHORS
                or not fc.inventory_record_current(rec) or type(rec.get('run_id')) is not int):
            continue
        url = parent.get('source_url')
        if (not url or rec.get('source_url') != url or restriction(url,seeds)
                or not re.fullmatch(r'https://(?:m\.weibo\.cn/detail/\d+|www\.bilibili\.com/video/BV[0-9a-zA-Z]{10})/?',url)):
            continue
        if any(x.get('source_url')==url and (x.get('experiment_parent_slug') or x.get('uploading')
               or x.get('source_check_retry_after')) for x in latest.values()):
            continue
        for p in rec['parts']:
            digest = p.get('source_sha256')
            if (p.get('status')!='verified' or p.get('cover_style')!='scene'
                    or not re.fullmatch('[0-9a-f]{64}',str(digest)) or digest in blocked
                    or not fc.retained_person_cover(p) or fc.inventory_publication_error(p,parent,state)
                    or fc.experiment.actual_profile(p)==fc.experiment.TREATMENT):
                continue
            yield parent,rec,digest
            break


def evidence(path, parent, digest):
    with zipfile.ZipFile(path) as z:
        def get(name):
            if z.getinfo(name).file_size > 12000000:
                raise ValueError('oversize evidence')
            return json.loads(z.read(name))
        report=get('batch_report.json')
        context=report.get('source_context') or {}
        if (report.get('slug')!=parent['slug'] or context.get('passed') is not True
                or context.get('source_url')!=parent['source_url']
                or context.get('source_sha256')!=digest
                or not 1200<=context['duration_sec']<=5400):
            return False
        cues=get('_tmp/cues_raw.json')
        story=get('_tmp/story_selection.json')
        if (story.get('requested_profile')!=fc.experiment.TREATMENT
                or story.get('selection_completed') is not True or not story.get('candidates')
                or story.get('transcript_sha256')!=fc.experiment.digest(cues)):
            return False
        return bool(additional(cues,story['candidates']))


def proven(parent, rec, digest):
    rows=fc.gh('GET',f"/actions/runs/{rec['run_id']}/artifacts?per_page=100",timeout=15)
    item=next((x for x in rows['artifacts'] if x['name']=='editorial-'+parent['slug']
               and not x['expired'] and 0<x['size_in_bytes']<8000000),None)
    if not item:return False
    with tempfile.TemporaryDirectory() as work:
        z=Path(work)/'report.zip'
        fc.download_reviewed_zip(item['id'],z,attempts=1,timeout_sec=15,max_bytes=8000000)
        return evidence(z,parent,digest)


def capacity(stock, state, running, now):
    # Match the dispatcher's two-day operating floor. A pool of portrait
    # stories alone cannot cover either afternoon.
    stories=stock.get('experiment_ready') or {}
    ordinary=stock.get('ordinary_ready') or {}
    if any(type(bucket.get(k)) is not int or bucket[k]<0
           for bucket in (stories,ordinary) for k in ('portrait','landscape')):
        return False
    if (not stock.get('inventory_fresh') or not fc.experiment.production_preparing()
            or sum(stock['ordinary_ready'].values())<fc.MAX_PUBLISH_PER_DAY
            or (sum(stories.values())>=4 and stories['landscape']>=2)
            or len(running)>=fc.MAX_ACTIVE_SOURCES):
        return False
    date=int((now+28800)//86400)
    rows=list(fc._latest_dispatches(state))
    if sum(1 for e in rows if e.get('archive_event_revision')
           and int((e['ts']+28800)//86400)==date)>=2:return False
    return not any(e['slug'] in running and e.get('editorial_profile')==fc.experiment.TREATMENT
                   for e in rows)


def recover():
    seeds=json.loads((Path(fc.__file__).resolve().parent.parent/'bilibili_seeds.json').read_text())['seeds']
    def fresh():
        running={r['display_title'].split(' · ')[-1] for status in ('queued','in_progress')
                 for r in fc.gh('GET',f'/actions/workflows/{fc.WF_PRODUCE}/runs?status={status}&per_page=100',
                                timeout=15)['workflow_runs']}
        if len(running)>=fc.MAX_ACTIVE_SOURCES:return None
        state=fc.load_state()
        stock=json.loads(fc.gh('GET','/contents/'+fc.SOURCE_INVENTORY_KEY+'?ref=main',raw=True,timeout=20))
        ready=fc.source_inventory(state,stock)
        if not capacity(ready,state,running,time.time()):return None
        return state,ready,[x for x in eligible_archive(state,stock,seeds) if x[0]['slug'] not in running]
    snapshot=fresh()
    if not snapshot:return None
    rows=snapshot[2]
    offset=(int(time.time()//1800)*3)%max(1,len(rows))
    for parent,rec,digest in (rows[offset:]+rows[:offset])[:3]:
        try:
            if not proven(parent,rec,digest):continue
        except Exception as exc:
            print('Archive evidence unavailable',type(exc).__name__)
            continue
        def submit():
            current=fresh()
            if not current or not fc.publisher_code_is_current():return None
            state,ready,options=current
            match=next((e for e,r,h in options if (e['slug'],r['artifact_id'],r['run_id'],h,e['source_url'])==
                        (parent['slug'],rec['artifact_id'],rec['run_id'],digest,parent['source_url'])),None)
            if not match:return None
            slug='ly-story-'+fc.experiment.digest(['archive-event-v1',digest])[:14]
            if any(x['slug']==slug for x in state['dispatched']):return None
            layout='landscape' if ready['experiment_ready']['landscape']<2 else 'portrait'
            child={k:match[k] for k in ('video_id','source_url','source','title','author','speech_date_context','publish_time') if k in match}
            child.update(slug=slug,key=slug,ts=int(time.time()),asset_url=match['source_url'],delay_hours=0,
                required_presentation_version=2,production_rules_version=fc.PRODUCTION_RULES_VERSION,
                editorial_profile=fc.experiment.TREATMENT,output_layout=layout,
                experiment_selection_revision=fc.experiment.SELECTION_REVISION,
                experiment_mother_sha256=digest,experiment_parent_slug=match['slug'],
                archive_event_revision=1,recovery_origin_run_id=rec['run_id'])
            state['dispatched'].append(child)
            if fc.save_state(state) is False:raise RuntimeError('reserve failed')
            sent=fc._request_quality_reprocess(state,child,slug,'亲历事件补选，保留母片库存并重新完整质检',rec['artifact_id'])
            return slug if sent else None
        result=fc.run_with_lease('dispatch',submit)
        return result if isinstance(result,str) else None
    return None
