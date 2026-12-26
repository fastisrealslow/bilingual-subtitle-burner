"""Repair a missed year modifier only in a verified second-pass answer."""
from math import ceil
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

from publishing_experiment import digest, validate_choices

# Match an entire local phrase. Only a single modifier may be inserted.
YEAR = re.compile(r'(?<![零〇一二三四五六七八九十])([一二][零〇一九][零〇一二三四五六七八九]{2}年)(以前|以后)([一-鿿]{1,3})(?=[，。！？]|$)')


def candidate(rows, pick):
    claim = pick.get('story_selection') or {}
    text = ''.join(c['text'] for c in rows)
    if (pick['start'] != 0 or pick['end'] != len(rows)-1 or claim.get('company_holding_evidence_version')
            or digest(text) != claim.get('transcript_sha256')):
        return
    hits = []
    for i,c in enumerate(rows):
        for m in YEAR.finditer(c['text']):
            pos = m.end(1)
            chars = c.get('caption_chars') or []
            if (len(chars)!=len(c['text']) or ''.join(t[0] for t in chars)!=c['text']
                    or chars[pos][2]-chars[pos][1]<.38 or text.count(m[0])!=1):
                continue
            if any(m[0] in claim[k] for k in ('subject_quote','event_quote','detail_quote')):
                continue
            start,end = int(c['start'])-6,ceil(c['end'])+3
            if start-2<rows[0]['start'] or end+2>rows[-1]['end']:
                continue
            context=''.join(r['text'] for r in rows if r['start']<end+2 and r['end']>start-2)
            if context.count(m[1])!=1:continue
            hits.append((i,pos,m[0],m[1]+'底'+m[2]+m[3],start,end))
    if len(hits)==1:return hits[0]


def apply(rows,pick,proof):
    target=candidate(rows,pick)
    if target is None:return
    i,pos,old,new,start,end=target
    if (proof.get('quote')!=new or proof.get('window')!=[start,end]
            or not re.fullmatch('[0-9a-f]{64}',proof.get('pcm16le_16k_padded_sha256',''))
            or proof.get('sensevoice')!=2 or proof.get('paraformer')!=2):
        return
    # The original 以 spans the two sounds. Divide its existing display
    # interval, never move a cue boundary or alter raw alignment evidence.
    row=rows[i]
    chars=list(row['caption_chars'])
    ch,a,b=chars[pos]
    if ch!='以' or not row['start']<=a<b<=row['end']:return
    chars[pos:pos+1]=[['底',a,(a+b)/2],[ch,(a+b)/2,b]]
    revised=list(rows)
    revised[i]=dict(row,text=row['text'].replace(old,new),caption_chars=chars)
    claim=pick['story_selection']
    quotes={k:claim[k] for k in ('kind','subject_quote','event_quote','detail_quote')}
    next_pick=validate_choices(revised,[pick],dict(choices=[dict(index=0,**quotes)]))[0]
    note=dict(proof,cue_start=row['start'],original=old,display_time_interpolated=True)
    return revised,dated_detail(revised,next_pick,note),note


def dated_detail(rows,pick,note):
    """Prefer a complete, source-verified answer to a generic measure noun.

    Only change the title evidence, keeping the speaker, event, full text,
    original detail in the audit trail, and all independent title checks.
    """
    from publishing_experiment import title_focus
    claim=pick['story_selection']
    if claim.get('kind')!='company_case' or claim.get('company_holding_evidence_version'):return pick
    quote=note.get('quote','')
    if (not re.fullmatch(r'[一二][零〇一九][零〇一二三四五六七八九]{2}年底以[前后](?:买|买入|卖|卖出)的',quote)
            or note.get('sensevoice')!=2 or note.get('paraformer')!=2):return pick
    detail=quote+'。'
    text=''.join(c['text'] for c in rows)
    if (digest(text)!=claim.get('transcript_sha256') or text.count(detail)!=1
            or not any(c['start']==note['cue_start'] and c['text']==detail for c in rows)
            or not text.index(claim['subject_quote'])<text.index(detail)<text.index(claim['event_quote'])
            or re.search('[？?]',text.split(detail,1)[1].split(claim['event_quote'],1)[0])):return pick
    focus=title_focus(claim)
    if (not focus['subjects'] or ''.join(focus['subjects']) not in claim['subject_quote'] or not focus['details']
            or not set(focus['details'])<={'数量','产品数量','比例','份额','总量','数目','占比','金额'}
            or not re.search('持有|持仓|买入|卖出|建仓|清仓|减持|增持',claim['event_quote'])):return pick
    choice={k:claim[k] for k in ('kind','subject_quote','event_quote')}
    choice.update(index=0,detail_quote=detail)
    try:revised=validate_choices(rows,[pick],dict(choices=[choice]))[0]
    except (IndexError,ValueError):return pick
    note['previous_detail_quote']=claim['detail_quote']
    return revised


