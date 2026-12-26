"""Measure facial motion in a native interview when the canvas center is empty."""


def pair(first,second,detector,rect):
    import cv2
    from live_motion import residual_motion
    x,y,w,h=[int(rect[k]) for k in ('x','y','width','height')]
    absent=dict(moving=False,reason='no_continuous_face')
    def largest(frame):
        boxes=detector(frame)
        if boxes is None or not len(boxes):return
        a,b,c,d=map(float,max(boxes,key=lambda p:p[2]*p[3])[:4])
        if not (min(c,d)>=48 and x<=a and y<=b and a+c<=x+w and b+d<=y+h):return
        return a+c/2,b+d/2,c,d
    f=largest(first)
    g=largest(second)
    if not f or not g:return absent
    # One fixed window for the pair. Never recenter two stationary images
    # independently or take a cut between two speakers as moving evidence.
    if any(abs(a-b)>.35*min(c,d) for a,b,c,d in zip(f[:2],g[:2],f[2:],g[2:])):return absent
    if any(max(a,b)>1.30*min(a,b) for a,b in zip(f[2:],g[2:])):return absent
    cx,cy,fw,fh=g
    rw,rh=min(w,int(1.5*fw)),min(h,int(1.5*fh))
    left=int(max(x,min(cx-rw/2,x+w-rw)))
    top=int(max(y,min(cy-rh/2,y+h-rh)))
    def gray(frame):
        area=frame[top:top+rh,left:left+rw]
        return cv2.resize(cv2.cvtColor(area,cv2.COLOR_BGR2GRAY),(240,180))
    return dict(residual_motion(gray(first),gray(second)),roi=[left,top,rw,rh])


def recheck(path,rect,detector,original):
    import cv2
    import numpy as np
    from live_motion import VERSION
    if (original.get('passed') is not False or original.get('window')!=rect
            or original.get('version')!=VERSION or len(original.get('samples',[]))!=12):
        raise ValueError('缺少原始全画面动作检查')
    cap=cv2.VideoCapture(str(path))
    try:
        fps=cap.get(cv2.CAP_PROP_FPS)
        seconds=cap.get(cv2.CAP_PROP_FRAME_COUNT)/fps if fps>0 else 0
        if seconds<15:raise ValueError('时长不足以逐段核实人物动作')
        samples=[]
        for t in np.linspace(1,seconds-2,24):
            frames=[]
            for offset in (0,.6):
                cap.set(cv2.CAP_PROP_POS_MSEC,float(t+offset)*1000)
                ok,frame=cap.read()
                if not ok:raise ValueError('人物动作采样解码失败')
                x,y,w,h=[int(rect[k]) for k in ('x','y','width','height')]
                if min(x,y)<0 or min(w,h)<=0 or x+w>frame.shape[1] or y+h>frame.shape[0]:
                    raise ValueError('人物动作区域越界')
                frames.append(frame)
            samples.append(dict(time=float(t),**pair(*frames,detector,rect)))
    finally:
        cap.release()
    thirds=[sum(s['moving'] for s in samples[i:i+8]) for i in (0,8,16)]
    return dict(version=VERSION,passed=sum(thirds)>=12 and min(thirds)>=2,
                samples=samples,moving_by_third=thirds,window=dict(rect),
                policy='affine_compensated_face_motion_v1',original=original)
