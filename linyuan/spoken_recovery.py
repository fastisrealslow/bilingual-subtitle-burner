"""Additional checks for continuous, conversational footage. No per-video rules."""
from copy import deepcopy
import json
import re

import editorial_policy as editorial
from audio_consensus import _pair
from source_selection import boundary_error, sentence_units

# Daily jobs can use the demonstrated audio checks. Extra discovery and
# reframing require an independently registered archive recovery.
DAILY = True
REVISION = 5


def bound_receipt(row):
    """A scheduled retry retains its original revision and source identity."""
    from publishing_experiment import digest
    revision=row.get('spoken_recovery_revision')
    sha=row.get('experiment_mother_sha256')
    return (type(revision) is int and 1<=revision<=REVISION
            and isinstance(sha,str) and re.fullmatch('[0-9a-f]{64}',sha)
            and row.get('slug')=='ly-spoken-'+digest([revision,sha])[:16])


def enabled(state, slug, source, url):
    if (not source or source.get('passed') is not True or not url or not slug
            or not state or not state.get('published')
            or not re.fullmatch('[0-9a-f]{64}',source.get('source_sha256') or '')
            or source.get('source_url',url) != url):
        return False
    rows = [r for r in state.get('dispatched', []) if r.get('slug') == slug]
    if len(rows) != 1:
        return False
    row=rows[0]
    if (row.get('source_url')!=url or row.get('failed') or row.get('publication_quarantined')
            or row.get('diagnostic_only') or row.get('no_reprint') or row.get('source_version_unresolved')):
        return False
    digest=row.get('experiment_mother_sha256')
    if slug.startswith('ly-spoken-'):
        return bound_receipt(row) and digest == source['source_sha256']
    return DAILY and (not digest or digest == source['source_sha256'])


def camera_scope(cues,picks):
    """Bind rejected native shots to both speech and the actual media interval."""
    result=[]
    for p in picks:
        a,b=p['start'],p['end']
        sha=p.get('story_selection',{}).get('transcript_sha256')
        if (p.get('selection_method')!='continuous_experience_v1'
                or type(a)!=int or type(b)!=int or not 0<=a<=b<len(cues)
                or not re.fullmatch('[0-9a-f]{64}',sha or '')):
            raise ValueError('Missing original shot evidence')
        lo,hi=cues[a]['start'],cues[b]['end']
        if not (0<=lo<hi and 15<=hi-lo<=180):
            raise ValueError('Invalid source window')
        result.append([a,b,lo,hi,sha])
    if not result or len({tuple(r) for r in result})!=len(result):
        raise ValueError('No distinct shot evidence')
    return result


def condition_terms(item):
    """Test alternative readings, never substitute one into the subtitle."""
    from spoken_impact import LITERAL
    q,why=item['quote'],item['reason']
    terms=LITERAL.findall(why)
    if not terms or not re.search('口吃|口语|重复|结巴|起头|语气词',why):
        return
    m=re.fullmatch(r'(?:如果|假如|要是|万一)一(不行|不成|出错|失败|出问题|出事|出差错)',terms[0])
    if not m or any(t not in (terms[0],'一','一旦'+m[1],'万一'+m[1]) for t in terms):
        return
    if (q.count(terms[0])==1 and re.search(re.escape(terms[0])+r'[啊呀]?[，,](?:那|这|你|他|我|可|也|就){0,4}就[^，。！？]{2,}',q)
            and not re.search(r'并不|没有|不一定|未必|除非|并非|或者|不不|[0-9零〇二两三四五六七八九十百千万亿%％]|买|卖|涨|跌|剂量',q)):
        return terms[0]


def joint_windows(src,rows,issues,work,sha,release,original):
    """Supplement only the impact assessment. Never feed repairs or voting."""
    from source_readback import _spans,_bounds,_observe_windows
    indices=[]
    for span,item in zip(_spans(rows,issues),issues):
        if span is None or not condition_terms(item):
            continue
        i,j,split=_bounds(rows,span)
        if (split and rows[j-1]['end']-rows[i]['start']<28
                and not any(o.get('i')==i and o.get('sentence_end')==j for o in original['obs'])):
            indices.append((i,j,True))
    if not 1<=len(indices)<=4:
        return []
    extra=_observe_windows(src,rows,list(dict.fromkeys(indices)),work,sha,release)
    if (not original.get('pcm') or extra.get('sha')!=sha or original.get('sha')!=sha
            or extra.get('pcm')!=original['pcm'] or extra.get('transcript_sha256')!=original['transcript_sha256']):
        return []
    return extra['obs']


