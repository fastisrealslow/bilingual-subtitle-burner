"""A host's question is not a failed observation of the guest.

Only alternating close-ups are supported here. Inspect every decoded frame
of the finished clip, then apply the existing identity and motion checks
again to deterministic samples on the guest's time axis. No stored faces.
"""
import hashlib
import re
from pathlib import Path


def questions(cues):
    if not cues:return []
    start=float(cues[0]['start'])
    at=start
    result=[]
    last=start
    for cue in cues:
        a,b=float(cue['start']),float(cue['end'])
        if not start<=a<b or a<last-.05:return []
        last=b
        text=cue['text'].strip()
        if re.search('[?？].+',text):return []
        if text.endswith(('？','?')):
            result.append((at-start,b-start))
        if text.endswith(('？','?','。','！','!')):
            at=b
    return result


def classify(rows,fps,turns,similarity):
    """Require recurring participant close-ups synchronized to real questions."""
    n=len(rows)
    if (not 12<=fps<=60 or not 20<=n/fps<=90 or not 2<=len(turns)<=6
            or turns[0][0]!=0 or not all(0<=a<b<=n/fps+.1 for a,b in turns)):
        raise ValueError('提问时间证据不足')
    runs=[]
    guest=[]
    for index,row in enumerate(rows):
        if row is None:
            # The source-preserving interview protocol counts non-face
            # pictures separately. Only a short, dark terminal fade is valid.
            if min(index,n-1-index)>=.15*fps:raise ValueError('成片内部存在未核实画面')
            role='source_illustration'
        elif .45<=row[0]<=1.00001:
            role='guest'
            guest.append(index)
        elif -1.00001<=row[0]<.25:
            role='participant'
        else:
            raise ValueError('说话人交界身份不明确')
        if not runs or runs[-1]['role']!=role:
            runs.append(dict(start_frame=index,role=role))
        runs[-1]['end_frame']=index+1
    others=[r for r in runs if r['role']=='participant']
    if (len(guest)<.6*n or len(others)!=len(turns)
            or len([r for r in runs if r['role']=='guest'])>len(turns)+1
            or not guest or guest[-1]<n-1-.15*fps):
        raise ValueError('完整回答或人物轮次证据不足')
    for r,(a,b) in zip(others,turns):
        lo,hi=r['start_frame']/fps,r['end_frame']/fps
        if (min(hi-lo,b-a)<.65 or max(abs(a-lo),abs(b-hi))>.8
                or min(b,hi)-max(a,lo)<.64*(b-a)):
            raise ValueError('主持人镜头和原声提问不同步')
    anchors=[rows[(r['start_frame']+r['end_frame'])//2][1] for r in (others[0],others[-1])]
    # Both distinct turns must independently confirm the other participant.
    for r in others:
        for obs in rows[r['start_frame']:r['end_frame']]:
            if not all(.45<=similarity(obs[1],anchor)<=1.00001 for anchor in anchors):
                raise ValueError('提问者跨镜头核验失败')
    count=sum(r['end_frame']-r['start_frame'] for r in others)
    missing=n-len(guest)-count
    for r in runs:
        if r['role']=='source_illustration':r['kind']='terminal_fade'
    samples=[(guest[int(len(guest)*(i+.5)/6)]+.5)/fps for i in range(6)]
    return dict(mode='verified_interview_context_v1',roles=runs,frames=n,decoded_frames=n,encoded_frames=n,
        encoded_duration=n/fps,source_frames_preserved=True,matched_frames=len(guest),other_face_frames=count,
        context_picture_frames=missing,no_face_frames=missing,unmatched_detection_frames=0,
        target_sample_times=samples,verified_face_ratio=(count+len(guest))/n,threshold=.45,passed=True,
        participant_max_score=max(row[0] for row in rows if row and row[0]<.25),
        minimum_guest_score=min(rows[i][0] for i in guest),question_times=turns,final_quality_approved=False)


def check_small_detection(image, people, detect):
    """Recheck a weak, tiny second box, including its full-resolution local ROI."""
    import cv2
    if len(people)!=2:return
    main,tiny=sorted(people,key=lambda r:-float(r[2]*r[3]))
    x,y,w,h=map(float,tiny[:4])
    height,width=image.shape[:2]
    if not (8<=min(w,h)<=max(w,h)<32 and .80<=tiny[-1]<.85 and main[-1]>=.90
            and min(main[2:4])>=128 and max(w,h)<min(main[2:4])*.15
            and x>w and y>h and x+2*w<width and y+2*h<height):return
    if (x<main[0]+main[2] and x+w>main[0] and y<main[1]+main[3] and y+h>main[1]):return
    patch=image[int(y-h):int(y+2*h),int(x-w):int(x+2*w)]
    for scale in (1,2,3):
        if len(detect(cv2.resize(patch,None,fx=scale,fy=scale))):return
    for scale in (.5,.75):
        found=detect(cv2.resize(image,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA))
        if len(found)!=1 or found[0][-1]<.88:return
        if any(abs(float(u)/scale-v)>.1*min(main[2:4]) for u,v in zip(found[0][:4],main[:4])):return
    return main,dict(box=[x,y,w,h],score=float(tiny[-1]),positive_patch_checks=0,primary_checks=2)


def single_transient(probes,fps):
    """A near-identical pair of decoded frames can repeat one false box."""
    if not probes:return True
    if len(probes)>2 or len(probes)/fps>.1:return False
    if len(probes)==1:return True
    a,b=probes
    return (b['frame']==a['frame']+1 and
            all(abs(u-v)<1 for u,v in zip(a['box'],b['box'])))


def audit(final,reference,models,cues,source_sha,region):
    import cv2
    turns=questions(cues)
    if len(turns)<2 or not re.fullmatch('[0-9a-f]{64}',source_sha or ''):
        raise ValueError('缺少完整对谈证据')
    det=cv2.FaceDetectorYN.create(str(models[0]),'',(320,320),score_threshold=.80,nms_threshold=.3,top_k=5000)
    rec=cv2.FaceRecognizerSF.create(str(models[1]),'')
    def detect(im):
        det.setInputSize(im.shape[1::-1])
        found=det.detect(im)[1]
        return [] if found is None else found
    def score(a,b):
        return float(rec.match(a,b,cv2.FaceRecognizerSF_FR_COSINE))
    ref=cv2.imread(str(reference))
    targets=detect(ref)
    if len(targets)!=1:raise ValueError('参考图缺少唯一说话人')
    target=rec.feature(rec.alignCrop(ref,targets[0])).copy()
    cap=cv2.VideoCapture(str(final))
    rows=[]
    probes=[]
    try:
        fps=cap.get(cv2.CAP_PROP_FPS)
        expected=int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if (not 12<=fps<=60 or not 20*fps<=expected<=90*fps or
                abs(expected/fps-(cues[-1]['end']-cues[0]['start']))>.15):
            raise ValueError('对谈画面与原片时长不一致')
        while True:
            ok,im=cap.read()
            if not ok:break
            if im.shape[1]!=region['width'] or im.shape[0]<region['height'] or len(rows)>=expected:
                raise ValueError('对谈画框不匹配')
            people=detect(im)
            if len(people)==0 and im.mean()<55:
                rows.append(None)
                continue
            if len(people)==2 and len(probes)<2 and fps<len(rows)<expected-fps:
                checked=check_small_detection(im,people,detect)
                if checked:
                    primary,probe=checked
                    probes.append(dict(probe,frame=len(rows)))
                    if single_transient(probes,fps):
                        people=[primary]
            if len(people)!=1:raise ValueError(f'单人正反打镜头人数不一致，画面序号 {len(rows)}')
            f=people[0]
            x,y,w,h=map(float,f[:4])
            if not (min(w,h)>=96 and 0<=x<x+w<=region['width']
                    and .2*h<=y<y+1.04*h<=region['height']):
                raise ValueError('重新取景时未完整保留人物')
            feat=rec.feature(rec.alignCrop(im,f)).copy()
            rows.append((score(target,feat),feat))
    finally:
        cap.release()
    if len(rows)!=expected:raise ValueError('对谈解码不完整')
    proof=classify(rows,fps,turns,score)
    for check in probes:
        i=check['frame']
        if not any(r['start_frame']+.25*fps<i<r['end_frame']-.25*fps
                   for r in proof['roles'] if r['role'] in ('guest','participant')):
            raise ValueError('切镜边缘不能排除第二位参与者')
    proof['single_frame_rechecks']=probes
    proof.update(source_sha256=source_sha,media_sha256=hashlib.sha256(Path(final).read_bytes()).hexdigest(),
                 reference_sha256=hashlib.sha256(Path(reference).read_bytes()).hexdigest(),
                 engine='alternating_closeups_yunet_sface_per_frame_cpu')
    return proof
