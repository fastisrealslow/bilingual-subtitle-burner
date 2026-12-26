"""Propose source-sentence ranges missed by explicit Q&A/chapter rules.

No proposal is editorial, subtitle, identity, picture or publication approval.
The existing automatic argument reader and every final gate still run.
"""
import hashlib
import json
import math
import re
import time
from pathlib import Path

import editorial_policy as editorial
import source_selection as selection

VERSION = 2026121304
MEDIUM_SOURCE_MIN_SECONDS = 60
MAX_WINDOW_CHARS = 6000
OVERLAP_SECONDS = 330
MAX_RETRY_PAIRS = 400


def eligible_duration(duration):
    """Allow a complete argument inside a medium source after rule selection fails."""
    minimum = max(20,editorial.MIN_SECONDS) if editorial.CONTENT_POLICY == 'reference_v1' else 900
    return (type(duration) in (int, float) and math.isfinite(duration)
            and minimum <= duration <= 5400)


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,
                                    separators=(',',':')).encode()).hexdigest()


def opening_allowed(text):
    # Classification only; never strip or rewrite a source cue.
    plain=re.sub(r'^(?:[啊嗯呃哦][，,、\s]*|对[，,、\s]+)+','',text)
    # A complete market observation can introduce a contrast. Do not remove
    # any words, and keep generic "那么这个..." continuations ineligible.
    if re.fullmatch(r'那么[，, ]*表面上(?:大家|我们)?看(?:着|起来)?[^。？！?]{0,16}(?:龙头股?|股市|指数|股票|市场)(?:就|又|都|在)?(?:涨|跌|上涨|下跌)了[。！!]',plain):
        return True
    # A discourse marker before a complete self-directed research question
    # does not require a missing antecedent. Keep the actual source words.
    if re.fullmatch(r'那么[，, ]*我们(?:应该|到底应该|应当|需要)(?:研究|关注|分析)什么(?:行业|企业|公司|方向)?[呢啊]?[？?]',plain):
        return True
    return bool(len(re.sub(r'\W','',plain))>=8 and not re.match(
        r'^(?:因为|所以|但是|因此|不过|而且|然后|实际上|除此|其中|'
        r'它|他|她|他们|这个|这些|这种|这就是|那个|那些|那是|那就|那么)',plain))


def opening_error(text):
    plain=re.sub(r'^(?:[啊嗯呃哦][，,、\s]*|对[，,、\s]+)+','',text)
    if re.match(r'^(?:这|那)(?:就|也|也就)?是(?:我|我们)(?:个人)?的?'
                r'(?:看法|观点|想法|判断|意思|结论)(?:[，,。]|$)',plain):
        return 'opening_only_refers_to_a_previous_view'
    # A camera-safe interval can start halfway through the explanation.
    if re.match(r'^(?:这(?:也|才)?是(?:产生|形成|导致|造成|带来|决定|影响|实现|取得)|'
                r'还有一[个条点](?:就是|是)|和[^，。！？]{1,12}有关[，。])',plain):
        return 'missing_opening_premise'
    return None


def pending_subject(cues,a,b):
    # ASR sometimes puts a full stop between a topical noun and its predicate.
    if b+1>=len(cues):return False
    tail=''.join(c['text'] for c in cues[max(a,b-3):b+1])
    return bool(re.search(r'[，,](?:这种|这样的|这类|这些)(?:公司|企业|行业|股票|产品)[。！？!?]$',tail)
                and re.match(r'^(?:应该|可能|将会|会|就会|可以|才能|往往|一般|都是|还是)',cues[b+1]['text']))


