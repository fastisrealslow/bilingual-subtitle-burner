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
