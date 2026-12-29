"""Measure usable inventory from actual deliverables, independently of jobs."""
import argparse
from collections import Counter
import hashlib
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

sys.path.insert(0, str(Path(__file__).parent/'fc'))
import index as fc
import dialogue_policy
import clip_index
import source_outcomes
import headline_policy
import live_motion
import title_rewrite
import stage_context
import caption_readability
import production_status
import upgrade_cover_delivery
import source_timeline

VERSION = 1
INVENTORY = Path(__file__).parent/'.automation/source_inventory.json'


def api(path):
    # Read-only requests may fail transiently while enumerating many pages.
    # Never turn a failed read into an empty result or a fresh stock timestamp.
    for attempt in range(3):
        try:
            raw = subprocess.check_output(['gh','api',f'repos/{fc.REPO}/{path}'],
                                          stderr=subprocess.PIPE, timeout=60)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            transient = isinstance(exc, subprocess.TimeoutExpired)
            if isinstance(exc, subprocess.CalledProcessError):
                error = exc.stderr or b''
                if isinstance(error, bytes):error = error.decode('utf-8', errors='replace')
                transient = bool(re.search(r'\bHTTP (?:408|429|500|502|503|504)\b', error))
            if not transient or attempt == 2:raise
            print(f'Inventory API temporary read failure; retry {attempt+1}/2', file=sys.stderr)
            time.sleep(2 ** (attempt+1))
            continue
        return json.loads(raw)


def validate_part(meta, directory):
    """A job exit code or metadata approval flag alone is insufficient."""
    name = meta.get('final')
    if not isinstance(name, str) or Path(name).name != name:
        return 'Invalid final filename'
    path = Path(directory)/name
    if not path.is_file():
        return 'Actual MP4 missing'
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    if sha != (meta.get('fingerprints') or {}).get('sha256'):
        return 'Actual MP4 fingerprint mismatch'
    if meta.get('render_mode') == 'live_video_card':
        # Revalidate old stock from actual encoded pixels. Only this measured,
        # SHA-bound proof may supplement legacy metadata at publication time.
        try:
            motion = live_motion.verify_window(path, live_motion.window_for_meta(meta))
        except ValueError as exc:
            return '真人动作验收失败：' + str(exc)
        meta.setdefault('final_live_identity', {})['motion'] = motion
    if meta.get('render_mode')=='stage_context':
        stage=meta.get('stage_context') or {}
        roi=(stage.get('final_presenter_motion') or {}).get('window')
        if not roi:return '舞台库存没有真人位置'
        motion=live_motion.verify_window(path,roi)
        if not motion['passed']:return '舞台库存真人区域动作不足'
    error = (fc.artifact_quality_error(meta) or fc.artifact_subtitle_error(meta, directory)
             or fc.artifact_cover_error(meta, directory))
    if error:
        return error
    error = fc.editorial.metadata_error(meta, fc.mp4_duration(path))
    if error:
        return error
    # Read the encoded dimensions, so a claimed landscape flag cannot fill 14:00.
    dimensions = json.loads(subprocess.check_output(['ffprobe','-v','error',
        '-select_streams','v:0','-show_entries','stream=width,height',
        '-of','json',str(path)], timeout=30))['streams'][0]
    declared = meta.get('resolution') or {}
    if any(dimensions[key] != declared.get(key) for key in ('width','height')):
        return 'Actual MP4 dimensions differ from metadata'
    probe = subprocess.run(['ffmpeg','-v','error','-xerror','-i',str(path),
        '-map','0:v:0','-map','0:a:0','-f','null','-'], capture_output=True, timeout=120)
    if probe.returncode:
        return 'Actual MP4 audio/video decode failed'
    return None


def audit_materials(items):
    result={}
    for item in items:
        src=item.get('source','unknown')
        counts=result.setdefault(src,Counter())
        counts['records']+=1
        extra=item.get('extra') or {}
        if isinstance(extra,str):
            try:extra=json.loads(extra)
            except ValueError:extra={}
        if extra.get('source_role')=='reference' or src=='competitor_reference':
            counts['reference_only']+=1
            continue
        url=item.get('url') or ''
        video=bool(item.get('video_url') or extra.get('video_url') or extra.get('mp4_url')
                   or extra.get('has_video') or 'bilibili.com/video/' in url or 'news.qq.com' in url)
        if not video:
            continue
        counts['video_candidates']+=1
        try:duration=float(extra.get('duration') or 0)
        except (TypeError,ValueError):duration=0
        counts['duration_unknown' if duration<=0 else 'too_short' if duration<fc.MIN_DUR
               else 'over_limit' if duration>5400 else 'duration_eligible']+=1
        if 600<=duration<=5400:counts['long_mother_candidates']+=1
    return result