def interview_units(cues):
    """Keep a stand-alone interviewer question with its dependent reply."""
    units=selection.sentence_units(cues)
    for i in range(len(units)-1):
        prev,answer=units[i:i+2]
        q=prev['end']
        if q<=prev['start'] or answer['start']!=q+1 or prev.get('joined_question'):continue
        question=cues[q]['text']
        # A pause can leave a new, explicit topic attached to the last
        # comma of an unrelated answer. Keep that topic with its explanation.
        change=(re.fullmatch(r'至于(?:你|您)(?:说|提到)(?:的)?[一-鿿A-Za-z0-9]{2,12}(?:是吧|对吧)[？?]',question)
                and not re.search(r'(?:说|提到)(?:的)?(?:这|那|它|他|她|此|其)',question)
                and re.search(r'[，,]$',cues[q-1]['text'])
                and 1<=cues[q]['start']-cues[q-1]['end']<=3
                and 0<=cues[q+1]['start']-cues[q]['end']<=1.5
                and len(answer['text'])>=8 and not selection.unresolved_question_tail(answer['text']))
        if not change:
            if not re.fullmatch(r'您[^。？！?!]{5,25}(?:吗|呢|么)[？?]',question):continue
            if not re.match(r'^(?:多一点|少一点|多一些|少一些|是的|对的)[啊呀，,。]',answer['text']):continue
            if not (re.search(r'[嗯啊]$',cues[q-1]['text'])
                    and .6<=cues[q]['start']-cues[q-1]['end']<=3
                    and 0<=cues[q+1]['start']-cues[q]['end']<=1.5):continue
        # Keep every original cue. The newly exposed unfinished prefix must
        # never become a suggested end point for the preceding answer.
        units[i]=dict(prev,end=q-1,text=prev['text'][:-len(question)],no_end=True)
        units[i+1]=dict(answer,start=q,text=question+answer['text'],joined_question=True)
    return units


def windows(cues):
    units=interview_units(cues)
    rows=[dict(unit,description=f"{unit['start']}-{unit['end']}|"
        f"{cues[unit['start']]['start']:.2f}-{cues[unit['end']]['end']:.2f}|{unit['text']}")
        for unit in units]
    result=[];start=0
    while start<len(rows):
        end=start;size=0
        while end<len(rows) and (end==start or size+len(rows[end]['description'])+1<=MAX_WINDOW_CHARS):
            size+=len(rows[end]['description'])+1;end+=1
        result.append(rows[start:end])
        if end==len(rows):break
        cutoff=cues[rows[end-1]['end']]['end']-OVERLAP_SECONDS
        # Progress is mandatory even when one unusually long source sentence
        # fills the window. No timestamp inside that sentence is invented.
        start=next((i for i in range(start+1,end)
                    if cues[rows[i]['start']]['start']>=cutoff),end)
    return result


def failed_picture_ranges(cues, picks, rejections):
    """Use only this attempt's measured obstructions or fully rejected clips."""
    if not picks or len(picks)!=len(rejections):
        return ()
    excluded=[];has_picture=False
    for n,(pick,failure) in enumerate(zip(picks,rejections),1):
        if (failure.get('part')!=n or failure.get('stage')!='part-quality'
                or failure.get('retryable') is not False):
            return ()
        reason=failure.get('reason','')
        a,b=pick['start'],pick['end']
        if reason.startswith('与已发布内容文字指纹重复：转写片段重合'):
            # A complete duplicate can coexist with separate failed pictures.
            # Never use this path for all-duplicate batches: those already
            # received one disjoint proposal attempt before part processing.
            excluded.append((a,b))
            continue
        has_picture=True
        missing=re.fullmatch(r'动态取景连续(\d+\.\d{2})秒缺少人脸',reason)
        gap=failure.get('source_gap')
        switch=re.fullmatch(r'动态取景剩余帧即使全部匹配也达不到80%：已匹配(\d+)/(\d+)，总帧数(\d+)；身份匹配但人脸短边不足96px的帧数\d+',reason)
        if ((missing or switch) and isinstance(gap,(list,tuple)) and len(gap)==2
                and all(type(t) in (float,int) and math.isfinite(t) for t in gap)):
            lo,hi=gap
            validated=missing and 2<hi-lo<=3 and abs(hi-lo-float(missing[1]))<=.0051
            if switch and hi-lo>2 and lo-cues[a]['start']>=20:
                matched,decoded,total=map(int,switch.groups())
                validated=(0<matched<decoded<=total and matched+total-decoded<math.ceil(total*.8))
            if validated and cues[a]['start']<=lo<hi<=cues[b]['end']:
                affected=[i for i in range(a,b+1)
                          if cues[i]['start']<=hi+1 and cues[i]['end']>=lo-1]
                if affected:
                    excluded.append((affected[0],affected[-1]))
                    continue
        exact=re.fullmatch(r'整段取景预检：源 (\d+(?:\.\d+)?)s，.+',reason)
        if exact:
            t=float(exact[1])
            if not cues[a]['start']<=t<=cues[b]['end']:
                return ()
            # Drop the entire affected source sentence, even if a cue spans
            # the obstruction. A cut is never made at an arbitrary video frame.
            affected=[i for i in range(a,b+1)
                      if cues[i]['start']<=t+1 and cues[i]['end']>=t-1]
            if affected:
                excluded.append((affected[0],affected[-1]))
                continue
        elif not reason.startswith(('动态取景剩余帧即使全部匹配也达不到80%',
                                    '动态取景连续','原画无法通过真人画面清理门禁',
                                    '来源角标无法避开且保留完整人脸')):
            return ()
        excluded.append((a,b))
    return tuple(excluded) if has_picture else ()


