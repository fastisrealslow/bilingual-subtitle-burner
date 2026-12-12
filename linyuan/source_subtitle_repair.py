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
    has_brand=any(re.search('[偏骗]仔癀',c['text']) for c in cues)
    if not has_brand and not any(old in c['text'] for c in cues for old in PAIRS):return cues,[]
    import cv2
    cap=cv2.VideoCapture(str(src))
    try:
        fps=cap.get(cv2.CAP_PROP_FPS)
        if not 1<=fps<=120:return cues,[]
        def read(t,text=None,pos=None):
            index=round(t*fps)
            if not cap.set(cv2.CAP_PROP_POS_FRAMES,index):return None if text is not None else (-1,[])
            ok,frame=cap.read()
            if not ok or abs(cap.get(cv2.CAP_PROP_POS_FRAMES)-index-1)>.5:return None if text is not None else (-1,[])
            h=frame.shape[0]
            if text is not None:
                return brand_proof(frame[int(.88*h):],ocr,index,text,pos)
            rows=ocr()(frame[int(.66*h):int(.90*h)])[0] or []
            return index,[(r[1],r[2]) for r in rows]
        result,changes=checked_cues(cues,read)
        if not has_brand:return result,changes
        fixed,extra=brand_cues(result,read)
        return fixed,changes+extra
    except (cv2.error,ValueError,RuntimeError,OSError):
        return cues,[]
    finally:
        cap.release()


def brand_cues(cues, read):
    """Only repair an aligned first character corroborated by the same interview."""
    correct = '片仔癀'
    if len({c['start'] for c in cues if correct in c['text']}) < 2:
        return cues,[]
    out = list(cues)
    changes = []
    for n,c in enumerate(cues):
        text = c['text']
        hits = list(re.finditer('[偏骗]仔癀',text))
        chars = c.get('caption_chars') or []
        if (len(hits)!=1 or len(chars)!=len(text) or any(len(r[0])!=1 for r in chars)
                or ''.join(r[0] for r in chars)!=text):continue
        pos = hits[0].start()
        before,lo,hi = chars[pos]
        if before not in ('偏','骗') or not c['start']<=lo<hi<=c['end']:continue
        times = [max(c['start'],lo-.18),min(c['end'],hi+.10)]
        if times[1]-times[0]<.22:continue
        proofs = []
        for t in times:
            proof = read(t,text,pos)
            if not proof or not proof['confidence']>=.97:break
            proofs.append(proof)
        if (len(proofs)!=2 or proofs[0]['frame']>=proofs[1]['frame']
                or proofs[0]['subtitle']!=proofs[1]['subtitle']):continue
        fixed = list(chars)
        fixed[pos] = ['片',lo,hi]
        out[n] = dict(c,text=text[:pos]+'片'+text[pos+1:],caption_chars=fixed)
        changes.append(dict(cue=n,before=before,after='片',start=lo,end=hi,proofs=proofs))
    return out,changes


def brand_proof(image,ocr,index,text,pos):
    # OCR can confuse the last glyph with 廣. It is never edited. Re-read
    # the prefix containing the disputed glyph separately at double size.
    import cv2
    rows=ocr()(image)[0] or []
    if any(text[pos:pos+3] in r[1] for r in rows):return None
    matches=[r for r in rows if re.fullmatch('[一-鿿]{1,8}片仔[癀廣][一-鿿]{2,8}',r[1])]
    if len(matches)!=1:return None
    box,line,score=matches[0]
    if line.count('片仔')!=1:return None
    i=line.index('片仔')
    if (not score>=.9 or pos<i or line[:i]!=text[pos-i:pos]
            or not text[pos+3:].startswith(line[i+3:])):return None
    left=min(x for x,y in box)
    right=max(x for x,y in box)
    unit=(right-left)/len(line)
    prefix=line[:i+2]
    region=image[:,max(0,round(left-1.2*unit)):round(left+len(prefix)*unit)]
    if unit<1 or not region.size:return None
    detail=ocr()(cv2.resize(region,None,fx=2,fy=2,interpolation=cv2.INTER_CUBIC))[0] or []
    if len(detail)!=1 or detail[0][1]!=prefix:return None
    return dict(frame=index,subtitle=line,context_confidence=float(score),
                verified_prefix=prefix,confidence=float(detail[0][2]))