def inventory_counts(records, state):
    # Use exactly the publisher's current receipts, topic cooldowns and duplicate
    # exclusions. Two layouts of the same speech are only one usable item.
    stock=fc.source_inventory(state,dict(quality_gate_version=fc.QUALITY_GATE_VERSION,
        editorial_policy_version=fc.editorial.VERSION,updated_at=time.time(),artifacts=records))
    return {k:stock[k] for k in ('verified_live','verified_audio_card','verified_landscape',
            'verified_portrait','verified_weekly_full','portrait_target',
            'landscape_target','daily_mix_usable','target_reserve','publishable_now')}


def cached_artifact(api, artifact_id):
    """404 is evidence of removal; transient/auth failures must not erase stock."""
    try:
        return api(f'actions/artifacts/{int(artifact_id)}')
    except (subprocess.CalledProcessError, urllib.error.HTTPError) as exc:
        if getattr(exc, 'code', None) == 404:
            return None
        try:
            response = json.loads(getattr(exc, 'output', None) or '{}')
        except (ValueError, TypeError):
            response = {}
        if str(response.get('status')) == '404' or response.get('message') == 'Not Found':
            return None
        raise


def find_deliveries(candidates, api, runs, previous=()):
    """Use the recent artifact index plus exact older runs, never a 300-file horizon."""
    found = {}
    # Artifact IDs are not a clock. The real 31ebc0 recovery created at 05:17
    # has a LOWER ID than its broken 05:05 producer bundle, and GitHub lists
    # the older/higher ID first. Explicit creation time decides canonicality.
    def generation(artifact):
        return (str(artifact.get('created_at') or ''),int(artifact.get('id') or 0))
    index_error=None
    try:
        for page in range(1, 4):
            rows = api(f'actions/artifacts?per_page=100&page={page}').get('artifacts', [])
            for artifact in rows:
                slug = artifact['name'].removeprefix('deliver-')
                if (artifact['name'].startswith('deliver-') and slug in candidates
                        and fc.inventory_record_current(artifact)):
                    if slug not in found or generation(artifact)>generation(found[slug]):
                        found[slug]=artifact
            if len(rows) < 100:
                break
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, urllib.error.URLError, TimeoutError) as exc:
        # A failed repository-wide index must not block narrower, independently
        # authenticated reads of our actual producer runs and known files.
        # Those reads still fail closed; the old timestamp is never refreshed
        # merely because a previous approval exists.
        index_error=exc
        error=getattr(exc,'stderr',b'') or b''
        if isinstance(error,bytes):error=error.decode('utf-8',errors='replace')
        status=re.search(r'\bHTTP (\d{3})\b',error)
        print('Repository artifact index unavailable; verifying exact producer runs and known artifact identities; '
              f'error_type={type(exc).__name__}; http_status={status.group(1) if status else getattr(exc,"code",None)}',file=sys.stderr)
    run_artifacts={}
    def artifacts_for(run_id):
        if run_id not in run_artifacts:
            endpoint=f'actions/runs/{int(run_id)}/artifacts'
            response=api(endpoint)
            rows=list(response.get('artifacts',[]))
            total=response.get('total_count',len(rows))
            # Large stock replay runs retain report and delivery artifacts.
            for page in range(2,21):
                if len(rows)>=total:break
                response=api(endpoint+f'?per_page=30&page={page}')
                batch=response.get('artifacts',[])
                if not batch:raise RuntimeError('Exact producer artifact listing is incomplete')
                rows.extend(batch)
            if len(rows)<total:raise RuntimeError('Exact producer artifact listing exceeds bounded pages')
            run_artifacts[run_id]=rows
        return run_artifacts[run_id]
    for slug in candidates.keys() - found.keys():
        run = runs.get(slug) or {}
        if run.get('status') != 'completed':
            continue
        # A partial batch can upload a valid delivery even if its final job failed.
        rows = artifacts_for(run['id'])
        matches = [a for a in rows if a['name'] == 'deliver-' + slug and fc.inventory_record_current(a)]
        if matches:
            found[slug] = max(matches, key=generation)
    # Cached acceptance is not proof that GitHub still holds the file. Resolve
    # exact IDs beyond the recent pages instead of keeping ghost stock for 80d.
    for record in previous:
        slug = record.get('slug')
        current=found.get(slug)
        if slug not in candidates or (current and current['id']==record['artifact_id']):
            continue
        if (current and record.get('created_at')
                and generation(current)>=generation({'created_at':record['created_at'],'id':record['artifact_id']})):
            continue
        if record.get('run_id'):
            artifact=next((a for a in artifacts_for(record['run_id'])
                           if int(a.get('id',0))==int(record['artifact_id'])),None)
        else:
            artifact = cached_artifact(api, record['artifact_id'])
        if (artifact and artifact.get('name') == 'deliver-' + slug
                and int(artifact.get('id', 0)) == int(record['artifact_id'])
                and fc.inventory_record_current(artifact)
                and (current is None or generation(artifact)>generation(current))):
            found[slug] = artifact
    if index_error is not None and not found:
        # Failed discovery is not a newly verified empty reserve.
        raise index_error
    return found