def failed_audit_ranges(cues,picks,rejections):
    """Isolate exact source quotes, never correct an ASR issue or join its sides."""
    prefix='原始ASR存在影响理解的疑点，禁止猜改后发布：'
    if not picks or len(picks)!=len(rejections):return ()
    removed=[]
    for i,(pick,rejection) in enumerate(zip(picks,rejections),1):
        reason=rejection.get('reason','')
        if (rejection.get('part')!=i or rejection.get('stage')!='part-quality'
                or rejection.get('retryable') is not False or not reason.startswith(prefix)):
            return ()
        try:issues=json.loads(reason[len(prefix):])
        except ValueError:return ()
        if not isinstance(issues,list) or not issues:return ()
        a,b=pick['start'],pick['end']
        text=''.join(c['text'] for c in cues[a:b+1])
        for issue in issues:
            if not isinstance(issue,dict):return ()
            quote=issue.get('quote')
            suspect=issue.get('suspect_quote')
            if (not isinstance(quote,str) or not isinstance(suspect,str) or not suspect.strip()
                    or suspect not in quote or text.count(quote)!=1):
                return ()
            start=text.index(quote);end=start+len(quote)
            offset=0;affected=[]
            for j in range(a,b+1):
                stop=offset+len(cues[j]['text'])
                if stop>start and offset<end:affected.append(j)
                offset=stop
            if not affected:return ()
            removed.append((affected[0],affected[-1]))
    return tuple(sorted(set(removed)))


def disjoint_retry_ranges(cues,picks,rejections):
    """For a mixed batch, discard whole failed parts before seeking another answer."""
    if not picks or len(picks)!=len(rejections):return ()
    removed=[]
    visual=False
    contradictory=False
    for i,(pick,failure) in enumerate(zip(picks,rejections),1):
        if (failure.get('part')!=i or failure.get('stage')!='part-quality'
                or failure.get('retryable') is not False):return ()
        a,b=pick.get('start'),pick.get('end')
        if type(a)!=int or type(b)!=int or not 0<=a<=b<len(cues):return ()
        reason=failure.get('reason')
        if not isinstance(reason,str):return ()
        if reason.startswith(('动态取景剩余帧即使全部匹配也达不到80%',
                '原画无法通过真人画面清理门禁','来源角标无法避开且保留完整人脸',
                '真人动态区仍有稳定来源角标：','真人动态区仍有原素材字幕或免责声明条',
                '真人动态区检出跨帧变化的原素材字幕','真人动态区检出持续黑边/错误取景',
                '标题前动态窗口缺少持续局部动作：')):
            visual=True
        elif reason.startswith(('整段取景预检：源 ','动态取景连续')):
            if not failed_picture_ranges(cues,[pick],[dict(failure,part=1)]):return ()
            visual=True
        elif reason=='供需原话存在相反的数量关系，须更换独立选段':
            if editorial.transcript_integrity_error(''.join(r['text'] for r in cues[a:b+1]))!=reason:return ()
            contradictory=True
        elif reason.startswith('原始ASR存在影响理解的疑点，禁止猜改后发布：'):
            if not failed_audit_ranges(cues,[pick],[dict(failure,part=1)]):return ()
        elif not (reason.startswith('与已发布内容文字指纹重复：转写片段重合') or
                re.match(r'完整观点验收未通过：(complete_argument|standalone_opening|reasoning_present|natural_ending)；',reason)):
            return ()
        removed.append((a,b))
    if not (visual or contradictory):
        # A completed editorial rejection is local to that answer. Only
        # re-read whole, separate answers when every rejected part has a
        # complete audit and none reports a disputed word or missing proof.
        if not all(re.fullmatch(
                r'完整观点验收未通过：(complete_argument|standalone_opening|reasoning_present|natural_ending)'
                r'；完整性理由：[^；\n]+；原文问题：\[\]',r['reason']) for r in rejections):
            return ()
        blocked=tuple(sorted(set(removed+list(quoted_speaker_conflicts(cues)))))
        return blocked if any(request(group) for group in remaining_windows(cues,blocked)) else ()
    return tuple(sorted(set(removed+list(quoted_speaker_conflicts(cues)))))


