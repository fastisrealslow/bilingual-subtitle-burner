"""Last native cover proposal when full exclusion leaves no 960px frame.

Only peripheral branding is eligible. A near-face mark, rights notice,
unknown overlay, QR, or missing identity fails closed. Never extend pixels.
"""
import math
import re

import cv2
import numpy as np
from PIL import Image


def _blocked(rows):
    return any(re.search(r'版权|授权|声明|禁止|转载|不得|严禁|未经|免责声明|仅供|风险|侵权|投资建议|©',
                         str(r['text'])) for r in rows)


def _within(zone,rect):
    a,b,c,d=zone
    x,y,r,t=rect
    return a<=x and b<=y and c>=r and d>=t


def _intersects(left,right):
    a,b,c,d=left
    x,y,r,t=right
    return a<r and b<t and c>x and d>y


def _zones(rows, W, H):
    """Use OCR plus the measured adjacent icon area; no template coordinates."""
    top=[r for r in rows if r['confidence']>=.75 and r['rect'][3]<.33]
    platform=[r['rect'] for r in top if re.search(
        r'微博视频号|哔哩哔哩|bilibili',r['text'],re.I) and r['rect'][0]>.78]
    if platform:
        a,b,c,d=platform[0]
        if d>.16 or d-b>.085 or c-a>.20:return
        lower=max([d]+[r['rect'][3] for r in top if r['rect'][0]>=a-.03])
        return 'badge',[(a-2*(d-b)*H/W-.013,0,1,lower+.022)]
    right=[r['rect'] for r in top if r['rect'][0]>.79 and r['rect'][2]<.98
           and len(r['text'])<=4 and r['rect'][3]<.21]
    if len(right)==2 and abs(right[0][0]-right[1][0])<.025:
        a=min(r[0] for r in right)
        b=min(r[1] for r in right)
        c=max(r[2] for r in right)
        d=max(r[3] for r in right)
        if b<.025 and .06<c-a<.13 and .11<d-b<.20:
            return 'boxed_badge',[(a-(c-a)*.94,0,1,d+.028)]
    credits=[r['rect'] for r in top if r['text'].startswith('视频来源') and r['rect'][0]>.55]
    dates=[r['rect'] for r in top if re.fullmatch(r'\d{8}',r['text']) and r['rect'][0]>.72]
    if credits and dates and any(r['rect'][2]<.17 and r['rect'][3]>.22 for r in top):
        a=min(r[0] for r in credits)-.012
        d=max(r[3] for r in dates+credits)+.019
        if d<.23:return 'flat_stage',[(0,0,.27,.18),(a,0,1,d)]


def _smooth(view,rect,flat):
    """Diffuse a small logo around its perimeter, using only local colours."""
    x,y,r,t=rect
    patch=view[y:t,x:r]
    if min(patch.shape[:2])<10:raise ValueError('角落裁切余量过小')
    base=np.median(patch.reshape(-1,3),axis=0)
    if flat and np.mean(np.max(abs(patch.astype(float)-base),axis=2)<40)<.68:
        raise ValueError('角落不是均匀背景')
    if flat:
        # Low-pass the measured backdrop, avoiding colour bleed from the lettering.
        field=patch.copy()
        field[np.max(abs(patch.astype(float)-base),axis=2)>32]=base
    else:
        field=patch
    blur=cv2.GaussianBlur(field,(0,0),max(8,min(patch.shape[:2])*.21))
    yy,xx=np.indices(patch.shape[:2])
    edge=np.minimum(t-y-1-yy,xx if x else r-x-1-xx)
    alpha=np.clip(edge/(8 if flat else 16),0,1)[...,None]
    patch[:]=np.rint(patch*(1-alpha)+blur*alpha).astype(np.uint8)


def eye_detail(frame,face,detector):
    """Weaker of the two local contrast measurements, not a blink classifier."""
    detector.setInputSize(frame.shape[1::-1])
    _,found=detector.detect(frame)
    if found is None:return 0
    matches=[r for r in found if len(r)>=8 and max(abs(r[:4]-np.array(face)))<.10*face[2]]
    if len(matches)!=1:return 0
    landmarks=matches[0][4:8].reshape(2,2)
    span=abs(float(landmarks[1,0]-landmarks[0,0]))
    if span<45:return 0
    gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
    values=[]
    for x,y in landmarks:
        patch=gray[round(y-.09*span):round(y+.09*span),round(x-.16*span):round(x+.16*span)]
        if not patch.size:return 0
        low,high=np.percentile(patch,[10,90])
        values.append(round(float(high-low),1))
    return min(values)


