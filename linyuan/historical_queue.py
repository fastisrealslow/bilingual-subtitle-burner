"""A fixed batch of replayed historical candidates. No publication operations."""
import json
from pathlib import Path
import time

PLAN = json.loads(Path(__file__).with_name('historical_queue.json').read_text())


def retry_batch():
    rows = []
    for parent in PLAN:
        if 'retry' not in parent:
            continue
        retry = parent['retry']
        if len(retry['ranges']) != 1 or retry['ranges'][0] not in parent['ranges']:
            raise ValueError('历史重试必须限定一个原区间')
        rows.append(dict(parent,child=retry['child'],ranges=retry['ranges']))
    return rows


def followup_batch():
    return [dict(r,child=r['followup']) for r in retry_batch() if r.get('followup')]


def portrait_batch():
    return [dict(r,child=r['portrait_retry']) for r in retry_batch() if r.get('portrait_retry')]


def trim_batch():
    rows=[]
    for parent in PLAN:
        if 'trim' not in parent:
            continue
        trim=parent['trim']
        (lo,hi),=trim['ranges']
        if not (120<=hi-lo<=330 and any(a==lo and hi<b for a,b in parent['ranges'])):
            raise ValueError('历史裁尾必须保留原开头并在原区间内结束')
        rows.append(dict(parent,child=trim['child'],ranges=trim['ranges']))
    return rows


def task(slug):
    for row in retry_batch()+followup_batch()+portrait_batch()+trim_batch():
        if row['child'] == slug:
            return row
        if slug and slug in (row.get('previous_followup'),row.get('prior_readback'),row.get('previous_context'),row.get('previous_clause'),row.get('previous_speech'),row.get('previous_trim'),row.get('previous_copy'),row.get('previous_view')):
            return dict(row,child=slug)
    return next((r for r in PLAN if slug and slug in (r['child'],r['previous_child'],r.get('preflight_child'))), None)


def exact(cues, row, digest, url, state, inventory, now):
    from historical_sections import discovery_state, fingerprint, fresh
    from source_selection import sentence_units
    from keynote_proposals import proposal_error
    if digest != row['source_sha256'] or url != row['url'] or not state.get('published'):
        raise ValueError('历史母片或发布证据不匹配')
    ledger = discovery_state(state,inventory,now)
    units = sentence_units(cues)
    starts = {u['start']:u['text'] for u in units}
    ends = {u['end'] for u in units}
    picks, failed = [], []
    for lo,hi in row['ranges']:
        left = [i for i in starts if abs(cues[i]['start']-lo)<.01]
        right = [i for i in ends if abs(cues[i]['end']-hi)<.01]
        reason = '原始整句时间边界不匹配'
        if len(left)==len(right)==1 and 120<=hi-lo<=330:
            a,b = left[0],right[0]
            pick=dict(start=a,end=b,score=7,selection_method='historical_argument_v1',
                      reason='历史未用原句重放，待独立审核')
            reason=proposal_error(cues,starts[a],a,b)
            if not reason and not fresh(cues,pick,digest,url,ledger,(),fingerprint):
                reason='与发布或库存重合，或历史证据不足'
            if not reason:
                picks.append(pick)
                continue
        failed.append(dict(start=lo,end=hi,reason=reason))
    return picks,failed