def ordered_transfers(found, old, budget, *, workers=3):
    """Prefetch a bounded number of immutable ZIPs. Validation stays serial."""
    from concurrent.futures import ThreadPoolExecutor
    from collections import deque
    from shutil import disk_usage
    from itertools import islice
    # Preserve admission order, even with interleaved cache hits. An unavailable
    # transfer still uses one attempt and can never become a media verdict.
    pending=deque()
    with tempfile.TemporaryDirectory() as scratch:
        if disk_usage(scratch).free < 6*1024**3:
            workers=1
        workers=max(1,min(3,workers))
        eligible=((s,a) for s,a in found.items() if a['id'] not in old)
        requests=iter(enumerate(islice(eligible,max(0,budget))))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            def fill():
                while len(pending)<workers:
                    item=next(requests,None)
                    if item is None:break
                    i,(slug,a)=item
                    archive=Path(scratch)/f'{i}.zip'
                    job=pool.submit(fc.download_reviewed_zip,a['id'],archive,attempts=2)
                    pending.append((slug,archive,job))
            fill()
            for slug,a in found.items():
                if a['id'] in old:
                    yield slug,a,None,None
                elif pending:
                    key,archive,job=pending.popleft()
                    if key!=slug:raise RuntimeError('Delivery transfer order mismatch')
                    try:
                        yield slug,a,archive,job
                    finally:
                        if job.done():archive.unlink(missing_ok=True)
                    fill()


def validation_signature():
    import portrait_library
    return hashlib.sha256(Path(portrait_library.__file__).read_bytes()+Path(__file__).read_bytes()+Path(source_outcomes.__file__).read_bytes()
        +Path(dialogue_policy.__file__).read_bytes()+Path(clip_index.__file__).read_bytes()+Path(fc.editorial.__file__).read_bytes()
        +Path(fc.experiment.__file__).read_bytes()+Path(fc.__file__).read_bytes()+Path(headline_policy.__file__).read_bytes()+Path(live_motion.__file__).read_bytes()+Path(title_rewrite.__file__).read_bytes()+Path(stage_context.__file__).read_bytes()+Path(caption_readability.__file__).read_bytes()+Path(upgrade_cover_delivery.__file__).read_bytes()
        +Path(source_timeline.__file__).read_bytes()+source_timeline.REGISTRY.read_bytes()
        +Path(fc.upload_recovery.__file__).read_bytes()+Path(__file__).with_name("bili_archive_status.py").read_bytes()
        +Path(__file__).with_name("fingerprint_match.py").read_bytes()+Path(__file__).with_name("publication_fingerprints.py").read_bytes()).hexdigest()


