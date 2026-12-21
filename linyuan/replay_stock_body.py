"""Rebuild pending portrait cards from the last clean, verified picture and ASS."""
import copy
import json
import os
from pathlib import Path
from datetime import datetime, timezone
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

from artifact_range import delivery_files
from compact_delivery import compact
import live_motion
import portrait_replay
import presentation
import produce_cn as producer
from publication_history import fetch
from source_admission_guard import check
from source_supply import api, fc, validate_part

ROOT = Path(__file__).resolve().parent
LARGE = presentation.PORTRAIT_LARGE_LIVE_REGION
POLICY = 2026121902


def pending(part):
    size = part.get('resolution') or {}
    if size.get('height', 0) <= size.get('width', 0) or part.get('render_mode') != 'live_video_card':
        return False
    # The inventory measures motion above the first caption row, not the
    # whole rendered window. A small window with captions inside still needs work.
    expected = live_motion.window_for_meta({'layout_proof': presentation.portrait_review_layout('contrast', LARGE)})
    return ((part.get('motion') or {}).get('window') != expected
            or ('layout_proof' in part and not fc.portrait_release_ready(part)))


def queue(state, stock, seeds):
    ready = set()
    if stock.get('updated_at', 0) > time.time() or not fc.source_inventory(
            state, stock, ready_parts=ready)['inventory_fresh']:
        raise ValueError('库存过期，等待重新核验')
    entries = {e['slug']:e for e in fc._latest_dispatches(state)}
    jobs = []
    for batch in stock['artifacts']:
        slug = batch['slug']
        entry = entries.get(slug)
        if (not entry or entry.get('publication_quarantined')
                or not re.fullmatch('ly-[a-zA-Z0-9-]+', slug)
                or entry.get('source_url') != batch.get('source_url')
                or any(type(batch.get(k)) is not int or batch[k] <= 0 for k in ('run_id','artifact_id'))):
            continue
        parts = [{k:p[k] for k in ('index','sha256','source_sha256','segments','subtitle_sha256')}
                 for p in batch['parts'] if (batch['artifact_id'],p['index'],p.get('sha256')) in ready and pending(p)]
        if parts and not check(entry['source_url'], slug, seeds, state):
            jobs.append(dict(slug=slug, run_id=batch['run_id'], artifact_id=batch['artifact_id'],
                             source_url=batch['source_url'], parts=parts))
    return jobs


def read_jobs(live=False):
    if live:
        state = fetch(fc.REPO)
        stock = json.loads(subprocess.check_output(['gh','api','-H','Accept: application/vnd.github.raw+json',
            'repos/'+fc.REPO+'/contents/linyuan/.automation/source_inventory.json?ref=main'], timeout=90))
    else:
        state = json.loads((ROOT/'.automation/fc_state.json').read_bytes())
        stock = json.loads((ROOT/'.automation/source_inventory.json').read_bytes())
    return queue(state, stock, json.loads((ROOT/'bilibili_seeds.json').read_bytes())['seeds'])


def is_latest(job):
    data = api('actions/artifacts?name=deliver-'+job['slug']+'&per_page=100')
    hits = [a for a in data['artifacts'] if a['name'] == 'deliver-'+job['slug'] and not a['expired']]
    from private_bundle import BASE, items
    if job['artifact_id']>=BASE or os.getenv('PRIVATE_BUNDLE_READ')=='1':
        hits.extend(a for a in items() if a['name']=='deliver-'+job['slug'])
    return bool(hits and max(hits, key=lambda a:(a['created_at'],a['id']))['id'] == job['artifact_id'])


def check_latest(job):
    if not is_latest(job):
        raise ValueError('原交付已变更，等待库存重新核验')


