"""Source observations for framing and independent transcript review."""
import json
from pathlib import Path


def repeated_columns(rows):
    columns = []
    for r in rows:
        if len(r.get('rect', ())) != 4 or len(r.get('text', '')) < 3:
            continue
        x,y,u,v = r['rect']
        if (float(r.get('confidence') or 0) >= .75 and 0 <= x < u <= 1
                and 0 <= y < v <= 1 and u-x <= .055 and v-y >= .13
                and 'frame' in r):
            columns.append(r)
    result = set()
    for row in columns:
        near = [r for r in columns if all(abs(a-b) <= .012
                for a,b in zip(row['rect'],r['rect']))]
        if len({r['frame'] for r in near}) >= 3:
            x,y,u,v = zip(*(r['rect'] for r in near))
            result.add((max(0,min(x)-.004),max(0,min(y)-.006),
                        min(1,max(u)+.004),min(1,max(v)+.006)))
    return sorted(result)


def still_crop(windows, intervals, width, height):
    """Reuse coordinates only, never sample the resized composition."""
    if len(intervals) != 1 or set(windows) != {1}:
        return ''
    proof = windows[1][1]
    frame = proof.get('framing') or {}
    box = proof.get('first_crop')
    # A single measured reframe can supply portrait coordinates after settling.
    # Original frames are still identified and checked individually, including OCR.
    changes = frame.get('geometry_reframes') or []
    if (len(changes)==1 and changes[0].get('reason')=='stable guest between source columns'
            and changes[0].get('frame',1e9)<.1*proof.get('frames',0)
            and changes[0].get('replacement')
            and not frame.get('cut_frames')
            and frame.get('held_frames',0)>=.90*proof.get('frames',0)
            and proof.get('passed') is True):
        box=changes[0]['replacement']
    elif (proof.get('passed') is not True or not box or len(box) != 4
            or box != proof.get('last_crop') or proof.get('frames',0) < 2
            or frame.get('held_frames') != proof['frames']-1
            or frame.get('pan_frames') != 0 or frame.get('cut_frames') != []
            or frame.get('geometry_reframes') or any(type(i) != int for i in box)):
        return ''
    if not box or len(box)!=4 or any(type(i)!=int for i in box):
        return ''
    x,y,w,h = box
    if min(x,y) < 0 or min(w,h) <= 0 or x+w > width or y+h > height:
        return ''
    return f'crop={w}:{h}:{x}:{y}'


def recognition_notes(digest, start, end, text):
    """Additional ASR observations cannot modify subtitles or decide a verdict."""
    if not digest:
        return []
    data = json.loads(Path(__file__).with_name('replay_asr.json').read_text())
    return [row for row in data.get(digest, []) if row['quote'] in text.replace('，','')
            and start <= row['window'][0]-2 and end >= row['window'][1]+2]


def speech_restart(cue, nxt):
    import re
    text=cue['text']
    match=re.fullmatch(r'([他她我你])([我你他她]说[你我他她](?:这个|那个))，',text)
    chars=cue.get('caption_chars') or []
    after=nxt.get('caption_chars') or []
    if (not match or text[0]==text[1] or not nxt['text'].startswith(text[0])
            or not after or after[0][0]!=text[0] or len(chars)!=len(text)
            or ''.join(c[0] for c in chars)!=text):
        return None
    left=chars[1][1]-chars[0][2]
    right=after[0][1]-chars[-2][2]
    if .20<=left<=.8 and .8<=right<=2:
        return match[2],[round(left*1000),round(right*1000)]


def mark_paused_repeats(cues, digest, readings=()):
    """Punctuate measured restarts with independent recognition support. Preserve digits and word times."""
    import re
    if not cues:
        return cues, []
    rows = recognition_notes(digest,cues[0]['start'],cues[-1]['end'],
                             ''.join(c['text'] for c in cues))
    result, changes = list(cues), []
    for r in rows:
        word = r['quote']
        if (r['sensevoice'] != 2 or r['paraformer'] != 2
                or not re.fullmatch(r'([一二三四五六七八九零]{2})\1年',word)):
            continue
        a,b = r['window']
        for n,c in enumerate(result):
            text = c['text']
            chars = c.get('caption_chars') or []
            if (not a <= c['start'] < c['end'] <= b or text.count(word)!=1
                    or text != ''.join(t[0] for t in chars) or len(chars)!=len(text)):
                continue
            k = text.index(word)+2
            stop,resume = chars[k-1][2],chars[k][1]
            if not .30 <= resume-stop <= 1.2:
                continue
            result[n] = dict(c,text=text[:k]+'，'+text[k:],
                             caption_chars=chars[:k]+[['，',stop,stop]]+chars[k:])
            changes.append(dict(cue=n,before=word,after=word[:2]+'，'+word[2:],
                                start=stop,end=resume,proofs=[r]))
    for r in readings:
        if (not r.get('restart_ms') or r['sensevoice']!=2 or r['paraformer']!=2
                or r['quote'] not in r['agreement']):
            continue
        for n,c in enumerate(result[:-1]):
            if (c['start']!=r['cue_start'] or
                    speech_restart(c,result[n+1])!=(r['quote'],r['restart_ms'])):
                continue
            chars=c['caption_chars']
            stop=chars[0][2]
            text=c['text'][0]+'，'+c['text'][1:]
            result[n]=dict(c,text=text,caption_chars=chars[:1]+[['，',stop,stop]]+chars[1:])
            changes.append(dict(cue=n,before=c['text'],after=text,start=stop,
                                end=chars[1][1],proofs=[r]))
    return result, changes


