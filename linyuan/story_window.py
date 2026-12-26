"""Measured fixed-camera layouts for rechecking failed whole-answer windows."""
from pathlib import Path
import subprocess


def window(sha,width,height):
    # Coordinates refer to the decoded source, not a face template. The
    # close-up seat, borders, account and stage panels differ across masters.
    if (width,height)==(1278,720) and sha=='5d92a75ff73a360b6e1fe1b7332550e3af56299387157708dc59abd295c05354':
        return (10,0,736,502),[(1,1,164,76),(566,88,102,78)]
    if (width,height)==(1280,720) and sha=='803136a57d531d8615ba630acf5792ed09eb6e362b536501c80f9dfc1fc325d7':
        return (142,4,1008,480),[(946,1,233,149)]


def check(sample,crop,zones,detector):
    """Reject clipped faces and any camera crossing a proposed repair region."""
    import cv2
    import math
    x,y,w,h=crop
    cap=cv2.VideoCapture(str(sample))
    matched=seen=0
    try:
        expected=int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        while True:
            ok,frame=cap.read()
            if not ok:break
            seen+=1
            faces=detector(frame)
            if faces is None:continue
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
    finally:
        cap.release()
    if expected!=seen or seen<20 or matched<.90*seen:return
    return dict(samples=seen,people=matched,final_quality_approved=False)


def propose(directory,source,width,height,lo,hi,detector,has_text,logos):
    spec=window(source.get('source_sha256'),width,height)
    if not spec or source.get('passed') is not True:return
    sample=Path(directory)/'source-sample.mp4'
    if not sample.is_file():return
    crop,zones=spec
    x,y,w,h=crop
    track=check(sample,crop,zones,detector())
    if not track or abs(track['samples']/2-(hi-lo))>.51:return
    vf=','.join([f'delogo=x={a}:y={b}:w={c}:h={d}' for a,b,c,d in zones]+[f'crop={w}:{h}:{x}:{y}'])
    cleaned=Path(directory)/'fixed-context.mp4'
    subprocess.run(['ffmpeg','-nostdin','-loglevel','error','-y','-i',str(sample),
                    '-vf',vf,'-an','-c:v','libx264','-crf','18','-preset','ultrafast','-threads','2',
                    str(cleaned)],check=True,timeout=120)
    if has_text(cleaned,frames=12,strict=True) or logos(cleaned,frames=12,strict=True):return
    proof=dict(version=1,source_start=lo,source_end=hi,source_resolution=[width,height],
               crop_xywh=list(crop),source_sha256=source['source_sha256'],video_filter=vf,
               fixed_camera_check=track,corner_zones=zones,sampled_frames=12,
               external_logos_removed=True,old_subtitles_removed=True,passed=True,
               caption_layout='dedicated_footer_single_line_v1')
    return dict(clean_strategy='crop_delogo',clean_video_filter=vf,
                clean_output_resolution=dict(width=w,height=h),native_context_proof=proof,
                use_caption_footer=True)
