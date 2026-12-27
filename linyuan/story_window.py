"""Measured fixed-camera layouts for rechecking failed whole-answer windows."""
from pathlib import Path
import re
import subprocess


STAGE='c999632b30f21d1d066b2eb7b70faf64e9719623646bfa3fd0b72c57db75ec9d'


def window(sha,width,height):
    if (width,height)==(1280,626) and sha==STAGE:
        # Keep the summit credit intact. The guest's head crosses its left
        # edge. Only the separate date and outer masthead are treated.
        return (214,16,972,568),[(207,15,145,102),(946,74,249,56)]
    # Coordinates refer to the decoded source, not a face template. The
    # close-up seat, borders, account and stage panels differ across masters.
    if (width,height)==(1278,720) and sha=='5d92a75ff73a360b6e1fe1b7332550e3af56299387157708dc59abd295c05354':
        return (10,0,736,502),[(1,1,164,76),(566,88,102,78)]
    if (width,height)==(1280,720) and sha=='803136a57d531d8615ba630acf5792ed09eb6e362b536501c80f9dfc1fc325d7':
        return (116,4,1010,568),[(946,1,233,149)]


def check(sample,crop,zones,detector,*,stage=False):
    """Reject clipped faces and any camera crossing a proposed repair region."""
    import cv2
    import math
    x,y,w,h=crop
    cap=cv2.VideoCapture(str(sample))
    matched=seen=0
    visible=[]
    try:
        expected=int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        while True:
            ok,frame=cap.read()
            if not ok:break
            seen+=1
            faces=detector(frame)
            if faces is None:faces=[]
            has_face=False
            for face in faces:
                u,v,a,b=map(float,face[:4])
                if not all(map(math.isfinite,(u,v,a,b))):return
                if min(a,b)<40:continue
                if not (x<=u and u+a<=x+w and y<=v-.20*b and v+1.04*b<=y+h):return
                if any(l<u+a+8 and l+cw>u-8 and t<v+b+4 and t+ch>v-.22*b
                       for l,t,cw,ch in zones):return
                has_face=True
            matched+=int(has_face)
            visible.append(has_face)
    finally:
        cap.release()
    if expected!=seen or seen<20:return
    if stage:
        # Permit an opening or closing audience shot, never a missing guest
        # in the middle of an answer.
        if matched<.75*seen or not all(visible[seen//5:-max(1,seen//5)]):return
    elif matched<.90*seen:return
    return dict(samples=seen,people=matched,final_quality_approved=False)


def measured_window(width,height,marks):
    """Try one wide two-seat crop above the usual lower third. Every
    candidate still needs full face tracks and a second, strict OCR pass.
    """
    if height<600 or not 1.45<=width/height<=2.1:return
    h=int(height*.79)//2*2
    w=min(width,round(h*8/9)*2)//2*2
    x=(width-w)//4*2
    if w<800 or h<470:return
    zones=[]
    for l,t,r,b in marks:
        if not (0<=l<r<=1 and 0<=t<b<=1):return
        if t*height>=h+.01*height:continue
        if b>.22 or not (r<=.24 or l>=.76):return
        left=max(1,int(l*width)-int(width*.012))
        top=max(1,int(t*height)-int(height*.02))
        right=min(width-2,int(r*width)+int(width*.012))
        bottom=min(height-2,int(b*height)+int(height*.02))
        # Join adjacent lines of the same corner inscription.
        for a,c,d,e in zones[:]:
            if a>right or c>bottom or d<left or e<top:continue
            zones.remove((a,c,d,e))
            left,top,right,bottom=min(a,left),min(c,top),max(d,right),max(e,bottom)
        zones.append((left,top,right,bottom))
    # An icon often adjoins a two-line corner credit on the inside.
    # Reserve at most one adjacent square, constrained by the face track.
    if len(zones)==1:
        a,b,c,d=zones[0]
        right_side=a>width/2
        if d-b>.14*height and c-a>.08*width:
            pad=min(int(.07*width),int(.65*(d-b)))
            if right_side:a-=pad
            else:c+=pad
            zones=[(a,b,c,d)]
        shift=min(x,int(.015*width)//2*2)
        x+=-shift if right_side else shift
    # This proposal already removes both side strips. Only marks inside
    # the actual output can require repair. Keep the full padded rectangle
    # even for a one-pixel overlap and recheck the rendered crop as usual.
    zones=[(a,b,c-a,d-b) for a,b,c,d in zones if a<x+w and c>x]
    if len(zones)>2 or sum(c*d for a,b,c,d in zones)>.05*width*height:return
    return (x,int(.006*height)//2*2,w,h),zones


def conference_window(width,height,marks):
    """Try a central landscape view between a header and a ticker.

    A large seated speaker can extend below the conventional lower third.
    Keep more height, exclude side graphics and give captions their own row.
    No inpainting. Require the full face track and clean encoded frames.
    """
    if not marks or height<640 or not 1.6<=width/height<=1.95:return
    if any(not (0<=l<r<=1 and 0<=t<b<=1 and (r<=.20 or l>=.80))
           for l,t,r,b in marks):return
    lower=[l for l,t,r,b in marks if t>=.80]
    if not lower:return
    y=int(height/8)//2*2
    h=int(height*13/16)//2*2
    w=round(h*.64)*2
    # Bias slightly away from the side with the lower branding.
    side=int(all(l>=.80 for l in lower))-int(all(l<.20 for l in lower))
    x=(width-w)//4*2-side*(int(width/320)//2*2)
    if any(l*width<x+w and r*width>x and t*height<y+h and b*height>y
           for l,t,r,b in marks):return
    return (x,y,w,h),[]


def closeup_window(width,height,marks):
    """Reserve a separate brand band for native cameras with little headroom.

    Keep the source's entire top edge in the chosen window. The band is the
    same solid color as the dedicated subtitle footer, never invented hair,
    mirror padding or enlarged pixels. No banners on a face.
    """
    if height<640 or not 1.60<=width/height<=1.95:return
    h=int(height*.75)//2*2
    w=round(h*8/9)*2
    top=[]
    for l,t,r,b in marks:
        if not 0<=l<r<=1 or not 0<=t<b<=1:return
        if t>=.77:continue
        if b>.20 or not (r<=.20 or l>=.80):return
        top.append((l,t,r,b))
    if not top or len(top)>4:return
    right=all(l>=.80 for l,t,r,b in top)
    if not right and not all(r<=.20 for l,t,r,b in top):return
    x=(width-w)//2*2 if right else 0
    a=max(1,int(min(r[0] for r in top)*width-.015*width))
    b=max(1,int(min(r[1] for r in top)*height-.028*height))
    c=min(width-2,int(max(r[2] for r in top)*width+.018*width))
    d=min(height-2,int(max(r[3] for r in top)*height+.028*height))
    # OCR sees the two rows of text but may miss the adjacent graphic.
    # Keep one square at the inside edge, within the same total area cap.
    if (len(top)>=2 and min(r[3] for r in top)<=max(r[1] for r in top)
            and d-b>=.14*height and c-a>=.08*width):
        pad=min(.07*width,1.14*(max(r[3] for r in top)-min(r[1] for r in top))*height)
        a=max(1,int(min(r[0] for r in top)*width-(pad if right else .009*width)))
        c=min(width-2,int(max(r[2] for r in top)*width+(.009*width if right else pad)))
        b=max(1,int(min(r[1] for r in top)*height-.014*height))
        d=min(height-2,int(max(r[3] for r in top)*height+.014*height))
    if (c-a)*(d-b)>.05*w*h:return
    return (x,0,w,h),[(a,b,c-a,d-b)],round(height*.064)*2


def closeup_track(sample,crop,zones,detector,band):
    """Require a complete detected face in the ORIGINAL at every sample."""
    import cv2
    import math
    x,y,w,h=crop
    cap=cv2.VideoCapture(str(sample))
    count=tight=0
    minimum=h
    try:
        expected=int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        while True:
            ok,image=cap.read()
            if not ok:break
            count+=1
            found=detector(image)
            if found is None or not len(found):return
            leads=0
            for face in found:
                u,v,a,b=map(float,face[:4])
                if not all(map(math.isfinite,(u,v,a,b))):return
                if min(a,b)<40:continue
                if not (x<=u and u+a<=x+w and v>=0 and v+1.08*b<=h):return
                if any(l<u+a+10 and l+cw>u-10 and t<v+b+6 and t+ch>v-.24*b
                       for l,t,cw,ch in zones):return
                if b<.35*h:continue
                leads+=1
                if len(face)<14 or not (.20*w<=u+a/2-x<=.80*w and v+band>=.22*b):return
                eyes=[float(face[i]) for i in (5,7)]
                lips=[float(face[i]) for i in (11,13)]
                if not (v+.20*b<min(eyes)<=max(eyes)<min(lips)<=max(lips)<v+b):return
                if any(not max(x,u-.02*a)<float(face[i])<min(x+w,u+1.02*a) for i in (4,6,8,10,12)):return
                minimum=min(minimum,v)
                tight+=int(v<.20*b)
            if leads!=1:return
    finally:
        cap.release()
    if count!=expected or count<20 or tight<count*.5:return
    return dict(samples=count,people=count,source_min_top_px=minimum,
                top_brand_band_px=band,tight_frames=tight,final_quality_approved=False)


def propose(directory,source,width,height,lo,hi,detector,has_text,logos):
    # New masters and previously reviewed interviews take the same route.
    # Existing verified layouts remain a fallback. The summit camera has a
    # separate moving-microphone check and must never skip it.
    args=(directory,source,width,height,lo,hi,detector,has_text,logos)
    legacy=window(source.get('source_sha256'),width,height)
    if source.get('source_sha256')!=STAGE:
        try:
            candidate=_attempt(*args)
        except (ValueError, OSError, subprocess.SubprocessError):
            if not legacy:raise
            candidate=None
        if candidate:return candidate
    if legacy:
        return _attempt(*args,spec=legacy)


def _attempt(directory,source,width,height,lo,hi,detector,has_text,logos,*,seat_only=False,spec=None):
    measured=False
    if (source.get('passed') is not True or not isinstance(source.get('source_sha256'),str)
            or not re.fullmatch('[a-f0-9]{64}',source['source_sha256'])):return
    sample=Path(directory)/'source-sample.mp4'
    if not sample.is_file():return
    track=None
    band=0
    if not spec:
        import cv2
        cap=cv2.VideoCapture(str(sample))
        try:
            if (cap.get(3),cap.get(4))!=(width,height) or abs(cap.get(5)-2)>.01:return
        finally:
            cap.release()
        marks=logos(sample,frames=12,strict=True)
        if marks is None:return
        spec=None if seat_only else measured_window(width,height,marks)
        if spec:
            track=check(sample,*spec,detector())
            measured=bool(track)
        if not track:
            import story_seat
            seat=story_seat.propose(sample,width,height,marks,detector(),logos)
            if seat:spec,track=seat
        if seat_only and not track:return
        if not track:
            close=closeup_window(width,height,marks)
            if close:
                crop,zones,band=close
                track=closeup_track(sample,crop,zones,detector(),band)
                spec=crop,zones
        if not track:
            band=0
            spec=conference_window(width,height,marks)
            if not spec:return
            track=check(sample,*spec,detector())
            if not track:return
    crop,zones=spec
    x,y,w,h=crop
    stage=source.get('source_sha256')==STAGE
    if not track:track=check(sample,crop,zones,detector(),stage=stage)
    if not track or abs(track['samples']/2-(hi-lo))>.51:return
    vf=','.join([f'delogo=x={a}:y={b}:w={c}:h={d}' for a,b,c,d in zones]+[f'crop={w}:{h}:{x}:{y}'])
    if band:vf+=f',pad={w}:{h+band}:0:{band}:color=0x101c2b'
    cleaned=Path(directory)/'fixed-context.mp4'
    subprocess.run(['ffmpeg','-nostdin','-loglevel','error','-y','-i',str(sample),
                    '-vf',vf,'-an','-c:v','libx264','-crf','18','-preset','ultrafast','-threads','2',
                    str(cleaned)],check=True,timeout=120)
    evidence={}
    if has_text(cleaned,frames=12,strict=True,**({'mic':evidence} if stage else {})) or logos(cleaned,frames=12,strict=True):
        if measured:
            return _attempt(directory,source,width,height,lo,hi,detector,has_text,logos,seat_only=True)
        return
    proof=dict(version=1,source_start=lo,source_end=hi,source_resolution=[width,height],
               crop_xywh=list(crop),source_sha256=source['source_sha256'],video_filter=vf,
               fixed_camera_check=track,corner_zones=zones,sampled_frames=12,
               external_logos_removed=True,old_subtitles_removed=True,passed=True,
               caption_layout='dedicated_footer_single_line_v1')
    if band:
        proof.update(brand_band_px=band,source_pixels_xywh=[0,band,w,h])
        h+=band
    if stage:
        if not evidence.get('moving_flag'):return
        proof.update(stage_prop=evidence)
    return dict(clean_strategy='crop_delogo',clean_video_filter=vf,
                clean_output_resolution=dict(width=w,height=h),native_context_proof=proof,
                use_caption_footer=True)


def physical_flag(samples,kept,evidence):
    """Only remove detections printed on the moving red microphone flag
    from the subtitle histogram. The text remains visible in the footage.
    """
    import cv2
    import numpy as np
    flags=[]
    for i,s in enumerate(samples):
        image=s['frame']
        h,w=image.shape[:2]
        hsv=cv2.cvtColor(image,cv2.COLOR_BGR2HSV)
        red=(hsv[:,:,1]>115)&(hsv[:,:,2]>95)&((hsv[:,:,0]<9)|(hsv[:,:,0]>163))
        mask=cv2.morphologyEx(red.astype(np.uint8),cv2.MORPH_CLOSE,np.ones((5,5),np.uint8))
        contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        candidates=[]
        for c in contours:
            x,y,cw,ch=cv2.boundingRect(c)
            if not (.05*w<x and x+cw<.68*w and .60*h<y and y+ch<.99*h
                    and .11*w<cw<.20*w and .10*h<ch<.20*h):continue
            center,(a,b),angle=cv2.minAreaRect(c)
            if min(a,b)<=0 or not 1.6<max(a,b)/min(a,b)<3.7:continue
            if not cv2.contourArea(c)>.60*a*b:continue
            tilt=(angle+45)%90-45  # OpenCV can return negative angles
            if abs(tilt)>30:continue
            candidates.append((i,center,tilt,cv2.convexHull(c)))
        if len(candidates)==1:flags.extend(candidates)
    if (len(flags)<6 or np.ptp([t[1][0] for t in flags])<.1*w
            or np.ptp([t[2] for t in flags])<6):return kept
    result=list(kept)
    proof=[]
    for i,center,angle,hull in flags:
        result[i]=[]
        for box in kept[i]:
            points=np.float32(box).reshape(-1,2)
            # A subtitle line extending outside the physical panel stays.
            if (np.ptp(points[:,0])<.21*w and np.ptp(points[:,1])<.18*h
                    and cv2.pointPolygonTest(hull,tuple(map(float,points.mean(axis=0))),False)>0
                    and all(cv2.pointPolygonTest(hull,tuple(map(float,p)),True)>-.036*w for p in points)):
                proof.append(dict(frame=i,center=center,angle=angle,box=points.tolist()))
            else:result[i].append(box)
    if len({r['frame'] for r in proof})<4:return kept
    evidence.update(moving_flag=proof,samples=len(samples),final_quality_approved=False)
    return result


def fresh_interval(src,directory,source,width,height,lo,hi,detector,has_text,logos):
    """An over-wide cached mother may have no interval samples at all."""
    if not source.get('passed') or not 0<=lo<hi:return
    directory=Path(directory)
    directory.mkdir(parents=True,exist_ok=True)
    subprocess.run(['ffmpeg','-nostdin','-loglevel','error','-y','-ss',str(lo),
                    '-i',str(src),'-t',str(hi-lo),'-vf','fps=2','-an','-c:v','libx264',
                    '-preset','ultrafast','-crf','23','-threads','2',
                    str(directory/'source-sample.mp4')],check=True,timeout=180)
    return propose(directory,source,width,height,lo,hi,detector,has_text,logos)