def guest_window(samples, exclusions, width, height, output_size):
    """Propose a tighter shot only for a stable subject between two vertical labels."""
    import math
    from live_tracking import avoid_overlays
    faces = [r['face'] for r in samples if r.get('face')]
    if len(faces)<10 or output_size!=(632,470):
        return None
    columns = [a for a,b,c,d in exclusions if 0<c-a<.07 and d-b>.13]
    if not (any(.1<a<.4 for a in columns) and any(.6<a<.9 for a in columns)):
        return None
    centers = [x+w/2 for x,y,w,h in faces]
    right = min(centers)>width*.52
    if (not right and max(centers)>width*.48) or max(centers)-min(centers)>width*.075:
        return None
    top=min(y-h*.28 for x,y,w,h in faces)
    bottom=max(y+h+8 for x,y,w,h in faces)
    h=2*math.ceil(max(236,bottom-top,max(f[3] for f in faces)*1.62)/2)
    w=2*math.ceil(h*632/470/2)
    if w>width*.34 or h>height:
        return None
    x=round((sum(centers)/len(faces)-w/2)/2)*2
    y=round(((top+bottom-h)/2)/2)*2
    # Leave space for the entire vertical label even when the initial
    # shot is just below it. Otherwise a small upward movement forces a pan.
    if right:
        edge=min(a for a in columns if .6<a<.9)
        x=min(x,math.floor((edge*width-4-w)/2)*2)
    box=(x,y,w,h)
    try:
        for face in faces:
            box=avoid_overlays(box,face,width,height,exclusions)
        if any(avoid_overlays(box,face,width,height,exclusions)!=box for face in faces):
            return None
    except ValueError:
        return None
    if (right and box[0]<width*.48) or (not right and box[0]+w>width*.5):
        return None
    return box


def portrait_detail(path, box, identity):
    """Measure original and feed-size detail on the SAME identified face."""
    import cv2
    from cover_face_quality import measure
    score = identity.get('sharpness',0)
    if not 20 <= score < 60:
        return identity
    x,y,w,h = box
    pixels = cv2.imread(str(path))
    if (pixels is None or min(w,h)<96 or min(x,y)<0 or x+w>pixels.shape[1]
            or y+h>pixels.shape[0]):
        return identity
    face = pixels[y:y+h,x:x+w]
    detail = measure(face)
    result = dict(identity,inset_detail=detail,editorial_inset_floor=40)
    result.pop('sharpness_floor_unchanged',None)
    if score<40 and min(w,h)>=144:
        small = cv2.resize(face,(96,round(h*96/w)),interpolation=cv2.INTER_AREA)
        detail['detail_at_96'] = float(cv2.Laplacian(
            cv2.cvtColor(small,cv2.COLOR_BGR2GRAY),cv2.CV_64F).var())
    return result


def retained_portraits(lo, hi, extract, identify, detect, error):
    """Search the original excerpt, keeping only fully eligible portraits."""
    from presentation import editorial_detail_ok
    import subprocess
    candidates = []
    for n in range(64):
        # Visit all eight sections before probing a section again.
        t = round(lo+(hi-lo)*((n%8)*8+n//8+.5)/64,3)
        try:
            path = extract(t,'portrait-'+str(n))
        except subprocess.SubprocessError:
            continue
        if path is None:
            continue
        try:
            _,box,identity = identify([path])
        except error:
            continue
        x,y,w,h = box
        identity = portrait_detail(path,box,identity)
        if not editorial_detail_ok(identity) or identity.get('cosine_score',0)<.45:
            continue
        from PIL import Image
        with Image.open(path) as frame:
            if min(x,y)<0 or x+w>frame.width or y+h>frame.height:
                continue
        if detect([path]):
            continue
        candidates.append((path,box,dict(identity,source_second=t,retained_search_samples=n+1)))
        if len(candidates)>=6:
            break
    if not candidates or detect([c[0] for c in candidates]):
        return None
    return max(candidates,key=lambda c:(c[2]['sharpness']>=60,c[2]['cosine_score'],c[2]['sharpness']))
