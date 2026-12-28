"""Independent support between alternating single-speaker close-ups.

Only unmodified portrait comparisons supply guest anchors. Question timing,
motion, source provenance and layout approval are separate caller checks.
"""
import hashlib
import math
from pathlib import Path
import re

import numpy as np

ENGINE='independent_shots_yunet_sface_cpu'


def _digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):
            h.update(block)
    return h.hexdigest()


def _iou(a,b):
    x,y,w,h=a
    u,v,p,q=b
    area=max(0,min(x+w,u+p)-max(x,u))*max(0,min(y+h,v+q)-max(y,v))
    return area/(w*h+p*q-area)


def _support(v, shot, groups, role, threshold):
    matches=[]
    opposite=[]
    for j,(name,all_vectors,anchors) in enumerate(groups):
        if shot==j:continue
        if name==role:
            sim=v@anchors.T
            matches.append(np.partition(sim,-3,axis=1)[:,-3])
        else:
            opposite.append((v@all_vectors.T).max(axis=1))
    own=np.min(matches,axis=0)
    other=np.max(opposite,axis=0)
    margin=own-other
    if not (np.all(own>=threshold) and np.all(margin>=.10) and np.all(other<.45)):
        raise ValueError('跨镜支持不足或另一人过于接近')
    return dict(minimum_support=float(own.min()),max_opposite=float(other.max()),
                minimum_margin=float(margin.min()),supporting_shots=len(matches),
                per_shot_support=[float(x.min()) for x in matches])


def classify(rows,ref,fps,threshold):
    n=len(rows)
    if not (12<=fps<=60 and 20*fps<=n<=90*fps and .45<=threshold<=1):
        raise ValueError('对谈复核时长、帧率或阈值异常')
    visible=[i for i,r in enumerate(rows) if r is not None]
    if not visible or visible[-1]-visible[0]+1!=len(visible) or max(
            visible[0],n-1-visible[-1])>.15*fps:
        raise ValueError('内部缺帧或淡出过长')
    start,end=visible[0],visible[-1]+1
    cuts=[start]
    for i in range(start+1,end):
        box,v=rows[i]
        prev,u=rows[i-1]
        if v@u<threshold or _iou(box,prev)<.5:
            cuts.append(i)
    cuts.append(end)
    if not 5<=len(cuts)-1<=13:raise ValueError('正反打镜头数量不符')
    groups=[]
    roles=[]
    guest=[]
    for a,b in zip(cuts,cuts[1:]):
        if b-a<.65*fps:raise ValueError('镜头过短或身份跳变')
        v=np.stack([r[1] for r in rows[a:b]])
        direct=v@ref
        hit=direct>=threshold
        peak=float(direct.max())
        thirds=[int(x.sum()) for x in np.array_split(hit,3)]
        if not (np.isfinite(direct).all() and np.allclose(np.linalg.norm(v,axis=1),1,atol=1e-5)):
            raise ValueError('人脸向量无效')
        # Count independent observations, excluding near-identical stills.
        if peak<.25:
            name='participant'
            anchors=v
        elif (hit.mean()>=.15 and hit.sum()>=6 and min(thirds)>=1
              and direct.min()>=.25):
            name='guest'
            guest.extend(range(a,b))
            anchors=v[hit]
        else:
            raise ValueError(f'镜头 {a}-{b} 原照证据不足，直接匹配 {int(hit.sum())}/{b-a}，峰值 {peak:.4f}')
        if groups and groups[-1][0]==name:raise ValueError('正反打角色不交替')
        distinct=[]
        for x in anchors:
            if all(x@y<.999 for y in distinct):distinct.append(x)
            if len(distinct)>=6:break
        if len(distinct)<6:raise ValueError('独立人脸帧不足')
        groups.append((name,v,anchors))
        roles.append(dict(role=name,start_frame=a,end_frame=b,direct_matches=int(hit.sum()),
                          peak=peak,direct_by_third=thirds,minimum_direct=float(direct.min()),anchor_count=len(anchors)))
    if (sum(r['peak']>=max(.50,threshold) for r in roles)<2 or len(guest)<.60*n or sum(g[0]=='guest' for g in groups)<3
            or not 2<=sum(g[0]=='participant' for g in groups)<=6
            or guest[-1]!=end-1):
        raise ValueError('嘉宾镜头或主持人交叉核验证据不足')
    for i,(name,v,_) in enumerate(groups):
        roles[i].update(_support(v,i,groups,name,threshold))
    indices=[guest[int(len(guest)*(k+.5)/6)] for k in range(6)]
    guests=[r for r in roles if r['role']=='guest']
    hosts=[r for r in roles if r['role']=='participant']
    if start:roles.insert(0,dict(role='source_illustration',start_frame=0,end_frame=start,kind='terminal_fade'))
    if end<n:roles.append(dict(role='source_illustration',start_frame=end,end_frame=n,kind='terminal_fade'))
    context=dict(mode='verified_interview_context_v1',engine=ENGINE,roles=roles,frames=n,
        decoded_frames=n,encoded_frames=n,encoded_duration=n/fps,fps=fps,source_frames_preserved=True,
        matched_frames=len(guest),other_face_frames=len(visible)-len(guest),
        context_picture_frames=n-len(visible),no_face_frames=n-len(visible),unmatched_detection_frames=0,
        target_sample_times=[(i+.5)/fps for i in indices],verified_face_ratio=len(visible)/n,
        threshold=threshold,minimum_guest_score=min(r['minimum_support'] for r in guests),
        participant_max_score=max(r['peak'] for r in hosts),question_times=[],final_quality_approved=False)
    return context,indices,groups