def download(slug, run_id, artifact_id, dest):
    if not all(type(i) is int and i > 0 for i in (artifact_id,run_id)):
        raise ValueError('缺少原始交付编号')
    from private_bundle import BASE, describe
    info = describe(artifact_id) if artifact_id>=BASE else api(f'actions/artifacts/{artifact_id}')
    if (info['name'] != 'deliver-'+slug or info['workflow_run']['id'] != run_id
            or info['id'] != artifact_id or info['expired']):
        raise ValueError('原始交付不可用或不属于该批次')
    dest.mkdir()
    archive = dest/'input.zip'
    fc.download_reviewed_zip(artifact_id, archive)
    with zipfile.ZipFile(archive) as z:
        if len(set(z.namelist())) != len(z.namelist()) or z.getinfo('meta.json').file_size > 4*1024**2:
            raise ValueError('交付目录异常')
        raw = z.read('meta.json')
        payload = json.loads(raw)
        rows = payload if isinstance(payload,list) else [payload]
        if not 1 <= len(rows) <= 40 or any(r['slug']!=slug for r in rows):
            raise ValueError('交付批次不符')
        names = {name for row in rows for name in delivery_files(row)}
        if sum(z.getinfo(n).file_size for n in names) > 2*1024**3 or 'input.zip' in names:
            raise ValueError('交付文件异常')
        for n in names:
            with z.open(n) as source, (dest/n).open('xb') as target:
                shutil.copyfileobj(source, target)
        (dest/'meta.json').write_bytes(raw)
    archive.unlink()


def digest(row):
    return row['fingerprints']['sha256']


def validate_input(row, folder):
    for name in delivery_files(row):
        if (folder/name).is_symlink() or not (folder/name).is_file():
            raise ValueError('缺少原始文件')
    if (row.get('layout_review_only') or row.get('speaker') != '林园'
            or producer._file_sha256(folder/row['final']) != digest(row)
            or producer._file_sha256(folder/row['cover']) != row['cover_proof']['sha256']):
        raise ValueError('原片或封面与验收记录不符')
    issue = validate_part(copy.deepcopy(row), folder)
    if issue:
        raise ValueError(issue)


def clean_input(current, directory, scratch):
    """Never crop an image containing previously burnt-in subtitles."""
    if current['layout_proof'].get('subtitle_position') != 'in_picture':
        return current, directory
    replay = current.get('stock_body_replay') or {}
    proof = current.get('portrait_reframe') or {}
    old = replay.get('original_video_sha256')
    if (not old or replay.get('output_video_sha256') != digest(current) or proof.get('input_sha256') != old
            or replay.get('source_sha256') != current['source_sha256']
            or not proof.get('audio_stream_verified_unchanged') or not proof.get('subtitle_text_and_timing_preserved')):
        raise ValueError('无法定位入画前已验收的原交付')
    base = scratch/'clean'
    download(current['slug'], replay['original_run_id'], replay['original_artifact_id'], base)
    payload = json.loads((base/'meta.json').read_bytes())
    matches = [r for r in (payload if isinstance(payload,list) else [payload]) if digest(r)==old]
    if len(matches)!=1 or any(matches[0].get(k)!=current.get(k) for k in (
            'slug','final','source_sha256','segments','title','cover_title','speaker','subtitle_text_sha256','source_platform')):
        raise ValueError('原交付与当前选段或文案不匹配')
    row = matches[0]
    validate_input(row,base)
    return row,base