def distinct_picture_backups(ranked):
    """Try the strongest preview and a separate answer before nearby variants."""
    if len(ranked)<2:return list(ranked)
    first=ranked[0]
    for other in ranked[1:]:
        if other['end']<first['start'] or other['start']>first['end']:
            return [first,other]
    return ranked[:2]


def quoted_speaker_conflicts(cues):
    """Omit ambiguous self-address, never rewrite the words or speaker."""
    excluded=[]
    for row in selection.sentence_units(cues):
        quote=re.search(r'(?:人说|对我说|跟我说)[：:][“「]?([一-鿿]{2,3})[，,]你这个人',row['text'])
        if quote and quote[1] != '林园':
            excluded.append((row['start'],row['end']))
    return excluded


def remaining_windows(cues, excluded):
    """Only intact source sentences outside excluded time ranges."""
    if not excluded:
        return windows(cues)
    result = []
    seen = set()
    for rows in windows(cues):
        group = []
        for row in [*rows, None]:
            if row is not None and not any(
                    row['start'] <= end and start <= row['end'] for start, end in excluded):
                group.append(row)
                continue
            if group:
                start,end = group[0]['start'],group[-1]['end']
                if ((start,end) not in seen
                        and cues[end]['end']-cues[start]['start'] >= editorial.MIN_SECONDS):
                    result.append(group)
                    seen.add((start,end))
                group = []
    return result


def retry_windows(cues,groups):
    """Keep the longest first read. Spend the second on the most new material."""
    if len(groups)<=1:return list(groups)
    def bounds(g):
        return cues[g[0]['start']]['start'],cues[g[-1]['end']]['end']
    def duration(g):
        a,b=bounds(g)
        return b-a
    ranked=sorted(groups,key=duration,reverse=True)
    left,right=bounds(ranked[0])
    def novel(g):
        a,b=bounds(g)
        return b-a-max(0,min(right,b)-max(left,a))
    return [ranked[0],max(ranked[1:],key=novel)]


def request(rows, *, minimum=20):
    if sum(len(row['description'])+1 for row in rows)>MAX_WINDOW_CHARS:
        return None  # Never truncate or split an oversized source sentence.
    starts=[row['start'] for row in rows if opening_allowed(row['text'])]
    ends=[row['end'] for row in rows if not row.get('no_end') and not selection.unresolved_question_tail(row['text'])]
    if not starts or not ends:return None
    item=dict(type='object',additionalProperties=False,required=['start','end'],properties={
        'start':dict(type='integer',enum=starts),'end':dict(type='integer',enum=ends)})
    schema=dict(type='object',additionalProperties=False,required=['picks'],properties={
        'picks':dict(type='array',maxItems=3,items=item)})
    prompt=('这是原始长篇讲话的一组完整原句，现有规则没有识别出问答/章节。'
        '只提出最多三个不同的连续片段供后续独立审核，不判断成片合格，不写标题或摘要。'
        '优先本人实际经历、选择及理由，或点名公司的具体事情；没有适合的片段可返回空数组。'
        f'每段{minimum}至330秒，按原声起止秒核算，不用固定时长切割、不拼接。'
        '开头必须独立交代主题，保留必要问题和前提；不能从“因为/所以/它/这个”这类依赖前文的句子开始。'
        '同一件事的理由、条件、否定和自然结尾都要保留，不能只留结论。'
        '不要跨入新话题，不要把下一问及其铺垫接在前一段后面，不用寒暄或片尾凑时长。'
        'start/end只选允许的原始字幕编号，不是秒数、行号或句子序号。'
        '每行格式是字幕起止编号|原声起止秒|完整原句。仅返回规定JSON。\n'
        +'\n'.join(row['description'] for row in rows))
    return prompt,schema


