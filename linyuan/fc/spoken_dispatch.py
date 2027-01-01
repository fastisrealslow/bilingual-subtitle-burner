"""Re-run failed archive receipts through normal live production, once per revision."""
import json
import os
from pathlib import Path
import re
import sys
import time

import index as fc
import story_gap_dispatch as archive
from spoken_recovery import REVISION

PLAN=Path(__file__).with_name('spoken_batch.json')


def digest_slug(sha):
    return 'ly-spoken-'+fc.experiment.digest([REVISION,sha])[:16]


def original(state, row, seeds, held):
    if not state.get('published'):
        raise ValueError('Missing live publication history')
    latest={e['slug']:e for e in fc._latest_dispatches(state)}
    parent=latest.get(row['slug'])
    if not parent or not parent.get('failed') or parent.get('failure_stage') not in ('editorial-or-render','quality-service'):
        raise ValueError('Expected a terminal production failure')
    url=parent['source_url']
    sha=row['source_sha256']
    # The legacy ledger uses source_quality_rejected even for a failed
    # *render*. Require the final zero-delivery receipt and its positive
    # original media check before testing eligibility for a new child.
    report=parent.get('production_failure_summary') or {}
    ctx=report.get('source_context') or {}
    if (report.get('slug')!=parent['slug'] or report.get('run_id')!=row['latest_run']
            or type(report.get('accepted')) is not int or report['accepted']!=0
            or not report.get('artifact_id') or ctx.get('passed') is not True
            or ctx.get('source_url')!=url or parent.get('source_version_unresolved')):
        raise ValueError('No definitive zero-delivery production receipt')
    if (not re.fullmatch('[0-9a-f]{64}',sha) or ctx.get('source_sha256')!=sha
            or parent.get('production_dispatch_run_id')!=row['latest_run']
            or parent['slug'] in state['published'] or parent.get('publication_quarantined')
            or parent.get('diagnostic_only') or parent.get('experiment_parent_slug')
            or not archive.allowed(dict(parent,failed=False,source_quality_rejected=False),seeds,held)):
        raise ValueError('Source, run or admission evidence mismatch')
    return parent


def wide_retry(related,sha,needs,read=archive.download):
    """One same-source recovery may use an open native landscape slot.

    Require the previous job's actual failed cut proofs. Never change the
    layout of a pending task or mark the old failure as an accepted video.
    """
    if not needs.get('landscape'):
        return False
    previous=[e for e in related if e.get('spoken_discovery_only')
              and e.get('experiment_mother_sha256')==sha]
    if not previous or any(e.get('output_layout')=='landscape' for e in previous):
        return False
    last=max(previous,key=lambda e:e.get('ts',0))
    run=last.get('production_dispatch_run_id')
    summary=last.get('production_failure_summary') or {}
    if (last.get('output_layout')!='portrait' or not last.get('failed') or not run
            or last.get('source_check_retry_after') or last.get('publication_quarantined')
            or summary.get('run_id')!=run or summary.get('accepted')!=0):
        return False
    report=read(last,run)
    batch=report['batch_report']
    source=batch['source_context']
    rejected=batch.get('rejected',[])
    size=source.get('resolution') or {}
    selected=report['story_selection'].get('selected') or []
    return bool(source.get('source_sha256')==sha and source.get('passed') is True
        and size.get('width',0)>size.get('height',0)>=720
        and not batch.get('retryable') and batch.get('accepted')==0 and not batch.get('accepted_finals')
        and selected and len(rejected)==len(selected)
        and all(r.get('category')=='framing' for r in rejected)
        and all(p.get('selection_method')=='continuous_experience_v1' and p.get('story_selection')
                for p in selected))


