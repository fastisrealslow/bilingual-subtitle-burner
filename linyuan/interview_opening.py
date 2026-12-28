"""Bounded retry for an interview with a long personal introduction."""
import re
import time


def split_units(lines):
    """Do not let a question following a full stop share an evidence ID."""
    return [unit for text in lines for unit in re.split(
        r'(?<=[。！？!?])(?=(?:那|那么)?您[^。！？!?]{1,28}[？?])',text) if unit]


def question_timing(rows):
    """Use word times for mixed speech, keeping adjacent questions together."""
    if not rows:return []
    start=rows[0]['start']
    questions=[]
    last=start
    after_stop=True
    text=''
    sentence_start=None
    previous_question=False
    for index,row in enumerate(rows):
        chars=row.get('caption_chars') or []
        if ''.join(c[0] for c in chars)!=row['text']:return []
        for char,a,b in chars:
            if not (row['start']-.08<=a<=b<=row['end']+.08 and a>=last-.08):return []
            last=b
            if after_stop:
                sentence_start=a if index or text or questions else start
                after_stop=False
            text+=char
            if char in '。！？!?':
                if char in '？?':
                    if previous_question and questions:
                        questions[-1][1]=b-start
                    elif '您' in text and len(text)>=6:
                        questions.append([sentence_start-start,b-start])
                    else:return []
                previous_question=char in '？?'
                after_stop=True
                text=''
    if text or previous_question or not 2<=len(questions)<=6:return []
    return questions


def proposal(rows,quiet):
    if not 8<=len(rows)<=80:return
    # Only an explicit host self-introduction ending in a clean pause.
    # Preserve the subject and the entire question, follow-up and answer.
    for i in range(2,len(rows)-4):
        elapsed=rows[i]['start']-rows[0]['start']
        remaining=rows[-1]['end']-rows[i]['start']
        if not (12<=elapsed<=60 and 20<=remaining<=90 and elapsed>=.4*remaining):continue
        gap=rows[i]['start']-rows[i-1]['end']
        if not .32<=gap<=2:continue
        head=''.join(c['text'] for c in rows[:i])
        if not (re.search(r'我.{0,20}您',head) and re.search(r'我是|我个人|我的经历|我记得|我是您|我曾经',head)
                and not re.search(r'回答|回复|上一个问题|换个话题|请下一位|另一位|[如果假]如|如果|除非|前提是|在此条件下',head)):
            continue
        question=''.join(c['text'] for c in rows[i:i+4]).split('？')[0]
        if not (re.match(r'^(?:这种|这类|这个|对于|关于)?[\u4e00-\u9fff]{2,10}(?:是您|您认为|您觉得|您会|您怎么看)',question)
                and not re.match(r'^(?:这一点|这个问题|这个事情|这种情况|这种看法|这个观点|刚才|上面|前面)',question)):
            continue
        # A referenced action must be named again, not just "this/that".
        topic=re.split('是您|您认为|您觉得|您会|您怎么看',question)[0]
        topic=re.sub(r'^(?:这种|这类|这个|对于|关于)','',topic)
        if not any(topic[j:j+2] in head for j in range(len(topic)-1)):continue
        retained=[dict(c) for c in rows[i:]]
        cut=round(rows[i]['start']-min(.12,gap/3),6)
        retained[0]['start']=cut
        times=question_timing(retained)
        if not times or times[0][0]!=0 or times[0][1]>remaining*.4:continue
        if quiet(cut):return i,retained,times


def recover(cues,a,b,pick,digest,url,state,inventory,now,quiet):
    from source_selection import boundary_error
    from historical_sections import discovery_state,fingerprint,fresh
    if (not url or not re.fullmatch('[0-9a-f]{64}',digest or '') or not state.get('published')
            or not inventory.get('artifacts') or not 0<=now-inventory.get('updated_at',0)<10800
            or not 0<=a<b<len(cues) or (pick.get('start'),pick.get('end'))!=(0,b-a)
            or pick.get('selection_method')!='source_question_answer_v2' or pick.get('field_dialogue')
            or pick.get('story_selection') or pick.get('intro_retry')):return
    result=proposal(cues[a:b+1],quiet)
    if not result:return
    offset,retained,times=result
    trial=list(cues)
    trial[a+offset]=retained[0]
    absolute=dict(start=a+offset,end=b,selection_method='source_question_answer_v2')
    ledger=discovery_state(state,inventory,time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(now)))
    if boundary_error(trial,absolute) or not fresh(trial,absolute,digest,url,ledger,(),fingerprint):return
    return a+offset,retained,dict(absolute,start=0,end=len(retained)-1,intro_retry=True,
                                 reason='从原声停顿开始，完整保留独立提问、追问和回答',question_times=times)