def unnamed_reference(rows,span,item,observations):
    """A repeated demonstrative can point back to a single unnamed place."""
    from spoken_impact import aligned
    q,why=item['quote'],item['reason']
    if (not re.search('口吃|重复|口语',why) or not re.search('没说|未说明|未提及|指代|未说|未交代|没提',why)
            or re.search('人名|企业名误|说话人|错字|漏字|同音|近音|另一个|两家|不同的|另外|其他|另一|假如|如果|不|没|未|非|无|买|卖|价格|比例|剂量|[0-9二两三四五六七八九十百千万亿%％]',q)
            or re.search('同音|近音|漏字|听错|识别错|归属|否定|数字|金额|人名|张冠李戴',why)
            or len(q)>94 or q.count('一家')!=1):
        return
    first=re.match(r'(?:我|我们)[^，。！？]{0,16}(?:去过|去了|走访了|参观了|考察了|到了)一家[一-鿿]{0,9}?(公司|企业|工厂|商店|门店|餐厅|饭店)[，。]',q)
    repeat=re.search(r'(这个|这家)\1(公司|企业|工厂|商店|门店|餐厅|饭店)[^，。！？]{3,18}',q)
    if not first or not repeat or first.end()>repeat.start():
        return
    if not any(first[1] in group and repeat[2] in group for group in (
            ('企业','公司','工厂'),('饭店','餐厅'),('商店','门店'))):
        return
    if not re.fullmatch(r'(?:他|她|他们|她们|就|让|我|那个|呃|啊|嗯|说|请|也|是|，){0,12}',q[first.end():repeat.start()]):
        return
    mention=aligned(rows,span,item,first[0],observations)
    ref=aligned(rows,span,item,repeat[0],observations)
    if (mention and ref and mention['exact']==ref['exact']==4 and mention['windows']==ref['windows']):
        return dict(ref,speech_pattern='unnamed_reference',antecedent=first[0])


def resumed_topic(rows,span,item,observations):
    """A comma does not end a Chinese topic-comment sentence.

    Check the topic, repeated word, resumed object and actual speaker's
    action against the relevant audio, without completing a sentence for them.
    """
    from spoken_impact import LITERAL,MATERIAL,aligned,spoken
    q,why=item['quote'],item['reason']
    terms=LITERAL.findall(why)
    if (not re.search('缺少谓语|无谓语|没有谓语|缺谓语',why)
            or not re.search('叠词|重复|口吃',why) or len(terms)<2 or len(q)>88
            or MATERIAL.search(why) or re.search('漏字|识别错误|否定|近音|同音|指代不明',why)
            or re.search('买|卖|涨|跌|股票|持有|贷款|证券|价格|钱|风险|药|剂量|公司|投资|假如|如果|否则|年份|日期|时间|数量',q+why)):
        return
    incidental=re.findall(r'[前后过这那上下][一二两三四五六七八九十几][天周月年]',q)
    if len(incidental)>1:
        return
    other=q
    for term in incidental:
        check=aligned(rows,span,item,term,observations)
        if not check or check['exact']!=4 or term in why or q.count(term)!=1:
            return
        other=other.replace(term,'')
    if re.search('[0-9零〇一二两三四五六七八九十百千万亿%％]',other):
        return
    parts=re.split('[，,]',q)
    if len(parts)<3 or parts[0] not in terms:
        return
    opening=re.fullmatch(r'(我(?:现在|以前|之前|当时|原来|原先)?)(这个|那个|的|这|那)([一-鿿]{2,6})',parts[0])
    tail=re.fullmatch(r'(我(?:还|又|才|再|就|也|后来|只好|还是){0,3}把它)([一-鿿]{1,5}?)(回来|回去|过来|过去|回家)[。！]',parts[-1])
    if not opening or not tail or re.search('不|没|非|未|无|别',parts[0]+parts[-1]):
        return
    obj=opening[3]
    if (q.count(obj)!=2 or not re.search(r'(?:这个|那个|这|那|的)'+re.escape(obj)+'$',parts[-2])
            or len(parts[-2])>24):
        return
    stutters=[t for t in terms if re.search(r'([一-鿿])\1',t) and t in ''.join(parts[1:-2])]
    if len(stutters)!=1 or len(stutters[0])<4 or q.count(stutters[0])!=1:
        return
    repeat=stutters[0]
    single=re.sub(r'([一-鿿])\1',r'\1',repeat,count=1)
    if any(t not in (parts[0],parts[-2],repeat,single) for t in terms):
        return
    anchors=[opening[1],repeat,parts[-2]+'，'+tail[1],tail[3]]
    if any(q.count(a)!=1 for a in anchors):
        return
    proofs=[aligned(rows,span,item,t,observations) for t in anchors]
    if any(not r or r['exact']!=4 for r in proofs):
        return
    def readings(proof):
        windows=[(o.get('lo'),o.get('hi'),o.get('hash')) for o in observations]
        if any(windows.count(tuple(w))!=1 for w in proof['windows']):
            return []
        return [spoken(observations[windows.index(tuple(w))][key])
                for w in proof['windows'] for key in ('sv','para')]
    # Confirm the same object, tolerating only a spoken determiner. The
    # four readings of the final movement must be continuous and have the
    # same agent, object and direction. Do not rewrite homophones.
    prefix=readings(proofs[0])
    if len(prefix)!=4 or any(not re.search(re.escape(opening[1])+r'(?:的|这|那|这个|那个)'+re.escape(obj),s) for s in prefix):
        return
    ending=readings(proofs[2])
    if len(ending)!=4 or proofs[2]['windows']!=proofs[3]['windows']:
        return
    verbs=[]
    for s in ending:
        action=s.partition(spoken(anchors[2]))[2].partition(tail[3])[0]
        if not action or len(action)!=len(tail[2]) or re.search('不|没|无|未|非|别|买|卖|送人|丢|扔|换',action):
            return
        verbs.append(action)
    if verbs.count(tail[2])<3 or any(v[-1]!=tail[2][-1] for v in verbs):
        return
    return dict(proofs[1],speech_pattern='resumed_topic',anchors=proofs,
                action_readings=verbs,original_action=tail[2])