def camera_retry(related,sha,run,read=archive.download):
    """Only repeat a zero-output framing failure, never a live delivery."""
    from spoken_recovery import camera_scope
    previous=[e for e in related if e.get('spoken_discovery_only')
              and e.get('experiment_mother_sha256')==sha]
    if not previous or type(run)!=int or run<=0:return
    last=max(previous,key=lambda e:e.get('ts',0))
    summary=last.get('production_failure_summary') or {}
    if (last.get('production_dispatch_run_id')!=run or last.get('output_layout')!='landscape'
            or not last.get('failed') or last.get('source_check_retry_after')
            or last.get('publication_quarantined') or summary.get('run_id')!=run
            or summary.get('accepted')!=0):return
    report=read(last,run)
    batch=report['batch_report']
    ctx=batch['source_context']
    selected=report['story_selection'].get('selected') or []
    rejected=batch.get('rejected',[])
    if (not selected or ctx.get('source_sha256')!=sha or ctx.get('passed') is not True
            or batch.get('retryable') or batch.get('accepted')!=0 or batch.get('accepted_finals')
            or len(rejected)!=len(selected)
            or any(r.get('category')!='framing' or r.get('retryable') or r.get('part')!=i
                   for i,r in enumerate(rejected,1))):return
    return dict(previous_run=run,source_sha256=sha,shots=camera_scope(report['cues'],selected))


def evidence(plan):
    if type(plan)!=list or not 1<=len(plan)<=fc.MAX_ACTIVE_SOURCES:
        raise ValueError('Expected one bounded batch')
    seeds,held=archive.catalog()
    state=fc.load_state()
    validated=[]
    for row in plan:
        if any(type(row[k])!=int or row[k]<=0 for k in ('original_run','latest_run')):
            raise ValueError('Invalid run identifier')
        parent=original(state,row,seeds,held)
        run_id=row['original_run']
        run=fc.gh('GET',f'/actions/runs/{run_id}')
        if (run['head_branch']!='main' or run['conclusion']!='failure' or run['status']!='completed'
                or run['display_title']!='中文源出片 · '+parent['slug']
                or run['path'].split('@')[0]!='.github/workflows/'+fc.WF_PRODUCE):
            raise ValueError('Not a failed main producer')
        report=archive.download(parent,run_id)['batch_report']
        n=sum(r.get('category')=='asr_transcript' for r in report['rejected'])
        if (report['source_context']['source_sha256']!=row['source_sha256']
                or report['accepted']!=0 or report.get('accepted_finals')
                or report['experiment_production']['requested']!=fc.experiment.TREATMENT
                or n!=row['objections'] or not n and not row.get('control')):
            raise ValueError('Archive receipt mismatch')
        print('verified',parent['slug'],n,digest_slug(row['source_sha256']),flush=True)
        validated.append(row)
    return validated


