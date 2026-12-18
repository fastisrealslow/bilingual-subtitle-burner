"""Recover real portrait frames where a persistent video crop cuts off a chin."""
import math
from pathlib import Path


def clean_bottom(frame, engine, confirm):
    """Cut only below the subject. Source text can be absent between captions."""
    h,w=frame.shape[:2]
    boxes,_=engine(frame,use_det=True,use_rec=False,use_cls=False)
    boxes=confirm(frame,boxes if boxes is not None else [],engine)
    if any(min(p[1] for p in box)<.70*h for box in boxes):
        return 0
    return min([h]+[max(0,math.floor(min(p[1] for p in box))-8) for box in boxes])


def search(src,lo,hi,tmp,identify,detect,engine,confirm,error):
    import cv2
    import numpy as np
    from presentation import editorial_detail_ok, qr_is_plausible, qr_candidate_has_finders
    from replay_evidence import portrait_detail
    cap=cv2.VideoCapture(str(src))
    passed=[]
    seen=checked=0
    try:
        fps=cap.get(cv2.CAP_PROP_FPS)
        if not 1<=fps<=120 or not 0<=lo<hi:
            return None
        first=math.ceil(lo*fps)
        if not cap.set(cv2.CAP_PROP_POS_FRAMES,first):
            return None
        step=max(1,math.ceil((hi-lo)*fps/600))
        for n in range(first,math.ceil(hi*fps)):
            if not cap.grab():
                break
            if (n-first)%step:
                continue
            ok,raw=cap.retrieve()
            if not ok or abs(cap.get(cv2.CAP_PROP_POS_FRAMES)-n-1)>.5:
                continue
            h,w=raw.shape[:2]
            left,right=int(w*.21),int(w*.74)
            frame=raw[:int(h*.965),left:right]
            # Propose a bottom edge above coloured lower thirds. No colour filtering,
            # inpainting, enhancement or resizing on the accepted pixels.
            b,g,r=cv2.split(frame[int(h*.82):])
            yellow=(r>195)&(g>160)&(b<100)
            lines=np.flatnonzero(yellow.sum(axis=1)>w*.006)
            if len(lines):
                frame=frame[:int(h*.82)+int(lines[0])-8]
            seen+=1
            bottom=clean_bottom(frame,engine,confirm)
            if bottom<h*.72:
                continue
            path=Path(tmp).with_suffix(f'.native-{n}.png')
            original=frame[:bottom]
            if not cv2.imwrite(str(path),original):
                continue
            keep=False
            try:
                checked+=1
                try:
                    _,box,proof=identify([path])
                except error:
                    continue
                x,y,fw,fh=box
                if min(x,y)<0 or x+fw>right-left or y+fh>bottom or min(fw,fh)<96:
                    continue
                proof=portrait_detail(path,box,proof)
                if proof.get('cosine_score',0)<.45 or not editorial_detail_ok(proof):
                    continue
                if clean_bottom(original,engine,confirm)!=bottom or detect([path]):
                    continue
                found,points=cv2.QRCodeDetector().detect(original)
                if (found and points is not None and qr_is_plausible(points,right-left,bottom)
                        and qr_candidate_has_finders(original,points)):
                    continue
                passed.append((path,box,dict(proof,source_second=n/fps,
                    native_crop_xywh=[left,0,right-left,bottom],source_frame=n)))
                keep=True
                if len(passed)>=6:
                    break
            finally:
                if not keep:
                    path.unlink(missing_ok=True)
    finally:
        cap.release()
    print(f'[原片人像] 颜色初筛后{seen}帧，逐帧检查{checked}帧，候选{len(passed)}帧',flush=True)
    if not passed or detect([r[0] for r in passed]):
        return None
    return max(passed,key=lambda r:(r[2]['cosine_score'],r[2]['sharpness']))
