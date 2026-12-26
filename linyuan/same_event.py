"""Locate another recording of an intact answer. No media approval transfers."""
import hashlib
import re

from publishing_experiment import digest,validate_choices
from source_selection import sentence_units,boundary_error


def locate(original,other,offset=0,rate=8000):
    """Offline preparation using mono PCM. Reject cuts, loops and clock drift."""
    import numpy as np
    from scipy.signal import correlate
    a,b=(np.asarray(y,dtype=np.float64) for y in (original,other))
    n=rate*6
    if (a.ndim!=1 or b.ndim!=1 or len(a)<20*rate or len(b)<len(a)
            or not np.isfinite(a).all() or not np.isfinite(b).all()):
        raise ValueError('missing audio')
    powers=np.cumsum(np.r_[0.,b*b])
    power=powers[n:]-powers[:-n]
    hits=[]
    for i in np.linspace(0,len(a)-n,10,dtype=int):
        window=a[i:i+n]-a[i:i+n].mean()
        scores=correlate(b,window,mode='valid',method='fft')
        scores/=np.sqrt(np.maximum(1,power*np.dot(window,window)))
        j=int(np.argmax(scores))
        score=float(scores[j])
        scores[max(0,j-rate):j+rate]=0
        if score<.80 or scores.max()>.68:raise ValueError('ambiguous or weak correspondence')
        hits.append([round(offset+(j-int(i))/rate,6),round(score,5)])
    clocks=[x[0] for x in hits]
    t=float(np.median(clocks))
    if max(clocks)-min(clocks)>.08 or t<0 or t+len(a)/rate>offset+len(b)/rate+.01:
        raise ValueError('edited or incomplete correspondence')
    return dict(start=round(t,3),end=round(t+len(a)/rate,3),hits=hits)


def shingles(text):
    plain=re.sub(r'[^\w]','',text.lower())
    return {hashlib.sha256(plain[i:i+3].encode()).hexdigest()[:12] for i in range(len(plain)-2)}


def evidence(cues,span,match):
    rows=[c for c in cues if span['start']<=c['start'] and c['end']<=span['end']]
    text=''.join(c['text'] for c in rows)
    if digest(text)!=span['text_sha'] or abs(match['end']-match['start']-(span['end']-span['start']))>.1:
        raise ValueError('reference evidence changed')
    ranges=[]
    for a,b in span['quotes']:
        if text.count(text[a:b])!=1:raise ValueError('ambiguous anchor')
        i=0;selected=[]
        for c in rows:
            j=i+len(c['text'])
            if a<j and b>i:selected.append(c)
            i=j
        ranges.append([round(selected[0]['start']-span['start'],3),
                       round(selected[-1]['end']-span['start'],3),sorted(shingles(text[a:b]))])
    return dict(**match,kind=span['kind'],anchors=ranges,reference_text_sha=span['text_sha'],
                sample=sorted(shingles(text))[:48])


def select(cues,r):
    """Use the new transcript and its own sentence and cue times exclusively."""
    from editorial_policy import transcript_integrity_error
    if (len(r['hits'])!=10 or any(abs(t-r['start'])>.08 or not .8<=s<=1 for t,s in r['hits'])
            or len(r['sample'])<30 or len(r['anchors'])!=3):raise ValueError('incomplete cross-recording evidence')
    units=sentence_units(cues)
    near=[u for u in units if r['start']-6<=cues[u['start']]['start']<=r['end']+6]
    if not near:raise ValueError('no corresponding answers')
    first=min(near,key=lambda u:abs(cues[u['start']]['start']-r['start']))
    last=min(near,key=lambda u:abs(cues[u['end']]['end']-r['end']))
    a,b=first['start'],last['end']
    if (a>=b or abs(cues[a]['start']-r['start'])>2.5 or abs(cues[b]['end']-r['end'])>2.5
            or not 20<=cues[b]['end']-cues[a]['start']<=330):
        raise ValueError('incomplete transcript or boundary drift')
    text=''.join(c['text'] for c in cues[a:b+1])
    if (len(shingles(text).intersection(r['sample']))<.7*len(r['sample'])
            or transcript_integrity_error(text) or not re.search('[？?]',text[:100])):
        raise ValueError('different dialogue')
    pick=dict(start=a,end=b,selection_method='source_question_answer_v2',
              reason='同场录音交叉定位，按当前原片独立复核问答、画面和字幕')
    issue=boundary_error(cues,pick)
    if issue:raise ValueError(issue)
    quotes=[]
    for lo,hi,words in r['anchors']:
        if not words:raise ValueError('insufficient anchor text')
        matches=[]
        for u in near:
            if not a<=u['start']<=u['end']<=b:continue
            if abs(cues[u['start']]['start']-lo-r['start'])>3:continue
            for v in near:
                if not u['end']<=v['end']<=b or abs(cues[v['end']]['end']-hi-r['start'])>3:continue
                quote=''.join(c['text'] for c in cues[u['start']:v['end']+1])
                tokens=shingles(quote)
                score=2*len(tokens.intersection(words))/(len(tokens)+len(words))
                if score>=.58:matches.append((score,quote))
        if not matches:raise ValueError('source quote not independently reproduced')
        quotes.append(max(matches)[1])
    choice=dict(index=0,kind=r['kind'],subject_quote=quotes[0],event_quote=quotes[1],detail_quote=quotes[2])
    return validate_choices(cues,[pick],dict(choices=[choice]))[0]



def prepare(original,span,cues,other,pcm,comparison,offset,seeds):
    """Build one queue hint from an already admitted alternate master."""
    from source_admission_guard import restriction
    if (not other.get('parent') or other['url']==original['url'] or other['sha']==original['sha']
            or not all(re.fullmatch('[0-9a-f]{64}',x['sha']) for x in (original,other))
            or other.get('direct_dispatch') is not True or not 1200<=other['duration']<=5400
            or span not in original['ranges'] or restriction(other['url'],seeds)
            or restriction(original['url'],seeds)):
        raise ValueError('alternative unavailable')
    proof=evidence(cues,span,locate(pcm,comparison,offset))
    if proof['end']>other['duration']:raise ValueError('alignment outside alternate')
    row={k:other[k] for k in ('parent','url','sha','run_id')}
    row.update(reference_sha=original['sha'],ranges=[proof])
    return 'ly-story-replay-'+digest([other['sha'],proof['reference_text_sha']])[:10],row