def proposal_error(cues, first, a, b):
    """Apply the same checks to the initial picks and each measured alternative."""
    reason = opening_error(first)
    if not editorial.MIN_SECONDS <= cues[b]['end'] - cues[a]['start'] <= 330:
        return reason or 'duration_outside_source_policy'
    if not reason and pending_subject(cues,a,b):return "missing_subject_predicate"
    return (reason or selection.boundary_error(cues, dict(start=a, end=b))
            or editorial.transcript_integrity_error(''.join(c['text'] for c in cues[a:b+1])))


def validate(cues,rows,data):
    if not isinstance(data,dict) or set(data)!={'picks'} or not isinstance(data['picks'],list) or len(data['picks'])>3:
        raise ValueError('Invalid keynote proposal response')
    allowed=request(rows)
    if allowed is None:return [],[]
    props=allowed[1]['properties']['picks']['items']['properties']
    accepted=[];rejected=[]
    for row in data['picks']:
        if (not isinstance(row,dict) or set(row)!={'start','end'}
                or any(type(row[k]) is not int or row[k] not in props[k]['enum'] for k in ('start','end'))
                or row['start']>row['end']):
            raise ValueError('Proposal cuts inside a sentence or uses a forbidden opening/ending')
        a,b=row['start'],row['end']
        first=next(unit['text'] for unit in rows if unit['start']==a)
        reason=proposal_error(cues,first,a,b)
        if reason:
            rejected.append(dict(start=a,end=b,reason=reason));continue
        accepted.append(dict(start=a,end=b,score=7,
            reason='从原始完整句提出连续候选，仍须独立观点、字幕和画面验收',
            selection_method='model_proposed_source_sentences_v1'))
    return accepted,rejected


def duration_retry(cues, rows, rejected):
    """Let the reader reconsider complete sentences with measured legal endpoints."""
    if not rejected or any(r['reason'] not in ('duration_outside_source_policy',
            'missing_opening_premise','missing_subject_predicate') for r in rejected):
        return None
    return measured_request(cues,rows,rejected)


