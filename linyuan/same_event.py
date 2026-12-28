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
    audible=power>np.max(power)*1e-6
    if not audible.any():raise ValueError('missing audio')
    def peak(i):
        window=a[i:i+n]-a[i:i+n].mean()
        scores=correlate(b,window,mode='valid',method='fft')
        scores/=np.sqrt(np.maximum(1,power*np.dot(window,window)))
        scores[~audible]=0
        if not np.isfinite(scores).all() or np.max(np.abs(scores))>1.00001:
            raise ValueError('invalid correlation')
        j=int(np.argmax(scores))
        score=float(scores[j])
        scores[max(0,j-rate):j+rate]=0
        if scores.max()>.68:raise ValueError('ambiguous correspondence')
        return (offset+(j-int(i))/rate,score)

    hits=[]
    support=[]
    for idx,i in enumerate(np.linspace(0,len(a)-n,10,dtype=int)):
        clock,score=peak(i)
        # A tiny timing change within one window can split a strong peak.
        # Require two additional full windows covering that whole interval.
        # Never replace the first or last sample or align a second weak one.
        if score<.80:
            if (idx in (0,9) or score<.60 or support or i<n//2 or i+n+n//2>len(a)):
                raise ValueError('weak correspondence')
            pair=[peak(i-n//2),peak(i+n//2)]
            if (min(v for _,v in pair)<.80 or max(abs(t-clock) for t,_ in pair)>.01
                    or abs(pair[0][0]-pair[1][0])>.01):
                raise ValueError('unconfirmed speech window')
            support.append(dict(index=idx,original=[round(clock,6),round(score,5)],windows=pair))
            clock=sum(t for t,_ in pair)/2
            score=min(v for _,v in pair)
        hits.append([round(clock,6),round(score,5)])
    clocks=[x[0] for x in hits]
    t=float(np.median(clocks))
    for row in support:
        clocks.extend([row["original"][0],*(t for t,_ in row["windows"])])
    if max(clocks)-min(clocks)>.08 or t<0 or t+len(a)/rate>offset+len(b)/rate+.01:
        raise ValueError('edited or incomplete correspondence')
    return dict(start=round(t,3),end=round(t+len(a)/rate,3),hits=hits,
                **({"window_support":support} if support else {}))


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
    if 'window_support' in r:
        entry,=r['window_support']
        i=entry['index']
        left,right=entry['windows']
        t,score=entry['original']
        clocks=[x[0] for x in r['hits']]+[t,left[0],right[0]]
        if (type(i)!=int or not 0<i<9 or not .6<=score<.8
                or any(not .80<=v<=1 or not abs(at-t)<=.01 for at,v in (left,right))
                or not abs(left[0]-right[0])<=.01 or not max(clocks)-min(clocks)<=.080001
                or r['hits'][i]!=[round((left[0]+right[0])/2,6),round(min(left[1],right[1]),5)]):
            raise ValueError('invalid paired speech observations')
    units=sentence_units(cues)
    near=[u for u in units if r['start']-6<=cues[u['start']]['start']<=r['end']+6]
    if not near:raise ValueError('no corresponding answers')
    first=min(near,key=lambda u:abs(cues[u['start']]['start']-r['start']))
    last=min(near,key=lambda u:abs(cues[u['end']]['end']-r['end']))
    a,b=first['start'],last['end']
    # ASR can attach a pause filler after the previous speaker's full stop.
    # Only split at an actual timed cue aligned with the original question.
    if abs(cues[a]['start']-r['start'])>2.5:
        starts=[k for k in range(1,b)
                if abs(cues[k]['start']-r['start'])<=.25
                and re.search(r'[。！!][嗯啊呃哦][，,]$',cues[k-1]['text'])
                and .45<=cues[k]['start']-cues[k-1]['end']<=3
                and re.match(r'^(?:就是|那么|那|请问)?您',cues[k]['text'])
                and re.search(r'[？?]',''.join(c['text'] for c in cues[k:k+4])[:72])]
        if len(starts)==1:
            a=starts[0]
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
        if not matches and len(words)>=6:
            # A changed period can merge a short original quotation with
            # trailing interjections. Only accept an exact timed shingle set.
            exact=[c['text'] for c in cues[a:b+1]
                   if abs(c['start']-lo-r['start'])<=.25 and abs(c['end']-hi-r['start'])<=.25
                   and shingles(c['text'])==set(words) and text.count(c['text'])==1]
            if len(exact)==1:
                matches.append((1.,exact[0]))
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


def recording_candidates(title, duration, seeds, speaker='林园'):
    """Shortlist by unambiguous event date, speaker and runtime. No approvals."""
    from datetime import date, datetime, timedelta, timezone
    from source_admission_guard import restriction

    def day(text):
        dates = set()
        for y, m, d in re.findall(
                r'(?<![0-9])(20[0-9]{2})[-./年]?(\d{1,2})[-./月]?(\d{1,2})日?(?![0-9])', text):
            try:
                dates.add(date(int(y), int(m), int(d)))
            except ValueError:
                return None
        return next(iter(dates)) if len(dates) == 1 else None

    target = day(title)
    if not target or not speaker or speaker not in title or not 1200 <= duration <= 5400:
        return []

    def same_day(text, posted):
        # A bare month and day is a discovery clue only when it is also
        # the exact local upload date. Do not infer a year for an archive.
        if day(text)==target:
            return True
        if (not isinstance(posted,str) or re.search(r'20\d{2}',text)
                or len(re.findall(r'\d+月\d+日',text))!=1
                or not re.match(r'^\s*0?%d月0?%d日' % (target.month,target.day),text)):
            return False
        try:
            stamp=datetime.fromisoformat(posted.replace('Z','+00:00'))
            return bool(stamp.tzinfo and stamp.astimezone(timezone(timedelta(hours=8))).date()==target)
        except (ValueError,OverflowError):
            return False
    matches = {}
    for s in seeds:
        text = s.get('title') or ''
        pages = s.get('pages') or []
        url = s.get('url') or ''
        if (speaker not in text or not same_day(text,s.get('published_at')) or s.get('direct_dispatch') is not True
                or len(pages) != 1 or s.get('no_reprint') != 0
                or not re.fullmatch(r'https://www\.bilibili\.com/video/BV[0-9a-zA-Z]{10}/?', url)
                or url.rstrip('/').split('/')[-1] != s.get('bvid') or restriction(url, seeds)):
            continue
        size = pages[0].get('duration')
        if (isinstance(size, (float, int)) and 1200 <= size <= 5400
                and abs(size - duration) <= min(180, .05 * duration)):
            matches[url] = size
    return sorted(matches, key=lambda u: (abs(matches[u]-duration), u))


def find_recording(original, span, cues, title, duration, seeds, pcm, read_archive):
    """Read only admitted archives. Yield at most one hint per failed answer.

    read_archive(url) returns (manifest, mono_8khz_pcm, offset_seconds) or None.
    Input metadata narrows the scan, audio proves correspondence and the new
    master still has to pass normal source, transcript, duplicate and media QC.
    """
    best = None
    for url in recording_candidates(title, duration, seeds):
        if url == original['url']:
            continue
        try:
            archived = read_archive(url)
            if not archived:
                continue
            other, audio, offset = archived
            if other.get('url') != url:
                continue
            key, row = prepare(original, span, cues, other, pcm, audio, offset, seeds)
        except (ValueError, OSError):
            continue
        score = min(s for _, s in row['ranges'][0]['hits'])
        if best is None or score > best[0]:
            best = (score, key, row)
    return best[1:] if best else None


def recovery_hint(title, source, url, cues, pick, seeds):
    """Emit reproducible locations on framing rejection, not title or QA overrides."""
    claim = pick.get('story_selection') or {}
    segment = cues[pick['start']:pick['end'] + 1]
    text = ''.join(c['text'] for c in segment)
    if (source.get('passed') is not True or pick.get('selection_method') != 'source_question_answer_v2'
            or not url or not re.fullmatch('[0-9a-f]{64}', source.get('source_sha256') or '')
            or not text or digest(text) != claim.get('transcript_sha256')):
        return
    from source_admission_guard import restriction
    if restriction(url, seeds):
        return
    quotes = []
    for name in ('subject_quote', 'event_quote', 'detail_quote'):
        q = claim.get(name)
        if not q or text.count(q) != 1:
            return
        quotes.append([text.index(q), text.index(q) + len(q)])
    if not re.search(r'20\d{2}|[0-9]{1,2}月[0-9]{1,2}日',title or ''):
        source_titles={s.get('title') for s in seeds if s.get('url')==url
                       and s.get('direct_dispatch') is True and s.get('title')}
        if len(source_titles)==1:
            title=source_titles.pop()
    matches = [u for u in recording_candidates(title or '', source['duration_sec'], seeds)
               if u.rstrip('/') != url.rstrip('/')]
    if matches:
        span = dict(start=segment[0]['start'], end=segment[-1]['end'], kind=claim['kind'],
                    quotes=quotes, text_sha=digest(text))
        return dict(url=url, sha=source['source_sha256'], ranges=[span], candidates=matches,
                    media_approved=False)