def colloquial(rows, span, item, observations):
    """Require the actual *whole sentence* four times, including the consequence."""
    from spoken_impact import LITERAL, MATERIAL, aligned, spoken
    from transcript_impact import CONTRADICTION
    from transcript_review_evidence import AUDIO_ACCESS_CLAIM
    q, why = item['quote'], item['reason']
    terms = LITERAL.findall(why)
    if AUDIO_ACCESS_CLAIM.search(why) or CONTRADICTION.search(why):
        return
    reference=unnamed_reference(rows,span,item,observations) or resumed_topic(rows,span,item,observations)
    if reference:
        return reference
    # Distinguish the speaker explicitly recalling two possibilities from
    # an ASR system unsure which of two spellings to put in a caption.
    # Neither alternative may be substituted, chosen or removed.
    if (len(terms)==1 and q.count(terms[0])==1 and len(q)<=96
            and re.fullmatch(r'[一-鿿]{2,10}还是(?:什么)?[一-鿿]{2,10}',terms[0])
            and re.search('说话者自己|本人不确定|自己不确定|记忆模糊|记不清',why)
            and re.search('不影响(?:整体|核心|主要|理解|原意)',why)
            and not re.search('识别|听错|转写|同音|近音|漏字|错字|张冠李戴|可能影响|影响事实',why)
            and not re.search('买|卖|增持|减持|涨|跌|药|剂量|金额|比例|否定|立场|风险|不记得|不是|没|并非|从未',q+why)
            and not re.search('[0-9零〇一二两三四五六七八九十百千万亿%％]',terms[0])
            and not AUDIO_ACCESS_CLAIM.search(why) and not CONTRADICTION.search(why)):
        term=terms[0]
        memory=re.search(r'(?:我记得是|我记得好像是|我印象中是|我记不清是)'+re.escape(term),q)
        if memory:
            proof=aligned(rows,span,item,memory[0],observations)
            if proof and proof['exact']==4:
                return dict(proof,speech_pattern='explicit_alternatives')
    if (not terms or not terms[0] or q.count(terms[0]) != 1 or len(q) > 80
            or not re.search(r'口吃|口头|口语|结巴|重复|结舌|多余|语气词',why)
            or AUDIO_ACCESS_CLAIM.search(why) or CONTRADICTION.search(why)
            or MATERIAL.search(why.replace('风险论述','').replace('风险描述',''))
            or re.search(r'漏字|(?<!口语)省略|截断|缺失|同音|近音|漏听|是否为|疑为|可能是指|可能指',why)
            or ('省略' in why and not condition_terms(item))
            or re.search(r'[0-9零〇二两三四五六七八九十百千万亿%％]|买|卖|增持|减持|涨|跌|药|剂量|时间|日期|金额|比例',q)):
        return
    term = terms[0]
    # In "如果一...就...", 一 is adverbial. Require the entire
    # conditional and its consequence, not just a matching negative suffix.
    conditional = condition_terms(item)
    repeated = (re.search(r'([一-鿿]{2,5})\1',spoken(term))
                and not re.search(r'不|没|无|未|非|别|一|是否|要是|条件|如果|风险',q+why)
                and all(t in term for t in terms))
    if not (conditional or repeated):
        return
    evidence = aligned(rows,span,item,q,observations)
    if not evidence or evidence['exact'] != 4:
        return
    return dict(evidence,term=term,whole_quote=q,
                speech_pattern='condition' if conditional else 'repeat')