def recheck(final,region,reference,models,threshold,duration,cues,source_sha,work):
    import cv2
    if not (re.fullmatch('[0-9a-f]{64}',source_sha or '') and cues
            and abs(cues[-1]['end']-cues[0]['start']-duration)<=.15
            and all(c['start']<c['end'] for c in cues)
            and all(x['end']<=y['start']+.05 for x,y in zip(cues,cues[1:]))):
        raise ValueError('缺少对谈原片及字幕时间证据')
    media=_digest(final)
    ref_hash=_digest(reference)
    detector=cv2.FaceDetectorYN.create(str(models[0]),'',(320,320),score_threshold=.80,
                                      nms_threshold=.3,top_k=5000)
    rec=cv2.FaceRecognizerSF.create(str(models[1]),'')
    def extract(image,portrait=False):
        if image is None:raise ValueError('无法读取核验图')
        h,w=image.shape[:2]
        detector.setInputSize((w,h))
        faces=detector.detect(image)[1]
        if faces is None and not portrait and image.mean()<55:return None
        if faces is None or len(faces)!=1:raise ValueError('单人镜头人数异常')
        f=faces[0]
        x,y,b,c=map(float,f[:4])
        if not portrait and not (min(b,c)>=96 and 0<=x<x+b<=w and .2*c<=y<y+1.04*c<=h):
            raise ValueError('近景人脸不完整')
        v=rec.feature(rec.alignCrop(image,f)).copy().ravel()
        norm=np.linalg.norm(v)
        if not (np.isfinite(norm) and norm>0):raise ValueError('人像特征无效')
        return ((x,y,b,c),v/norm)
    ref=extract(cv2.imread(str(reference)),True)[1]
    x,y,w,h=(region[k] for k in ('x','y','width','height'))
    if x or y or w<=h or h<=0:raise ValueError('仅核验横版整幅原画')
    rows=[]
    cap=cv2.VideoCapture(str(final))
    try:
        fps=cap.get(cv2.CAP_PROP_FPS)
        n=int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if not (12<=fps<=60 and 20<=n/fps<=90 and abs(n/fps-duration)<=.15):
            raise ValueError('编码时长不一致')
        while True:
            ok,image=cap.read()
            if not ok:break
            if len(rows)>=n or image.shape[1]!=w or image.shape[0]<h:
                raise ValueError('画面数量或范围不一致')
            rows.append(extract(image[:h]))
        if len(rows)!=n:raise ValueError('解码不完整')
        context,indices,groups=classify(rows,ref,fps,threshold)
        runs=[r for r in context['roles'] if r['role']!='source_illustration']
        directory=Path(work)
        directory.mkdir(parents=True,exist_ok=True)
        checks=[]
        for k,i in enumerate(indices,1):
            shot=next(j for j,r in enumerate(runs) if r['start_frame']<=i<r['end_frame'])
            if not cap.set(cv2.CAP_PROP_POS_FRAMES,i):raise ValueError('无法定位抽检帧')
            ok,image=cap.read()
            path=directory/f'frame_{k}.jpg'
            if not (ok and abs(cap.get(cv2.CAP_PROP_POS_FRAMES)-i-1)<.1
                    and cv2.imwrite(str(path),image[:h],[cv2.IMWRITE_JPEG_QUALITY,95])):
                raise ValueError('固定嘉宾时间抽检失败')
            sample=extract(cv2.imread(str(path)))
            if sample is None or _iou(sample[0],rows[i][0])<.65 or sample[1]@rows[i][1]<.80:
                raise ValueError('JPEG未对应原帧')
            support=_support(sample[1][None,:],shot,groups,'guest',threshold)
            checks.append(dict(frame=i,direct=float(sample[1]@ref),jpeg_sha256=_digest(path),**support))
    finally:
        cap.release()
    if media!=_digest(final) or ref_hash!=_digest(reference):raise ValueError('核验期间文件已变化')
    context.update(media_sha256=media,reference_sha256=ref_hash,source_sha256=source_sha,
                   jpeg_checks=checks,passed=True)
    scores=[r['minimum_support'] for r in checks]
    verdict=dict(engine=ENGINE,same_person_frames=list(range(1,7)),different_person_frames=[],
                 uncertain_frames=[],watermark_texts=[],match_fraction=1.,best_cover_frame=1+scores.index(max(scores)),
                 confidence_scope='independent_shot_support_only',
                 confidence=round(min(.99,.75+1.5*(min(scores)-threshold)),3),
                 reason='按嘉宾时轴六等分抽检，每帧与其余嘉宾镜头各至少三枚原照锚点匹配',
                 sample_times=context['target_sample_times'],sampling_scope='verified_guest_turns')
    return verdict,context
