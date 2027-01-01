"""Bounded rescan of past long interviews. Only the producer can approve a clip."""
import json
import re
import tempfile
import time
import zipfile
from pathlib import Path

import index as fc
from archive_story_gap import proposals
from publication_fingerprints import transcript_duplicate
from source_admission_guard import restriction

ROOT = Path(__file__).resolve().parents[1]
DAY = 86400
MAX_RECOVERIES = fc.MAX_ACTIVE_SOURCES  # at most one full queue of archive jobs per rolling day


def catalog():
    seeds = json.loads((ROOT/'bilibili_seeds.json').read_text())['seeds']
    wb = json.loads((ROOT/'weibo_seeds.json').read_text())
    held = set(map(str, wb['research_only_mids']))
    held.update(str(row['mid']) for key in ('research_only_videos','quarantined_non_target')
                for row in wb[key] if row.get('mid'))
    return seeds, held


def allowed(row, seeds, held):
    url = row.get('source_url') or ''
    return (row.get('editorial_profile') == fc.experiment.TREATMENT
            and row.get('author') not in fc.COMPETITOR_AUTHORS
            and row['slug'] not in fc.REVIEW_PAUSED_SLUGS
            and (not row.get('weekly_full_week') or row['weekly_full_week'] <
                 time.strftime('%G-W%V',time.gmtime(time.time()+28800)))
            and not any(row.get(k) for k in ('failed','source_quality_rejected','uploading',
                'source_check_retry_after','archive_gap','no_reprint',
                'diagnostic_only','reuse_hold_reason'))
            and bool(re.fullmatch(r'https://(?:m\.weibo\.cn/detail/\d+|www\.bilibili\.com/video/BV[0-9a-zA-Z]{10})/?', url))
            and url.rstrip('/').split('/')[-1] not in held
            and not restriction(url, seeds))


def read_report(path, row):
    with zipfile.ZipFile(path) as z:
        def load(name):
            if z.namelist().count(name) != 1 or z.getinfo(name).file_size > 12_000_000:
                raise ValueError('missing or ambiguous report')
            return json.loads(z.read(name))
        batch = load('batch_report.json')
        ctx = batch['source_context']
        if (batch['slug'] != row['slug'] or ctx['source_url'] != row['source_url']
                or ctx['passed'] is not True or not 1200 <= ctx['duration_sec'] <= 5400
                or not re.fullmatch('[0-9a-f]{64}', ctx['source_sha256'])
                or row.get('experiment_mother_sha256', ctx['source_sha256']) != ctx['source_sha256']):
            raise ValueError('source mismatch')
        return dict(batch_report=batch, cues=load('_tmp/cues_raw.json'),
                    story_selection=load('_tmp/story_selection.json'))


def download(row, run_id, reader=read_report):
    data = fc.gh('GET', f'/actions/runs/{run_id}/artifacts?per_page=100', timeout=12)
    item, = [a for a in data['artifacts'] if a['name']=='editorial-'+row['slug']
             and not a['expired'] and 0<a['size_in_bytes']<8_000_000]
    with tempfile.TemporaryDirectory() as d:
        path = Path(d)/'evidence.zip'
        fc.download_reviewed_zip(item['id'], path, attempts=1, timeout_sec=16, max_bytes=8_000_000)
        return reader(path, row)


def related(state, url, sha):
    return [r for r in fc._latest_dispatches(state)
            if r.get('editorial_profile') == fc.experiment.TREATMENT and
            (r.get('source_url') == url or r.get('experiment_mother_sha256') == sha)]


def fingerprint(cues, pick):
    from produce_cn import transcript_fingerprints, transcript_ngram_fingerprints
    text = ''.join(c['text'] for c in cues[pick['start']:pick['end']+1])
    return dict(transcript_simhash=transcript_fingerprints(text),
                transcript_ngrams=transcript_ngram_fingerprints(text))


