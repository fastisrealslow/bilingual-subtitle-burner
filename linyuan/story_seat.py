"""Measure an off-centre guest only after the full two-seat view fails."""
from pathlib import Path
import subprocess


def seat_crop(width, height, marks, faces):
    if height < 680 or not 1.55 <= width/height <= 1.95:
        return
    if not (any(r <= .20 for l,t,r,b in marks) and any(l >= .80 for l,t,r,b in marks)):
        return
    if any(not (0 <= l < r <= 1 and 0 <= t < b <= .20 and (r <= .20 or l >= .80))
           for l,t,r,b in marks):
        return
    h = int(.70*height)//2*2
    w = round(h*1.47/2)*2
    inset = int(width*.008)//2*2
    if not faces:
        return
    centers = [(u+a/2)/width for u,v,a,b in faces]
    if max(centers)-min(centers) > .16:
        return
    if .22 <= min(centers) <= max(centers) < .42:
        x = inset
    elif .58 < min(centers) <= max(centers) <= .78:
        x = width-inset-w
    else:
        return
    if any(not (x+.04*w < u and u+a < x+.96*w and v-.2*b>=0
                and .18*h < b < .72*h and v+1.1*b < h) for u,v,a,b in faces):
        return
    return x,0,w,h


def corner_zones(crop, marks):
    x,y,w,h = crop
    edges = [[],[]]
    for box in marks:
        l,t,r,b = box
        if not (0 <= l < r <= 1 and 0 <= t < b <= .30 and (r < .24 or l > .76)):
            return
        edges[int(l>.5)].append(box)
    zones = []
    for i, group in enumerate(edges):
        if not group:
            return
        l = min(q[0] for q in group)
        t = min(q[1] for q in group)
        r = max(q[2] for q in group)
        b = max(q[3] for q in group)
        if b-t>.155 or r-l>.20:
            return
        a = max(1,int(x+(l-.021)*w))
        c = min(x+w-1,int(x+(r+.021)*w))
        top = max(1,int(y+(t-.025)*h))
        bottom = int(y+(b+.035)*h)
        zones.append((a,top,c-a,bottom-top))
    if sum(c*d for a,b,c,d in zones) <= .06*w*h:
        return zones


def propose(sample,width,height,marks,detector,logos):
    import cv2
    from story_window import check
    if not (any(r<=.2 for l,t,r,b in marks) and any(l>=.8 for l,t,r,b in marks)):
        return
    cap=cv2.VideoCapture(str(sample))
    faces=[]
    try:
        expected=int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        for _ in range(expected):
            ok,frame=cap.read()
            if not ok:return
            found=detector(frame)
            if found is None:continue
            large=[tuple(map(float,b[:4])) for b in found if min(b[2:4])>=40]
            if len(large)>1:return
            faces.extend(large)
    finally:
        cap.release()
    if expected<20 or len(faces)<.90*expected:return
    crop=seat_crop(width,height,marks,faces)
    if not crop:return
    x,y,w,h=crop
    view=Path(sample).with_name('seat-check.mp4')
    subprocess.run(['ffmpeg','-nostdin','-loglevel','error','-y','-i',str(sample),
                    '-vf',f'crop={w}:{h}:{x}:{y}','-an','-c:v','libx264','-crf','18',
                    '-preset','ultrafast','-threads','2',str(view)],check=True,timeout=120)
    zones=corner_zones(crop,logos(view,frames=12,strict=True) or [])
    if not zones:return
    track=check(sample,crop,zones,detector)
    if track:return (crop,zones),track
