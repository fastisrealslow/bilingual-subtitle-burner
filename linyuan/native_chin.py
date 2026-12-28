"""Recheck a borderline lower face edge at two higher input resolutions."""
import math


def remeasure(frame, face, exclusions, detector, index):
    """Return conservative geometry and evidence, or None to retain the original.

    Call only on one already identified, full-size guest. No image is edited.
    """
    height,width=frame.shape[:2]
    if not (1080<=width<=1920 and height>=600):
        return
    def valid(f):
        return len(f)>=15 and all(math.isfinite(v) for v in f[:15]) and f[14]>=.8
    if not valid(face):return
    x,y,w,h=map(float,face[:4])
    if min(w,h)<96 or h<.25*height:return
    bands=[t*height for l,t,r,b in exclusions if l==0 and r==b==1 and .8<=t<.96]
    if not bands:return
    edge=math.floor(min(bands)/2)*2
    if not 0<y+h+2-edge<=min(8,.03*h):return
    import cv2
    # Use the original pixels and a second, near-native size. Require both.
    rows=[]
    for scale in (1.,.9):
        a,b=round(width*scale),round(height*scale)
        img=frame if scale==1 else cv2.resize(frame,(a,b))
        detector.setInputSize((a,b))
        fs=detector.detect(img)[1]
        if fs is None or len(fs)!=1 or not valid(fs[0]):return
        f=[float(v)*(width/a if j%2==0 else height/b) for j,v in enumerate(fs[0][:14])]
        if any(abs(u-v)>.06*min(w,h) for u,v in zip(f[4:],face[4:14])):return
        if any(abs(u-v)>.05*h for u,v in zip(f[:4],face[:4])):return
        rows.append(f)
    bases=[v[1]+v[3] for v in rows]
    if max(bases)-min(bases)>.018*h:return
    bottom=math.ceil(max(bases))+1
    if not y+.96*h<=bottom<y+h or bottom+2>edge:return
    if max(max(v[11],v[13]) for v in [*rows,face])+.17*h>bottom:return
    # Keep all original headroom and both horizontal margins, also enclosing
    # the native estimates. Never change the identity landmarks.
    left=min(x,*(v[0] for v in rows))
    right=max(x+w,*(v[0]+v[2] for v in rows))
    head=min(y-.22*h,*(v[1]-.22*v[3] for v in rows))
    top=math.floor((head+.22*bottom)/1.22)
    refined=list(map(float,face))
    refined[:4]=[left,top,right-left,bottom-top]
    return refined,dict(frame=index,initial=list(map(float,face[:4])),measured=[v[:4] for v in rows],
                        result=refined[:4],edge=edge)