def eligible(row,state,inventory,items,seeds,active):
    from fc import index as F
    from source_admission_guard import restriction
    slug=row['slug']; child=row['child']; url=row['url']; sha=row['source_sha256']
    entries={e['slug']:e for e in F._latest_dispatches(state)}
    parent=entries.get(slug) or {}
    if child in entries or child in state.get('published',{}):
        return 'already_requested'
    for prior in filter(None,(row.get('previous_speech'),row.get('previous_copy'))):
        if prior in state.get('published',{}) or entries.get(prior,{}).get('uploading'):
            return 'restricted'
        if any(r.get('slug')==prior and any(p.get('status')=='verified' for p in r.get('parts',[]))
               for r in inventory.get('artifacts',[])):
            return 'busy'
    if slug in F.REVIEW_PAUSED_SLUGS or child in F.REVIEW_PAUSED_SLUGS or restriction(url,seeds):
        return 'restricted'
    if parent.get('failed') or parent.get('source_url')!=url or parent.get('uploading'):
        return 'parent_changed'
    if not any(url in (i.get('page_url'),i.get('url'),i.get('video_url'))
               and isinstance(i.get('extra'),dict) and F.experiment.long_candidate(i)
               and i.get('author','') not in F.COMPETITOR_AUTHORS
               and i['extra'].get('no_reprint')!=1 and i['extra'].get('direct_dispatch') is not False
               and i['extra'].get('source_role') not in ('catalog_only','reference') for i in items):
        return 'source_ineligible'
    receipts=(state.get('published',{}).get(slug) or {}).get('parts') or []
    if not receipts or any(p.get('source_sha256')!=sha or not p.get('source_segments')
            or p.get('status')!='published' or not p.get('bvid') for p in receipts):
        return 'missing_receipt'
    related={k for k,e in entries.items() if e.get('source_url')==url or e.get('experiment_mother_sha256')==sha}
    if len(active)>=F.MAX_ACTIVE_SOURCES or any(
            r['display_title'].split(' · ')[-1] in related|{child} for r in active):
        return 'busy'
    if not F.source_inventory(state,inventory).get('inventory_fresh'):
        return 'stale'
    return None


def request(row):
    from fc import index as F
    state=F.load_state()
    def read(path):
        return json.loads(F.gh('GET','/contents/'+path+'?ref=main',raw=True))
    inventory=read(F.SOURCE_INVENTORY_KEY)
    active=[]
    for status in ('queued','in_progress','waiting','pending'):
        active.extend(F.gh('GET',f'/actions/workflows/{F.WF_PRODUCE}/runs?status={status}&per_page=100')['workflow_runs'])
    data=read(F.DATA_JSON)
    issue=eligible(row,state,inventory,data if isinstance(data,list) else data['items'],
                   read('linyuan/bilibili_seeds.json')['seeds'],active)
    if issue:return dict(reason=issue)
    parent=next(e for e in F._latest_dispatches(state) if e['slug']==row['slug'])
    slug=row['child']
    child={k:parent[k] for k in ('source_url','source','author','title','video_id',
           'speech_date_context','publish_time') if k in parent}
    child.update(slug=slug,key=slug,ts=int(time.time()),delay_hours=0,asset_url=row['url'],
        editorial_profile='baseline',output_layout='auto',historical_parent=row['slug'],
        required_presentation_version=2,production_rules_version=F.PRODUCTION_RULES_VERSION,
        recovery_origin_run_id=row['run_id'])
    # Save intent before POST. A lost response cannot authorize another job.
    state['dispatched'].append(child)
    F.save_state(state)
    inputs=dict(source=row['url'],slug=slug,speaker='林园',occasion='历史长访谈独立观点复核',
        source_platform=F.platform_of(parent['source']),auto_publish='false',include_full='false',
        editorial_profile='baseline',output_layout='auto',recovery_run_id=str(row['run_id']))
    F.gh('POST',f'/actions/workflows/{F.WF_PRODUCE}/dispatches',dict(ref='main',inputs=inputs))
    return dict(dispatched=1,slug=slug)


def main():
    from fc import index as F
    pending=[r for r in followup_batch() if r.get('previous_view')]
    if not pending:return
    for attempt in range(24):
        row=pending.pop(0)
        result=F.run_with_lease('dispatch',lambda:request(row))
        print(row['child'],json.dumps(result,ensure_ascii=False),flush=True)
        if not result.get('dispatched') and result.get('reason')!='already_requested':
            if result.get('reason') not in (None,'busy','stale'):
                raise RuntimeError(result['reason'])
            pending.append(row)
        if not pending:return
        time.sleep(45)
    raise RuntimeError('queue waiting for capacity or fresh inventory')


if __name__=='__main__':main()