def proposal(frame,index,face,identity,evidence,logos,border,detector):
    H,W=frame.shape[:2]
    fx,fy,fw,fh=face
    if (W<960 or H<540 or min(fw,fh)<96 or identity['sharpness']<40
            or identity['cosine_score']<.50 or _blocked(evidence)):
        return
    # Do not follow a moving account into the image, including fragments
    # recognized away from the original handle in a neighbouring frame.
    handles={r['text'][1:] for r in evidence if r['text'].startswith('@') and len(r['text'])>=4}
    if any((r['rect'][1]>.26 or r['rect'][0]<.60) and len(r['text'])>=3
           and any(r['text'].lstrip('@') in h for h in handles) for r in evidence):return
    rows=[r for r in evidence if r['frame']==index]
    measured=_zones(rows,W,H)
    if not measured:return
    kind,regions=measured
    ax,ay,aw,ah=border['active_crop']
    if aw<960 or ah<540:return
    if kind=='flat_stage':
        # The masthead may obscure a pillarbox. Stay beyond its entire panel.
        ax0=ax
        ax=max(ax,math.ceil(.167*W))
        aw-=ax-ax0
        ay=max(ay,math.ceil(.042*H))
    elif kind=='boxed_badge':
        # Require the dark rectangular panel as well as stacked short OCR labels.
        panel=[r['rect'] for r in rows if r['rect'][0]>.79 and r['rect'][3]<.21]
        if not panel:return
        l=int(min(r[0] for r in panel)*W);r=int(max(r[2] for r in panel)*W)
        top=int(max(r[3] for r in panel)*H)
        if r<=l or top<1 or (frame[:top,l:r].max(axis=2)<65).mean()<.55:return
        ay=max(ay,math.ceil(.025*H))
    if kind=='badge' and fw>=200 and fy<fh*.22:
        if ay or fy<max(26,fh*.09):return
        y=0
    else:
        y=min(H-540,border['active_crop'][1]+ah-540,math.floor(fy-max(12,fh*(.22 if kind=="flat_stage" else .35))))
        if y<ay:return
    if kind=='flat_stage':y=ay
    if not (y+12<=fy and fy+fh<=y+525 and y+540<=border['active_crop'][1]+ah):return
    # Avoid cutting hair while keeping the native crop near the face centre.
    right_limit=regions[-1][0]*W
    max_patch=170 if kind=='badge' else 138
    upper=ax+aw-960
    if kind!='flat_stage':upper=min(upper,math.floor(right_limit+max_patch-960))
    x=max(ax,min(upper,round(fx+fw/2-480)))
    if x>upper or fx<x+140 or fx+fw>x+820:return
    window=(x/W,y/H,(x+960)/W,(y+540)/H)
    boxes=[]
    for a,b,c,d in regions:
        if not _intersects(window,(a,b,c,d)):continue
        box=max(0,math.floor(a*W-x)),0,min(960,math.ceil(c*W-x)),math.ceil(d*H-y)
        if box[3]>135:return
        boxes.append(box)
    if not boxes:return
    if sum((r-l)*b for l,t,r,b in boxes)>960*540*(.115 if kind=='flat_stage' else .043):return
    # Refuse any other measured source marks including the opposite lower corner.
    for rect in list(logos)+[r['rect'] for r in rows if r['confidence']>=.70]:
        if not _intersects(window,rect):continue
        if any(_within(zone,rect) for zone in regions):continue
        if (kind=='flat_stage' and rect[2]<.17 and rect[0]<window[0]):return
        if rect[3]<.30 or rect[1]>.76 or rect in logos:return
        if any(r['rect']==rect and re.search(r'@|视频|微博|关注|快手|抖音|哔哩|\d{6}',r['text'])
               for r in rows):return
    detector.setInputSize((W,H))
    _,others=detector.detect(frame)
    if others is None:return
    for u,v,w,h in [face]+[row[:4] for row in others]:
        margin=max(24,.18*w)
        if any(_intersects((x+l,y+t,x+r,y+b),(u-margin,v-.5*h,u+w+margin,v+1.3*h))
               for l,t,r,b in boxes):return
    view=frame[y:y+540,x:x+960].copy()
    for rect in boxes:
        _smooth(view,rect,kind in ('flat_stage','boxed_badge'))
    detail=identity['sharpness']<60
    if detail:
        if min(fw,fh)<160 or identity['cosine_score']<.65:return
        # Bounded luminance contrast on real edges. No enlargement, generative
        # detail, added noise, or repeated tuning against the acceptance score.
        lab=cv2.cvtColor(view,cv2.COLOR_BGR2YCrCb)
        lum=lab[:,:,0].astype(np.float32)
        high=lum-cv2.GaussianBlur(lum,(0,0),1.55)
        lab[:,:,0]=np.rint(np.clip(lum+np.clip(high*.62,-9,9),0,255)).astype(np.uint8)
        view=cv2.cvtColor(lab,cv2.COLOR_YCrCb2BGR)
    proof=dict(native_corner_mode=kind,raw_face_detail=identity['sharpness'],
               raw_cosine=identity['cosine_score'],bounded_luminance_contrast=detail)
    return Image.fromarray(cv2.cvtColor(view,cv2.COLOR_BGR2RGB)),(x,y,960,540),boxes,proof
