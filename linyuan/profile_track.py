"""Verify fixed whole-timeline JPEG samples in one continuous guest close-up.

Only direct portrait matches can serve as anchors. Never pass a reference
between shots or retain embeddings. An unsuccessful check returns the raw verdict.
"""
import hashlib
import math
from pathlib import Path


def overlap(a,b):
    x,y,w,h=a
    u,v,p,q=b
    area=max(0,min(x+w,u+p)-max(x,u))*max(0,min(y+h,v+q)-max(y,v))
    return area/(w*h+p*q-area)


def verify(rows, samples, indices, reference, fps, threshold):
    """Rows are None or (box, unit embedding). Reject any break within a shot."""
    import numpy as np
    if not (12<=fps<=60 and .45<=threshold<=1 and len(samples)==len(indices)==6
            and 20*fps<=len(rows)<=120*fps and len(set(indices))==6
            and all(0<=i<len(rows) for i in indices)):
        return None
    runs=[]
    for i,row in enumerate(rows):
        if row is None: continue
        if i==0 or rows[i-1] is None or overlap(row[0],rows[i-1][0])<.50 or (
                row[1]@rows[i-1][1]<threshold):
            runs.append([i,i+1])
        else:
            runs[-1][1]=i+1
    for start,end in runs:
        if end-start<.60*len(rows) or sum(start<=i<end for i in indices)<5:
            continue
        vectors=np.stack([r[1] for r in rows[start:end]])
        direct=vectors@reference
        if not np.isfinite(direct).all() or (direct>=threshold).mean()<.20:
            return None
        groups=[]
        for third in np.array_split(np.arange(len(direct)),3):
            ids=third[direct[third]>=max(.50,threshold)]
            if len(ids)<3 or ids[-1]-ids[0]<.25*fps: return None
            groups.append(ids)
        # Every frame must agree with at least two direct anchors in EACH third.
        def scores(v):
            return np.stack([np.partition(v@vectors[g].T,-2,axis=-1)[...,-2]
                             for g in groups],axis=-1)
        minima=scores(vectors).min(axis=0)
        if not (minima>=threshold).all():return None
        checked={}
        for k,(sample,i) in enumerate(zip(samples,indices),1):
            if not start<=i<end or sample is None: continue
            if not (overlap(sample[0],rows[i][0])>=.65 and
                    sample[1]@rows[i][1]>=max(.80,threshold)): return None
            values=scores(sample[1])
            if not (values>=threshold).all(): return None
            checked[k]=values.tolist()
        if len(checked)>=5:
            return dict(start_frame=start,end_frame=end,decoded_frames=len(rows),fps=fps,
                        threshold=threshold,direct_matches=int((direct>=threshold).sum()),
                        anchor_floor=max(.50,threshold),anchor_frames=[(g+start).tolist() for g in groups],
                        minimum_group_scores=minima.tolist(),sample_group_scores=checked,
                        final_quality_approved=False)
    return None


def recheck(final, region, reference, frames, verdict, models, threshold, duration):
    import cv2
    import numpy as np
    original=set(verdict.get('same_person_frames',[]))
    if not (1<=len(original)<5 and len(frames)==6 and .45<=threshold<=1
            and verdict.get('confidence',0)>=.75 and not verdict.get('watermark_texts')
            and verdict.get('engine')=='opencv_yunet_sface_cpu'):
        return verdict
    detector=cv2.FaceDetectorYN.create(str(models[0]),'',(320,320),score_threshold=.80,
                                      nms_threshold=.3,top_k=5000)
    rec=cv2.FaceRecognizerSF.create(str(models[1]),'')
    def read(image, portrait=False):
        if image is None:return None
        h,w=image.shape[:2]
        detector.setInputSize((w,h))
        found=detector.detect(image)[1]
        if found is None or len(found)!=1:return None
        f=found[0]
        x,y,b,c=map(float,f[:4])
        if not portrait and not (min(b,c)>=96 and 0<=x<x+b<=w and .2*c<=y<y+1.04*c<=h):
            return None
        v=rec.feature(rec.alignCrop(image,f)).copy().ravel()
        norm=np.linalg.norm(v)
        if not (np.isfinite(norm) and norm>0):return None
        return ((x,y,b,c),v/norm)
    ref=read(cv2.imread(str(reference)),True)
    if ref is None:return verdict
    samples=[read(cv2.imread(str(path))) for path in frames]
    if not any(samples[i] is not None and samples[i][1]@ref[1]>=threshold
               for i in range(6) if i+1 in original):return verdict
    cap=cv2.VideoCapture(str(final))
    rows=[]
    x,y,w,h=(region[k] for k in ('x','y','width','height'))
    try:
        fps=cap.get(cv2.CAP_PROP_FPS)
        n=int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if not (12<=fps<=60 and 20<=duration<=120 and abs(n/fps-duration)<=.15):
            return verdict
        while True:
            ok,image=cap.read()
            if not ok:break
            if (len(rows)>=n or not 0<=x<x+w<=image.shape[1] or
                    not 0<=y<y+h<=image.shape[0]):return verdict
            rows.append(read(image[y:y+h,x:x+w]))
    finally:
        cap.release()
    if len(rows)!=n:return verdict
    indices=[math.ceil(duration*i*fps/7) for i in range(1,7)]
    proof=verify(rows,samples,indices,ref[1],fps,threshold)
    if not proof:return verdict
    same=sorted(proof['sample_group_scores'])
    if not original.issubset(same):return verdict
    proof['reference_sha256']=hashlib.sha256(Path(reference).read_bytes()).hexdigest()
    proof['direct_verdict']=verdict
    result=dict(verdict,same_person_frames=same,match_fraction=len(same)/6,
                profile_track=proof,confidence_scope='direct_matches_only',
                reason=f'原照直接匹配{len(original)}/6，连续近景三组原照锚点复核{len(same)}/6')
    for key in ('different_person_frames','uncertain_frames'):
        result[key]=[i for i in verdict.get(key,[]) if i not in same]
    return result
