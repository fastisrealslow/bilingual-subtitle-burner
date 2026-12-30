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


def windows(width,height,marks,samples,edges=(0,0)):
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
        lo=_even(width*max(inset,left+.016)+2) if left else edges[0]
        hi=_even(width*min(1-inset,right-.016)) if right<1 else _even(width-edges[1])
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


def measure(sample,width,height,detect,borders):
    import numpy as np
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
            # Credits can interrupt encoded side bars. Use the first column
            # with picture across at least one fifth of the actual rows.
            active=(cv2.cvtColor(small,cv2.COLOR_BGR2GRAY)>18).mean(axis=0)>.2
            if active.any():
                borders.append((int(np.argmax(active))/scale,int(np.argmax(active[::-1]))/scale))
            faces=detect(small)
            samples.append([[float(z)/scale for z in f[:14]] for f in ([] if faces is None else faces)
                            if min(f[2:4])>=40*scale])
        return samples if len(samples)==count else []
    finally:
        cap.release()


def propose(src,work,source,width,height,lo,hi,detect,has_text,logos,headroom,visual_error,*,rows=None):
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
    borders=[]
    samples=measure(sample,width,height,detect(),borders)
    edges=(0,0)
    if samples and len(borders)==len(samples):
        edges=tuple(_even(min(side)+width*.018) if .025*width<min(side)<.15*width else 0
                    for side in zip(*borders))
    record=dict(source_sha256=source['source_sha256'],source_start=lo,source_end=hi,
                samples=len(samples),side_clearance=edges,attempts=[],final_quality_approved=False)
    def save():
        data=json.dumps(record,ensure_ascii=False,indent=2)
        (work/'camera-candidates.json').write_text(data)
        if rows is not None:
            (work.parent/f'selection_diagnostics_{work.name}.json').write_text(data)
    save()
    if not samples or abs(len(samples)/2-(hi-lo))>.51:return
    from presentation import verify_render, layout_for, footer_layout_for
    def candidates():
        for shot in windows(width,height,marks,samples,edges):
            if len(record['attempts'])>=4:break
            yield shot
        if rows is not None:
            from close_camera import shots
            coverage=rows(sample,frames=18,max_w=960,strict=True)
            yield from shots(width,height,marks,samples,edges,coverage,record)
            save()
    for box,band,track in candidates():
        x,y,w,h=box
        if footer_layout_for(w,h+band,single_line=True)['mode']!='landscape':continue
        zones=track.get('corner_zones',[])
        vf=','.join([f'delogo=x={a}:y={b}:w={c}:h={d}' for a,b,c,d in zones]+[f'crop={w}:{h}:{x}:{y}'])
        if band:vf+=f',pad={w}:{h+band}:0:{band}:color=0x101c2b'
        row=dict(crop=list(box),band=band,close_up=bool(track.get('close_up')))
        record['attempts'].append(row)
        preview=work/'camera.mp4'
        subprocess.run(base+['-i',str(sample),'-vf',vf]+opts+[str(preview)],check=True,timeout=150)
        try:
            verify_render(preview,layout_for(w,h+band,False))
            headroom(preview,w,h+band,**({'close_up':True} if track.get('close_up') else {}))
            if has_text(preview,frames=12,strict=True):raise ValueError('原字幕仍在')
            if logos(preview,frames=12,strict=True):raise ValueError('选段角标仍在')
        except (ValueError,visual_error) as exc:
            row['reason']=str(exc)[:150]
            save()
            if sum(r['close_up'] for r in record['attempts'])>=4:break
            continue
        if track.get('close_up'):
            from close_camera import scan
            try:
                track['dense_check']=scan(src,lo,hi,width,height,box,zones,detect())
            except ValueError as exc:
                row['reason']=str(exc)
                save()
                return
            row['dense_check']=track['dense_check']
        row['selected']=True
        save()
        proof=dict(version=1,source_start=lo,source_end=hi,source_resolution=[width,height],
                   crop_xywh=list(box),source_sha256=source['source_sha256'],video_filter=vf,
                   fixed_camera_check=track,corner_zones=zones,sampled_frames=12,
                   external_logos_removed=True,old_subtitles_removed=True,passed=True,
                   caption_layout='dedicated_footer_single_line_v1',
                   brand_band_px=band,source_pixels_xywh=[0,band,w,h])
        return dict(clean_strategy='crop_delogo' if zones else 'crop',clean_video_filter=vf,
                    clean_output_resolution=dict(width=w,height=h+band),
                    native_context_proof=proof,use_caption_footer=True)


