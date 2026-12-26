"""Retained interview covers: crop publisher marks before treating tiny edge text."""
import math
import re


def exclusions(rows, frame_index, full, logos):
    """Keep every measured logo, header and caption band as a hard exclusion.
    A few characters on a physical backdrop are not a full-width overlay.
    """
    hard=list(full)
    minor=[]
    for row in rows:
        if float(row['confidence'])<.75:continue
        x,y,r,b=row['rect']
        if not (b<.30 or y>.80 or (row['frame']==frame_index and (r<.20 or x>.80))):continue
        text=str(row['text'])
        rect=(max(0,x-.004),max(0,y-.004),min(1,r+.004),min(1,b+.004))
        if (b<=.25 and r-x<=.085 and b-y<=.095 and x>=.20 and r<=.80
                and 1<=len(text)<=4 and not re.search(
                    r'@|微博|视频|抖音|快手|版权|禁止|未经|哔哩|weibo|bili|douyin',text,re.I)
                and not any(x<d and r>a and y<e and b>c for a,c,d,e in logos)):
            if row['frame']==frame_index:minor.append(rect)
        elif rect not in hard:hard.append(rect)
    return hard,minor


def clean_corner(image, box, minor, face, detector):
    """Feather a small piece of background lettering only at a new outer corner.
    Never touch faces or use a patch to extend a frame or replace a source.
    """
    from PIL import Image, ImageFilter, ImageDraw
    import cv2
    import numpy as np
    x,y,w,h=box
    W,H=image.size
    view=image.crop((x,y,x+w,y+h))
    zones=[]
    for a,b,c,d in minor:
        left,top,right,bottom=a*W-x,b*H-y,c*W-x,d*H-y
        if right<=0 or bottom<=0 or left>=w or top>=h:continue
        if not (left>=w*.74 or right<=w*.26) or bottom>h*.25:continue
        pad=max(12,math.ceil(max(right-left,bottom-top)*.54))
        zone=(max(0,int(left-pad)),max(0,int(top-pad)),
              min(w,math.ceil(right+pad)),min(h,math.ceil(bottom+pad)))
        if zone not in zones:zones.append(zone)
    if not zones:return view,[]
    if len(zones)>2 or sum((c-a)*(d-b) for a,b,c,d in zones)>.025*w*h:
        raise ValueError('封面角落小字占比过大')
    detector.setInputSize((W,H))
    _,others=detector.detect(cv2.cvtColor(np.asarray(image),cv2.COLOR_RGB2BGR))
    if others is None:raise ValueError('无法复核角落与人脸距离')
    for fx,fy,fw,fh in [face]+[row[:4] for row in others]:
        if any(x+a<fx+1.4*fw and x+c>fx-.4*fw and y+b<fy+1.4*fh and y+d>fy-.5*fh
               for a,b,c,d in zones):
            raise ValueError('封面文字靠近人脸，必须换帧')
    for zone in zones:
        patch=view.crop(zone)
        mask=Image.new('L',patch.size,0)
        radius=max(2,min(patch.size)//14)
        inset=radius+1
        ImageDraw.Draw(mask).rounded_rectangle((inset,inset,patch.width-inset-1,patch.height-inset-1),
                                                radius=3*radius,fill=255)
        view.paste(patch.filter(ImageFilter.GaussianBlur(min(patch.size)*.38)),
                   zone,mask.filter(ImageFilter.GaussianBlur(radius)))
    return view,[list(z) for z in zones]
