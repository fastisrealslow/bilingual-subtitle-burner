"""Recover an over-wide, already cleaned conversation after single-guest tracking failed."""
from itertools import combinations
import hashlib
import math
from pathlib import Path


def plan(preview, width, height, detector_factory, role_check=None):
    """Keep all camera cuts. Add the existing one-line caption strip below the image."""
    import cv2
    from presentation import footer_layout_for
    if height < 480 or width <= 2.1*height:
        raise ValueError('无需另行适配横向画面')
    layout=footer_layout_for(width,height,single_line=True)
    if width>2.1*layout['canvas']['height']:
        raise ValueError('字幕区排版后横屏仍然过宽')
    detector=detector_factory()
    cap=cv2.VideoCapture(str(preview))
    seen=pairs=singles=0
    gaps=[]
    try:
        expected=int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        while True:
            ok,frame=cap.read()
            if not ok:break
            if frame.shape[:2]!=(height,width):
                raise ValueError('横屏复核尺寸不一致')
            faces=detector(frame)
            if (faces is None or len(faces)==0) and role_check and len(gaps)<2:
                gaps.append(seen)
                seen+=1
                continue
            if faces is None or len(faces) not in (1,2):
                raise ValueError('未能完整识别对谈人物')
            for face in faces:
                x,y,w,h=map(float,face[:4])
                if (not all(map(math.isfinite,(x,y,w,h))) or min(w,h)<=0 or x<0 or x+w>width
                        or y<.20*h or y+h>height-.04*h):
                    raise ValueError('横屏对谈人物贴边或不完整')
            pairs+=int(len(faces)==2)
            singles+=int(len(faces)==1 and min(faces[0][2:4])>=96)
            seen+=1
    finally:
        cap.release()
    if expected!=seen or seen<6 or pairs<2 or singles<2:
        raise ValueError('缺少完整对谈与近景证据')
    extra={}
    if gaps:
        audit=role_check()
        if audit['samples']!=seen or audit['counts']['insert']!=len(gaps):
            raise ValueError('插图时间与人物记录不符')
        extra['role_review']=audit
    return dict(**extra,mode='native_dialogue_footer_v1',samples=seen,pairs=pairs,
                closeups=singles,source_region=layout['source_region'],canvas=layout['canvas'],
                final_quality_approved=False)


def corroborate(observations, similarity, threshold=.45):
    """No chaining. Both independent close-ups must directly match the reference."""
    anchors=[i for i,rows in enumerate(observations,1) if len(rows)==1
             and rows[0][0]>=max(.50,threshold) and min(rows[0][1][2:])>=96]
    evidence={}
    for i,rows in enumerate(observations,1):
        if not 1<=len(rows)<=2 or i in anchors:continue
        score,box,feature=rows[0]
        if not (.40<=score<=1 and min(box[2:])>=48):continue
        if len(rows)==2 and not rows[1][0]<.30:continue
        for a,b in combinations(anchors,2):
            if b-a<2 or i in (a,b):continue
            left,right=observations[a-1][0][2],observations[b-1][0][2]
            cross=similarity(left,right)
            scores=[similarity(feature,f) for f in (left,right)]
            if not (.60<=cross<.9999 and max(scores)>=.60 and all(max(.55,threshold)<=s<=1.00001 for s in scores)):
                continue
            if len(rows)==2 and not all(similarity(rows[1][2],f)<.30 for f in (left,right)):
                continue
            evidence[i]=dict(anchors=[a,b],direct=round(score,4),anchor_agreement=round(cross,4),
                             similarities=[round(s,4) for s in scores])
            break
    return evidence


def recheck(reference, frames, verdict, models, threshold):
    """Re-read the same six full frames. Never switch the target to a smaller face."""
    import cv2
    if (len(frames)!=6 or len(verdict['same_person_frames'])<2 or len(verdict['same_person_frames'])>=5
            or verdict.get('watermark_texts') or verdict.get('confidence',0)<.75):
        return verdict
    detector=cv2.FaceDetectorYN.create(str(models[0]),'',(320,320),score_threshold=.80,
                                       nms_threshold=.3,top_k=5000)
    rec=cv2.FaceRecognizerSF.create(str(models[1]),'')
    def faces(path):
        image=cv2.imread(str(path))
        if image is None:raise ValueError('对谈核验帧缺失')
        detector.setInputSize(image.shape[1::-1])
        _,found=detector.detect(image)
        if found is None:return []
        rows=sorted(found,key=lambda f:float(f[2]*f[3]),reverse=True)
        return [(list(map(float,row[:4])),rec.feature(rec.alignCrop(image,row))) for row in rows]
    def cosine(a,b):
        return float(rec.match(a,b,cv2.FaceRecognizerSF_FR_COSINE))
    refs=faces(reference)
    if not refs:return verdict
    hashes=[hashlib.sha256(Path(f).read_bytes()).hexdigest() for f in frames]
    if len(set(hashes))!=6:return verdict
    seen=[[(cosine(refs[0][1],v),box,v) for box,v in faces(path)] for path in frames]
    extra=corroborate(seen,cosine,threshold)
    direct=set(verdict['same_person_frames'])
    extra={i:info for i,info in extra.items() if i not in direct and set(info['anchors'])<=direct}
    if not extra:return verdict
    same=sorted(direct|set(extra))
    return {**verdict,'same_person_frames':same,'match_fraction':len(same)/6,
            'different_person_frames':[i for i in verdict['different_person_frames'] if i not in extra],
            'uncertain_frames':[i for i in verdict['uncertain_frames'] if i not in extra],
            'dialogue_evidence':dict(direct=sorted(direct),corroborated=extra,
                reference_sha256=hashlib.sha256(Path(reference).read_bytes()).hexdigest(),
                frame_sha256=hashes),
            'reason':f'全片固定六帧，直接匹配 {len(direct)} 帧，两张独立近景交叉确认 {len(extra)} 帧',
            'direct_reason':verdict.get('reason'),'confidence_scope':'direct_matches_only'}

