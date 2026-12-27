"""Independent, dense role check for conversations with at most one brief insert.

All observations are in presentation order. No model features are persisted.
A participant appearing with the verified guest never counts as the guest.
"""
import hashlib
import math
from pathlib import Path


def classify(rows, fps, similarity, threshold, *, allow_no_insert=False):
    n=len(rows)
    if not (1<=fps<=60 and 20<=n/fps<=120 and .45<=threshold<=1):
        raise ValueError('对谈时长、帧率或阈值无效')
    missing=[i for i,r in enumerate(rows) if not r]
    if not missing and not allow_no_insert:
        raise ValueError('插图必须是对谈内部的单个短切镜')
    if missing and (missing[0]==0 or missing[-1]==n-1
            or missing[-1]-missing[0]+1!=len(missing) or len(missing)>min(2*fps,.10*n)):
        raise ValueError('插图必须是对谈内部的单个短切镜')
    # Two independent views of a participant next to a directly matched guest.
    pairs=[i for i,r in enumerate(rows) if len(r)==2 and r[0][0]>=threshold
           and r[1][0]<.25 and min(r[1][1][2:])>=40 and min(r[0][1][2:])>=48]
    if len(pairs)<2 or pairs[-1]-pairs[0]<.6*fps:
        raise ValueError('缺少可核验的对谈同框')
    anchors=[rows[i] for i in (pairs[0],pairs[-1])]
    for k in (0,1):
        if not .6<=similarity(anchors[0][k][2],anchors[1][k][2])<.99999:
            raise ValueError('同框身份不一致或重复静帧')
    counts=dict(guest=0,participant=0,pair=0,insert=0)
    runs=[]
    for i,r in enumerate(rows):
        if not r:
            role='insert'
        elif len(r)==1 and r[0][0]>=threshold and min(r[0][1][2:])>=96:
            role='guest'
        else:
            # A wide shot is recorded separately even when both faces match.
            other=[similarity(r[-1][2],a[1][2]) for a in anchors]
            if (len(r)>2 or not r[-1][0]<.25 or not min(other)>=.30
                    or not sum(other)/len(other)>=.363):
                raise ValueError('无法确认同场对谈者')
            role='participant'
            if len(r)==2:
                if not (r[0][0]>=threshold or (r[0][0]>=.20 and all(
                        similarity(r[0][2],a[0][2])>=.40 for a in anchors))):
                    raise ValueError('同框发生换人')
                role='pair'
        counts[role]+=1
        if not runs or runs[-1]['role']!=role:
            runs.append(dict(role=role,start_frame=i))
        runs[-1]['end_frame']=i+1
    if counts['guest']<.60*n or not counts['participant'] or len(runs)>60:
        raise ValueError('嘉宾独立近景或对谈证据不足')
    return dict(samples=n,fps=fps,counts=counts,roles=runs,anchors=[pairs[0],pairs[-1]],
                threshold=threshold,final_quality_approved=False)


def audit(path, region, reference, models, threshold, *, preview=False, allow_no_insert=False):
    import cv2
    cap=cv2.VideoCapture(str(path))
    detector=cv2.FaceDetectorYN.create(str(models[0]),'',(320,320),score_threshold=.80,
                                      nms_threshold=.3,top_k=5000)
    rec=cv2.FaceRecognizerSF.create(str(models[1]),'')
    def faces(frame):
        detector.setInputSize(frame.shape[1::-1])
        _,found=detector.detect(frame)
        return sorted([] if found is None else found,key=lambda f:-f[2]*f[3])
    def similarity(a,b):
        return float(rec.match(a,b,cv2.FaceRecognizerSF_FR_COSINE))
    rows=[]
    try:
        fps=cap.get(cv2.CAP_PROP_FPS)
        expected=int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if (not 1<=fps<=60 or (fps!=1 if preview else fps<12)
                or not 20*fps<=expected<=120*fps):
            raise ValueError('对谈抽帧范围无效')
        ref=cv2.imread(str(reference))
        found=faces(ref) if ref is not None else []
        if not found:raise ValueError('对谈参考照无效')
        target=rec.feature(rec.alignCrop(ref,found[0]))
        w,h=region['width'],region['height']
        if region.get('x',0) or region.get('y',0):raise ValueError('对谈区域偏移')
        while True:
            ok,frame=cap.read()
            if not ok:break
            if frame.shape[1]!=w or frame.shape[0]<h or len(rows)>=expected:
                raise ValueError('对谈帧几何或数量不一致')
            image=frame[:h]
            found=faces(image)
            if len(found)>2:raise ValueError('对谈人数异常')
            row=[]
            for f in found:
                x,y,fw,fh=map(float,f[:4])
                if not (0<=x<x+fw<=w and .2*fh<=y<y+1.04*fh<=h):
                    raise ValueError('对谈人物贴边')
                feat=rec.feature(rec.alignCrop(image,f))
                score=similarity(target,feat)
                if not math.isfinite(score):raise ValueError('无效人脸分数')
                row.append((score,(x,y,fw,fh),feat))
            rows.append(row)
    finally:
        cap.release()
    if len(rows)!=expected:raise ValueError('对谈解码不完整')
    return dict(**classify(rows,fps,similarity,threshold,allow_no_insert=allow_no_insert),
                reference_sha256=hashlib.sha256(Path(reference).read_bytes()).hexdigest(),
                scope='preview_1fps' if preview else 'encoded_every_frame')


def midpoints(duration):
    """One fixed central sample per sixth, identical to the tiled mark review."""
    return [duration*(n+.5)/6 for n in range(6)]
