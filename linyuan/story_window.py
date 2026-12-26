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
    zones=[(a,b,c-a,d-b) for a,b,c,d in zones]
    if len(zones)>2 or sum(c*d for a,b,c,d in zones)>.05*width*height:return
    return (x,int(.006*height)//2*2,w,h),zones


def propose(directory,source,width,height,lo,hi,detector,has_text,logos):
    spec=window(source.get('source_sha256'),width,height)
    if (source.get('passed') is not True or not isinstance(source.get('source_sha256'),str)
            or not re.fullmatch('[a-f0-9]{64}',source['source_sha256'])):return
    sample=Path(directory)/'source-sample.mp4'
    if not sample.is_file():return
    if not spec:
        import cv2
        cap=cv2.VideoCapture(str(sample))
        try:
            if (cap.get(3),cap.get(4))!=(width,height) or abs(cap.get(5)-2)>.01:return
        finally:
            cap.release()
        marks=logos(sample,frames=12,strict=True)
        if marks is None:return
        spec=measured_window(width,height,marks)
        if not spec:return
    crop,zones=spec
    x,y,w,h=crop
    stage=source.get('source_sha256')==STAGE
    track=check(sample,crop,zones,detector(),stage=stage)
    if not track or abs(track['samples']/2-(hi-lo))>.51:return
    vf=','.join([f'delogo=x={a}:y={b}:w={c}:h={d}' for a,b,c,d in zones]+[f'crop={w}:{h}:{x}:{y}'])
    cleaned=Path(directory)/'fixed-context.mp4'
    subprocess.run(['ffmpeg','-nostdin','-loglevel','error','-y','-i',str(sample),
                    '-vf',vf,'-an','-c:v','libx264','-crf','18','-preset','ultrafast','-threads','2',
                    str(cleaned)],check=True,timeout=120)
    evidence={}
    if has_text(cleaned,frames=12,strict=True,**({'mic':evidence} if stage else {})) or logos(cleaned,frames=12,strict=True):return
    proof=dict(version=1,source_start=lo,source_end=hi,source_resolution=[width,height],
               crop_xywh=list(crop),source_sha256=source['source_sha256'],video_filter=vf,
               fixed_camera_check=track,corner_zones=zones,sampled_frames=12,
               external_logos_removed=True,old_subtitles_removed=True,passed=True,
               caption_layout='dedicated_footer_single_line_v1')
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
