"""Find a fixed interview pane from the source, then verify it from frame zero."""
import math


def propose(cap, first, count, faces, score, threshold):
    """Later frames can locate a pane. They cannot vouch for any earlier face."""
    import cv2
    import numpy as np
    rows, edges = [], []
    paired = 0
    try:
        for offset in sorted({0, *[int(count*(i+.5)/12) for i in range(12)]}):
            cap.set(cv2.CAP_PROP_POS_FRAMES, first+offset)
            ok, frame = cap.read()
            if not ok:
                return None
            height, width = frame.shape[:2]
            found = [f for f in faces(frame) if min(f[2:4])>=80]
            targets = [f for f in found if score(frame,f)>=max(.45,threshold)]
            if len(targets)>1:
                return None
            if not targets:
                continue
            paired += len(found)>1
            rows.append(targets[0][:4])
            band = frame[height//4:3*height//4]
            edges.append(cv2.absdiff(band[:,1:],band[:,:-1]).max(2).mean(0))
        if paired<6 or len(rows)<10:
            return None
        x,y,w,h = np.array(rows,dtype=float).T
        centers = x+w/2
        if np.ptp(centers)>.10*width:
            return None
        # Two persistent vertical seams, outside every sampled face.
        strength=np.median(edges,axis=0)
        seams=np.flatnonzero(strength>18)+1
        left=seams[seams<x.min()-12]
        right=seams[seams>(x+w).max()+12]
        if not len(left) or not len(right):
            return None
        a,b=int(left[-1]),int(right[0])
        if b-a>width*.48 or b-a<272:
            return None
        # Stay inside both seams, clear of neighbouring captions and names.
        a=(a+9)//2*2
        b=(b-8)//2*2
        bottom=[]
        for i in (0,count//2,count-1):
            cap.set(cv2.CAP_PROP_POS_FRAMES,first+i)
            ok,frame=cap.read()
            if not ok:
                return None
            strip=frame[:,a:b]
            bottom.append(cv2.absdiff(strip[1:],strip[:-1]).max(2).mean(1))
        lines=np.flatnonzero(np.median(bottom,axis=0)>22)+1
        below=lines[lines>(y+h).max()+10]
        if not len(below):
            return None
        end=(int(below[0])-6)//2*2
        top=min(end-376,math.floor(min(y-.42*h)/2)*2)
        if top<0 or end-top>1.8*(b-a):
            return None
        crop=a,top,b-a,end-top
        active=fit(crop,(680,752))
        if active[0]<350 or active[1]<620:
            return None
        return crop
    finally:
        cap.set(cv2.CAP_PROP_POS_FRAMES,first)


def fit(box, output):
    """Maintain the source aspect ratio and 2x cap. Reserve the caption baseline."""
    w,h=box[2:]
    scale=min(2.,output[0]/w,(output[1]-112)/h)
    return tuple(int(v*scale/2)*2 for v in (w,h))


def extend(image, size, output):
    import cv2
    import numpy as np
    w,h=size
    picture=cv2.resize(image,size,interpolation=cv2.INTER_LANCZOS4)
    x=(output[0]-w)//2
    back=cv2.copyMakeBorder(picture,0,output[1]-h,x,output[0]-x-w,cv2.BORDER_REPLICATE)
    blur=cv2.resize(cv2.GaussianBlur(cv2.resize(back,(68,76),interpolation=cv2.INTER_AREA),
                                    (13,13),3),output,interpolation=cv2.INTER_LINEAR)
    # Feather only the margins, leaving the face and the top of the head untouched.
    alpha=np.minimum(np.arange(w),np.arange(w)[::-1])[None,:]
    alpha=np.clip(np.minimum(alpha,np.arange(h)[::-1,None])/10,0,1).astype('float32')[:,:,None]
    roi=blur[:h,x:x+w]
    roi[:]=picture*alpha+roi*(1-alpha)
    return blur


def portrait_core(image,box):
    x,y,w,h=box
    return image[y+h//4:y+3*h//4,x+w//4:x+3*w//4]


def stationary_match(image,face,plan):
    import cv2
    for box,patch in plan:
        if max(abs(a-b) for a,b in zip(face[:4],box))<=8:
            region=portrait_core(image,box)
            if region.shape==patch.shape and cv2.absdiff(region,patch).mean()<=9:return True
    return False



class BackgroundPlan(list):
    """Sparse face detections need stronger proof from the underlying pixels."""
    def __init__(self):
        super().__init__()
        self.sparse=[]


def fixed_patch(frames,box):
    import numpy as np
    import cv2
    patches=[portrait_core(f,box) for f in frames]
    if not patches or min(patches[0].shape[:2])<8:return
    ref=np.median(patches,axis=0).astype('uint8')
    if ref.std()<8 or any(cv2.absdiff(r,ref).mean()>6 for r in patches):return
    return ref



def direct_samples(cap,first,count,pane,faces,score,feature,threshold):
    """Take twelve fixed observations from this pane. No indirect samples are admitted."""
    import cv2
    x,y,w,h=pane
    result=[]
    try:
        for offset in sorted({int(count*(i+.5)/12) for i in range(12)}):
            cap.set(cv2.CAP_PROP_POS_FRAMES,first+offset)
            ok,image=cap.read()
            if not ok:return []
            region=image[y:y+h,x:x+w]
            found=[b for b in faces(region) if min(b[2:4])>=80]
            if len(found)!=1 or min(found[0][2:4])<96:continue
            direct=score(region,found[0])
            if max(.52,threshold)<=direct<=1.00001:
                result.append((offset,direct,feature(region,found[0]).copy()))
        return result
    finally:
        cap.set(cv2.CAP_PROP_POS_FRAMES,first)


def corroboration(direct,threshold,feature,anchors,similarity,fps):
    """Require two distinct, direct guest sightings separated by at least two seconds."""
    if not max(.363,threshold)<=direct<.45 or not fps>0:return
    matches=[]
    for offset,score,vector in anchors:
        if not .52<=score<=1.00001:continue
        measured=similarity(vector,feature)
        if .60<=measured<=1.00001:matches.append((offset,vector,measured))
    for i,(a,left,u) in enumerate(matches):
        for b,right,v in matches[i+1:]:
            if abs(b-a)<2*fps:continue
            cross=similarity(left,right)
            if .60<=cross<.9999:
                return dict(primary=round(direct,5),anchors=[a,b],similarities=[round(u,5),round(v,5)],
                            agreement=round(cross,5))


def confirmed(region,face,score,threshold,support):
    direct=score(region,face)
    if max(.45,threshold)<=direct<=1.00001:return True
    return bool(support and min(face[2:4])>=96 and support(region,face,direct))


def background_portrait(cap,first,count,pane,faces,score,threshold,support=None):
    # Fixed studio portraits are sometimes detected as a second copy of
    # the speaker. Require repeated, stationary, high-detail pixel patches.
    import cv2
    import numpy as np
    x,y,w,h=pane
    small=[];guests=[];sampled=[]
    try:
        for offset in sorted({0,*[int(count*(i+.5)/12) for i in range(12)]}):
            cap.set(cv2.CAP_PROP_POS_FRAMES,first+offset)
            ok,f=cap.read()
            if not ok:return
            region=f[y:y+h,x:x+w]
            sampled.append(region.copy())
            found=sorted(faces(region),key=lambda r:r[2]*r[3],reverse=True)
            if (not 1<=len(found)<=4 or min(found[0][2:4])<96
                    or not confirmed(region,found[0],score,threshold,support)):return
            guests.append(found[0][:4])
            for other in found[1:]:
                if max(other[2:4])>min(72,.40*min(found[0][2:4])):return
                box=tuple(map(int,other[:4]))
                a,b,u,v=box
                if min(u,v)<20 or a<4 or b<4 or a+u>w-4 or b+v>h-4:return
                track=next((xs for xs in small if max(abs(j-k) for j,k in zip(box,xs[0][0]))<=8),None)
                if track is None:
                    track=[]
                    small.append(track)
                track.append((box,region.copy(),offset))
        if not 1<=len(small)<=3 or np.ptp(np.asarray(guests)[:,:2],axis=0).max()<10:return
        plan=BackgroundPlan()
        for track in small:
            positions=[item[2] for item in track]
            if len(set(positions))<2:return
            box=tuple(map(int,np.median([item[0] for item in track],axis=0)))
            if len(set(positions))<4 or max(positions)-min(positions)<count*.6:
                ref=fixed_patch(sampled,box)
                if ref is None:return
                plan.append((box,ref))
                plan.sparse.append((box,ref))
                continue
            patches=[portrait_core(f,box) for _,f,_ in track]
            ref=np.median(patches,axis=0).astype('uint8')
            if ref.std()<8 or any(cv2.absdiff(r,ref).mean()>9 for r in patches):return
            plan.append((box,ref))
        return plan
    finally:
        cap.set(cv2.CAP_PROP_POS_FRAMES,first)


def live_guest(region,people,plan,score,threshold,support=None):
    # No erasing people, projecting identities across frames or synthesizing
    # pixels. A moving secondary face invalidates the entire proposal.
    for box,ref in getattr(plan,'sparse',()):
        import cv2
        if cv2.absdiff(portrait_core(region,box),ref).mean()>6:
            raise ValueError('固定分屏仍有未核验人物或活动背景')
    found=sorted(people,key=lambda f:f[2]*f[3],reverse=True)
    if (not 1<=len(found)<=1+len(plan) or min(found[0][2:4])<96
            or not confirmed(region,found[0],score,threshold,support)
            or any(max(f[2:4])>min(72,.40*min(found[0][2:4])) or not stationary_match(region,f,plan)
                   for f in found[1:])):
        raise ValueError('固定分屏仍有未核验人物或活动背景')
    return found[:1]

def paired_guest(image, observe, threshold):
    """Two live interview windows separated by a visible central divider."""
    import numpy as np
    h,w=image.shape[:2]
    mid=w//2
    if w<600 or h<=w:return
    both=observe(image)
    if len(both)!=2:return
    ordered=sorted(both,key=lambda pair:pair[0][0])
    if any(min(b[2:4])<max(96,w*.13) or b[0]<i*mid+5 or b[0]+b[2]>(i+1)*mid-5
           or b[1]<12 or b[1]+b[3]>h-8 for i,(b,_) in enumerate(ordered)):return
    left,right=[row[0] for row in ordered]
    top=int(min(left[1],right[1]))
    bottom=int(max(left[1]+left[3],right[1]+right[3]))
    band=image[top:bottom].astype('float32')
    line=band[:,mid-1:mid+2]
    if (line.std()>15 or any(np.abs(side-line.mean()).mean()<24
            for side in (band[:,mid-15:mid-8],band[:,mid+8:mid+15]))):return
    chosen=[]
    for i,(box,full) in enumerate(ordered):
        local=observe(image[:,i*mid:(i+1)*mid])
        if len(local)!=1:return
        b,score=local[0]
        if (min(b[2:4])<96 or max(abs(a-c) for a,c in zip(box[:4],
                (b[0]+i*mid,b[1],b[2],b[3])))>.20*min(box[2:4])):return
        if min(full,score)>=max(.45,threshold):
            chosen.append((i,list(map(int,box[:4])),round(min(full,score),4)))
        elif max(full,score)>=threshold:return
    if len(chosen)==1:return chosen[0]


def paired_verdict(reference, frames, original, models, threshold):
    """The sole face of an equal-width pane is compared twice on each original frame."""
    import cv2
    import numpy as np
    import hashlib
    from pathlib import Path
    if len(frames)!=6 or original.get('watermark_texts') or len(original['same_person_frames'])>=5:return original
    detector=cv2.FaceDetectorYN.create(str(models[0]),'',(320,320),score_threshold=.8,nms_threshold=.3,top_k=5000)
    rec=cv2.FaceRecognizerSF.create(str(models[1]),'')
    def boxes(im):
        detector.setInputSize(im.shape[1::-1])
        _,rows=detector.detect(im)
        return [] if rows is None else list(rows)
    ref=cv2.imread(str(reference))
    if ref is None:return original
    found=boxes(ref)
    if not found:return original
    anchor=rec.feature(rec.alignCrop(ref,max(found,key=lambda b:b[2]*b[3])))
    def observe(im):
        return [(b,float(rec.match(anchor,rec.feature(rec.alignCrop(im,b)),cv2.FaceRecognizerSF_FR_COSINE)))
                for b in boxes(im)]
    evidence=[];hashes=[];regions=[]
    for path in frames:
        im=cv2.imread(str(path))
        if im is None:return original
        row=paired_guest(im,observe,threshold)
        if not row or (evidence and row[0]!=evidence[0][0]):return original
        evidence.append(row)
        hashes.append(hashlib.sha256(Path(path).read_bytes()).hexdigest())
        regions.append(portrait_core(im,tuple(row[1])))
    if len(set(hashes))!=6:return original
    # Require movement in the speaker's own face region. The other pane or
    # changing captions cannot animate a stationary reference portrait.
    if (np.ptp([e[1][:2] for e in evidence],axis=0).max()<8
            or max(cv2.absdiff(cv2.resize(r,(64,64)),cv2.resize(regions[0],(64,64))).mean()
                   for r in regions[1:])<8):return original
    return dict(original,same_person_frames=list(range(1,7)),different_person_frames=[],
                uncertain_frames=[],match_fraction=1.,best_cover_frame=max(range(6),key=lambda i:evidence[i][2])+1,
                confidence=min(.99,.75+max(0,min(e[2] for e in evidence)-threshold)*1.5),
                primary_scope='fixed_equal_interview_pane',direct_reason=original.get('reason'),
                reason='对称双人分屏，全画面和同侧独立窗口逐帧核验均通过 6/6',
                paired_guest=dict(samples=evidence,frame_sha256=hashes))


def clean_pane(pane, face, width, height, exclusions, output=(680,752)):
    """Fit a single window inside the guest pane, never translate into another pane."""
    from live_tracking import avoid_overlays
    boxes={pane}
    for mark in exclusions:
        a,b,c,d=(round(v*s,6) for v,s in zip(mark,(width,height,width,height)))
        keep=set()
        for x,y,w,h in boxes:
            if x>=c or y>=d or x+w<=a or y+h<=b:
                keep.add((x,y,w,h))
                continue
            left=math.ceil((c+4)/2)*2
            right=math.floor((a-4)/2)*2
            top=math.ceil((d+4)/2)*2
            bottom=math.floor((b-4)/2)*2
            for box in ((left,y,x+w-left,h),(x,y,right-x,h),
                        (x,top,w,y+h-top),(x,y,w,bottom-y)):
                if box[2]<256 or box[3]<376:continue
                active=fit(box,output)
                if active[0]<350 or active[1]<620:continue
                try:
                    if avoid_overlays(box,face,width,height,[mark])==box:keep.add(box)
                except ValueError:
                    continue
        if not keep or len(keep)>64:raise ValueError('分屏与来源标记重叠')
        boxes=keep
    def preference(r):
        x,y,w,h=r
        fx,fy,fw,fh=map(float,face[:4])
        # Spare head and jaw room is more useful than a few extra pixels
        # of backdrop. Only compare boxes inside the original shot.
        reserve=min((fx-x)/fw,(x+w-fx-fw)/fw,(fy-y)/fh-.22,(y+h-fy-fh)/fh)
        return (-min(.15,reserve),-w*h,r)
    for box in sorted(boxes,key=preference):
        if avoid_overlays(box,face,width,height,exclusions)==box:return box
    raise ValueError('分屏与来源标记重叠')


def dual_portrait(cap, first, count, faces, score, threshold):
    """Measure the verified guest's own side of a native vertical call."""
    import cv2
    def observe(image):
        return [(b,score(image,b)) for b in faces(image)]
    rows=[]
    try:
        for i in range(6):
            cap.set(cv2.CAP_PROP_POS_FRAMES,first+int(count*(i+1)/7))
            ok,frame=cap.read()
            if not ok:return
            h,w=frame.shape[:2]
            row=paired_guest(frame,observe,threshold)
            if not row or rows and row[0]!=rows[0][0]:return
            rows.append(row)
        x=(w//2+9)//2*2 if rows[0][0] else 8
        width=(w//2-16)//2*2
        height=int(width*1.36)//2*2
        if width<316 or height<376:return
        y=int(min(b[1]-.84*b[3] for _,b,_ in rows))//2*2
        if y<0 or y+height>h:return
        if any(b[0]<x+8 or b[0]+b[2]+8>x+width or b[1]+b[3]+12>y+height for _,b,_ in rows):return
        return x,y,width,height
    finally:
        cap.set(cv2.CAP_PROP_POS_FRAMES,first)


def portrait_preview(src,start,duration,reference,models,threshold):
    import cv2
    from live_tracking import frame_interval
    detector=cv2.FaceDetectorYN.create(str(models[0]),'',(320,320),score_threshold=.80,nms_threshold=.3,top_k=5000)
    rec=cv2.FaceRecognizerSF.create(str(models[1]),'')
    def detect(image):
        h,w=image.shape[:2]
        scale=min(1,960/max(w,h))
        small=cv2.resize(image,(round(w*scale),round(h*scale))) if scale<1 else image
        detector.setInputSize(small.shape[1::-1])
        _,boxes=detector.detect(small)
        if boxes is None:return []
        boxes[:,:14]/=scale
        return list(boxes)
    ref=cv2.imread(str(reference))
    refs=detect(ref) if ref is not None else []
    if not refs:return
    identity=rec.feature(rec.alignCrop(ref,max(refs,key=lambda f:f[2]*f[3])))
    def score(image,face):
        return float(rec.match(identity,rec.feature(rec.alignCrop(image,face)),cv2.FaceRecognizerSF_FR_COSINE))
    cap=cv2.VideoCapture(str(src))
    try:
        first,count=frame_interval(start,duration,cap.get(cv2.CAP_PROP_FPS),round(cap.get(cv2.CAP_PROP_FRAME_COUNT)))
        return dual_portrait(cap,first,count,detect,score,threshold)
    finally:
        cap.release()


def clear_caption_band(original,output,tracking,region,caption_top,*,plain=False):
    """Fit a real, continuous guest shot above the captions without cropping the face."""
    import cv2
    import subprocess
    from pathlib import Path
    size=(region['width'],region['height'])
    framing=tracking.get('framing') or {}
    available=caption_top-region['y']-8
    if (size!=(680,752) or not 620<=available<752 or not tracking.get('passed')
            or tracking.get('mode') or framing.get('fixed_panel') or framing.get('caption_fit')
            or tracking.get('matched_ratio',0)<.8 or not tracking.get('frames')
            or not tracking['frames']==tracking.get('encoded_frames')==tracking.get('decoded_frames')):
        raise ValueError('真人窗口无法在不裁切人物的前提下留出字幕带')
    h=available//2*2
    w=round(h*size[0]/size[1]/2)*2
    info=cv2.VideoCapture(str(original))
    try:
        fps=info.get(cv2.CAP_PROP_FPS)
        if (not 1<=fps<=120 or info.get(cv2.CAP_PROP_FRAME_COUNT)!=tracking['frames']
                or (info.get(cv2.CAP_PROP_FRAME_WIDTH),info.get(cv2.CAP_PROP_FRAME_HEIGHT))!=size):
            raise ValueError('真人窗口原始帧数或尺寸不一致')
    finally:
        info.release()
    # The input is the verified silent plate. Keep every frame and timestamp.
    filters=(f'scale={w}:{h}:flags=lanczos,setsar=1,split=2[fg][bg];'
             f'[bg]scale=68:76,gblur=sigma=3,scale=680:752[base];'
             f'[base][fg]overlay=(W-w)/2:0,setsar=1')
    if plain:
        filters=(f'scale={w}:{h}:flags=lanczos,setsar=1,'
                 'pad=680:752:(ow-iw)/2:0:color=0x101c2b')
    try:
        subprocess.run(['ffmpeg','-v','error','-y','-i',str(original),'-an','-filter_complex',filters,
                        '-fps_mode','passthrough','-c:v','libx264','-preset','veryfast','-crf','17',
                        '-pix_fmt','yuv420p',str(output)],check=True,timeout=240)
        final=cv2.VideoCapture(str(output))
        try:
            if (not final.isOpened() or final.get(cv2.CAP_PROP_FRAME_COUNT)!=tracking['frames']
                    or abs(final.get(cv2.CAP_PROP_FPS)-fps)>.001):
                raise ValueError('字幕避让前后时间轴不一致')
        finally:
            final.release()
    except BaseException:
        Path(output).unlink(missing_ok=True)
        raise
    framing['caption_fit']=dict(active_size=[w,h],output_size=list(size),source_frames=tracking['frames'],
                                verified_frames=tracking['frames'],method='uniform_caption_clearance')
    if plain:framing['caption_fit']['background']='plain'


def caption_retry(tracking,region,top,error):
    """Only refit a fully tracked, moving guest after the usual refit fails."""
    if not str(error).startswith('画内字幕在第 ') or '个抽检帧可能遮住人物面部' not in str(error):return
    current=(tracking.get('framing') or {}).get('caption_fit') or {}
    frames=tracking.get('frames')
    if (tracking.get('passed') is not True or tracking.get('mode') or not frames
            or any(tracking.get(k)!=frames for k in ('encoded_frames','decoded_frames','matched_frames'))
            or tracking.get('other_face_frames') or (region.get('width'),region.get('height'))!=(680,752)
            or current.get('method')!='uniform_caption_clearance' or current.get('background')
            or current.get('verified_frames')!=frames or current.get('source_frames')!=frames
            or current.get('output_size')!=[680,752] or top-region['y']<632):return
    from copy import deepcopy
    fresh=deepcopy(tracking)
    proof=fresh['framing'].pop('caption_fit')
    fresh['framing']['prior_caption_fit']=dict(proof,objection=str(error))
    return fresh


def verify_empty_footer(plate,tracking,region,caption_top):
    """Require a real blank gap on every decoded frame of the neutral fit."""
    import cv2
    import hashlib
    from pathlib import Path
    fit=tracking['framing']['caption_fit']
    width,height=fit['active_size']
    top=caption_top-region['y']
    frames=tracking['frames']
    if not (fit.get('background')=='plain' and fit.get('method')=='uniform_caption_clearance'
            and tracking.get('passed') is True and frames==tracking.get('matched_frames')
            and frames==fit.get('verified_frames')==fit.get('source_frames') and frames>0
            and (region['width'],region['height'])==(680,752)
            and 620<=height<=top-12 and 0<top<752 and abs(width-height*680/752)<=1):
        raise ValueError('缺少连续原画及字幕留白实测证据')
    cap=cv2.VideoCapture(str(plate))
    try:
        for i in range(frames):
            ok,image=cap.read()
            if not ok or image.shape!=(752,680,3):raise ValueError('字幕留白复核缺帧')
            # Four rows at the resampling boundary may contain compression
            # noise. The remaining eight rows and the entire caption area
            # must contain only the known pad colour, never source pixels.
            rows=image[height+4:]
            if cv2.countNonZero(cv2.inRange(rows,(31,16,4),(55,40,28)))!=rows.shape[0]*680:
                raise ValueError('字幕带内存在非留白画面')
        if cap.read()[0]:raise ValueError('字幕留白复核发现多余帧')
    finally:
        cap.release()
    return dict(frames=frames,top=top,solid_from=height+4,
                sha256=hashlib.sha256(Path(plate).read_bytes()).hexdigest())

class PoseInterval:
    """Verify brief pose changes against two independent direct source observations.

    Every face in the interval must match BOTH references. Never promote an
    intermediate measurement to an anchor or count it as a primary match.
    An unresolved interval invalidates the render, including at EOF.
    """
    def __init__(self, fps, count, similarity):
        self.fps = fps
        self.limit = min(count // 100, int(fps / 3))
        self.similarity = similarity
        self.left = self.previous = None
        self.pending = []
        self.proof = []

    def finish(self):
        if self.pending:
            raise ValueError(f'固定分屏第{self.pending[0][0]}帧缺少双侧身份凭据')
        self.left = self.previous = None

    def observe(self, n, box, direct, feature, cut, need):
        if cut or box is None or min(box[2:4]) < 96 or not 0 <= direct <= 1.00001:
            self.finish()
            return False
        point = (n, direct, feature, tuple(map(float, box[:4])))
        if self.previous:
            k, _, v, (x, y, w, h) = self.previous
            a, b, c, d = point[3]
            overlap = max(0, min(a+c, x+w)-max(a, x)) * max(0, min(b+d, y+h)-max(b, y))
            if (k+1 != n or n-self.left[0] > self.fps*.75
                    or overlap < .72 * (w*h+c*d-overlap)
                    or not .72 <= self.similarity(v, feature) <= 1.00001):
                self.finish()
        if direct >= .52:
            if self.pending:
                k, score, ref, _ = self.left
                agreement = self.similarity(ref, feature)
                if not .72 <= agreement < .9999:
                    self.finish()
                for j, raw, vec, _ in self.pending:
                    l = self.similarity(ref, vec)
                    r = self.similarity(feature, vec)
                    if not (.55 <= l <= 1.00001 and .55 <= r <= 1.00001 and l+r >= 1.2):
                        self.finish()
                    self.proof.append(dict(frame=j, primary=round(raw, 5),
                        anchors=[k, n], direct_scores=[round(score, 5), round(direct, 5)],
                        similarities=[round(l, 5), round(r, 5)], agreement=round(agreement, 5)))
                self.pending.clear()
            self.left = point
        if self.left is None:
            return False
        self.previous = point
        if need:
            if len(self.pending)+len(self.proof) >= self.limit or direct >= .45:
                return False
            self.pending.append(point)
        return need
