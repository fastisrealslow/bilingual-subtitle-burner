"""Find continuous interview answers worth another read. No frame is approved here."""
import math
import time


def sample(src,reference,models,threshold,duration,*,limit=540,seconds=70,offset=0,marks=None):
    import cv2
    started=time.monotonic()
    detector=cv2.FaceDetectorYN.create(str(models[0]),'',(320,320),score_threshold=.80,
                                       nms_threshold=.3,top_k=5000)
    recognizer=cv2.FaceRecognizerSF.create(str(models[1]),'')
    def detect(frame):
        h,w=frame.shape[:2]
        scale=min(1,800/max(w,h))
        small=cv2.resize(frame,(round(w*scale),round(h*scale))) if scale<1 else frame
        detector.setInputSize((small.shape[1],small.shape[0]))
        _,found=detector.detect(small)
        if found is None:return []
        faces=found.copy()
        faces[:,:14]/=scale
        return faces
    ref=cv2.imread(str(reference))
    if ref is None:raise ValueError('参考照不可读')
    face=max(detect(ref),key=lambda f:f[2]*f[3])
    identity=recognizer.feature(recognizer.alignCrop(ref,face))
    cap=cv2.VideoCapture(str(src))
    try:
        fps=cap.get(cv2.CAP_PROP_FPS)
        if not 1<=fps<=120:raise ValueError('无法确认原始帧率')
        step=max(1.25,duration/limit)
        rows=[]
        n=-1
        for i in range(limit):
            when=(i+.5)*step
            if when>=duration or time.monotonic()-started>=seconds:break
            target=round((offset+when)*fps)
            if n<target-4*fps:
                if not cap.set(cv2.CAP_PROP_POS_FRAMES,target):break
                if offset and abs(cap.get(cv2.CAP_PROP_POS_FRAMES)-target)>.5:break
                n=target-1
            while n<target:
                if not cap.grab():return rows
                n+=1
            ok,frame=cap.retrieve()
            if not ok:break
            matched=False
            for f in detect(frame):
                if min(f[2],f[3])<96:continue
                feature=recognizer.feature(recognizer.alignCrop(frame,f))
                if float(recognizer.match(identity,feature,cv2.FaceRecognizerSF_FR_COSINE))>=threshold:
                    if marks is not None and not has_room(f,frame.shape,marks):continue
                    matched=True
                    break
            rows.append((round(n/fps,3),matched))
        return rows
    finally:
        cap.release()


def has_room(face,shape,marks):
    # Match the render preflight in original source coordinates. Passing a
    # sampled frame is only a hint for ranking complete transcript answers.
    from live_tracking import geometry_obstruction
    height,width=shape[:2]
    return geometry_obstruction(face,width,height,marks) is None


def stable_groups(cues,groups,samples,minimum,query):
    """Suggest intact original sentences; never use a preview as a cut point."""
    if len(samples)<3 or any(type(t) not in (int,float) or not math.isfinite(t)
                              or t<0 or type(ok) is not bool for t,ok in samples):
        return []
    steps=[b-a for (a,_),(b,_) in zip(samples,samples[1:])]
    if min(steps)<=0 or max(steps)>1.55:return []
    runs=[]
    start=None
    for i,(_,ok) in enumerate(samples):
        if ok and start is None:start=i
        if start is not None and (not ok or i==len(samples)-1):
            end=i if ok else i-1
            lo=samples[start][0];hi=samples[end][0]
            if hi-lo>=minimum:
                # A sample is not a sentence boundary. At most half a sample
                # interval may restore the first sentence of an existing run.
                # Do not infer a missing first sample or extend across a miss.
                margin=min(.75,(lo-samples[start-1][0])/2) if start else 0
                next_miss=samples[i][0] if not ok else None
                runs.append((lo,hi,margin,next_miss))
            start=None
    options=[]; extra=[]
    for lo,hi,margin,next_miss in runs:
        for group in groups:
            rows=[r for r in group if lo<=cues[r['start']]['start'] and cues[r['end']]['end']<=hi]
            if not rows or len(rows)==len(group):continue
            first=group.index(rows[0])
            if first and margin:
                preceding=group[first-1]
                a,b=cues[preceding['start']]['start'],cues[preceding['end']]['end']
                if (lo-margin<=a<lo<=b<=hi and preceding['end']+1==rows[0]['start']
                        and query(cues,[preceding,*rows])):
                    rows=[preceding,*rows]
            length=cues[rows[-1]['end']]['end']-cues[rows[0]['start']]['start']
            if length>=minimum and query(cues,rows):
                options.append((length,rows))
                continue
            # Recover one intact final sentence straddling the last hit,
            # strictly before an observed miss. This only asks the reader;
            # never trim at sample times or skip frame-by-frame validation.
            last=group.index(rows[-1])
            if next_miss is None or last+1>=len(group):continue
            final=group[last+1]
            a,b=cues[final['start']]['start'],cues[final['end']]['end']
            if not (final['start']==rows[-1]['end']+1 and a<=hi<b<next_miss and b-hi<=1.25):continue
            length=b-cues[rows[0]['start']]['start']
            if length>=minimum and query(cues,[*rows,final]):
                extra.append((length,[*rows,final]))
    chosen=[]
    # Keep both existing slots if already filled; extra windows are backfills.
    for _,rows in sorted(options,key=lambda x:-x[0])+sorted(extra,key=lambda x:-x[0]):
        if any(rows[0]['start']<=g[-1]['end'] and g[0]['start']<=rows[-1]['end'] for g in chosen):
            continue
        chosen.append(rows)
        if len(chosen)>=2:break
    return chosen


def preview_interval(cues, groups, duration):
    """Keep one contiguous scan and prefer complete, non-rejected answers."""
    if not 810 < duration <= 5400:
        return None
    intervals = []
    for rows in groups:
        if not rows:
            continue
        a = cues[rows[0]['start']]['start']
        b = cues[rows[-1]['end']]['end']
        if 0 <= a < b <= duration and b - a >= 20:
            intervals.append((a, b))
    if not intervals:
        return None
    # The overlapping reader windows must not cast multiple votes.
    merged = []
    for a,b in sorted(intervals):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0],max(merged[-1][1],b))
        else:
            merged.append((a,b))
    starts = {0.,duration-810}
    for a,b in merged:
        starts.update(max(0.,min(duration-810,t)) for t in (a-2,b-808,a,b-810))
    def score(t):
        return (sum(max(0,min(t+810,b)-max(a,t)) for a,b in merged),
                sum(t+1 <= a and b <= t+809 for a,b in intervals),-t)
    return max(starts,key=score),810


def try_sample(src,reference,models,threshold,duration,*,cues=(),groups=(),mark_probe=None):
    # Only the ordering of optional retries benefits from this probe.
    # A partial or unavailable preview never becomes a negative verdict.
    if not 60<=duration<=5400:return []
    try:
        offset,length=0,duration
        if duration>810:
            interval=preview_interval(cues,groups,duration)
            if not interval:return []
            offset,length=interval
        marks=()
        if mark_probe:
            try:
                marks=tuple(mark_probe(offset,length))
            except Exception:
                # Optional OCR failure cannot veto the original proposals.
                pass
        return sample(src,reference,models,threshold,length,offset=offset,marks=marks)
    except Exception:
        return []
