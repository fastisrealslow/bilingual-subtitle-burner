"""Recover an intact question and answer separated from an ASR fault.

No text substitutions, internal splices or inferred timestamps. Keep the
approved event AND detail. Only a company question may replace a previous
company question naming the same subject.
"""
import re

import publishing_experiment as story
from editorial_policy import MIN_SECONDS, transcript_integrity_error
from source_selection import boundary_error, sentence_units


def sentence_edge(cue, offset):
    """Split a joined answer/question only across a measured pause."""
    chars=cue.get('caption_chars') or []
    text=cue['text']
    if (not 0<offset<len(text) or len(chars)!=len(text)
            or any(len(c)!=3 or c[0]!=t or not cue['start']<=c[1]<=c[2]<=cue['end']
                   for t,c in zip(text,chars))
            or any(a[1]>b[1] for a,b in zip(chars,chars[1:]))):return
    end=max(c[2] for c in chars[:offset])
    if chars[offset][1]-end<.16 or end<=cue['start']:return
    return dict(cue,text=text[:offset],end=end,caption_chars=chars[:offset])


def recover(cues, pick, issues):
    claim=pick.get('story_selection') or {}
    if (not issues or pick.get('selection_method')!='source_question_answer_v2'
            or pick['start']!=0 or pick['end']!=len(cues)-1
            or claim.get('version')!=story.VERSION or claim.get('company_holding_evidence_version')):
        return
    text=''.join(c['text'] for c in cues)
    if story.digest(text)!=claim.get('transcript_sha256'):return
    faults=[r.get('suspect_quote') for r in issues]
    if any(not q or q not in text for q in faults):return
    event,detail=claim['event_quote'],claim['detail_quote']
    if any(text.count(q)!=1 for q in (event,detail)):return
    first=min(text.index(q) for q in (event,detail))
    last=max(text.index(q)+len(q) for q in (event,detail))
    # Keep all text through the answer. Only exit at a new interview question.
    end=len(text)
    for m in re.finditer(r'(?<=[。！!])(?:哎|那|嗯|好|啊|，|,)*(?:您|请问|那么您|一般.{0,18}多少|接下来|还有一个问题)',text):
        if m.start()<last:continue
        q=text[m.start():]
        if not re.match(r'[^。！!]{1,85}[？?]|[^。！!]{0,10}您(?:觉得|认为|怎么看|刚才说)',q):continue
        end=m.start()
        break
    rows=[]
    consumed=0
    for c in cues:
        n=end-consumed
        if n<=0:break
        part=c if n>=len(c['text']) else sentence_edge(c,n)
        if not part:return
        rows.append(part)
        consumed+=len(c['text'])
    if not rows or consumed<end or text[end-1] not in '。！!':return
    # Retain the original opening unless there is a fault before the event.
    options=[(0,claim['subject_quote'])]
    if claim['kind']=='company_case' and any(q in text[:first] for q in faults):
        names=[n for n in story.title_focus(claim)['subjects'] if len(n)>=2 and n not in {'时间','时候','现在','当年','目前','估值'}]
        for u in sentence_units(rows):
            if u['start']==0 or not u['text'].endswith(('？','?')):continue
            if not names or not all(n in u['text'] for n in names):continue
            if rows[u['start']]['start']-rows[u['start']-1]['end']<.16:continue
            if len(''.join(c['text'] for c in rows[:u['end']+1]))>first:continue
            options.append((u['start'],u['text']))
    for start,subject in options:
        portion=rows[start:]
        original=''.join(c['text'] for c in portion)
        if (original==text or not text[:end].endswith(original)
                or any(q in original for q in faults)
                or not all(q in original for q in (subject,event,detail))
                or not MIN_SECONDS<=portion[-1]['end']-portion[0]['start']<=330
                or transcript_integrity_error(original)):continue
        choice=dict(index=0,kind=claim['kind'],subject_quote=subject,event_quote=event,detail_quote=detail)
        candidate=dict(start=start,end=len(rows)-1,selection_method='source_question_answer_v2',
                       reason='按原声完整提问和回答收窄；保留原事件和细节，重新审核')
        if boundary_error(rows,candidate):continue
        try:
            validated=story.validate_choices(rows,[candidate],dict(choices=[choice]))[0]
        except (IndexError,ValueError):continue
        return portion,dict(validated,start=0,end=len(portion)-1)

