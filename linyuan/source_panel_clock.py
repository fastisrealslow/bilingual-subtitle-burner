"""Locate faint broadcast clocks immediately left of a vertical topic strip."""
import re


def clock(frame,evidence,reader):
    import cv2
    h,w=frame.shape[:2]
    for row in evidence:
        if row.get('confidence',0)<.85 or len(row.get('text',''))<3:continue
        a,b,c,d=row['rect']
        if not (.55<a<.96 and .015<=b<=.18 and .10<=d-b<=.42 and
                0<(c-a)*w<(d-b)*h*.45):continue
        left,right=round((a-.135)*w),round(a*w)
        top,bottom=int(max(0,b-.019)*h),int((b+.101)*h)
        tile=frame[top:bottom,left:right]
        gray=cv2.cvtColor(cv2.resize(tile,None,fx=2,fy=2),cv2.COLOR_BGR2GRAY)
        enhanced=cv2.createCLAHE(clipLimit=3,tileGridSize=(4,4)).apply(gray)
        for points,text,score in reader(enhanced)[0] or ():
            if score<.90 or not re.fullmatch(r'(?:[01]?[0-9]|2[0-3])[:：][0-5][0-9]',text.strip()):continue
            xs,ys=zip(*points)
            x0,x1=(left+min(xs)/2)/w,(left+max(xs)/2)/w
            y0,y1=(top+min(ys)/2)/h,(top+max(ys)/2)/h
            if .02<=x1-x0<=.12 and .012<=y1-y0<=.09 and 0<=a-x1<=.025:
                return (max(0,x0-.02),max(0,y0-.02),min(1,x1+.01),min(1,y1+.02))
        break


def recurring(observations):
    """Require independent frame indices at a consistent location."""
    hits=[v for v in observations.values() if v]
    if len(hits)<3:return []
    if any(max(seq)-min(seq)>.015 for seq in zip(*hits)):return []
    a,b,c,d=zip(*hits)
    return [(min(a),min(b),max(c),max(d))]
