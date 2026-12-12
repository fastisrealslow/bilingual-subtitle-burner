"""Bound a persistent red-on-white corner panel even if its lettering defies OCR."""


def candidate(frame):
    import cv2
    import numpy as np
    h,w = frame.shape[:2]
    if h < 96 or w < 96:
        return None
    white = (np.min(frame[:round(.22*h)],axis=2)>190).astype('uint8')
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT,(max(3,int(w*.009)|1),max(3,int(h*.012)|1)))
    mask = cv2.morphologyEx(white,cv2.MORPH_CLOSE,kernel)
    found = []
    for contour in cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]:
        x,y,a,b = cv2.boundingRect(contour)
        if y>.06*h or min(x,w-x-a)>.02*w or not (.09<=a/w<=.32 and .035<=b/h<=.16):
            continue
        if not (1.8<=a/b<=6 and cv2.contourArea(contour)>=.88*a*b
                and .42<=white[y:y+b,x:x+a].mean()<=.92):
            continue
        region = frame[y:y+b,x:x+a].astype('int16')
        red = (region[:,:,2]-region[:,:,0]>60) & (region[:,:,2]-region[:,:,1]>40)
        if red.mean()<.015:
            continue
        thumb = cv2.resize(region,(48,18),interpolation=cv2.INTER_AREA)
        found.append(((w,h),(x,y,x+a,y+b),thumb))
    return found[0] if len(found)==1 else None


def exclusion(observations):
    """Return a proposal only. Existing identity and framing checks still apply."""
    if len(observations)!=6 or any(v is None for v in observations.values()):
        return []
    (w,h),_,ref = next(iter(observations.values()))
    boxes = []
    for size,box,thumb in observations.values():
        if size!=(w,h) or abs(thumb-ref).mean()>6:
            return []
        boxes.append(box)
    if any(max(seq)-min(seq)>3 for seq in zip(*boxes)):
        return []
    left,top,right,bottom = zip(*boxes)
    return [(max(0,min(left)/w-.015),max(0,min(top)/h-.015),
             min(1,max(right)/w+.015),min(1,max(bottom)/h+.015))]