def discover(state, stock, runs, *, now, fetch=download, limit=24):
    seeds, held = catalog()
    rows = list(fc._latest_dispatches(state))
    pool = [r for r in rows if now-28*DAY < r['ts'] < now-1800 and allowed(r, seeds, held)]
    pool.sort(key=lambda r: (-r['ts'],r['slug']))
    # Advance in half-hour slices. Push verification can check one full cycle.
    pages = max(1,(len(pool)+limit-1)//limit)
    start = int(now//1800) % pages * limit
    seen = set()
    cache = {}
    def report(row):
        slug = row['slug']
        run = runs[slug]
        if (run['status'] != 'completed' or run['conclusion'] not in ('success','failure')
                or type(run['id']) is not int or run['id'] <= 0
                or run['display_title'] != '中文源出片 · '+slug
                or row.get('production_dispatch_run_id',run['id']) != run['id']):
            raise ValueError('incomplete or superseded run')
        if slug not in cache:
            cache[slug] = None
            cache[slug] = fetch(row, run['id'])
        return cache[slug]
    used = [p for row in rows for p in (row.get('archive_gap') or {}).get('fingerprints',[])]
    until = time.monotonic()+240
    # A partial final page must wrap around. Otherwise a timer always landing
    # in that half-hour can keep seeing the same handful of ineligible rows.
    for row in (pool[start:]+pool[:start])[:limit]:
        if time.monotonic() > until:
            break
        try:
            original = report(row)
            if not original:
                continue
            source = original['batch_report']['source_context']
            url, sha = row['source_url'], source['source_sha256']
            if sha in seen:
                continue
            group = related(state,url,sha)
            if len(group)>10 or any(e.get('archive_gap') for e in group):
                continue
            reports = [report(e) for e in group]
            if not all(reports):
                continue
            cues = original['cues']
            options = proposals(cues, reports, source, url, state, stock)
            picks, prints = [], []
            for pick in options:
                fp = fingerprint(cues,pick)
                if any(transcript_duplicate(fp, other) for other in used+prints):
                    continue
                picks.append(pick)
                prints.append(fp)
                if len(picks)==3:
                    break
            if picks:
                seen.add(sha)
                used.extend(prints)
                yield row, runs[row['slug']]['id'], reports, original, picks, prints
        except Exception as exc:
            # Missing evidence excludes one family, never the primary queue.
            print('归档暂不具备复核条件', row['slug'], type(exc).__name__)


def snapshot():
    active = [run for status in ('queued','in_progress') for run in
        fc.gh('GET', f'/actions/workflows/{fc.WF_PRODUCE}/runs?status={status}&per_page=100',
              timeout=15)['workflow_runs']]
    if len(active)>=fc.MAX_ACTIVE_SOURCES:
        return None
    state = fc.load_state()
    stock = json.loads(fc.gh('GET','/contents/'+fc.SOURCE_INVENTORY_KEY+'?ref=main',raw=True,timeout=20))
    ready = fc.source_inventory(state,stock)
    week = ready.get('week_reserve')
    if (not ready.get('inventory_fresh') or not week or not week['priority_shortfall']
            or not fc.experiment.production_preparing()
            or sum(ready['ordinary_ready'].values())<fc.MAX_PUBLISH_PER_DAY):
        return None
    needs = fc.treatment_replenishment_deficits(ready,state,active,time.time())
    recent = len({e.get('experiment_mother_sha256',e['slug']) for e in fc._latest_dispatches(state)
                  if (e.get('archive_gap') or e.get('spoken_discovery_only')) and e['ts']>=time.time()-DAY})
    room = min(MAX_RECOVERIES-recent,fc.MAX_ACTIVE_SOURCES-len(active),sum(needs.values()))
    if room<=0:
        return None
    return state,stock,active,needs,room


def correction_proof(path, row):
    from conversion_readback import FILES,proposal
    with zipfile.ZipFile(path) as z:
        files={}
        for name in FILES:
            if z.namelist().count(name)!=1 or z.getinfo(name).file_size>12_000_000:
                raise ValueError('missing correction evidence')
            files[name]=json.loads(z.read(name))
    batch=files['batch_report.json']
    source=batch['source_context']
    if (batch['slug']!=row['slug'] or source['source_url']!=row['source_url']
            or source['source_sha256']!=row['experiment_mother_sha256']
            or source['passed'] is not True or batch['accepted']!=0
            or len(batch['rejected'])!=1 or batch['rejected'][0].get('category')!='asr_transcript'):
        return None
    return proposal(files,row['archive_gap'],source['source_sha256'])


def correction_options(state):
    """One independent re-review per failed gap, only with fresh audio evidence."""
    rows={e['slug']:e for e in fc._latest_dispatches(state)}
    retrying={e['archive_gap'].get('retry_of') for e in rows.values() if e.get('archive_gap')}
    seeds,held=catalog()
    for old in rows.values():
        gap=old.get('archive_gap')
        if (not gap or gap.get('retry_of') or old['slug'] in retrying or old['slug'] in state['published']
                or old.get('uploading') or old['slug'] in fc.REVIEW_PAUSED_SLUGS
                or old.get('source_check_retry_after') or time.time()-old['ts']>DAY
                or old.get('editorial_profile')!=fc.experiment.TREATMENT
                or type(old.get('production_dispatch_run_id')) is not int):
            continue
        parent=rows.get(old.get('experiment_parent_slug'))
        if not parent or not allowed(parent,seeds,held) or parent['source_url']!=old.get('source_url'):
            continue
        try:
            run_id=old['production_dispatch_run_id']
            run=fc.gh('GET',f'/actions/runs/{run_id}',timeout=12)
            if (run.get('conclusion')!='failure' or run['status']!='completed'
                    or run['id']!=run_id or run['head_branch']!='main'
                    or run['display_title']!='中文源出片 · '+old['slug']):
                continue
            proof=download(old,run_id,correction_proof)
            if proof:
                yield old,parent,proof
        except Exception as exc:
            print('原声纠错凭证不可用',old['slug'],type(exc).__name__)


def submit_correction(item):
    current=snapshot()
    if not current or not fc.publisher_code_is_current():
        return []
    state,stock,active,needs,room=current
    old,parent,proof=item
    sha=old['experiment_mother_sha256']
    url=old['source_url']
    slug='ly-story-gap-'+fc.experiment.digest(['conversion-v1',old['slug'],sha])[:14]
    group=related(state,url,sha)
    if (not proof or not allowed(parent,*catalog()) or parent not in group or old not in group
            or old['slug'] in state['published'] or old.get('uploading')
            or any(e['slug']==slug for e in state['dispatched'])
            or any(e.get('archive_gap') and e!=old for e in group)
            or any(r['display_title'].endswith(' · '+e['slug']) for e in group for r in active)
            or any(p.get('status')=='verified' for r in stock.get('artifacts',[])
                   if r['slug']==old['slug'] for p in r.get('parts',[]))):
        return []
    layout='landscape' if needs['landscape'] else 'portrait'
    entry={k:old[k] for k in ('video_id','source_url','title','source','author','speech_date_context',
        'publish_time','experiment_parent_slug','experiment_mother_sha256') if k in old}
    run_id=old['production_dispatch_run_id']
    entry.update(slug=slug,key=slug,asset_url=url,ts=int(time.time()),delay_hours=0,
        required_presentation_version=2,production_rules_version=fc.PRODUCTION_RULES_VERSION,
        editorial_profile=fc.experiment.TREATMENT,output_layout=layout,
        experiment_selection_revision=fc.experiment.SELECTION_REVISION,
        recovery_origin_run_id=run_id,archive_gap=dict(old['archive_gap'],retry_of=old['slug'],correction=proof))
    return [send(state,entry)]


def send(state,entry):
    response=fc.gh('POST',f'/actions/workflows/{fc.WF_PRODUCE}/dispatches',
        {'return_run_details':True,'ref':'main','inputs':dict(source=entry['source_url'],
            slug=entry['slug'],speaker='林园',occasion=entry.get('title','')[:30],
            auto_publish='false',include_full='false',output_layout=entry['output_layout'],
            editorial_profile=fc.experiment.TREATMENT,source_platform=fc.platform_of(entry['source']),
            recovery_run_id=str(entry['recovery_origin_run_id']))})
    state['dispatched'].append(entry)
    fc._save_production_receipt(state,entry,response)
    return entry['slug']


def submit(options):
    current = snapshot()
    if not current or not fc.publisher_code_is_current():
        return []
    state,stock,active,needs,room = current
    seeds,held = catalog()
    sent = []
    for parent,run_id,reports,original,picks,prints in options:
        if len(sent)>=room:
            break
        source = original['batch_report']['source_context']
        sha,url = source['source_sha256'],source['source_url']
        slug = 'ly-story-gap-'+fc.experiment.digest(['unread-v1',sha])[:14]
        group = related(state,url,sha)
        latest = next((e for e in group if e['slug']==parent['slug']),None)
        if (not latest or latest!=parent or not allowed(latest,seeds,held)
                or {r['batch_report']['slug'] for r in reports}!={e['slug'] for e in group}
                or any(e.get('archive_gap') or e.get('uploading') or e.get('source_check_retry_after') for e in group)
                or any(e['slug']==slug for e in state['dispatched'])
                or any(r['display_title'].endswith(' · '+e['slug']) for e in group for r in active)
                or any(transcript_duplicate(fp,old) for fp in prints for e in state['dispatched']
                       for old in (e.get('archive_gap') or {}).get('fingerprints',[]))):
            continue
        fresh = proposals(original['cues'], reports, source, url, state, stock)
        if not picks or not all(p in fresh for p in picks):
            continue
        layout = 'landscape' if needs['landscape'] else 'portrait'
        entry = {k:parent[k] for k in ('video_id','source_url','title','source','author',
                                      'speech_date_context','publish_time') if k in parent}
        entry.update(slug=slug,key=slug,asset_url=url,ts=int(time.time()),delay_hours=0,
            required_presentation_version=2,production_rules_version=fc.PRODUCTION_RULES_VERSION,
            editorial_profile=fc.experiment.TREATMENT,output_layout=layout,
            experiment_selection_revision=fc.experiment.SELECTION_REVISION,
            experiment_mother_sha256=sha,experiment_parent_slug=parent['slug'],
            recovery_origin_run_id=run_id,archive_gap=dict(version=1,
                transcript_sha256=fc.experiment.digest(original['cues']),picks=picks,fingerprints=prints))
        sent.append(send(state,entry))
        fc.experiment.consume_production_need(needs,layout)
    return sent


def recover(full_scan=False,max_jobs=None):
    current = snapshot()
    if not current:
        return []
    state,stock,_,_,room = current
    if max_jobs is not None:room=min(room,max_jobs)
    if room<=0:return []
    correction=next(correction_options(state),None)
    if correction:
        result=fc.run_with_lease('dispatch',lambda:submit_correction(correction))
        if isinstance(result,list) and result:
            return result
    runs = json.loads((ROOT.parent/'site/production_status.json').read_text())['runs']
    options = []
    for item in discover(state,stock,runs,now=time.time(),limit=96 if full_scan else 24):
        options.append(item)
        if len(options)>=room:
            break
    if not options:
        from spoken_dispatch import automatic
        return automatic(current,room)
    result = fc.run_with_lease('dispatch',lambda:submit(options))
    return result if isinstance(result,list) else []