# A phrase must have a domain-specific reading, local context and acoustic
# support. Only one glyph changes. The source timestamps are never shifted.
def spellings(cues):
    for i, row in enumerate(cues):
        text = row['text']
        if not ('开线' in text or '吵' in text):
            continue
        nearby = ''.join(r['text'] for r in cues[max(0,i-22):i+3])
        sentence = ''.join(r['text'] for r in cues[max(0,i-1):i+2])
        if (re.search(r'(?:日|周|月)开线',text) and '开盘' in nearby and '收盘' in nearby
                and re.search(r'股票|股价|股票市场|大盘|指数',nearby)
                and not re.search(r'线路|公交|铁路|地铁|列车|班车|通车',sentence)):
            for m in re.finditer(r'([日周月])开线',text):
                yield i,m.start()+1,'开','K',m[1]+'K线',m[1]+'开线'
        if ('炒作' in nearby and re.search('资本市场|股价|股票|证券',nearby)
                and not re.search('吵架|争吵|吵闹|吵醒|吵嘴|吵着|夫妻|老婆|媳妇|老公|打架|声音|噪[音声]|争执|争论',nearby)
                and re.search(r'(?:股票|概念|题材|公司|企业|板块|行情)(?:当时|那是|是|被|也|曾经|都|又|的|很){0,5}吵[得的]很',text)):
            for m in re.finditer('吵[得的]很',text):
                if not re.search(r'(?:股票|概念|题材|公司|企业|板块|行情)(?:当时|那是|是|被|也|曾经|都|又|的|很){0,5}$',text[:m.start()]):
                    continue
                yield i,m.start(),'吵','炒','炒的很','吵的很'


def sound_form(text):
    return re.sub(r'[\W_]', '', text).upper().replace('得很','的很')


def spelling_window(cues,i):
    # A display line may split the last word of a longer sentence. Decode
    # that entire sentence once, so the decoder hears the subject as well.
    end=min(len(cues),i+2)
    if (i+1<len(cues) and not re.search('[。！？!?]$',cues[i]['text'])
            and re.fullmatch(r'[^。！？!?]{1,3}[。！？!?]',cues[i+1]['text'])):
        start=i
        while (start>0 and i-start<5 and not re.search('[。！？!?]$',cues[start-1]['text'])
                and cues[start]['start']-cues[start-1]['end']<2):
            start-=1
        if ((start==0 or re.search('[。！？!?]$',cues[start-1]['text']))
                and cues[end-1]['end']-cues[start]['start']<=21):
            return start,end
    return i,end