def admit(rows, check=False, *, automatic_sent=None):
    seeds,held=archive.catalog()
    state=fc.load_state()
    if not fc.publisher_code_is_current():
        raise RuntimeError('Dispatch code has changed')
    inventory=json.loads(fc.gh('GET','/contents/'+fc.SOURCE_INVENTORY_KEY+'?ref=main',raw=True))
    ready=fc.source_inventory(state,inventory)
    if (not ready.get('inventory_fresh') or not ready.get('week_reserve')
            or not fc.experiment.production_preparing() or sum(ready['ordinary_ready'].values())<fc.MAX_PUBLISH_PER_DAY):
        raise RuntimeError('Need fresh inventory and ordinary reserve')
    active=[run for status in ('queued','in_progress') for run in
        fc.gh('GET',f'/actions/workflows/{fc.WF_PRODUCE}/runs?status={status}&per_page=100')['workflow_runs']]
    names={r['display_title'].split(' · ')[-1] for r in active}
    needs=fc.treatment_replenishment_deficits(ready,state,active,time.time())
    room=min(fc.MAX_ACTIVE_SOURCES-len(active),sum(needs.values()))
    known={e['slug'] for e in state['dispatched']}
    left=[]
    for row in rows:
        sha=row['source_sha256']
        slug=digest_slug(sha)
        if slug in known:
            print('registered',slug)
            continue
        parent=original(state,row,seeds,held)
        url=parent['source_url']
        group=archive.related(state,url,sha)
        if (slug in names or any(e['slug'] in names or e.get('uploading') or e.get('source_check_retry_after')
                or e.get('publication_quarantined') for e in group)):
            print('excluded',slug,'active or held sibling')
            continue
        if automatic_sent is not None and (len(group)!=1 or parent.get('uploading') or
                parent.get('source_check_retry_after') or any(e.get('source_url')==url or
                e.get('source_sha256')==sha for e in state['published'].values())):
            continue
        camera=None
        if 'caption_run' in row:
            from short_reply_retry import remaining
            if (row.get('discovery_only') is True and not row.get('wide_recovery')
                    and not row.get('framing_run') and needs.get('landscape')
                    and all(e['slug'] not in state['published'] for e in group)):
                camera=remaining(group,inventory['artifacts'],sha,row['caption_run'])
            if not camera:
                print('excluded',slug,'no disjoint source-backed subtitle repair')
                continue
        elif (any(not e.get('failed') for e in group) or any(a['slug'] in {e['slug'] for e in group} or
                   any(p.get('source_sha256')==sha for p in a['parts']) for a in inventory['artifacts'])):
            print('excluded',slug,'another receipt for this source')
            continue
        if room<=0:
            left.append(row)
            continue
        layout=parent.get('output_layout')
        if camera:
            layout='landscape'
        elif 'framing_run' in row:
            if (row.get('discovery_only') is True and not row.get('wide_recovery')
                    and needs.get('landscape')):
                camera=camera_retry(group,sha,row['framing_run'])
            if not camera:
                print('excluded',slug,'no matching framing failure or landscape demand')
                continue
            layout='landscape'
        elif row.get('wide_recovery'):
            if not row.get('discovery_only') or not wide_retry(group,sha,needs):
                print('excluded',slug,'no verified need for a landscape recovery')
                continue
            layout='landscape'
        if not needs.get(layout):
            layout='landscape' if needs['landscape'] else 'portrait'
        entry={k:parent[k] for k in ('video_id','source_url','title','source','author','speech_date_context','publish_time')
               if k in parent}
        entry.update(slug=slug,key=slug,asset_url=url,ts=int(time.time()),delay_hours=0,
            required_presentation_version=2,production_rules_version=fc.PRODUCTION_RULES_VERSION,
            editorial_profile=fc.experiment.TREATMENT,output_layout=layout,
            experiment_selection_revision=fc.experiment.SELECTION_REVISION,
            experiment_mother_sha256=sha,experiment_parent_slug=parent['slug'],
            recovery_origin_run_id=row['original_run'],spoken_recovery_revision=REVISION,
            spoken_discovery_only=row.get('discovery_only') is True)
        if camera:
            entry['camera_replay']=camera
        if not check:
            archive.send(state,entry)
            if automatic_sent is not None:
                automatic_sent.append(slug)
        print('candidate' if check else 'sent',slug,entry.get('production_dispatch_run_id'),layout,flush=True)
        known.add(slug)
        fc.experiment.consume_production_need(needs,layout)
        room-=1
    return left


