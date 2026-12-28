"""Retain the full lower source edge during a brief, well tracked lean."""
import math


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
