"""Re-run the current source-cover policy against an immutable accepted delivery."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile

from compact_delivery import compact
from stock_cover_queue import fc

POLICY = fc.STOCK_COVER_POLICY


def bind_story_cover(row,old_sha):
    """After verifying the old binding and both JPEGs, change only the cover digest."""
    if row.get('editorial_profile')!=fc.experiment.TREATMENT:return
    original=row.get('experiment_proof') or {}
    fresh=row['cover_proof']['sha256']
    if original.get('cover_sha256')!=old_sha:
        raise ValueError('Prior story cover mismatch')
    replacement=dict(original,cover_sha256=fresh)
    checked={**row,'experiment_proof':replacement}
    error=fc.experiment.proof_error(checked)
    if error:raise ValueError('Updated story: '+error)
    row['experiment_proof']=replacement


def retained_anchor(row,segments):
    """Re-find a verified video instant on the exact mother, never use final pixels."""
    live=row.get('final_live_identity') or {}
    times=live.get('sample_times') or []
    best=live.get('best_cover_frame')
    if (len(segments)==1 and live.get('sampling_scope')=='whole_timeline'
            and live.get('media_sha256') and live['media_sha256']==(row.get('fingerprints') or {}).get('sha256')
            and type(best)==int and best in (live.get('same_person_frames') or [])
            and 1<=best<=len(times)):
        start,end=segments[0]
        offset=times[best-1]
        if type(offset) in (int,float) and 0<=offset<end-start:
            return start+offset
    return (row.get('visual_identity') or {}).get('best_cover_time')


def validate_candidate(out, proof, style, segments):
    if (style not in ('scene','editorial') or proof.get('style') != style
            or proof.get('source_kind') != 'verified_source_frame'
            or proof.get('cover_layout_version') != 3
            or proof.get('face_fully_visible') is not True):
        raise ValueError('Missing verified source frame or complete face')
    if style=='editorial':
        if not fc.verified_editorial_replay(proof, [dict(start=lo,end=hi) for lo,hi in segments]):
            raise ValueError('Editorial cover needs a verified unobstructed in-segment face')
    elif proof.get('no_added_text') is not True:
        raise ValueError('Missing no-text scene proof')
    error=fc.artifact_cover_error(dict(cover=out.name,cover_proof=proof),out.parent)
    if error:
        raise ValueError(error)


def identity_window(row):
    from live_motion import window_for_meta
    from presentation import PORTRAIT_LARGE_LIVE_REGION
    # The portrait renderer checks identity in the full live picture. Its
    # motion check independently excludes the moving caption strip.
    region=(row.get('layout_proof') or {}).get('live_region')
    if region==PORTRAIT_LARGE_LIVE_REGION and fc.portrait_release_ready(row):
        return dict(region)
    return window_for_meta(row)


def fallback_eligible(row, previous):
    """Rechecked body required even when its previous cover was typography."""
    if not fc.final_person_verified(row,delivery=True):
        return False
    if previous.get('automatic_cover_policy') and previous.get('style')=='scene':
        return True
    return (previous.get('style') in ('dark','light','editorial')
            and row.get('render_mode')=='live_video_card'
            and fc.experiment.actual_profile(row)==fc.experiment.BASELINE
            and not fc.editorial.framing_hold(row) and fc.portrait_release_ready(row))


def replay(directory, source, request, state, *, producer=None, pack=compact):
    if producer is None:
        import produce_cn as producer
    directory, source = Path(directory), Path(source)
    slug = request['slug']
    if not re.fullmatch(r'ly-[a-zA-Z0-9-]+',slug):
        raise ValueError('Invalid delivery slug')
    requested = {part['sha256']:part for part in request['parts']}
    published = {p.get('bvid') and (p.get('fingerprints') or {}).get('sha256')
                 for receipt in state.get('published',{}).values()
                 for p in receipt.get('parts',[])}
    metadata = directory/'meta.json'
    if metadata.is_symlink():
        raise ValueError('Unsafe delivery metadata')
    data = json.loads(metadata.read_text())
    rows = data if isinstance(data,list) else [data]
    with source.open('rb') as f:
        source_sha = hashlib.file_digest(f,'sha256').hexdigest()
    if (not requested or len(requested) != len(request['parts'])
            or any(p['source_sha256']!=source_sha for p in requested.values())):
        raise ValueError('Missing or mismatched original source, keep previous inventory unchanged')
    duration = float(producer.probe(source,'format=duration'))
    results=[]
    with tempfile.TemporaryDirectory(prefix='cover-replay-',dir=directory) as tmp:
        work=Path(tmp)
        reference=producer._download_speaker_reference('林园',work)
        for index,row in enumerate(rows):
            sha=(row.get('fingerprints') or {}).get('sha256')
            target=requested.get(sha)
            if row.get('slug')!=slug:
                raise ValueError('Wrong delivery identity')
            if not target or sha in published:
                continue
            retry_real = bool(row.get('final') and not (fc.retained_person_cover(row)
                              and fc.final_person_verified(row,delivery=True)))
            if (target['index'] != index or row.get('speaker')!='林园'
                    or (not retry_real and ((row.get('cover_proof') or {}).get('automatic_cover_policy')
                    or ((row.get('cover_proof') or {}).get('stock_cover_replay') or {}).get('policy')==POLICY))):
                raise ValueError('Unmatched, non-target or already upgraded part')
            segments=[(v['start'],v['end']) for v in row.get('segments',[])]
            if (target['segments']!=row.get('segments') or not segments
                    or row.get('source_sha256')!=source_sha or target['source_sha256']!=source_sha):
                raise ValueError('母片字节或选段无法与原始交付凭证核对')
            name=row.get('cover')
            if not isinstance(name,str) or Path(name).name!=name:
                raise ValueError('Invalid cover filename')
            old_proof=row.get('cover_proof') or {}
            old_cover=directory/name
            if old_cover.is_symlink() or hashlib.sha256(old_cover.read_bytes()).hexdigest()!=old_proof.get('sha256'):
                raise ValueError('原交付封面指纹不一致')
            if row.get('editorial_profile')==fc.experiment.TREATMENT and fc.experiment.proof_error(row):
                raise ValueError('Original story evidence no longer matches this delivery')
            if retry_real:
                video=directory/row['final']
                if video.parent!=directory or video.is_symlink() or producer._file_sha256(video)!=sha:
                    raise ValueError('库存 MP4 指纹不一致')
                res=row['resolution']
                rect=(identity_window(row) if row.get('render_mode')=='live_video_card' else
                      dict(x=0,y=0,width=res['width'],height=int(res['height']*.8)))
                if row.get('render_mode')=='stage_context':
                    raise ValueError('舞台画面需要重新核验实际演讲者区域')
                row['final_live_identity']=producer.verify_final_live_identity(video,work,'林园',None,
                    suffix=str(index),live_region=rect,target_times=(row.get('interview_context') or {}).get('target_sample_times'))
            out=work/name
            result=dict(video_sha256=sha, old_style=old_proof.get('style'))
            try:
                style,reason=producer.make_new_video_cover(source,None,segments,row['cover_title'],
                    row['speaker'],out,reference_path=reference,
                    clean_filter=(row.get('native_context_proof') or {}).get('video_filter',''),
                    preferred_time=retained_anchor(row,segments),
                    source_duration=duration,source_url=request.get('source_url'),retained_only=True,
                    allow_editorial_fallback=(old_proof.get('style') in ('dark','light')
                        and not (retry_real and fallback_eligible(row,old_proof))))
            except producer.VisualQualityError as exc:
                if re.search(r'超时|timeout|不可用|未安装|下载失败|缺少依赖|Traceback',str(exc),re.I):
                    raise
                if retry_real:
                    # Reuse the production portrait fallback only after the actual
                    # video passes identity checks and all retained scenes fail.
                    from portrait_library import render,bind,KIND
                    if not fallback_eligible(row,old_proof):
                        raise
                    proof=render(out,reference,source_sha,row['title'],str(exc),producer.select_verified_cover_face)
                    if not proof:raise
                    row.update(cover_style='scene',cover_proof=proof,cover_person_image_verified=True)
                    bind(row)
                    if (row.get('cover_person_image_source')!=KIND or not fc.eligible_person_cover(row)
                            or fc.artifact_cover_error(row,work)):
                        raise ValueError('资料人像未通过库存身份及封面核对')
                    for name in (out.name,proof['feed_preview'],proof['thumbnail']):
                        asset=work/name
                        if (asset.parent!=work or asset.is_symlink() or not asset.is_file()
                                or (directory/name).is_symlink()):
                            raise ValueError('Unsafe portrait asset')
                        shutil.copyfile(asset,directory/name)
                    result.update(outcome='retained_verified_fallback',reason=str(exc),
                                  new_cover_sha256=proof['sha256'],source_kind=KIND)
                else:
                    proof=dict(old_proof)
                    result.update(outcome='retained_verified_fallback',reason=str(exc))
            else:
                proof=json.loads(Path(str(out)+'.proof.json').read_text())
                validate_candidate(out,proof,style,segments)
                alternate=proof.get('public_rendition')
                if alternate and alternate.get('mother_sha256')!=source_sha:
                    raise ValueError('Public portrait is not bound to the accepted mother')
                assets=(out,work/proof['feed_preview'],work/proof['thumbnail'])
                for asset in assets:
                    if asset.parent!=work or asset.is_symlink() or not asset.is_file():
                        raise ValueError('Invalid replay cover asset')
                for asset in assets:
                    if (directory/asset.name).is_symlink():
                        raise ValueError('Unsafe cover destination')
                    shutil.copyfile(asset,directory/asset.name)
                proof.pop('automatic_cover_policy',None)
                row['cover_style']=style
                row['cover_person_image_source']='verified_source_frame'
                row['cover_person_image_verified']=True
                row['cover_fallback_reason']=reason
                result.update(outcome='verified_'+style,new_cover_sha256=proof['sha256'])
            proof['stock_cover_replay']=dict(policy=POLICY,outcome=result['outcome'],
                original_artifact_id=request['artifact_id'],original_run_id=request['run_id'],
                source_sha256=source_sha,video_sha256=sha,original_cover_sha256=old_proof['sha256'])
            row['cover_proof']=proof
            bind_story_cover(row,old_proof['sha256'])
            results.append(result)
    if {r['video_sha256'] for r in results} != set(requested) - published:
        raise ValueError('Delivery no longer contains the requested original parts')
    if results:
        metadata.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
        pack(directory,slug)
    report=dict(slug=slug,policy=POLICY,replayed=results)
    (directory/'stock-cover-replay.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    return report


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--directory',required=True)
    ap.add_argument('--source',required=True)
    ap.add_argument('--request',required=True)
    ap.add_argument('--state',required=True)
    a=ap.parse_args()
    read=lambda p:json.loads(Path(p).read_text())
    print(json.dumps(replay(a.directory,a.source,read(a.request),read(a.state)),ensure_ascii=False))


if __name__=='__main__':
    main()