def propose_spelling(cues, candidates, evidence, sha):
    if (evidence.get('sha')!=sha or not re.fullmatch('[0-9a-f]{64}',sha or '')
            or not re.fullmatch('[0-9a-f]{64}',evidence.get('pcm',''))
            or evidence.get('transcript_sha256')!=editorial.text_digest(''.join(r['text'] for r in cues))):
        return cues,[]
    result = deepcopy(cues)
    notes = []
    for i,at,before,after,target,variant in candidates:
        start,j=spelling_window(cues,i)
        pair = _pair([o for o in evidence['obs'] if o['i']==start and o.get('sentence_end')==j],
                     cues[start:j],round(cues[-1]['end']*16000))
        if not pair:
            continue
        # Reject any window containing a second occurrence, missing sound,
        # or no evidence for the preferred spelling from either decoder.
        heard = [[sound_form(row[k]) for k in ('sv','para')] for row in pair]
        local = sound_form(''.join(row['text'] for row in cues[max(0,start-3):min(len(cues),j+3)]))
        if (local.count(variant)!=1 or target in local
                or any(not any(target in s for s in window) for window in heard)
                or any(s.count(target)+s.count(variant)!=1 for window in heard for s in window)):
            continue
        # Bind the word to adjacent speech, so e.g. a different discussion
        # of a weekly chart in a padded window cannot authorize this edit.
        raw=sound_form(''.join(r['text'] for r in cues[i:j]))
        if raw.count(variant)!=1:
            continue
        left,right=raw.split(variant)
        # The short window may start right at a clause boundary.
        left=left[-1:] if re.search(r'[，。！？、,!?][^，。！？、,!?]'+re.escape(variant),cues[i]['text']) else left[-2:]
        right=right[:2]
        if not (left or right) or any(
                not ((left and left+variant in s.replace(target,variant)) or
                     (right and variant+right in s.replace(target,variant)))
                for window in heard for s in window):
            continue
        row = result[i]
        chars = row.get('caption_chars',[])
        if (not chars or ''.join(c[0] for c in chars)!=row['text'] or row['text'][at]!=before
                or len(chars[at])!=3 or not row['start']<=chars[at][1]<chars[at][2]<=row['end']):
            continue
        chars[at][0] = after
        row['text'] = row['text'][:at]+after+row['text'][at+1:]
        notes.append(dict(kind='market_spelling',cue=i,offset=at,before=before,after=after,
                          source_sha256=sha,pcm=evidence['pcm'],observations=pair))
    return (result,notes) if notes else (cues,[])


def verify(src,cues,work,sha,release):
    from source_readback import _observe_windows
    candidates=list(spellings(cues))
    if not candidates or len(candidates)>8:
        return cues,[]
    indices=list(dict.fromkeys((*spelling_window(cues,p[0]),True) for p in candidates))
    evidence=_observe_windows(src,cues,indices,work,sha,release)
    return propose_spelling(cues,candidates,evidence,sha)


# A whole answer can cover several different events. Find the parts that can
# stand alone, before a distant bad transcription erases the entire answer.
EVENT = re.compile(r'^(?:啊|哎|那个|这个|嗯|其实|那么|比如说|[，,])*'
                   r'(?:我|我们)[^。？！？!]{0,42}(?:去了|去过|去看|去问|碰到|遇到|拜访|参观|采访|'
                   r'考察|走访|调研|出差|出国|买过|买了|卖了|投了|做过|去.{1,8}的时候)')
WHEN = re.compile(r'今天|昨天|前天|那天|上周|上个|之前|前段|以前|那时|当时|早年|小时候|刚才|曾经|当年|后来|去年|那年|有一次|第[一二三]次|年前|刚刚')
SHIFT = re.compile(r'^(?:啊|嗯|那么|哎|[，,])*(?:接下来|换个|下一个|另外|最后一个|还有一个问题|谢谢|请问|您|咱们再|我们再谈|举另外|再举)')
DEPENDENT = re.compile(r'^(?:啊|嗯|哎|那个|这个|[，,])*(?:但|可是|然而|而且|所以|因为|不过|实际上|并不是|除非|如果|只要|只有|前提|风险|也就是|更正|说错|不代表|反过来|举个反例)')
ENDING = re.compile(r'所以|结果|后来|最后|于是|明白了|才知道|才能|我发现|我就觉得|原来|就是这个|不取决于|这就是|不同|觉得|道理|没想到|事实上|实际上|我认为|才发现')
GUARD = re.compile(r'除非|前提|风险|警告|注意的是|不构成|仅供|不能据此|更正|说错|并非如此|修正|不准确|条件是')