def recover_mother(request, directory, expected):
    """Fetch an allowed production source only once per batch. Never accept a new cut."""
    import mother_media_cache
    import ci_fetch_generic

    url = request['source_url']
    bili = re.fullmatch(r'https://www[.]bilibili[.]com/video/BV[a-zA-Z0-9]{10}/?(?:[?]p=\d+)?',url)
    if not bili and not re.fullmatch(r'https://m[.]weibo[.]cn/detail/\d+',url):
        raise ValueError('原片地址无法复核')
    dest = directory/'_mother'
    video = dest/'video.mp4'
    if not dest.exists():
        dest.mkdir()
        failure = dest/'failure.json'
        try:
            if not mother_media_cache.restore(url,dest,fc.REPO):
                if bili:
                    subprocess.run([sys.executable,str(ROOT/'ci_fetch_bilibili.py'),'--url',url,
                        '--out',str(video),'--budget-seconds','420','--failure-report',str(failure)],
                        check=True, timeout=480, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                else:
                    downloaded = ci_fetch_generic.fetch(url,dest,failure,budget_sec=420)
                    if downloaded != video:
                        downloaded.replace(video)
        except (OSError,RuntimeError,ValueError,subprocess.SubprocessError):
            raise ValueError('原片不可用，保留原交付') from None
    if not video.is_file() or video.is_symlink() or producer._file_sha256(video)!=expected:
        raise ValueError('原片缺失或指纹与交付不一致')
    return video


def upgrade(row, directory, request, scratch):
    validate_input(row, directory)
    base, folder = clean_input(row, directory, scratch)
    media = scratch/'media'
    media.mkdir()
    for name in delivery_files(base):
        shutil.copyfile(folder/name, media/name)
    try:
        revised = portrait_replay.reframe(copy.deepcopy(base), media, scratch/'work', stock_release=True)
    except portrait_replay.ArchiveFramingError as archived:
        try:
            source = recover_mother(request, directory, base['source_sha256'])
            revised = portrait_replay.reframe(copy.deepcopy(base), media, scratch/'retrack',
                                              stock_release=True, mother=source)
        except (OSError,RuntimeError,ValueError,subprocess.SubprocessError) as issue:
            raise ValueError(f'{archived}；母片复检：{issue}') from issue
    proof = revised['portrait_reframe']
    if (revised['layout_proof'].get('live_region')!=LARGE or not proof['enlargement']
            or revised['layout_proof'].get('subtitle_position')!='in_picture'
            or proof['input_sha256']!=digest(base) or digest(revised)==digest(row)
            or not all(proof[k] for k in ('subtitle_text_and_timing_preserved','audio_stream_verified_unchanged',
                                         'original_asr_edit_proof_replayed'))):
        raise ValueError('未得到完整的大画窗验收凭证')
    # The cover may have been independently upgraded since the clean render.
    for k in set(row) | set(revised):
        if k=='cover' or k.startswith('cover_'):
            if k in row:
                revised[k] = copy.deepcopy(row[k])
            else:
                revised.pop(k,None)
    cover = revised['cover_proof']
    binding = cover.get('stock_cover_replay')
    if binding:
        if binding.get('video_sha256') != digest(row) or binding.get('source_sha256') != row['source_sha256']:
            raise ValueError('封面验收与当前视频不匹配')
        binding.update(previous_video_sha256=digest(row), video_sha256=digest(revised))
    for name in set(delivery_files(row)) - {row['final'],*row['subtitle_files'],*row.get('subtitle_edit_proofs',[])}:
        shutil.copyfile(directory/name, media/name)
    revised['stock_body_replay'] = dict(policy=POLICY, original_artifact_id=request['artifact_id'],
        original_run_id=request['run_id'], original_video_sha256=digest(row), clean_video_sha256=digest(base),
        output_video_sha256=digest(revised), cover_sha256=cover['sha256'], source_sha256=row['source_sha256'])
    validate_input(revised,media)
    for name in delivery_files(revised):
        shutil.copyfile(media/name,directory/name)
    return revised


def replay(directory, job):
    data = json.loads((directory/'meta.json').read_bytes())
    rows = data if isinstance(data,list) else [data]
    reports = []
    for part in job['parts']:
        i = part['index']
        row = rows[i]
        if (row['slug']!=job['slug'] or digest(row)!=part['sha256'] or row['source_sha256']!=part['source_sha256']
                or row['subtitle_text_sha256']!=part['subtitle_sha256'] or row['segments']!=part['segments']):
            raise ValueError('库存和原始交付不一致')
        result = dict(index=i, title=row['title'], video_sha256=digest(row), policy=POLICY)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                updated = upgrade(row,directory,job,Path(tmp))
            rows[i] = updated
            result.update(status='updated', output_video_sha256=digest(updated),
                          enlargement=updated['portrait_reframe']['enlargement'])
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            result.update(status='retained', reason=str(exc)[:240])
        reports.append(result)
        print('PORTRAIT',json.dumps(result,ensure_ascii=False),flush=True)
    (directory/'stock-body-report.json').write_text(json.dumps(reports,ensure_ascii=False,indent=2))
    if any(r['status']=='updated' for r in reports):
        (directory/'meta.json').write_text(json.dumps(data if isinstance(data,list) else rows[0], ensure_ascii=False,indent=2))
        compact(directory,job['slug'])
        return True
    return False


def recent_attempts(now, fetch_runs=api):
    """Cool down individual unchanged failures. Results for other parts never suppress a batch."""
    path = 'linyuan-stock-body-replay.yml'
    runs = fetch_runs(f'actions/workflows/{path}/runs?branch=main&status=success&per_page=20')
    seen = set()
    for run in runs['workflow_runs']:
        if (run.get('head_branch')!='main' or run.get('conclusion')!='success'
                or run.get('path')!='.github/workflows/'+path):
            continue
        finished = datetime.fromisoformat(run['updated_at'].replace('Z','+00:00'))
        if not 0 <= (now-finished).total_seconds() < 7*86400:
            continue
        run_id = int(run['id'])
        artifacts = fetch_runs(f'actions/runs/{run_id}/artifacts?per_page=100')['artifacts']
        if not any(a['name'].startswith('stock-body-replay-') and not a.get('expired') for a in artifacts):
            continue
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(['gh','run','download',str(run_id),'--repo',fc.REPO,
                           '--pattern','stock-body-replay-*','--dir',tmp],check=True,timeout=150)
            for report in Path(tmp).rglob('stock-body-report.json'):
                if report.is_symlink() or report.stat().st_size>512*1024:
                    continue
                for item in json.loads(report.read_bytes()):
                    # This revision affects only fixed panes limited by width or caption height.
                    # Keep the existing cooldown for unrelated failures.
                    same = item.get('policy')==POLICY
                    unaffected = (item.get('policy')==2026121901 and bool(item.get('reason'))
                                  and not item['reason'].startswith(('画内字幕在第','全片无固定取景')))
                    if item.get('status')=='retained' and (same or unaffected):
                        seen.add(item['video_sha256'])
    return seen


def fresh_parts(jobs, seen):
    result = []
    for job in jobs:
        parts = [p for p in job['parts'] if p['sha256'] not in seen]
        if parts:
            result.append(dict(job,parts=parts))
    return result


def main():
    if sys.argv[1]=='select':
        jobs = read_jobs()
        if jobs and os.getenv('GITHUB_EVENT_NAME')!='workflow_dispatch':
            jobs = fresh_parts(jobs,recent_attempts(datetime.now(timezone.utc)))
        # A new delivery can be awaiting independent inventory inspection.
        # Never re-run its previous version in that interval.
        jobs = [j for j in jobs if is_latest(j)]
        # Split only if the queue grows beyond a single Actions matrix.
        offset = (int(time.time()//86400) % ((len(jobs)+199)//200 or 1))*200
        batch = [dict(slug=b['slug'],run_id=b['run_id'],artifact_id=b['artifact_id'],
                      indices=','.join(str(p['index']) for p in b['parts'])) for b in jobs[offset:offset+200]]
        print('待复检片段',sum(len(b['parts']) for b in jobs),'批次',len(jobs))
        with open(os.environ['GITHUB_OUTPUT'],'a') as out:
            print('matrix='+json.dumps(dict(include=batch)),file=out)
            print('count='+str(len(batch)),file=out)
        return
    if sys.argv[1]!='render':
        raise ValueError('Unknown mode')
    job = next(j for j in read_jobs() if j['slug']==os.environ['SLUG']
               and j['artifact_id']==int(os.environ['ORIGIN_ARTIFACT']) and j['run_id']==int(os.environ['ORIGIN_RUN']))
    check_latest(job)
    folder = Path('/tmp/stock-body')
    download(job['slug'],job['run_id'],job['artifact_id'],folder)
    indices = {int(i) for i in os.environ['PENDING_INDICES'].split(',')}
    parts = [p for p in job['parts'] if p['index'] in indices]
    if not parts or len(parts)!=len(indices):
        raise ValueError('待重排片段已变化')
    if replay(folder, dict(job,parts=parts)):
        if job not in read_jobs(live=True):
            raise ValueError('库存或发布状态变化，放弃本轮替换')
        check_latest(job)
        with open(os.environ['GITHUB_OUTPUT'],'a') as out:
            print('ready=true',file=out)


if __name__=='__main__':
    main()