def automatic_candidates(state, inventory, now, *, fetch=archive.download):
    """Re-open only a verified zero-delivery long source with a different whole episode."""
    from produce_cn import story_selection_inputs
    from spoken_recovery import continuous_candidates
    from story_event_proposals import additional
    import publication_fingerprints as fp
    seeds,held=archive.catalog()
    rows=list(fc._latest_dispatches(state))
    known={e['slug'] for e in rows}
    used=[p for r in inventory['artifacts'] for p in r.get('parts',[]) if p.get('status')=='verified']
    scans=0
    for e in sorted(rows,key=lambda x:-x.get('ts',0)):
        if (e.get('editorial_profile')!=fc.experiment.TREATMENT or e.get('weekly_full_week')
                or e.get('failure_stage') not in ('editorial-or-render','quality-service')
                or not e.get('failed') or e.get('experiment_parent_slug') or not 1800<now-e.get('ts',0)<28*archive.DAY
                or e.get('source_check_retry_after') or e.get('uploading')):
            continue
        failure=e.get('production_failure_summary') or {}
        ctx=failure.get('source_context') or {}
        sha=ctx.get('source_sha256')
        run=failure.get('run_id')
        if (not sha or type(run)!=int or run<=0 or digest_slug(sha) in known
                or ctx.get('passed') is not True or failure.get('accepted')!=0
                or any(p.get('source_sha256')==sha for p in used)
                or any(p.get('source_url')==e.get('source_url') or p.get('source_sha256')==sha
                       for p in state['published'].values())):
            continue
        row=dict(slug=e['slug'],latest_run=run,original_run=run,source_sha256=sha,discovery_only=True)
        try:
            parent=original(state,row,seeds,held)
        except ValueError:
            continue
        try:
            if len(archive.related(state,parent['source_url'],sha))!=1:
                continue
            if scans>=12:
                break
            scans+=1
            report=fetch(parent,run)
            batch=report['batch_report']
            cues=report['cues']
            selection=report['story_selection']
            n=sum(r.get('category')=='asr_transcript' for r in batch['rejected'])
            if (not n or batch.get('retryable') or batch.get('accepted')!=0 or batch.get('accepted_finals')
                    or batch['source_context']['source_sha256']!=sha
                    or batch['experiment_production']['requested']!=fc.experiment.TREATMENT
                    or selection.get('transcript_sha256')!=fc.experiment.digest(cues)):
                continue
            old={(p['start'],p['end']) for p in selection['candidates']}
            picks=[p for p,_ in continuous_candidates(cues,additional(cues,[]))
                   if (p['start'],p['end']) not in old]
            if not picks:
                continue
            eligible,_=story_selection_inputs(cues,picks,batch['source_context'],parent['source_url'],state)
            prints = [archive.fingerprint(cues,p) for p in eligible]
            if not any(not any(fp.transcript_duplicate(proof,q.get('fingerprints')) for q in used)
                       for proof in prints):
                continue
            yield dict(row,objections=n)
        except Exception as exc:
            print('原声候选证据不足',e['slug'],type(exc).__name__)


def automatic(snapshot, room):
    """Only normal dispatch on trusted main can invoke this bounded fallback."""
    if (os.environ.get('GITHUB_REPOSITORY')!=fc.REPO or os.environ.get('GITHUB_REF')!='refs/heads/main'
            or os.environ.get('GITHUB_EVENT_NAME') not in ('push','workflow_run','workflow_dispatch','schedule')
            or os.environ.get('METERED_BACKGROUND')!='false' or room<=0):
        return []
    state,inv=snapshot[:2]
    plan=[]
    for row in automatic_candidates(state,inv,time.time()):
        try:
            plan.extend(evidence([row]))
        except Exception as exc:
            print('原声旧任务无法复核',row['slug'],type(exc).__name__)
        if len(plan)>=min(2,room):
            break
    if not plan:
        return []
    def submit():
        fresh=archive.snapshot()
        if not fresh:
            return []
        sent=[]
        admit(plan[:min(room,fresh[-1])],automatic_sent=sent)
        return sent
    result=fc.run_with_lease('dispatch',submit)
    return result if isinstance(result,list) else []


def main(check=True):
    plan=evidence(json.loads(PLAN.read_text())['sources'])
    if check:
        print('held',len(admit(plan,True)))
        return
    if (os.environ['GITHUB_REPOSITORY']!=fc.REPO or os.environ['GITHUB_REF']!='refs/heads/main'
            or os.environ['GITHUB_EVENT_NAME']!='push'):
        raise RuntimeError('Requires trusted main batch')
    for _ in range(8):
        result=fc.run_with_lease('dispatch',lambda:admit(plan))
        if isinstance(result,list):
            plan=result
        if not plan:
            return
        print('Waiting outside lease for production capacity',len(plan),flush=True)
        time.sleep(90)
    raise RuntimeError('Some requests still waiting for normal capacity')


if __name__=='__main__':
    main(sys.argv[1:]!=['--send'])
