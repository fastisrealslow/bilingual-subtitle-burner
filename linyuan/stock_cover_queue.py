"""Rotate only pending legacy covers. Never relax the publisher's proof checks."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'fc'))
import index as fc
from source_admission_guard import check


def needs_replay(part, now):
    # A previously accepted reference stays schedulable during the retry.
    # Don't reprocess real photos, new deliveries, or a second rejection.
    proof = part.get('cover_proof') or {}
    replay = proof.get('stock_cover_replay') or {}
    return (not fc.automatic_cover_policy_current(part,now)
            or (replay.get('policy') == 2026121201
                and replay.get('outcome') == 'retained_verified_fallback'
                and proof.get('style') in ('light','dark')
                and not proof.get('automatic_cover_policy')))


def eligible(state, stock, seeds, now):
    if (stock.get('quality_gate_version') != fc.QUALITY_GATE_VERSION
            or stock.get('editorial_policy_version') != fc.editorial.VERSION
            or not 0 <= now - stock.get('updated_at',0) < 3*3600):
        return []
    # Share the exact production receipt, source interval and fingerprint
    # deduplication pass. Stale copies must not displace a newer delivery.
    ready = set()
    if not fc.source_inventory(state,stock,ready_parts=ready)['inventory_fresh']:
        return []
    latest = {e['slug']:e for e in fc._latest_dispatches(state)}
    jobs = []
    for record in stock.get('artifacts',[]):
        slug = record.get('slug')
        entry = latest.get(slug)
        if (not entry or entry.get('failed') or entry.get('uploading')
                or entry.get('publication_quarantined') or slug in fc.REVIEW_PAUSED_SLUGS
                or not re.fullmatch(r'ly-[a-zA-Z0-9-]+',slug)
                or not fc.inventory_record_current(record,now)
                or not fc._has_unpublished_part(entry,state)
                or any(type(record.get(k)) is not int or record[k]<=0 for k in ('run_id','artifact_id'))):
            continue
        url = entry.get('source_url','')
        if (url != record.get('source_url') or not re.fullmatch(
                r'https://(?:www\.bilibili\.com/video/BV[a-zA-Z0-9]{10}/?(?:\?p=\d+)?|m\.weibo\.cn/detail/\d+)',url)):
            continue
        targets = []
        for part in record.get('parts',[]):
            if ((record['artifact_id'],part.get('index'),part.get('sha256')) not in ready
                    or not needs_replay(part,now)
                    or not part.get('segments')
                    or not all(re.fullmatch('[0-9a-f]{64}',part.get(k) or '')
                               for k in ('source_sha256','sha256'))
                    or part['sha256'] != (part.get('fingerprints') or {}).get('sha256')
                    ):
                continue
            targets.append({k:part[k] for k in ('index','sha256','segments','source_sha256')})
        if (targets and len({p['source_sha256'] for p in targets})==1
                and not check(url,slug,seeds,state)):
            jobs.append(dict(slug=slug,run_id=record['run_id'],artifact_id=record['artifact_id'],
                             source_url=url,parts=targets))
    return sorted(jobs,key=lambda job:job['artifact_id'])


def recent_identity_repairs(jobs, stock, now):
    """Keep the regular rotation. A rollout can also recheck fresh blocked covers."""
    from datetime import datetime
    active={job['artifact_id']:job for job in jobs}
    selected=[]
    for record in stock['artifacts']:
        job=active.get(record.get('artifact_id'))
        if not job:continue
        try:
            created=datetime.fromisoformat(record['created_at'].replace('Z','+00:00')).timestamp()
        except (AttributeError,ValueError,KeyError,TypeError):
            continue
        if not 0<=now-created<86400:continue
        for part in record['parts']:
            proof=part.get('cover_proof') or {}
            face=proof.get('source_identity') or {}
            score=face.get('cosine_score')
            if (part.get('sha256') in {p['sha256'] for p in job['parts']}
                    and proof.get('style')=='scene' and proof.get('automatic_cover_policy')
                    and proof.get('source_kind')=='verified_source_frame'
                    and isinstance(score,(int,float)) and 0<score<.45):
                selected.append({k:job[k] for k in ('slug','run_id','artifact_id')})
                break
    return sorted(selected,key=lambda j:j['artifact_id'],reverse=True)[:2]


def rotate(jobs, now):
    # Twice daily, split a stable queue into pairs. Space out retries even
    # when just one failed legacy source is left. No permanent first page.
    cycle = max(14,(len(jobs)+1)//2)
    position = ((int(now)+8*3600)//43200 % cycle)*2
    return [{k:r[k] for k in ('slug','run_id','artifact_id')} for r in jobs[position:position+2]]


def matches(request, source):
    expected = {p.get('source_sha256') for p in request['parts']}
    if len(expected)!=1 or not source.is_file() or source.is_symlink():
        return False
    with source.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest() in expected


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--request',type=Path)
    parser.add_argument('--confirm',type=Path)
    parser.add_argument('--match-source',nargs=2,type=Path)
    args=parser.parse_args()
    if args.match_source:
        manifest, source=args.match_source
        raise SystemExit(0 if matches(json.loads(manifest.read_text()),source) else 1)
    now=time.time()
    load=lambda name:json.loads((ROOT/name).read_text())
    state=load('.automation/fc_state.json')
    if args.confirm:
        import subprocess
        from publication_history import fetch
        state=fetch(os.environ['GITHUB_REPOSITORY'])
        stock=json.loads(subprocess.check_output(['gh','api','-H','Accept: application/vnd.github.raw+json',
            'repos/'+os.environ['GITHUB_REPOSITORY']+'/contents/linyuan/.automation/source_inventory.json?ref=main'],
            timeout=60))
    else:
        stock=load('.automation/source_inventory.json')
    jobs=eligible(state,stock,load('bilibili_seeds.json')['seeds'],now)
    if args.confirm:
        if json.loads(args.confirm.read_text()) not in jobs:
            raise SystemExit('Inventory or publication history changed, discarding replay')
        return
    if args.request:
        row=next((r for r in jobs if r['slug']==os.environ['SLUG']
                  and r['run_id']==int(os.environ['ORIGIN_RUN'])
                  and r['artifact_id']==int(os.environ['ORIGIN_ARTIFACT'])),None)
        if not row:
            raise SystemExit('No longer eligible, original batch left untouched')
        args.request.write_text(json.dumps(row))
        print(row['source_url'])
    else:
        repairs=recent_identity_repairs(jobs,stock,now) if os.environ.get('GITHUB_EVENT_NAME')=='push' else []
        selected=repairs or rotate(jobs,now)
        print('Pending parts:',sum(len(r['parts']) for r in jobs),'batches:',len(jobs),'this run:',len(selected))
        with open(os.environ['GITHUB_OUTPUT'],'a') as f:
            print('matrix='+json.dumps(dict(include=selected)),file=f)
            print('count='+str(len(selected)),file=f)


if __name__=='__main__':
    main()