def merge_cover_replays(found, candidates, run_ids, fetch):
    """Find all finalized replay deliveries, even beyond the global recent index."""
    allowed={'.github/workflows/linyuan-stock-cover-replay.yml',
             '.github/workflows/linyuan-stock-cover-retry.yml',
             '.github/workflows/linyuan-stock-body-replay.yml'}
    for run_id in run_ids:
        endpoint=f'actions/runs/{run_id}'
        run=fetch(endpoint)
        if run.get('id')!=run_id or (run.get('path') or '').split('@',1)[0] not in allowed:
            raise ValueError('Invalid stock cover replay run')
        count=0
        for page in range(1,6):
            batch=fetch(f'{endpoint}/artifacts?per_page=100&page={page}')
            rows=batch['artifacts']
            count+=len(rows)
            for row in rows:
                name=row.get('name','')
                slug=name.removeprefix('deliver-')
                if (not name.startswith('deliver-') or slug not in candidates
                        or (row.get('workflow_run') or {}).get('id')!=run_id
                        or not fc.inventory_record_current(row)):
                    continue
                old=found.get(slug,{})
                if (row['created_at'],row['id'])>(old.get('created_at',''),old.get('id',0)):
                    found[slug]=row
            if count>=batch['total_count']:
                break
            if not rows:
                raise RuntimeError('Incomplete stock cover replay artifact listing')
        else:
            raise RuntimeError('Stock cover replay artifact listing exceeds its bounded pages')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--max-new',type=int,default=4)
    parser.add_argument('--cover-replay-run',type=int,action='append',default=[])
    args=parser.parse_args()
    from experiment_runtime import health as runtime_health
    if not runtime_health()['passed']:
        raise SystemExit('Story proof runtime preflight failed; no inventory refresh performed')
    state=fc.load_state()
    if not state.get('dispatched'):
        raise SystemExit('Production state unavailable; do not replace inventory with empty state')
    previous=json.loads(INVENTORY.read_text()) if INVENTORY.exists() else {}
    validation_sha=validation_signature()
    old={r['artifact_id']:r for r in previous.get('artifacts',[])} if (
        previous.get('version')==VERSION and previous.get('validation_sha256')==validation_sha
        and previous.get('quality_gate_version')==fc.QUALITY_GATE_VERSION) else {}
    rules_changed=previous.get('validation_sha256')!=validation_sha
    candidates={e['slug']:e for e in fc._latest_dispatches(state)
                if not e.get('failed') and e.get('production_rules_version')==fc.PRODUCTION_RULES_VERSION
                and e['slug'] not in fc.REVIEW_PAUSED_SLUGS and production_status.remaining(e,state)}
    # The artifact index survives beyond the most recent 30 production runs.
    # Metadata refresh can therefore no longer make older reserve clips vanish.
    status_path=production_status.STATUS_PATH
    snapshot=json.loads(status_path.read_text()) if status_path.exists() else {}
    runs=production_status.collect_runs(state,api,snapshot)
    from private_bundle import BASE, merge, items
    prev=[r for r in previous.get('artifacts',[]) if r['artifact_id']<BASE]
    found=find_deliveries(candidates,api,runs,prev)
    merge_cover_replays(found,candidates,args.cover_replay_run,api)
    if os.environ.get('GITHUB_REPOSITORY')==fc.REPO and os.environ.get('GITHUB_REF')=='refs/heads/main':
        try:
            merge(found,candidates,list(items()))
        except Exception:
            if len(prev)!=len(previous.get('artifacts',[])):raise
            print('Private delivery lookup unavailable, retained original inventory checks',file=sys.stderr)
    # A rule upgrade invalidates cached approvals, but must not publish a
    # partially rechecked stock count (four new batches used to hide older
    # reserves and trigger unnecessary refills). Finish the full recheck first.
    validation_budget=len(found) if rules_changed else args.max_new
    records=[];checked=0;validation_errors=[]
    for slug,a,archive,job in ordered_transfers(found,old,validation_budget):
        if a['id'] in old:
            records.append({**old[a['id']], 'expires_at':a.get('expires_at')});continue
        if checked>=validation_budget:continue
        checked+=1
        record=dict(slug=slug,artifact_id=a['id'],run_id=a['workflow_run']['id'],
                    expires_at=a.get('expires_at'),created_at=a.get('created_at'),
                    checked_at=int(time.time()),source_url=candidates[slug].get('source_url'),parts=[])
        try:
            with tempfile.TemporaryDirectory() as tmp:
                job.result()
                with zipfile.ZipFile(archive) as z:
                    # Extract only flat actual delivery files; no prefixed copy,
                    # traversal paths, symlinks or arbitrary executable content.
                    for info in z.infolist():
                        n=info.filename
                        if '/' in n or '\\' in n or n.startswith(slug+'.') or info.is_dir():continue
                        if (n=='meta.json' or n.endswith(('.mp4','.ass','.jpg'))
                                or n.startswith('subtitle_edit_proof') and n.endswith('.json')):
                            (Path(tmp)/n).write_bytes(z.read(info))
                data=json.loads((Path(tmp)/'meta.json').read_text())
                metas=data if isinstance(data,list) else [data]
                for i,m in enumerate(metas):
                    if i in fc.processed_part_indices(candidates[slug]):continue
                    error=validate_part(m,tmp)
                    column = {} if error else dialogue_policy.inspect(m, tmp)
                    record['parts'].append(dict(index=i,final=m.get('final'),title=m.get('title'),
                        **column,
                        duration_sec=m.get('duration_sec'),render_mode=m.get('render_mode'),
                        content_type=m.get('content_type'),resolution=m.get('resolution') or {},
                        source_sha256=m.get('source_sha256'),segments=m.get('segments'),
                        mother_source_resolution=m.get('mother_source_resolution'),
                        sha256=(m.get('fingerprints') or {}).get('sha256'),
                        fingerprints=m.get('fingerprints') or {},
                        editorial_profile=m.get('editorial_profile','baseline'),
                        requested_editorial_profile=m.get('requested_editorial_profile'),
                        experiment_selection_revision=m.get('experiment_selection_revision'),
                        experiment_proof=m.get('experiment_proof'),
                        long_story_family=m.get('long_story_family'),
                        cover_proof=m.get('cover_proof'),
                        cover_person_image_source=m.get('cover_person_image_source'),
                        cover_person_image_verified=m.get('cover_person_image_verified'),
                        subtitle_sha256=m.get('subtitle_text_sha256'),
                        layout_proof=m.get('layout_proof'),
                        final_live_identity=m.get('final_live_identity'),
                        interview_context=m.get('interview_context'),
                        motion=(m.get('final_live_identity') or {}).get('motion'),
                        cover_style=(m.get('cover_proof') or {}).get('style'),
                        cover_upgrade_eligible=upgrade_cover_delivery.upgrade_eligible(m),
                        cover_layout_version=(m.get('cover_proof') or {}).get('cover_layout_version'),
                        status='rejected' if error else 'verified',reason=error))
            records.append(record)
        except Exception as exc:
            # A network failure is retryable. Do not cache it as a media verdict.
            print('Inventory transfer/validation unavailable',slug,type(exc).__name__)
            if isinstance(exc,ModuleNotFoundError):
                validation_errors.append(dict(slug=slug,kind='runtime_dependency_missing',module=exc.name))
    # Only records whose exact artifact is still present can refresh inventory.
    payload=json.loads((Path(__file__).parent/'dashboard/data.json').read_text())
    items=payload if isinstance(payload,list) else payload.get('items',[])
    import reader_feedback
    result=dict(reader_feedback=reader_feedback.current(state, time.time()),
        version=VERSION,validation_sha256=validation_sha,quality_gate_version=fc.QUALITY_GATE_VERSION,
        editorial_policy_version=fc.editorial.VERSION,updated_at=int(time.time()),
        materials=audit_materials(items),inventory=inventory_counts(records,state),
        source_admission=fc.source_admission_audit(items,state),
        source_outcomes=source_outcomes.audit(state,records,fc._latest_dispatches(state),
            fc.processed_part_indices,fc.REVIEW_PAUSED_SLUGS),
        in_flight_placeholders=fc._pending_final_count(state),artifacts=records,
        validation_errors=validation_errors)
    INVENTORY.parent.mkdir(parents=True,exist_ok=True)
    INVENTORY.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    status_path.parent.mkdir(parents=True,exist_ok=True)
    status_path.write_text(json.dumps(production_status.build(state,result,runs),ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({k:result[k] for k in ['updated_at','inventory','materials','source_admission']},ensure_ascii=False))
    if validation_errors:
        raise SystemExit('Inventory runtime dependency failures: '+json.dumps(validation_errors))


if __name__=='__main__':main()