def review(src, rows, pick, directory, *, issues=None):
    target=candidate(rows,pick)
    if not target:return
    from recheck_quotes import observe
    _,_,old,quote,start,end=target
    if issues is not None and (not issues or any(not i.get('suspect_quote')
            or i['suspect_quote'] not in old for i in issues)):
        return
    with TemporaryDirectory(dir=directory) as folder:
        root=Path(folder)
        # Use the project's hash-pinned model preparer. This optional retry
        # cannot consume the normal pipeline's full title/encoding budget.
        subprocess.run([sys.executable,'-c',
                        'from pathlib import Path;from number_readback import prepare;'
                        'import sys;prepare(Path(sys.argv[1]))',str(root)],
                       cwd=Path(__file__).resolve().parent,check=True,timeout=180)
        wav=root/'audio.wav'
        subprocess.run(['ffmpeg','-nostdin','-v','error','-i',str(src),'-vn','-t',str(end+3),
                        '-ar','16000','-ac','1','-c:a','pcm_s16le',str(wav)],check=True,timeout=90)
        proof=observe(wav,root/'sv',root/'para',start,end,quote)
        return apply(rows,pick,proof)


def dated_drafts(claim,units,schema,speaker):
    """Draft from a bounded date reply. Never supply a speaker or review verdict."""
    from publishing_experiment import title_focus
    if (not claim or claim.get('kind')!='company_case' or claim.get('company_holding_evidence_version')
            or digest(''.join(units))!=claim.get('transcript_sha256')
            or set(schema.get('properties',{}))!={'b_focus','c_candidates'}):return
    try:guest=schema['properties']['b_focus']['properties']['b_evidence_ids']['items']['enum']
    except (KeyError,TypeError):return
    if not isinstance(guest,list) or any(type(i)!=int or not 0<=i<len(units) for i in guest):return
    question,event,detail=[claim[k] for k in ('subject_quote','event_quote','detail_quote')]
    m=re.fullmatch(r'([一二][零〇一九][零〇一二三四五六七八九]{2}年底以[前后])(买|买入|卖|卖出)的。',detail)
    if not m or not question.endswith(('？','?')):return
    focus=title_focus(claim)
    if len(focus['subjects'])!=1 or not 2<=len(focus['subjects'][0])<=6:return
    name=focus['subjects'][0]
    when,verb=m[1],m[2][0]
    action='买入' if verb=='买' else '卖出'
    dates=[i for i in guest if units[i]==detail]
    events=[i for i in guest if units[i]==event]
    if len(dates)!=1 or len(events)!=1 or dates[0]>=events[0]:return
    at=dates[0]
    names=[i for i in guest if i<at and name in units[i] and not re.search(r'[？?]|您|如果|比如|假设|老师|林总',units[i])]
    if not names or at-names[-1]>7:return
    if not all(i in guest for i in range(at,events[0]+1)):return
    lead=''.join(units[names[-1]:at])
    if (not re.search(r'(?:什么时候|什么时间|哪年|哪一年|什么时|何时|哪天|最后一次.{0,5}是什么)',lead)
            or re.search(r'如果|假设|别人|据说|听说|计划|准备|打算|哪家|另一|换个|不确定',lead)):return
    # Keep an exact transaction boundary. No claim about subsequent changes
    # in size, allocation, price, or whether a position is still held.
    base=f'{name}在{when}{action}'
    titles=[base,f'我{verb}{name}是在{when}',f'{verb}{name}的时间在{when}']
    if verb=='买' and re.fullmatch(r'(?:之后|后来|就是|其实|我|我们|就|都|，)*一直满仓持有。',event):
        titles[0]+='，之后一直满仓持有'
    return dict(b_focus=dict(a_claim=detail+event,b_evidence_ids=[names[-1],at,events[0]]),
                c_candidates=[dict(title=speaker+'：'+s,cover_title=base) for s in titles])
