"""Measured close-ups for rejected live shots. All coordinates are source pixels."""
import math

DAILY = True


def intact(face,width,height,zones=()):
    """Reserve the five visible landmarks even if hair meets the camera edge."""
    if len(face)<14 or not all(math.isfinite(z) for z in face[:14]):return False
    x,y,w,h,ex,ey,fx,fy,nx,ny,lx,ly,rx,ry=face[:14]
    if (min(w,h)<48 or x<0 or x+w>width or y<-.08*h or y+.91*h>height
            or min(ey,fy)<.23*h or max(ly,ry)+.13*h>height
            or not max(ey,fy)<ny<min(ly,ry) or fx-ex<.12*w or rx-lx<.09*w):
        return False
    for u,v in zip(face[4:14:2],face[5:14:2]):
        if not (x-.10*w<=u<=x+1.10*w and .10*w<=u<=width-.10*w
                and y+.16*h<=v<=y+.9*h):return False
        if any(a-.12*w<=u<=a+c+.12*w and b-.102*h<=v<=b+d+.102*h
               for a,b,c,d in zones):return False
    return True


def fits(face,box):
    """Check the real crop coordinates, including a nose outside a profile box."""
    x,y,w,h=box
    shifted=list(face[:14])
    for i in (0,4,6,8,10,12):
        shifted[i]-=x
        shifted[i+1]-=y
    return intact(shifted,w,h)


def verify_track(groups,count,width,height,box,zones):
    """Evaluate every decoded original frame against the chosen output window."""
    seen=0
    margin=height
    for people in groups:
        seen+=1
        if len(people)!=1:
            raise ValueError(f'近景原片第{seen}帧无法唯一定位人物')
        face=people[0]
        if not intact(face,width,height,zones) or not fits(face,box):
            raise ValueError(f'近景原片第{seen}帧五官与画框或清理区冲突')
        margin=min(margin,box[1]+box[3]-max(face[11],face[13]))
    if not count or seen!=count:
        raise ValueError('近景原片解码不完整')
    return dict(frames=seen,minimum_mouth_margin_px=round(margin,2),final_quality_approved=False)


def scan(src,lo,hi,width,height,box,zones,detect):
    """Run only for an otherwise successful close-up, before writing captions."""
    import cv2
    cap=cv2.VideoCapture(str(src))
    try:
        fps=cap.get(cv2.CAP_PROP_FPS)
        if not 1<=fps<=60 or not cap.set(cv2.CAP_PROP_POS_MSEC,lo*1000):
            raise ValueError('近景原片无法按时间定位')
        count=round((hi-lo)*fps)
        scale=min(1,960/width)
        def frames():
            for _ in range(count):
                ok,im=cap.read()
                if not ok or im.shape[:2]!=(height,width):return
                if scale<1:im=cv2.resize(im,(960,round(height*scale)))
                faces=detect(im)
                yield [] if faces is None else [[float(v)/scale for v in f[:14]] for f in faces]
        return dict(fps=fps,**verify_track(frames(),count,width,height,box,zones))
    finally:
        cap.release()


def corners(width,height,marks):
    """Bound the icon with its leading text row. Do not blur an entire side."""
    result=[]
    for l,t,r,b in marks:
        if t>=.5:continue
        if not (0<l<r<1 and 0<t<b<=.21 and (l>=.76 or r<=.24)):return
        # OCR sees the lettering but often misses the adjacent icon.
        extra=.068 if t<.10 else .038
        a=max(2,int(width*(l-(extra if l>.5 else .012))))
        c=min(width-2,math.ceil(width*(r+(.012 if l>.5 else extra))))
        y=max(2,int(height*(t-(.034 if t<.10 else .013))))
        d=min(height-2,math.ceil(height*(b+.015)))
        if (c-a)>.26*width or (d-y)>.16*height:return
        result.append((a,y,c-a,d-y))
    return result


def shots(width,height,marks,samples,edges,coverage,record):
    from presentation import footer_layout_for
    zones=corners(width,height,marks)
    info=record['close_up']=dict(zone_pixels=zones,eligible=False)
    if not zones or len(zones)>6 or len(samples)<20 or any(len(g)!=1 for g in samples):
        info['reason']='missing or multiple people, or unbounded corner'
        return
    faces=[g[0] for g in samples]
    if not all(intact(f,width,height,zones) for f in faces):
        info['reason']='feature or corner overlap'
        return
    # Estimate the first occupied lower row independently of upper corners.
    if len(coverage)!=100 or not all(0<=v<=1 for v in coverage):return
    limit=min([i/100 for i in range(51,100) if coverage[i]>=.10]+[.92]+[t for l,t,r,b in marks if t>=.5])
    first=min([i/100 for i in range(51,100) if coverage[i]>0]+[limit])
    left=min(f[0]-.055*f[2] for f in faces)
    right=max(f[0]+1.055*f[2] for f in faces)
    needed=max(max(f[1]+.91*f[3],max(f[11],f[13])+.13*f[3]) for f in faces)
    info.update(first_lower_row=limit,required_height=needed,horizontal_bounds=[left,right])
    # Keep the top row, the photographed features and the native pixel scale.
    # Prefer excluding a mark entirely. When a person moves across the corner,
    # clean only the measured rectangles, after checking every landmark.
    def even(v):return int(v)//2*2
    seen=set()
    for frac in (min(.77,first-.026),min(.77,limit-.026),min(.69,limit-.046),
                 min(.644,limit-.075),limit-.014):
        h=even(frac*height)
        if h<max(480,.55*height,needed):continue
        if any(not intact(f,width,h,zones) for f in faces):continue
        lo,hi=edges[0],width-edges[1]
        w=min(even(h*16/9),even(hi-lo))
        if (w<max(800,right-left) or footer_layout_for(w,h,single_line=True)['mode']!='landscape'):
            continue
        x=even(max(lo,min(hi-w,(left+right-w)/2)))
        if x>left or x+w<right or any(not .12*w<=f[0]+f[2]/2-x<=.88*w for f in faces):continue
        # Shift a little if that avoids touching the pixels of a logo.
        for a,b,c,d in zones:
            edge=even(a-2-w) if a>width/2 else even(a+c+4)
            if (lo<=edge<=hi-w and edge<=left and edge+w>=right and abs(edge-x)<.09*w
                    and all(.12*w<=f[0]+f[2]/2-edge<=.88*w for f in faces)):
                x=edge
        if (x,w,h) in seen:continue
        seen.add((x,w,h))
        if not all(fits(f,(x,0,w,h)) for f in faces):continue
        active=[z for z in zones if z[0]<x+w and z[0]+z[2]>x]
        info['eligible']=True
        yield (x,0,w,h),0,dict(close_up=True,samples=len(samples),people=len(faces),faces=len(faces),
            source_min_top_px=min(f[1] for f in faces),corner_zones=active,first_lower_row=limit,
            minimum_mouth_margin_px=min(h-max(f[11],f[13]) for f in faces),final_quality_approved=False)
    if not info['eligible']:info['reason']='no room between visible features and lower text'