def measured_request(cues,rows,rejected=()):
    query=request(rows)
    if query is None:return None
    prompt,schema=query
    fields = schema['properties']['picks']['items']['properties']
    starts = fields['start']['enum']
    ends = fields['end']['enum']
    # Dense windows can have thousands of pairs. Keep the model's proposed
    # start OR end in that case, with the opposite endpoint still free for
    # independent selection. Never auto-extend a short clip to the nearest cue.
    pairs = [(a, b) for a in starts for b in ends
             if a <= b and editorial.MIN_SECONDS <= cues[b]['end'] - cues[a]['start'] <= 330]
    if len(pairs) > MAX_RETRY_PAIRS and rejected:
        anchors = {r['start'] for r in rejected}
        tails = {r['end'] for r in rejected}
        pairs = [(a, b) for a, b in pairs if a in anchors or b in tails]
        if len(pairs) > MAX_RETRY_PAIRS:
            # Keep alternatives across the window, including the last pick.
            pairs = [pairs[i * (len(pairs) - 1) // (MAX_RETRY_PAIRS - 1)]
                     for i in range(MAX_RETRY_PAIRS)]
    if len(pairs)>MAX_RETRY_PAIRS:return None
    first = {row['start']: row['text'] for row in rows}
    options = [f'{a}-{b}' for a, b in pairs if not proposal_error(cues, first[a], a, b)]
    if not options:
        return None
    if not rejected:
        prompt=prompt.replace('原始长篇讲话','原始短片')
    prompt += (('\n之前选的片段时长或上下文不完整。重新阅读，' if rejected else '\n原片不足一分钟，')
               + '只从以下编号组合选择完整观点，'
               '若要补回原句，只能补同一观点缺少的前提、理由或结论。'
               '内容不足时返回空数组，禁止拼凑时长。用字符串“起点-终点”返回。\n'
               + '、'.join(options))
    schema['properties']['picks']['items'] = dict(type='string', enum=options)
    return prompt, schema


def validate_measured(cues,rows,schema,parsed):
    allowed = schema['properties']['picks']['items']['enum']
    if (not isinstance(parsed, dict) or set(parsed) != {'picks'}
            or not isinstance(parsed['picks'], list) or len(parsed['picks']) > 3
            or any(pair not in allowed for pair in parsed['picks'])):
        raise ValueError('Invalid measured sentence pair')
    choices = [dict(start=int(a), end=int(b)) for a,b in
               (pair.split('-') for pair in parsed['picks'])]
    return validate(cues, rows, dict(picks=choices))


def complete_gap_candidates(cues, picks, call, diagnostics):
    """Read at most two independent unused passages, never joining them."""
    occupied = [(p['start'], p['end']) for p in picks]
    if not occupied or any(cues[b]['end']-cues[a]['start']>=120 for a,b in occupied):
        return []
    groups = remaining_windows(cues, occupied + list(quoted_speaker_conflicts(cues)))
    def span(rows):
        return cues[rows[-1]['end']]['end'] - cues[rows[0]['start']]['start']
    attempts=[]
    for rows in sorted(groups, key=span, reverse=True):
        if span(rows)<120:
            break
        lo,hi=rows[0]['start'],rows[-1]['end']
        if any(lo<=r['last'] and hi>=r['first'] for r in attempts):
            continue
        query=request(rows,minimum=120)
        if not query:
            continue
        prompt,schema=query
        props=schema['properties']['picks']['items']['properties']
        # Avoid spending the model budget on a passage with no legal endpoints.
        starts,ends=set(),set()
        for a in props['start']['enum']:
            for b in props['end']['enum']:
                if a<=b and 120<=cues[b]['end']-cues[a]['start']<=330:
                    starts.add(a)
                    ends.add(b)
        if not starts:
            continue
        props['start']['enum']=sorted(starts)
        props['end']['enum']=sorted(ends)
        audit=dict(first=lo,last=hi)
        attempts.append(audit)
        diagnostics['complete_gap']=audit
        diagnostics['complete_gap_attempts']=attempts
        try:
            response=call('仅检查尚未选取的原文。若有独立完整的120至330秒论证，优先保留案例、理由和结论。'
                          '没有这样的连续长段就返回空数组，不跨题、不凑时长。\n'+prompt,schema)
            data=json.loads(response) if isinstance(response,str) else response
            candidates,rejected=validate(cues,rows,data)
        except Exception as exc:
            # Existing complete short answers must survive a reader outage.
            audit['error']=type(exc).__name__
            return []
        audit['rejected']=rejected
        result=[]
        for candidate in candidates:
            a,b=candidate['start'],candidate['end']
            if (cues[b]['end']-cues[a]['start']>=120 and
                    not any(p['start']<=b and p['end']>=a for p in result)):
                result.append(candidate)
        audit['proposed']=len(result)
        if result or len(attempts)>=2:
            return result
    return []


def propose(cues,source_report,call,path,*,budget_sec=1200,excluded=(),picture_retry=False,audit_retry=False,picture_samples=()):
    path=Path(path)
    source_sha=source_report.get('source_sha256')
    duration=source_report.get('duration_sec')
    if (source_report.get('passed') is not True or not re.fullmatch('[a-f0-9]{64}',str(source_sha))
            or not eligible_duration(duration)
            or not cues or cues[-1]['end']>duration+1):
        raise ValueError('Sentence proposals require a checked source and valid duration')
    identity=dict(version=VERSION,source_sha256=source_sha,transcript_sha256=digest(cues))
    text_runtime = getattr(call, 'text_runtime', None)
    if text_runtime is not None:
        identity['text_runtime'] = text_runtime
    if excluded:
        identity['audit_exclusions' if audit_retry else 'picture_exclusions' if picture_retry else 'published_ranges']=[list(pair) for pair in excluded]
    if picture_retry and picture_samples:
        identity['sample_digest']=digest(picture_samples)
    previous={}
    if path.is_file():
        try:
            saved=json.loads(path.read_text())
            if saved.get('identity')==identity:
                previous={digest([row['prompt'],row['schema']]):row['response']
                    for row in saved.get('calls',[]) if isinstance(row,dict)
                    and not row.get('error') and isinstance(row.get('response'),str)
                    and 'prompt' in row and 'schema' in row}
        except (ValueError,TypeError,KeyError):pass
    report=dict(identity=identity,picks=[],rejected=[],unresolved=[],calls=[],
                media_approved=False,selection_completed=False)
    from batch_delivery import write_json
    deadline=time.monotonic()+budget_sec
    alternate_topic=bool(excluded and not picture_retry)
    if alternate_topic:
        conflicts=quoted_speaker_conflicts(cues)
        if conflicts:
            report['unverified_speaker_ranges']=conflicts
            excluded=(*excluded,*conflicts)
    groups=remaining_windows(cues,excluded)
    suggested=[]
    if picture_retry and picture_samples:
        from source_picture_windows import stable_groups
        suggested=stable_groups(cues,groups,picture_samples,editorial.MIN_SECONDS,measured_request)
        report['picture_preview']=dict(sample_count=len(picture_samples),
            suggested=[[g[0]['start'],g[-1]['end']] for g in suggested],final_quality_approved=False)
    if picture_retry or audit_retry:
        # Never ask the reader to join separate sides of a rejected answer.
        groups=retry_windows(cues,groups)
    for index,rows in enumerate(suggested+groups):
        preview=index<len(suggested)
        short=preview or duration<MEDIUM_SOURCE_MIN_SECONDS
        query=measured_request(cues,rows) if short else request(rows)
        if query is None:continue
        prompt,schema=query
        if (duration>=900 and not short and editorial.CONTENT_POLICY=='reference_v1'
                and cues[rows[-1]['end']]['end']-cues[rows[0]['start']]['start']>=120):
            prompt=('优先寻找120至330秒的连续完整论证，先看能否保留同一观点的前提、案例、反例和结论。'
                    '完整长段优先于其中的短摘句。没有合适长段时仍保留独立短观点，禁止跨题或补白凑时长。\n'+prompt)
        if preview:
            prompt=('这是从访谈中找到的一组连续原话，画面预览只帮助寻找候选。'
                    '不要为通过画面检查而省略观点的前提、否定或后续结论。'
                    '首尾不完整、依赖前文或仍在等待回答时返回空数组。\n'+prompt)
        if audit_retry:
            prompt=('已将存在转写疑点的整句话隔离。只能选择另一段独立完整的论述，不能借用缺失原话，'
                    '不得截掉前提、否定、数字或后续答案。内容不独立时返回空数组。\n'+prompt)
        elif alternate_topic:
            prompt=('以下为避开已发内容之后的原片。每段只讲一件新事情，优先一件具体往事和与它直接相关的理由。'
                    '不得用整段访谈代替单个故事。主持人转问另一件事或回顾上个话题时，在提问前结束。'
                    '若有不同内容请分别提名；没有独立段落就返回空数组。\n'+prompt)
        key=digest([prompt,schema])
        record=dict(index=index,prompt=prompt,schema=schema,cache_reused=key in previous)
        try:
            if key in previous:response=previous[key]
            else:
                remaining=deadline-time.monotonic()
                if remaining<1:raise TimeoutError('Bounded keynote proposal budget exhausted')
                response=call(prompt,schema,min(600,remaining))
            record['response']=response
            parsed=json.loads(response) if isinstance(response,str) else response
            picks,rejected=(validate_measured(cues,rows,schema,parsed) if short
                            else validate(cues,rows,parsed))
            retry = duration_retry(cues, rows, rejected) if not short and not picks else None
            if retry:
                report['calls'].append(record)
                report['rejected'].extend(dict(window=index, **r) for r in rejected)
                prompt, schema = retry
                key = digest([prompt, schema])
                record = dict(index=index, prompt=prompt, schema=schema, cache_reused=key in previous)
                remaining = deadline - time.monotonic()
                if key not in previous and remaining < 1:
                    raise TimeoutError('Sentence re-selection budget exhausted')
                response = previous[key] if key in previous else call(prompt, schema, min(600, remaining))
                record['response'] = response
                parsed = json.loads(response) if isinstance(response, str) else response
                picks,rejected=validate_measured(cues,rows,schema,parsed)
            for pick in picks:
                if preview:report['picture_preview'].setdefault('reader_picks',[]).append([pick['start'],pick['end']])
                if not any((p['start'],p['end'])==(pick['start'],pick['end']) for p in report['picks']):
                    report['picks'].append(pick)
            report['rejected'].extend(dict(window=index,**r) for r in rejected)
        except Exception as exc:
            record['error']=f'{type(exc).__name__}: {exc}'
            report['unresolved'].append(dict(window=index,error=record['error']))
        report['calls'].append(record);write_json(path,report)
    report['picks'].sort(key=lambda p:p['start'])
    report['selection_completed']=not report['unresolved']
    write_json(path,report)
    return report
