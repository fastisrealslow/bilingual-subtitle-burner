"""Last-resort native landscape shot, measured on the rejected interval.

Never alters the source pixels inside the crop. A narrow strip in the existing
footer colour can give a tight camera breathing room without inventing hair.
Only proposals leave this module. The normal renderer checks the actual video.
"""
from pathlib import Path
import json
import math
import re
import subprocess


def recoverable(error):
    message=str(error)
    return (message.startswith('原画无法通过真人画面清理门禁') or
            re.fullmatch(r'整段取景预检：源 [0-9]+\.[0-9]+s，(?:原始画面不足以保留完整人脸及头顶余量|'
                         r'来源角标覆盖必须保留的人脸或头顶区域|逐帧取景：来源角标无法避开且保留完整人脸，须换取景或素材)',
                         message) is not None)


def _even(x):
    return int(x)//2*2


def windows(width,height,marks,samples):
    """Find a single stable shot that preserves all people, including the host."""
    if (height<600 or not 1.45<=width/height<=2.1 or len(samples)<20
            or not marks or any(len(t)!=4 for t in marks)):
        return
    if any(not (0<=l<r<=1 and 0<=t<b<=1) for l,t,r,b in marks):
        return
    top=[(l,t,r,b) for l,t,r,b in marks if t<.3]
    if not top or any(b>.23 or not (r<=.25 or l>=.75) for l,t,r,b in top):
        return
    # An OCR rectangle only covers the lettering. Reserve the adjacent icon
    # as well. For a corner logo over a panel prefer removing the whole side.
    left=max([r for l,t,r,b in top if r<=.25] or [0])
    right=min([l for l,t,r,b in top if l>=.75] or [1])
    faces=[]
    visible=0
    for group in samples:
        if not group:continue
        visible+=1
        for face in group:
            if len(face)<14 or not all(math.isfinite(z) for z in face[:14]):return
            x,y,w,h=face[:4]
            if min(w,h)<40 or min(x,y)<0 or x+w>width or y+h>height:return
            eyes=face[5:8:2];lips=face[11:14:2]
            if not (y+.15*h<min(eyes)<=max(eyes)<min(lips)<=max(lips)<y+h):return
            # In profile, the measured nose can project beyond the face box.
            # Enlarge the protected region instead of dropping the landmark.
            points=face[4:14:2]
            if any(not 0<z<width for z in points) or not y<face[9]<y+h:return
            x1=min(x,*points)
            w=max(x+w,*points)-x1
            x=x1
            faces.append((x,y,w,h))
    if visible<.95*len(samples) or not faces:return
    min_x=min(x-max(8,.04*w) for x,y,w,h in faces)
    max_x=max(x+w+max(8,.04*w) for x,y,w,h in faces)
    bottom=max(y+1.08*h for x,y,w,h in faces)
    shortfall=max(.24*h-y for x,y,w,h in faces)
    # No original forehead pixels are removed. This band is outside the shot.
    band=_even(shortfall+height*.035+2) if shortfall>0 else 0
    if band>height*.16 or (band and visible<len(samples)):return
    centers=[x+w/2 for x,y,w,h in faces]
    center=(min(centers)+max(centers))/2
    seen=set()
    for inset in (.255,.24,.228):
        lo=_even(width*max(inset,left+.016)+2) if left else (_even(width*.101) if width>=1600 else 0)
        hi=_even(width*min(1-inset,right-.016)) if right<1 else _even(width*(.899 if width>=1600 else 1))
        if lo>min_x or hi<max_x:continue
        for fraction in (.80,.765,.72,.68):
            h=_even(fraction*height)
            if h<max(480,bottom):continue
            w=min(hi-lo,_even(h*16/9))
            if w<max(800,1.26*(h+band),max_x-min_x):continue
            x=_even(min(hi-w,min_x,max(lo,max_x-w,center-w/2)))
            if x<lo or x+w<max_x or x>min_x or x+w>hi:continue
            if any(not .15*w<=u+a/2-x<=.85*w for u,v,a,b in faces if b>.28*h):continue
            if any(l*width<x+w and r*width>x and t*height<h for l,t,r,b in marks):continue
            box=(x,0,w,h)
            if box in seen:continue
            seen.add(box)
            yield box,band,dict(samples=len(samples),people=visible,faces=len(faces),
                source_min_top_px=min(y for x,y,w,h in faces),minimum_bottom_px=h-max(y+b for x,y,a,b in faces),
                horizontal_bounds=[min_x,max_x],top_brand_band_px=band,final_quality_approved=False)