def episodes(cues, existing, limit=4):
    """Propose whole original sentences, never splice out a disputed word."""
    units=sentence_units(cues)
    used={(p['start'],p['end']) for p in existing}
    chosen=[]
    for pos,unit in enumerate(units):
        start=unit['start']
        if (not EVENT.search(unit['text']) or not WHEN.search(unit['text'])
                or re.search('假设|假如|要是|计划|打算|想要|如果|建议|您|请问|[？?]',unit['text'])
                or (pos and GUARD.search(units[pos-1]['text']))):
            continue
        ends=[]
        for n in range(pos,min(pos+11,len(units))):
            u=units[n]
            end=u['end']
            seconds=cues[end]['end']-cues[start]['start']
            if (seconds>92 or (n>pos and (SHIFT.match(u['text']) or EVENT.match(u['text'])
                    and WHEN.search(u['text']) or cues[u['start']]['start']-cues[u['start']-1]['end']>6))):
                break
            if n<pos+2 or seconds<max(20,editorial.MIN_SECONDS) or not re.search('[。！!]$',u['text']):
                continue
            if re.search(r'(?:前提|更正|修正|风险|条件|例外)(?:是|呢|啊|就是)?[。！!]*$',u['text']):
                continue
            if (start,end) in used:
                continue
            following=units[n+1]['text'] if n+1<len(units) else ''
            pause = cues[end+1]['start']-cues[end]['end'] if end+1<len(cues) else 0
            if (GUARD.search(following) or (DEPENDENT.search(following) and
                    not (following.startswith('所以') and pause>=2 and ENDING.search(u['text'])))):
                continue
            kept=''.join(r['text'] for r in units[pos:n+1])
            if len(kept)>620 or editorial.transcript_integrity_error(kept):
                continue
            pick=dict(start=start,end=end,score=7,selection_method='continuous_experience_v1',
                      reason='从长回答中独立复核亲历事件，连续保留原声、经过和结论')
            if not boundary_error(cues,pick):
                ends.append((bool(ENDING.search(u['text'])),pause>=2,n,pick))
        if ends:
            _,_,last,pick=max(ends,key=lambda e:(e[0],e[1],e[2]))
            chosen.append((pick,dict(之前=''.join(u['text'] for u in units[max(0,pos-2):pos]),
                原段=''.join(u['text'] for u in units[pos:last+1]),
                之后=''.join(u['text'] for u in units[last+1:last+3]))))
        if len(chosen)>=limit:
            break
    return chosen


def continuous_candidates(cues, existing):
    """Allow a complete new episode inside a longer failed answer, never an isolated fix."""
    from archive_story_gap import _episodes
    chosen = list(episodes(cues,existing))
    if len(chosen) >= 4:
        return chosen
    units = sentence_units(cues)
    starts = {u['start']: i for i,u in enumerate(units)}
    ends = {u['end']: i for i,u in enumerate(units)}
    for pick in _episodes(cues):
        a,b = pick['start'],pick['end']
        i,j = starts[a],ends[b]
        if (j < i+2 or any(p['start'] <= b and p['end'] >= a for p,_ in chosen)
                or any((p['start'],p['end']) == (a,b) for p in existing)):
            continue
        before = ''.join(u['text'] for u in units[max(0,i-2):i])
        after = ''.join(u['text'] for u in units[j+1:j+3])
        text = ''.join(u['text'] for u in units[i:j+1])
        if (GUARD.search(before + after) or DEPENDENT.match(after)
                or DEPENDENT.match(text) or len(text)>620
                or editorial.transcript_integrity_error(text) or boundary_error(cues,pick)):
            continue
        chosen.append((dict(pick,score=7,selection_method='continuous_experience_v1',
                            reason='从完整回答复查独立原声经历，保留原话及相邻语境'),
                       dict(之前=before,原段=text,之后=after)))
        if len(chosen) == 4:
            break
    return chosen


def proposals(cues, existing, path):
    """Return proposals only. No generated quotations and no approval tokens.

    The standard story reader still selects event/subject/detail sentence
    numbers. The normal complete-argument and audio reviews run on the
    original passage, independently of this proposal stage.
    """
    audit=[]
    for pick,context in continuous_candidates(cues,existing):
        audit.append(dict(pick=pick,approved_for_delivery=False,
            transcript_sha256=editorial.text_digest(context['原段']),
            before=context['之前'],after=context['之后']))
    path.write_text(json.dumps(audit,ensure_ascii=False,indent=2))
    return [item['pick'] for item in audit]


def discovery_only(state,slug):
    """The bounded archive retry need not reproduce exhausted ordinary drafts."""
    return slug.startswith('ly-spoken-') and any(
        r.get('slug')==slug and bound_receipt(r)
        and r.get('spoken_discovery_only') is True for r in state.get('dispatched',[]))
