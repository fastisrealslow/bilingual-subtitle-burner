"""Recover first-person episodes missed by the complete Q&A planner.

Output is only a proposed continuous interval. The normal history, story
classifier, evidence binding, speaker, picture and editorial reviews follow.
"""
import re

PAST = re.compile(r'当时|有一年|那时|那年|那个时候|我那会|后来|早年|我刚|过去|小时候|毕业|当年|以前|去年|前几年|有一次|第[一二三]次|我为了|去.{1,6}工作')
ACTION = re.compile(r'我(?:们)?[^。？！!?]{0,22}(?:买了|卖了|花了|买过|卖过|做过|开了|赚了|亏了|去了|去过|出差|毕业|工作|发工资|上班|抓住了|调研了|去.{1,6}买|投资了|碰到过|遇到过)')
NOT_EVENT = re.compile(r'如果|假如|要是|假设|按照我|你看|将来|准备|打算|计划|可能会|建议|应该|你们|您|主持人|林总|[？?]')
SHIFT = re.compile(r'^(?:啊|好|嗯|呃|那么|那|再|，|。)*(?:下面|接下来|下一|另外一个|最后我|谢谢|建议大家|刚才您|请问|林总|我今天(?:讲|说|做)|我现在要|下面我)')
END = re.compile(r'[。！!][”」』"]*$')
def additional(cues, existing):
    from source_selection import sentence_units, boundary_error
    from editorial_policy import transcript_integrity_error, MIN_SECONDS
    units = sentence_units(cues)
    occupied = [(p['start'],p['end']) for p in existing]
    proposals = []
    for i, u in enumerate(units):
        if not ACTION.search(u['text']) or NOT_EVENT.search(u['text']):
            continue
        if any(lo <= u['end'] and hi >= u['start'] for lo,hi in occupied):
            continue
        left = i
        for k in range(i-1,max(-1,i-4),-1):
            prev = units[k]['text']
            if PAST.search(units[left]['text']) and left < i:break
            if NOT_EVENT.search(prev) or SHIFT.search(prev) or not END.search(prev):break
            if not (PAST.search(prev) or ACTION.search(prev)):break
            left = k
        a = units[left]['start']
        if not PAST.search(''.join(x['text'] for x in units[left:i+1])):continue
        if any(a <= hi and lo <= u['end'] for lo,hi in occupied):continue
        ends = []
        for k in range(i,min(i+12,len(units))):
            x = units[k]
            b = x['end']
            duration = cues[b]['end']-cues[a]['start']
            if (duration > 75 or any(a <= hi and lo <= b for lo,hi in occupied)
                    or (k>i and (SHIFT.search(x['text']) or re.search('您|林总|请问',x['text'])))):
                break
            if k>i and cues[x['start']]['start']-cues[x['start']-1]['end'] > 3:break
            if duration>=max(20,MIN_SECONDS) and k>i and END.search(x['text']):
                ends.append((b,k))
        for b,k in reversed(ends):
            text = ''.join(r['text'] for r in cues[a:b+1])
            if len(text)>600 or transcript_integrity_error(text):continue
            p = dict(start=a,end=b,score=7,selection_method='personal_event_proposal_v1',
                     reason='原片中连续的第一人称经历，待独立核对事件、细节与完整性')
            if boundary_error(cues,p):continue
            proposals.append(p)
            occupied.append((a,b))
            break
        if len(proposals)==3:break
    return proposals