def measure(sample,width,height,detect):
    import cv2
    cap=cv2.VideoCapture(str(sample))
    try:
        if abs(cap.get(5)-2)>.01:return []
        count=int(cap.get(7))
        samples=[]
        while True:
            ok,frame=cap.read()
            if not ok:break
            if frame.shape[:2]!=(height,width):return []
            scale=min(1,960/width)
            small=cv2.resize(frame,(round(width*scale),round(height*scale))) if scale<1 else frame
            faces=detect(small)
            samples.append([[float(z)/scale for z in f[:14]] for f in ([] if faces is None else faces)
                            if min(f[2:4])>=40*scale])
        return samples if len(samples)==count else []
    finally:
        cap.release()


def propose(src,work,source,width,height,lo,hi,detect,has_text,logos,headroom,visual_error):
    if (source.get('passed') is not True or not re.fullmatch('[a-f0-9]{64}',source.get('source_sha256') or '')
            or not 0<=lo<hi or not 15<=hi-lo<=180 or height<600 or not 1.45<=width/height<=2.1):
        return
    marks=source.get('detected_corner_logos') or []
    if not marks:return
    work=Path(work)
    work.mkdir(exist_ok=True,parents=True)
    sample=work/'sample.mp4'
    base=['ffmpeg','-nostdin','-y','-loglevel','error']
    opts=['-an','-c:v','libx264','-crf','18','-preset','ultrafast','-threads','2']
    subprocess.run(base+['-ss',str(lo),'-i',str(src),'-t',str(hi-lo),'-vf','fps=2']+opts+[str(sample)],
                   check=True,timeout=180)
    samples=measure(sample,width,height,detect())
    record=dict(source_sha256=source['source_sha256'],source_start=lo,source_end=hi,
                samples=len(samples),attempts=[],final_quality_approved=False)
    def save():
        (work/'camera-candidates.json').write_text(json.dumps(record,ensure_ascii=False,indent=2))
    save()
    if not samples or abs(len(samples)/2-(hi-lo))>.51:return
    from presentation import verify_render, layout_for, footer_layout_for
    for box,band,track in windows(width,height,marks,samples):
        x,y,w,h=box
        if footer_layout_for(w,h+band,single_line=True)['mode']!='landscape':continue
        vf=f'crop={w}:{h}:{x}:{y}'
        if band:vf+=f',pad={w}:{h+band}:0:{band}:color=0x101c2b'
        row=dict(crop=list(box),band=band)
        record['attempts'].append(row)
        preview=work/'camera.mp4'
        subprocess.run(base+['-i',str(sample),'-vf',vf]+opts+[str(preview)],check=True,timeout=150)
        try:
            verify_render(preview,layout_for(w,h+band,False))
            headroom(preview,w,h+band)
            if has_text(preview,frames=12,strict=True):raise ValueError('原字幕仍在')
            if logos(preview,frames=12,strict=True):raise ValueError('选段角标仍在')
        except (ValueError,visual_error) as exc:
            row['reason']=str(exc)[:150]
            save()
            if len(record['attempts'])>=4:break
            continue
        row['selected']=True
        save()
        proof=dict(version=1,source_start=lo,source_end=hi,source_resolution=[width,height],
                   crop_xywh=list(box),source_sha256=source['source_sha256'],video_filter=vf,
                   fixed_camera_check=track,corner_zones=[],sampled_frames=12,
                   external_logos_removed=True,old_subtitles_removed=True,passed=True,
                   caption_layout='dedicated_footer_single_line_v1',
                   brand_band_px=band,source_pixels_xywh=[0,band,w,h])
        return dict(clean_strategy='crop',clean_video_filter=vf,
                    clean_output_resolution=dict(width=w,height=h+band),
                    native_context_proof=proof,use_caption_footer=True)
