"""Verify a one-character ASR confusion against two timed source subtitle frames."""
import re

# Keep the vocabulary narrow. Never infer quantities, names or negation.
PAIRS = {'风运气':'碰运气','不育的机会':'不遇的机会','几十年不育':'几十年不遇'}


def checked_cues(cues, read):
    result=list(cues)
    changes=[]
    for n,cue in enumerate(cues):
        text=cue['text']
        chars=cue.get('caption_chars') or []
        if text!=''.join(c[0] for c in chars) or any(len(c[0])!=1 for c in chars):continue
        for old,new in PAIRS.items():
            if text.count(old)!=1:continue
            i=text.index(old)
            k=i+next(j for j,(a,b) in enumerate(zip(old,new)) if a!=b)
            before,lo,hi=chars[k]
            if not cue['start']<=lo<hi<=cue['end']:continue
            candidate=text[:i]+new+text[i+len(old):]
            context=candidate[max(0,k-3):k+5]
            if len(context)<6 or not re.fullmatch('[一-鿿]+',context):continue
            times=[max(cue['start'],lo-.18),min(cue['end'],hi+.1)]
            if times[1]-times[0]<.22:continue
            proofs=[]
            for t in times:
                frame,lines=read(t)
                if any(old in line for line,score in lines):break
                matching=[(line,score) for line,score in lines if score>=.97 and context in line]
                if len(matching)!=1:break
                proofs.append(dict(frame=frame,subtitle=matching[0][0],confidence=float(matching[0][1])))
            if len(proofs)!=2 or proofs[0]['frame']>=proofs[1]['frame']:continue
            fixed=list(chars)
            fixed[k]=[candidate[k],lo,hi]
            result[n]=dict(cue,text=candidate,caption_chars=fixed)
            changes.append(dict(cue=n,before=before,after=candidate[k],start=lo,end=hi,proofs=proofs))
            break
    return result,changes


def verify_source(src, cues, ocr):
    if not any(old in c['text'] for c in cues for old in PAIRS):return cues,[]
    import cv2
    cap=cv2.VideoCapture(str(src))
    try:
        fps=cap.get(cv2.CAP_PROP_FPS)
        if not 1<=fps<=120:return cues,[]
        def read(t):
            index=round(t*fps)
            if not cap.set(cv2.CAP_PROP_POS_FRAMES,index):return -1,[]
            ok,frame=cap.read()
            if not ok or abs(cap.get(cv2.CAP_PROP_POS_FRAMES)-index-1)>.5:return -1,[]
            h=frame.shape[0]
            rows=ocr()(frame[int(.66*h):int(.90*h)])[0] or []
            return index,[(r[1],r[2]) for r in rows]
        return checked_cues(cues,read)
    except (cv2.error,ValueError,RuntimeError,OSError):
        return cues,[]
    finally:
        cap.release()
