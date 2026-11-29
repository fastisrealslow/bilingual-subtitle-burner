"""Production entry point with a mandatory story, novelty and sampled visual preflight."""
import hashlib
import json
import os
from pathlib import Path
import re
import sys

root=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root/'linyuan'))
import produce_cn as P
import publishing_experiment as E
import source_selection as S
import story_production_backups as B
import visual_selection as V
from live_tracking import complete_face, scene_cover_crop

slug=os.environ['RUN_SLUG']
work=root/'linyuan'/'deliver'/slug/'_tmp'
proof_file=work/'story-prescreen.json'
proof=dict(source_url=os.environ['SOURCE_ORIGIN_URL'],slug=slug,passed=False,
           final_quality_approved=False,standard='transcript_history_then_exact_range_visual_samples')
select,rank,dedup,choose,transcribe=S.select,V.rank,P.story_selection_inputs,E.choose_stories,P.transcribe

class StopBeforeRender(RuntimeError):
    pass

def write():
    proof_file.parent.mkdir(parents=True,exist_ok=True)
    proof_file.write_text(json.dumps(proof,ensure_ascii=False,indent=2))

def stop(reason):
    proof['reason']=reason
    write()
    print(json.dumps(proof,ensure_ascii=False))
    raise StopBeforeRender(reason)

def census(*args,**kwargs):
    picks=select(*args,**kwargs)
    if not picks:stop('没有可供预筛的完整原声问答')
    return picks

def identify_source(*args,**kwargs):
    current=json.loads((work/'source_quality.json').read_text())
    proof['source_sha256']=current.get('source_sha256')
    expected=os.environ.get('TRIAL_EXPECTED_SOURCE_SHA256','')
    if expected and expected!=proof['source_sha256']:
        proof['previous_transcript_bound_to_current_source']=False
        stop('取到的母片与已查重的转写哈希不一致；本轮不出片')
    if expected:proof['previous_transcript_bound_to_current_source']=True
    if E.profile()!=E.TREATMENT or not E.MIN_MOTHER_SECONDS<=current['duration_sec']<=5400:
        stop('源时长或原生画面无法支撑现场故事')
    return transcribe(*args,**kwargs)

def visual_preflight(cues,picks,source,source_url,state):
    import cv2
    after_dedup,excluded=dedup(cues,picks,source,source_url,state)
    proof['duplicate_ranges']=excluded
    proof['novel_ranges']=len(after_dedup)
    if not after_dedup:stop('所有完整问答均被已发布素材或转写查重拦截')
    # Strong editorial hints decide which eight still-unpublished windows to sample.
    investigated=sorted(after_dedup,key=lambda pick:-V.story_hint(cues,pick))[:8]
    folder=work/'trial-visual'
    rank(src_path,cues,investigated,folder,
         P._download_speaker_reference('林园',work),P._local_face_models(),P._ocr(),
         P.verified_ocr_text_boxes,P.LOCAL_FACE_COSINE_THRESHOLD,sample_budget=48,seconds_budget=180)
    observed=json.loads((folder/'visual-selection.json').read_text())
    proof['visual_error']=observed.get('error')
    w,h=(source['resolution'][k] for k in ('width','height'))
    passed=[]
    for row,pick in zip(observed['candidates'],investigated):
        samples=row['samples']
        valid=0
        for i,s in enumerate(samples,1):
            frame=cv2.imread(str(folder/f"frame-{row['candidate']}-{i}.jpg"))
            if frame is None or s.get('status')!='possible' or not complete_face(s['face'],w,h):
                s['trial_pass']=False
                continue
            try:
                box=scene_cover_crop(s['face'],w,h,s.get('source_marks',[]))
                s['scene_crop']=box
            except ValueError as exc:
                s['trial_pass']=False
                s['trial_reason']=str(exc)
                continue
            fx,fy,fw,fh=box
            sh,sw=frame.shape[:2]
            crop=frame[round(fy*sh/h):round((fy+fh)*sh/h),round(fx*sw/w):round((fx+fw)*sw/w)]
            qr,_=cv2.QRCodeDetector().detect(crop)
            s['trial_pass']=not qr
            if qr:s['trial_reason']='拟裁切画面存在二维码'
            if s['trial_pass']:valid+=1
        row['passes']=len(samples)>=5 and valid==len(samples)
        if row['passes']:passed.append(pick)
    proof['visual_samples']=observed['candidates']
    proof['visual_candidates_passed']=len(passed)
    write()
    if not passed:stop('未找到抽帧均满足人脸、角标与裁切余量的问答')
    return passed,excluded

def only_proven_story(*args,**kw):
    result=choose(*args,**kw)
    proof['verified_stories_before_render']=len(result.get('selected',[]))
    if not proof['verified_stories_before_render']:
        stop('通过画面检查的候选没有原话证据完整的现场故事')
    proof['passed']=True
    write()
    return result

src_path=Path(sys.argv[sys.argv.index('--source')+1])
S.select=census
V.rank=lambda src,cues,picks,*a,**kw:picks
P.transcribe=identify_source
P.story_selection_inputs=visual_preflight
E.choose_stories=only_proven_story
B.plan=lambda originals,selected:(selected,None)
try:
    sys.exit(P.main())
except StopBeforeRender:
    sys.exit(0)
