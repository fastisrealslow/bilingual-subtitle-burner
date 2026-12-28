"""Retain the full lower source edge during a brief, well tracked lean."""
import math


def proposal(samples,width,height):
    """Start with a steady guest envelope; all original frames still have to fit."""
    if len(samples)!=12 or any(r.get('status')!='not_excluded' for r in samples):
        return
    faces=[r['face'] for r in samples]
    if min(min(f[2:]) for f in faces)<128:
        return
    centers=[x+w/2 for x,y,w,h in faces]
    if max(centers)-min(centers)>.10*width:
        return
    head=min(y-.22*h for x,y,w,h in faces)
    # Keep generous headroom while avoiding source headings outside the shot.
    top=2*math.floor(min(.10*height,.55*head)/2)
    # Reserve lateral movement between samples and enough active pixels
    # for a full-size presenter on a portrait card.
    span=max(x+w for x,y,w,h in faces)-min(f[0] for f in faces)
    margin=max(24,.12*max(w for x,y,w,h in faces),(.75*(height-top)-span)/2)
    left=2*math.floor((min(f[0] for f in faces)-margin)/2)
    right=2*math.ceil((max(x+w for x,y,w,h in faces)+margin)/2)
    if not 0<=left<right<=width or not 0<top<height or height%2:
        return
    box=(left,top,right-left,height-top)
    # The live card places captions at row 632. Reserve ten percent of the
    # available picture height for motion and detector uncertainty, then
    # still check actual decoded images using the standard caption test.
    scale=min(2,680/box[2],.90*632/box[3])
    active=tuple(2*int(scale*p/2) for p in box[2:])
    if active[0]<384 or active[1]<510:return
    return box,active


def bottom_window(face, previous, size, marks, *, fps, frames, n, used):
    width,height=size
    if (not previous or len(face)<15 or not 10<=fps<=60
            or min(n,frames-n-1)<fps or used+1>min(round(fps),frames*.02)
            or not all(math.isfinite(float(x)) for x in face[:15])):
        return
    x,y,w,h=map(int,previous)
    fx,fy,fw,fh=map(float,face[:4])
    top=height-h
    if (x<0 or top<0 or x+w>width or min(fw,fh)<128 or face[14]<.9
            or not 0<=top-y<=min(12,.02*h) or top%2
            or not 0<fy+fh+2-height<=min(.07*fh,.04*height)
            or fx<x+8 or fx+fw>x+w-8 or fy-max(8,.22*fh)<top):
        return
    if any(x<c*width and x+w>a*width and top<d*height and height>b*height
           for a,b,c,d in marks):
        return
    # Preserve all measured eyes, nose and both mouth corners. The only
    # uncertainty may be below them, beyond the physical end of the frame.
    ys=face[5:14:2]
    # Measure the mouth clearance as a fraction of the face actually in
    # the image. A detector's extrapolated area below it has no pixels.
    visible_height=min(fh,height-fy)
    if (not all(x+8<=v<=x+w-8 for v in face[4:14:2])
            or min(ys[:2])<fy+.12*fh or max(ys[:2])>=ys[2]
            or ys[2]>=min(ys[3:]) or max(ys[3:])+.15*visible_height>height):
        return
    return (x,top,w,h)
