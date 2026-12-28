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


def _outer_turn(cues, claim, faults, text, first, last):
    """Keep an intact follow-up between a disputed earlier turn and a host outro."""
    starts = []
    end = len(text)
    for unit in sentence_units(cues):
        i = unit['start']
        if not i or cues[i]['start'] - cues[i-1]['end'] < .16:
            continue
        prefix = ''.join(c['text'] for c in cues[:i])
        if not prefix.endswith(('。','！','!')):
            continue
        line = unit['text']
        if len(prefix) >= last:
            tail = text[len(prefix):]
            # A separate question about later events may be immediately
            # restated with its subject. Keep the earlier transaction intact.
            follow=re.fullmatch(r'(?:那么|那)?后来(?:您)?([一-鿿]{1,5}过)吗[？?]',line)
            if (follow and claim.get('kind')=='company_case'
                    and cues[i]['start']-cues[i-1]['end']>=1
                    and re.match(r'^后来[^。！？?!]{3,36}'+re.escape(follow[1])+r'吗[？?]',tail[len(line):])
                    and all(q in tail and q not in prefix for q in faults)
                    and not re.search(r'但是|不过|更正|不是|例外|其实|风险|条件|如果|除非|刚才|前提|准确|补充|说错|纠正|相反|仅限|只有|从来|绝对',tail)
                    and not re.search(r'从来|绝对|再也|永远|从未|再没|一直没|没有再',prefix)):
                end=len(prefix)
            # Only a final host recap. Never drop a condition, amount or warning.
            if (line == tail and len(tail) <= 96 and any(q in tail for q in faults)
                    and re.match(r'^(?:好[的了]?[，,]?|那么[，,]?)今天.{1,24}(?:谈了|讲了|聊了|分享了)',tail)
                    and not re.search(r'[？?0-9%％]|风险|注意|但|条件|如果|除非|前提|买|卖|建议|保证|不|没有|禁止|仅供|只能|切勿|提醒',tail)):
                end = len(prefix)
            if end != len(text):
                break
        following = text[len(prefix)+len(line):len(prefix)+len(line)+76].split('。')[0]
        if (claim['kind']=='personal_story' and len(prefix)+len(line) <= first
                and any(q in prefix for q in faults)
                and (re.match(r'^(?:那|那么|请问)?(?:您|你觉得|你认为|想问)',line) and line.endswith(('？','?'))
                     or re.match(r'^现在我们.{2,55}(?:什么时[候间]|如何|怎么)',line)
                     and re.search(r'如何|怎么|是否',following)
                     and '？' in following)):
            starts.append((i,claim['subject_quote']))
    return end,starts


def recover(cues, pick, issues):
    claim=pick.get('story_selection') or {}
    if (not issues or pick.get('selection_method')!='source_question_answer_v2'
            or pick['start']!=0 or pick['end']!=len(cues)-1
            or claim.get('version')!=story.VERSION or claim.get('company_holding_evidence_version')):
        return
    text=''.join(c['text'] for c in cues)
    if story.digest(text)!=claim.get('transcript_sha256'):return
    # Some reviewers identify the entire disputed sentence instead of a word.
    # Only discard a whole, uniquely located quote outside the retained answer.
    faults=[]
    for item in issues:
        q=item.get('suspect_quote',item.get('quote'))
        if not isinstance(q,str) or not q:return
        if 'suspect_quote' not in item and (len(q)<5 or text.count(q)!=1):return
        faults.append(q)
    if any(not q or q not in text for q in faults):return
    event,detail=claim['event_quote'],claim['detail_quote']
    if any(text.count(q)!=1 for q in (event,detail)):return
    first=min(text.index(q) for q in (event,detail))
    last=max(text.index(q)+len(q) for q in (event,detail))
    # Keep all text through the answer. Only exit at a new interview question.
    end,nested=_outer_turn(cues,claim,faults,text,first,last)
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
    for start,subject in options+nested:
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



def framing_failure(message):
    match = re.search(r'整段取景预检：源 (\d+(?:\.\d+)?)s，逐帧取景：来源角标无法避开且保留完整人脸', message)
    if match:
        return float(match[1])


def before_cutaway(cues, pick, failure_time):
    """Keep the full answer preceding a separate anecdote, never clip a claim.

    Only consider a switch to a past personal anecdote with a measured pause,
    after the final evidence sentence and before the actual framing failure.
    The original question and all three quotes must still be present once.
    """
    claim = pick.get('story_selection') or {}
    if (not cues or pick.get('selection_method') != 'source_question_answer_v2'
            or pick['start'] != 0 or pick['end'] != len(cues)-1
            or not cues[0]['start'] < failure_time < cues[-1]['end']
            or claim.get('version') != story.VERSION or claim.get('company_holding_evidence_version')):
        return
    text = ''.join(c['text'] for c in cues)
    if story.digest(text) != claim.get('transcript_sha256'):
        return
    quotes = {k:claim[k] for k in ('subject_quote','event_quote','detail_quote')}
    if any(not q or text.count(q)!=1 for q in quotes.values()):
        return
    units = sentence_units(cues)
    for i, unit in enumerate(units[:-2]):
        end = unit['end']
        if (cues[end]['end'] >= failure_time or not unit['text'].endswith(('。','！','!'))
                or cues[end+1]['start']-cues[end]['end'] < .5
                or cues[end+1]['start'] >= failure_time):
            continue
        # Require a distinct first-person episode, not a hedge, condition,
        # qualification, interrupted answer or second half of an argument.
        transition = units[i+1]['text'] + units[i+2]['text']
        if (not re.search(r'别人.{0,5}(笑话|问|说|叫)我|我记得|我讲.{0,3}(例子|故事)|我想起', units[i+1]['text'])
                or not re.search(r'过去|有一次|当时|当年|那时候|以前|那年',transition)
                or re.search(r'但是|不过|其实',units[i+1]['text'])
                or re.search(r'如果|假如|前提|并非|不是|风险|条件|除非|[？?]',transition)):
            continue
        portion = cues[:end+1]
        raw = ''.join(c['text'] for c in portion)
        if (not all(q in raw for q in quotes.values()) or not re.search('[？?]',raw[:120])
                or not MIN_SECONDS <= cues[end]['end']-cues[0]['start'] <= 330
                or re.search('建议大家|一定要买|保证收益|稳赚|推荐大家', raw)
                or transcript_integrity_error(raw)):
            continue
        candidate = dict(start=0,end=end,selection_method=pick['selection_method'],
                         reason='原问答及全部事实证据已结束，在后续独立往事之前按原声停顿收尾')
        if boundary_error(cues,candidate):
            continue
        try:
            choices = dict(choices=[dict(index=0,kind=claim['kind'],**quotes)])
            verified = story.validate_choices(cues,[candidate],choices)[0]
            from story_market_subject import market_event
            return portion,market_event(cues,verified)
        except (ValueError,IndexError):
            continue