def embedded_edges(frame):
    """Find long black-to-picture transitions outside a central video panel."""
    import numpy as np
    if frame is None or frame.ndim!=3:return
    H=len(frame)
    bright=(frame[:,::4,:3].mean(axis=2)>24).mean(axis=1)
    def edge(rows):
        for i in range(int(.14*H),int(.38*H)):
            if (rows[i]>.45 and rows[i:i+12].mean()>.46 and rows[i+12:i+90].mean()>.45
                    and rows[i-14:i-4].mean()<.15):
                return i
    a,b=edge(bright),edge(bright[::-1])
    if a is not None and b is not None and .40*H<H-a-b<.66*H:
        return a,H-b


def embedded_box(width,height,edges,coverage,marks):
    if (not 0<width<height or width%2 or width<840 or len(edges)<12 or not all(edges)
            or len(coverage)!=100 or not all(0<=f<=1 for f in coverage)):
        return
    upper,lower=zip(*edges)
    if max(upper)-min(upper)>6 or max(lower)-min(lower)>6:return
    label=next((i for i in range(55,77) if min(coverage[i:i+2])>=.5),None)
    if label is None:return
    y=_even(max(upper)+6)
    end=_even((label-.75)*height/100)
    h=end-y
    if not y<end<min(lower) or h<480 or not 1.5<=width/h<=2.25:return
    w=min(width,_even(2.07*h))
    x=_even((width-w)/2)
    if any(not 0<=a<c<=1 or not 0<=b<d<=1 or (b*height<end and d*height>y)
           for a,b,c,d in marks):
        return
    return x,y,w,h


def embedded(src,work,source,width,height,lo,hi,coverage,has_text,logos,headroom,visual_error):
    """Recover an actual interview embedded in a portrait title template."""
    import cv2
    if (source.get('passed') is not True or not re.fullmatch('[0-9a-f]{64}',source.get('source_sha256') or '')
            or not 840<=width<height or not 0<=lo<hi or not 20<=hi-lo<=180):
        return
    work=Path(work)
    work.mkdir(exist_ok=True,parents=True)
    base=['ffmpeg','-nostdin','-loglevel','error','-y']
    opts=['-an','-c:v','libx264','-crf','18','-preset','ultrafast','-threads','2']
    sample=work/'inner-sample.mp4'
    subprocess.run(base+['-ss',str(lo),'-i',str(src),'-t',str(hi-lo),'-vf','fps=2']+opts+[str(sample)],
                   check=True,timeout=180)
    cap=cv2.VideoCapture(str(sample))
    edges=[]
    try:
        count=int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        while True:
            ok,frame=cap.read()
            if not ok:break
            if frame.shape[:2]!=(height,width):return
            edges.append(embedded_edges(frame))
    finally:
        cap.release()
    if len(edges)!=count or abs(count/2-(hi-lo))>.51:return
    box=embedded_box(width,height,edges,coverage(sample,frames=12,strict=True),
                     source.get('detected_corner_logos') or [])
    if not box:return
    x,y,w,h=box
    from presentation import verify_render,layout_for
    vf=f'crop={w}:{h}:{x}:{y}'
    preview=work/'camera.mp4'
    subprocess.run(base+['-i',str(sample),'-vf',vf]+opts+[str(preview)],check=True,timeout=120)
    try:
        verify_render(preview,layout_for(w,h,False))
        headroom(preview,w,h)
        if has_text(preview,frames=12,strict=True) or logos(preview,frames=12,strict=True):return
    except (ValueError,visual_error):
        return
    proof=dict(version=1,source_start=lo,source_end=hi,source_resolution=[width,height],crop_xywh=list(box),
               source_sha256=source['source_sha256'],video_filter=vf,measured_panel_edges=edges,
               sampled_frames=12,external_logos_removed=True,old_subtitles_removed=True,passed=True,
               caption_layout='dedicated_footer_single_line_v1')
    (work/'camera-candidates.json').write_text(json.dumps(dict(proof,final_quality_approved=False)))
    return dict(clean_strategy='crop',clean_video_filter=vf,
                clean_output_resolution=dict(width=w,height=h),native_context_proof=proof,use_caption_footer=True)
