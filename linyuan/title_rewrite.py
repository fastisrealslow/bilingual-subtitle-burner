"""Source-grounded claim titles: propose angles, review them, never list keywords."""
import difflib
import hashlib
import json
import re
from headline_policy import copy_length_ok

VERSION = 2026091303
CHECKS = ('source_supported', 'central_point', 'attribution_correct',
          'preserves_qualifiers', 'cover_consistent', 'readable')
ABSTRACT_ANCHORS = frozenset({'原因', '标准', '问题', '情况', '结果', '时候', '方面', '东西', '基本上'})

# These are factual invariants, outside the replaceable style block.
COPY_FACT_CONSTRAINTS = """原话明确作出的判断也必须保留其语气，不能为了显得审慎而替嘉宾添加不确定性或观察建议。内容声明与嘉宾观点是两件事，不把编辑的态度写成嘉宾的话。
标题和封面各自保留假设条件；“如果发生某事”不是“已经发生某事”。逐项核对谁做了什么：本人没买不等于国家或企业不买；不需要不等于没有购买。不能从不同分句拼接主体和行动。
保留“再、追加、利润扩大”等范围：经营上不必追加投资，不等于企业赚钱不需成本，也不等于投资者不用本金。不能把企业生意的描述改成股价收益承诺。选方向“不会错”不能在封面压缩成“不亏、保本”；保留原话实际表达的判断。
如果标题含“前提是”“条件是”，封面也必须保留该完整条件，不能仅留下结果；字数不足时可询问“有什么前提”，不把条件藏掉或换成其他条件。
数字的范围不能压成一个端点：“十二三年”不能写成“十二年”，“两三倍”不能写成“两倍”；标题和封面都逐字核对数字与单位。
“我要赚够一万倍”是本人目标，不能改写为公司“能赚到一万倍”；标题和封面各自保留目标或意愿，不把愿望当已经验证的回报。
“十二个月”是时长，不是“十二月”；点位时间的“可能性很大、不好预测”不能在封面省掉。
标题和封面须各自说清对象，不写未解释的“这个点、此点、这三种病”。原文没有点位数值就不补数值，可改写为原文明确的预测边界。
压缩时保留真正被评价的对象：“某公司的现金流很好”评价的是现金流，不能写成“某公司是很好的现金流”；不能把对象的属性变成对象本身。
标题和封面必须写完对象、动作和宾语，不能以“真正的”“可能成为龙头的”等半句结束。封面写完整短句，不截取长标题的前18个字。
时间概率必须说明什么事件可能发生，不能仅删除不明点位，留下“十二个月可能性大”。
“不是A，而是B”须保留实际对象B；不能前半句仍把A当看好对象，后半句加上B就算修正。
讨论投资相关产品时，标题和封面均保留产品对象；不能把看好某类产品缩成看好疾病，也不能改成诊疗建议。
描述风险、供需或资产保存周期，不能推导成给观众的买卖指令。“建多了会出问题”不等于“别投资”；本人“我不买”不等于建议观众“别买”。标题和封面若写别买、不要投、赶紧买、必须卖等指令，原话须确实作出同方向、同操作的明确建议；不能用“推导出的建议”通过独立审核。"""


def compact(text):
    return re.sub(r'[^0-9A-Za-z\u4e00-\u9fff%％.]', '', str(text or ''))


def summary_heading(title):
    body = re.sub(r'^[^：:]+[：:]', '', str(title or ''))
    return bool(re.match(r'(?:谈|浅谈|关于|聊聊|解读|漫谈).{0,50}(?:与|和|、|讨论|投资|需求|时机)', body)
                or re.search(r'公开讨论$|投资(?:逻辑|哲学|理念)与|机遇与挑战', body))


def _json(text):
    match = re.search(r'\{.*\}', text, re.S)
    return json.loads(match.group(0) if match else text)


def source_units(transcript):
    """Number exact source spans; the model selects evidence instead of retyping it."""
    spans = re.findall(r'.+?(?:[。！？!?；;\n]|$)', transcript, re.S)
    units, current = [], ''
    for span in spans:
        for start in range(0, len(span), 100):
            chunk = span[start:start + 100]
            if current and len(current) + len(chunk) > 120:
                units.append(current)
                current = ''
            current += chunk
            if len(compact(current)) >= 30:
                units.append(current)
                current = ''
    if current:
        if units and len(compact(current)) < 8:
            units[-1] += current
        else:
            units.append(current)
    if ''.join(units) != transcript:
        raise ValueError('原文证据分组改变了字幕')
    return units


def subject_cue_spans(word, units):
    """Exact literal occurrences, including a word split by display cues."""
    from bisect import bisect_right
    bounds=[0]
    for unit in units:bounds.append(bounds[-1]+len(unit))
    return [list(range(bisect_right(bounds,m.start())-1,bisect_right(bounds,m.end()-1)))
            for m in re.finditer(re.escape(word),''.join(units))]


def subject_catalog(units, allowed_ids=None):
    """Offer exact source nouns, never model-invented compound evidence anchors."""
    from collections import Counter
    import jieba.posseg
    # Jieba tags some concrete multiword subjects (e.g. 并发症) as "l"
    # (fixed expression), not "n". Excluding them forced real source34 drafts
    # to anchor on 空间/药物 while dropping the actual answer's subject.
    # Real source66: jieba labels 生意/买卖 as verbs, excluding two ordinary
    # business nouns. This rejected a complete source-backed draft while
    # allowing the ASR error 折远 (tagged as a person's name) to anchor copy.
    # These lexical exceptions still require literal guest-source evidence;
    # accepting every verb would also admit context-free actions as subjects.
    business_nouns = {'生意', '买卖'}
    counts = Counter(word for word, tag in jieba.posseg.cut(''.join(units))
                     if (tag.startswith(('n', 'vn')) or tag in ('l', 'j') or word in business_nouns)
                     and 2 <= len(compact(word)) <= 8 and word not in ABSTRACT_ANCHORS)
    result={}
    for word,_ in counts.most_common(48):
        spans=[span for span in subject_cue_spans(word,units)
               if allowed_ids is None or all(i in allowed_ids for i in span)]
        if spans:result[word]=sorted({i for span in spans for i in span})
    return result


def proposal_schema(unit_count, subjects=None, guest_ids=None):
    # Resolve the speakers' meaning before selecting evidence IDs or writing
    # attractive copy. Runs 145/147 otherwise anchored on a host's hypothesis
    # and repeated it in all three drafts despite accurate rejection feedback.
    # Prefix dependent stages: schema serialization/grammar can sort map keys.
    # A 'focus' object sorts AFTER 'candidates', and 'reason' sorts after all
    # boolean review decisions. In run 150 this produced fluent but false
    # attribution even though both model-generated reviews said "passed".
    fields = {'a_claim':dict(type='string')}
    turn_fields=dict(a_start=dict(type='integer',minimum=0,maximum=max(0,unit_count-1)),
        b_end=dict(type='integer',minimum=0,maximum=max(0,unit_count-1)),
        c_role=dict(type='string',enum=['host','guest','unknown']))
    reading = dict(a_turns=dict(type='array',minItems=1,maxItems=min(120,unit_count),
        items=dict(type='object',additionalProperties=False,required=list(turn_fields),properties=turn_fields)),
        b_question_premise=dict(type='string'),c_guest_answer=dict(type='string'))
    fields['b_evidence_ids'] = dict(type='array', minItems=1, maxItems=4, uniqueItems=True,
        items=dict(type='integer', minimum=0, maximum=max(0, unit_count - 1)))
    # The local grammar padded minimum-length strings with spaces/newlines.
    # Check meaningful characters in Python and feed back the exact problem.
    # A grammar maxLength stops generation mid-phrase (real run 166 ended
    # the cover at "找到真正的"). Validate/derive complete copy afterwards.
    copies=dict(title=dict(type='string'),cover_title=dict(type='string'))
    schema=dict(type='object', additionalProperties=False, required=['a_reading','b_focus','c_candidates'], properties={
        'a_reading':dict(type='object',additionalProperties=False,required=list(reading),properties=reading),
        'b_focus':dict(type='object',additionalProperties=False,required=list(fields),properties=fields),
        'c_candidates':dict(type='array', minItems=3, maxItems=3,
            items=dict(type='object', additionalProperties=False, required=list(copies), properties=copies))})
    if guest_ids is not None:
        schema['required'].remove('a_reading');schema['properties'].pop('a_reading')
        fields['b_evidence_ids']['items']=dict(type='integer',enum=list(guest_ids))
    return schema


def main_answer_quotes(units):
    # Copy exact sentence spans mechanically. The model chooses meaning; it
    # must not recreate an ASR quotation from memory (run 35846866976 added
    # “目前/还是” and dropped fillers, so an otherwise correct answer failed).
    # Do not force arbitrary length cuts or merge across sentence boundaries.
    return list(dict.fromkeys(s for s in re.findall(r'[^。！？!?；;]+[。！？!?；;]*',''.join(units))
                              if 4<=len(compact(s))<=160 and len(s)<=200
                              and not answer_setup(s)))


def answer_setup(text):
    """A promise to explain a question is not the explanation itself."""
    return bool(re.match(
        r'^(?:那么|那|所以|现在|今天|接下来|啊|呃)*(?:我|我们)(?:就|再|先|要|来|详细|给大家|跟大家)*'
        r'(?:讲一下|讲一讲|讲讲|说一下|说一说|解释一下)(?:就是|是|关于|这个|一下)*'
        r'(?:为什么|怎么|如何|什么)',compact(text)))


def answer_reading_units(cues, speaker='林园'):
    """Join display-line continuations, preserving all text and excluded turns."""
    from speaker_attribution import other_guest_indices, named_handoffs
    host=explicit_host_cues(cues)
    other=other_guest_indices(cues,speaker)
    handoffs={r['cue'] for r in named_handoffs(cues,speaker)}
    units=[];current='';previous=None
    for i,cue in enumerate(cues):
        boundary=(i in host,i in other)
        # Do not glue an excluded question/other speaker to an eligible reply.
        # If punctuation is absent, keep the original cue boundary at 200
        # characters rather than cutting an arbitrary word or inventing a stop.
        if current and (boundary!=previous or i in handoffs or len(current)+len(cue)>200):
            units.append(current);current=''
        previous=boundary
        start=0
        # One displayed cue can contain the end of a host's question and
        # the start of the guest's reply (actual 311). Split every original
        # sentence stop, including stops inside a cue, before joining tails.
        for stop in re.finditer(r'[。！？!?；;]+[”’」』\"]?',cue):
            current+=cue[start:stop.end()]
            units.append(current);current='';start=stop.end()
        current+=cue[start:]
    if current:units.append(current)
    if ''.join(units)!=''.join(cues):
        raise ValueError('阅读分句改变了原始字幕')
    return units


def reading_schema(unit_count, answer_focus=False, units=None, answer_subject=False):
    turn=dict(a_start=dict(type='integer',minimum=0,maximum=unit_count-1),
              b_end=dict(type='integer',minimum=0,maximum=unit_count-1))
    # Run 158 assigned alternating roles before understanding the dialogue,
    # then copied almost the full interview into its answer summary. JSON
    # grammar order must put the actual meaning before the boundary bookkeeping.
    fields=dict(a_guest_answer=dict(type='string',maxLength=240),
        b_question_premise=dict(type='string',maxLength=240),
        c_guest_spans=dict(type='array',minItems=1,maxItems=unit_count,
        items=dict(type='object',additionalProperties=False,required=list(turn),properties=turn)))
    if answer_focus:
        # A short span list repeatedly omitted the antecedent of “这两个行业”
        # (real run 35850815645). Account for every complete sentence, without
        # silently turning unlabelled text into guest speech.
        fields.pop('c_guest_spans')
        sentence_roles={f'u{i:04d}':dict(type='string',enum=['host','guest','unknown'])
                        for i in range(unit_count)}
        fields['c_sentence_roles']=dict(type='object',additionalProperties=False,
            required=list(sentence_roles),properties=sentence_roles)
        # Run 35844419694 confused a list of main-answer IDs with the first
        # cue of every paragraph, including incomplete tails. Ask for one
        # actual claim in words; bind it back to cues ourselves, before drafts.
        fields['d_main_answer_quote']=dict(type='string',minLength=4,maxLength=200)
        if units is not None:
            quotes=main_answer_quotes(units)
            if not quotes:
                raise ValueError('没有可逐字绑定的完整长度原句，保留素材等待核对')
            fields['d_main_answer_quote']['enum']=quotes
        if answer_subject:
            fields['e_subject_name']=dict(type='string',minLength=2,maxLength=24)
    return dict(type='object',additionalProperties=False,required=list(fields),properties=fields)


def bind_answer_focus(reading, units, roles, speaker='林园'):
    quote=reading.get('d_main_answer_quote')
    if not isinstance(quote,str) or not 4<=len(compact(quote))<=160:
        raise ValueError('主要回答必须是一段完整的连续原话，不能列段落起点或自行概括')
    if answer_setup(quote):
        raise ValueError('讲一下为什么只是开场预告，主要回答须选择实际判断或行动，不能把预告当结论')
    from speaker_attribution import other_guest_indices
    blocked=explicit_host_cues(units) | other_guest_indices(units,speaker)
    # Preserve short continuation/negation cues. Length is a writer-evidence
    # constraint, not a speaker identity test. Never bridge unknown/host cues.
    passage='';owners=[];needle=compact(quote)
    for i,unit in enumerate(units):
        if roles[i]!='guest' or i in blocked:
            passage='';owners=[]
            continue
        text=compact(unit);passage+=text;owners.extend([i]*len(text))
        start=passage.find(needle)
        if start>=0:
            ids=list(dict.fromkeys(owners[start:start+len(needle)]))
            if set(ids)&set(guest_evidence_ids(units,roles,speaker)):
                return ids
    raise ValueError('主要回答原话未匹配到连续的已确认嘉宾回答；不能改写、拼接或借用主持人/未知句子')


def require_answer_focus(candidate, main_ids):
    if not set(candidate.get('evidence_ids',[])) & set(main_ids):
        raise ValueError('标题只引用旁枝解释，未引用独立阅读选出的主要回答')
    return candidate


def bind_answer_subject(reading, units, roles, speaker='林园'):
    """Carry a source-grounded object across the reader/writer boundary.

    This verifies provenance, not coreference semantics. The independent
    full-dialogue reviewer must still check that it is this answer's object.
    """
    name=reading.get('e_subject_name')
    if (not isinstance(name,str) or not 2<=len(name)<=24 or name!=name.strip()
            or not re.fullmatch(r'[\w\u4e00-\u9fff]+',name)
            or re.fullmatch(r'(?:这|那|该|本|当前|目前|上述|前述)(?:个|些|类|种)?(?:行业|赛道|市场|公司|企业|产品)',name)
            or not subject_catalog([name])):
        raise ValueError('主要回答对象必须是原文中的具体名称，不能用代词、标准或原因代替')
    # Actual 8B identified 中石油 but supplied ID 1 (only 它); 9B gave
    # [1,5,6,16] although only 5 contains that name. Locating a literal name
    # is deterministic bookkeeping, not another semantic task for the model.
    ids=[i for i in guest_evidence_ids(units,roles,speaker) if name in units[i]]
    if not ids:
        raise ValueError('主要回答对象没有逐字匹配已确认嘉宾原句；主持人假设不能充当对象证据')
    return dict(name=name,evidence_ids=ids,exact_source=[units[i] for i in ids])


def require_answer_subject(candidate, subject):
    if (not set(candidate.get('evidence_ids',[])) & set(subject['evidence_ids'])
            or any(subject['name'] not in candidate.get(k,'') for k in ('title','cover_title'))):
        raise ValueError('标题与封面都须写明阅读阶段确认的具体对象，并引用该对象对应的嘉宾原句')
    return candidate


def bind_reading(reading, units):
    if (not isinstance(reading,dict)
            or not 12<=len(compact(reading.get('a_guest_answer')))<=240
            or len(compact(reading.get('b_question_premise')))<4):
        raise ValueError('先分别读清嘉宾实际回答与主持人的问题前提，不能直接凭关键词写标题')
    if 'c_sentence_roles' in reading:
        mapping=reading['c_sentence_roles']
        expected=[f'u{i:04d}' for i in range(len(units))]
        if (not isinstance(mapping,dict) or set(mapping)!=set(expected)
                or any(mapping[k] not in ('host','guest','unknown') for k in expected)):
            raise ValueError('完整句子的说话人必须逐句核对；不能遗漏、猜补或改变编号')
        roles=[mapping[k] for k in expected]
        if 'guest' not in roles:
            raise ValueError('完整阅读未确认任何嘉宾回答')
        return roles
    spans=reading.get('c_guest_spans')
    if not isinstance(spans,list) or not spans:
        raise ValueError('必须找出能够明确归属嘉宾的实际回答，不能只列主持人的提问')
    # Classify only explicit guest replies. All other original cues remain in
    # full-source review as unknown, never discarded or silently made guest.
    # Run 161 emitted four host question starts and no guest reply at all.
    roles=['unknown']*len(units);last_end=-1
    for row in spans:
        if not isinstance(row,dict):raise ValueError('嘉宾回答区间格式无效')
        start,end=row.get('a_start'),row.get('b_end')
        if (type(start) is not int or type(end) is not int or start<=last_end
                or start<0 or end<start or end>=len(units)):
            raise ValueError('嘉宾回答区间必须顺序、不重叠且位于完整原文内')
        roles[start:end+1]=['guest']*(end-start+1);last_end=end
    return roles


def evidence_usable(text):
    if not isinstance(text,str):return False
    n=len(compact(text))
    if n>=8:return True
    if n<4:return False
    # Source8's main answer “还没有进入牛市” is seven characters, whereas
    # the rejected 818 fragment “还有一个” is four. A fixed eight-character
    # floor made the writer choose longer secondary explanations. Short cues
    # must themselves be complete predicates, never dangling enumerations.
    from headline_policy import complete
    return complete(text.strip('。！？!?；;')) and not re.search(
        r'(?:[一二两三四五几]个|首先|其次|另外|还有|就是说)[。！？!?；;]*$',text)


def guest_evidence_ids(units, roles, speaker='林园'):
    from speaker_attribution import other_guest_indices
    blocked=explicit_host_cues(units) | other_guest_indices(units,speaker)
    return [i for i,role in enumerate(roles)
            if role=='guest' and i not in blocked and evidence_usable(units[i])]


def _reply_after_polar_question(question,following):
    """End a sticky exclusion, without assigning the answer to a speaker."""
    if not re.search(r'(?:对不对|是不是|对吗|是吗|有没有道理|是否正确)[？?][”’」』"]?\s*$',question):
        return False
    if not following:return False
    # A bare agreement, a recap or another question cannot change the turn.
    # Read through the first sentence only, across at most two caption lines.
    statement=re.match(r'^([^。？！?!]{1,82})。',''.join(following[:2]).strip())
    if not statement or re.search(r'[?？]|您|请问|请教|您?的意思|总结|也就是说|主持人|我理解|我来|我再|听懂|各位|林总|老师|您看|那你|你说',statement[1]):
        return False
    claim=re.fullmatch(r'(?:嗯[，,]?)?(?:(?:不对|对|是|不是|没错|有道理)(?:着)?(?:的)?[啊呀吧呢]?[，,]){1,3}(.+)',statement[1])
    if not claim or not re.search('[，,]',following[0]):return False
    text=compact(claim[1])
    return (len(text)>=6 and not re.search('请|为什么|怎么|是不是|能不能|对不对|意思是|是否|吗|呢',text)
            and bool(re.search('还是|就是|关键|取决于|因为|在于|不能|应该|必须|需要|实际上|主要|认为|其实|首先|最终',text)))


def explicit_host_cues(units):
    """Exclude explicit questions/summaries; this never certifies a guest cue."""
    markers=re.compile(r'(?:您|你)(?:觉得|认为|怎么看|看好哪个)|你们.*(?:可能|会|如何|怎么)'
        r'|我可以这么理解|(?:林总|林园总|林远总).*(?:理解|请问|如何|怎么看)'
        r'|您的(?:过往|观点|意思)|我(?:也|大概|简单|来|再|先|这么|那我)*(?:听懂|听明白|理解|总结)'
        r'|这样理解|(?:接着|再).*问|话题.*告一段'
        r'|^(?:那)?看来(?:林总|林园总|林园|林远总)(?:给了|给大家|的意思|的观点)')
    from speaker_attribution import named_handoffs
    blocked={turn['cue'] for turn in named_handoffs(units)};host=False;recap=False
    for i,text in enumerate(units):
        body=compact(text)
        # Actual library314: this host recap was selected as guest evidence.
        # Exclude through its original full stop, then let the independent
        # reader identify the next reply; do not swallow the guest's rebuttal.
        if recap or re.match(r'^(?:所以)?(?:你|您)还是主张',body):
            blocked.add(i)
            recap=not bool(re.search(r'[。！？!?][”’」』\"]?\s*$',text))
            continue
        if markers.search(body):host=True
        elif host:
            if i and _reply_after_polar_question(units[i-1],units[i:i+2]):
                host=False
            # Actual d83: a completed question is answered with a third-person
            # acknowledgement and an explicit first-person contrast. The old
            # sticky host flag excluded the entire reply even when the reader
            # identified it. Only release the deterministic exclusion; every
            # cue still needs independent speaker and full-source review.
            if (i and re.search(r'[？?][”’」』\"]?\s*$',units[i-1])
                    and re.fullmatch(r'(?:他|她|它)(?:们)?(?:都)?(?:会|可以|是)'
                        r'[^，,。！？!?]{0,8}[，,](?:但是|但|不过|而)(?:我|我们)'
                        r'[^。！？!?]{2,36}。[”’」』\"]?',text)
                    and not re.search(r'你|您|请教|请问|想问|想知道|我来总结|听懂|意思是',text)):
                host=False
            # Real run 37813937032: the completed bull-market question
            # precedes "尽管...牛市初期...但是我们相信...趋势已经形成了。"
            # Sticky exclusion hid every substantive guest answer despite the
            # independent reader explicitly finding its span. Release only
            # this complete, topic-bound concessive assertion for attribution;
            # it is NOT automatically certified as guest speech.
            answer=''.join(units[i:i+3])
            assertion=compact(answer)
            if (i and re.search(r'[？?][”’」』\"]?\s*$',units[i-1])
                    and re.match(r'^(?:尽管|虽然)',body)
                    and re.search(r'(?:但是|但)(?:我|我们)(?:相信|认为|觉得)',assertion)
                    and re.search(r'[。][”’」』\"]?\s*$',answer)
                    and not re.search(r'[？?]|您|请问|是不是|会不会|是否',answer)
                    and any(topic in compact(units[i-1]) and topic in assertion
                            for topic in ('牛市','股市','市场','医药','消费','投资','企业'))):
                host=False
            # A question about a third party can receive a declarative answer
            # about 'he/she/it'. Requiring an 'I/we' opening excluded the whole
            # substantive answer. Release only for independent attribution;
            # this does not mark the sentence as guest speech.
            if (i and re.search(r'[？?][”’」』\"]?\s*$',units[i-1])
                    and re.match(r'^(?:他|她|它)(?:们)?(?:首先|主要|之所以|最初|起初)',body)
                    and not re.search(r'是不是|会不会|是否|为什么|怎么|您|吗|呢',body)):
                host=False
            # A completed question followed by an explicit topical reply can
            # end the deterministic exclusion. A '?' alone is insufficient:
            # real interviewers also continue with premises after a question.
            # Source17: “光伏能源你怎么看呢？” was followed by “光伏能源是
            # 这样的，就是我没有…”, but the sticky flag hid that whole answer
            # until “我们没参与”. Release it to the independent reader; this
            # does not automatically relabel the next cue as guest.
            reply=re.match(r'^([\u4e00-\u9fffA-Za-z]{2,12})是这样的(?:就是)?我',body)
            if (i and reply and reply[1] in compact(units[i-1])
                    and re.search(r'[？?][”’」』\"]?\s*$',units[i-1])):
                host=False
            # Source8 answers the completed market question directly with
            # “这个位置应该是不高”, without an 我 opening. The sticky host
            # flag otherwise hid it and “还没有进入牛市”, leaving only later
            # 市值 explanations available to the writer. Release this explicit
            # topical answer for independent attribution, never label it guest.
            if (i and re.search(r'[？?][”’」』\"]?\s*$',units[i-1])
                    and re.search(r'位置|估值|大盘|牛市|市场',''.join(units[max(0,i-8):i]))
                    and re.match(r'^(?:这个|目前的?|现在的?)?(?:位置|估值)(?:应该|目前|现在|确实|还是)*(?:是)?(?:不高|不低|高|低|便宜|贵)',body)
                    and not re.search(r'[？?]|吗|呢',text)):
                host=False
            opening=re.sub(r'^(?:嗯|啊|哎|呃|那个|这个|那么|现在|所以|就是|好|那)*','',body)
            # A finished question followed by a first-person answer can span
            # multiple caption cues. Release it only for independent attribution.
            # The host premise, subsequent recaps and other named guests remain excluded.
            if opening.startswith('我相信'):
                prior=''.join(units[max(0,i-9):i])
                question=re.search(r'(?:您|你)(?:怎么看待?|觉得|认为)([^。！？?]{2,48})[？?]',prior)
                statement=''.join(units[i:i+10])[:140]
                lead=re.split(r'[。！？?]',statement,maxsplit=1)[0]
                if (question and not re.search(r'您|你(?:们|认为|觉得|怎么看|的意思)|总说|老师说|的意思|听懂|总结|请问|请教|主持人|大家都|各位|朋友们',lead)
                        and not re.search(r'[？?]',statement[:len(lead)+1])
                        and re.search(r'。',statement)
                        and not re.search(r'您|请问|请教|我来总结|换个话题|下一个问题',prior[question.end():])):
                    topic=compact(question[1])
                    echo=compact(prior[question.end():]+lead)
                    if any(topic[k:k+2] in echo and topic[k:k+2] not in
                           {'行业','投资','问题','这个','市场','逻辑','情况','公司','板块','如何'}
                           for k in range(len(topic)-1)):
                        host=False
            if re.match(r'^(?:我觉得|我认为|我个人|我们|对了对|总的来说|总体来说)',opening) or '我老林' in body:
                host=False
        if host:blocked.add(i)
    return blocked


def review_schema(candidate_count):
    fields = {name:dict(type='boolean') for name in CHECKS}
    fields.update(index=dict(type='integer', minimum=0, maximum=candidate_count - 1),
                  appeal=dict(type='integer', minimum=1, maximum=5))
    return dict(type='object', additionalProperties=False, required=['reviews'], properties={
        'reviews':dict(type='array', minItems=candidate_count, maxItems=candidate_count,
            items=dict(type='object', additionalProperties=False, required=['a_analysis','b_verdict'], properties={
                'a_analysis':dict(type='object',additionalProperties=False,
                    required=['a_guest_answer','b_question_premise','c_reason'],properties={
                        k:dict(type='string') for k in ('a_guest_answer','b_question_premise','c_reason')}),
                'b_verdict':dict(type='object',additionalProperties=False,required=list(fields),properties=fields)}))})


def bind_evidence(item, units, join_spans=()):
    if not isinstance(item, dict):
        raise ValueError('候选不是JSON对象')
    ids = item.get('evidence_ids')
    if (not isinstance(ids, list) or not 1 <= len(ids) <= 4 or len(set(ids)) != len(ids)
            or any(type(i) is not int or not 0 <= i < len(units) for i in ids)):
        raise ValueError('原文证据编号无效')
    if 'evidence' in item:
        raise ValueError('证据必须从编号取回，不能由模型另写原文')
    gaps=set()
    for span in join_spans:
        if len(span)!=2 or span[1]!=span[0]+1 or not set(span)<=set(ids):
            raise ValueError('完整词证据只能连接已选择的相邻原句')
        gaps.add(tuple(span))
    groups=[];previous=None
    for i in sorted(ids):
        if groups and (previous,i) in gaps:groups[-1]+=units[i]
        else:groups.append(units[i])
        previous=i
    return {**item, 'evidence':groups}


def adjacent_guest_sentence(title,claim,units,guest_ids,focus_ids):
    """Find a unique two-line guest sentence already quoted in the shared claim.

    Multiple drafts can share four evidence ids. A draft quoting a line break
    sometimes gets only the final line. Limit the lookup to the same speaker,
    an adjacent line, and the same sentence. This proposes evidence only.
    """
    body=compact(str(title or '').split('：',1)[-1])
    if len(body)<14 or body not in compact(claim):return
    from difflib import SequenceMatcher
    matches=[]
    for i in range(1,len(units)):
        span=(i-1,i)
        if not set(span)<=set(guest_ids) or len(set(span)&set(focus_ids))!=1:continue
        a,b=units[i-1],units[i]
        if (not a.endswith(('，',',')) or not b.endswith(('。','！','!'))
                or re.search('[。？！?!]',a+b[:-1])):continue
        left,right=compact(a),compact(b)
        raw=left+right
        if len(raw)-len(body)>8 or min(len(left),len(right))<6:continue
        edits=SequenceMatcher(None,raw,body,autojunk=False).get_opcodes()
        gaps=0
        for tag,x,y,_,_ in edits:
            if tag=='equal':continue
            if tag!='delete':break
            # Only introductory speech particles or individual fillers.
            if x==0 and re.fullmatch(r'(?:你想吧|你看|我说|所以|其实|那么)?(?:当你|你|我)?',raw[x:y]):
                if y>len(left)-6:break
                continue
            if (raw[x:y] not in ('啊','呀','嗯','呃','那','是') or y==len(raw)
                    or raw[x-1] in '不没非只还但就' or raw[y] in '不没非'):break
            gaps+=1
        else:
            if gaps<=2:matches.append(list(span))
    if len(matches)==1:return matches[0]


def bind_guest_candidate(item, raw_focus, units, subjects, guest_ids):
    raw=item.get('a_focus',raw_focus)
    if not isinstance(raw,dict):raise ValueError('候选缺少自己的原文判断')
    claim=raw.get('a_claim');ids=raw.get('b_evidence_ids')
    if not isinstance(claim,str) or not copy_length_ok(claim,500):
        raise ValueError('先写清有原文依据的完整判断和限定，再写标题')
    if not isinstance(ids,list) or any(type(i) is not int or i not in guest_ids for i in ids):
        raise ValueError('候选证据属于主持人或未知归属，须回到嘉宾原话')
    if not 1<=len(ids)<=4:raise ValueError('原文证据编号数量无效')
    # JSON-schema uniqueItems is not enforced by every local grammar. Real
    # 8B drafts repeated 27/30 and discarded otherwise reviewable copy. Exact
    # duplicate IDs add no evidence: deduplicate only after guest attribution
    # and type/range checks, then retrieve the original bytes as before.
    unique=list(dict.fromkeys(ids))
    def split_spans(ids):
        return [span for word in subjects if word in str(item.get('title') or '')
                for span in subject_cue_spans(word,units) if len(span)==2
                and all(i in guest_ids for i in span) and set(span)<=set(ids)]
    result=bind_candidate(item,dict(claim=claim,evidence_ids=unique),units,subjects,
                          join_spans=split_spans(unique))
    if not result['subject']:
        # A real draft selected cue13 "酒…" but not cue12 "…白". Complete
        # only that exact two-cue noun, never another fact/turn. No title text,
        # speaker label, semantic approval or four-ID budget is fabricated.
        options=[]
        for word in subjects:
            at=str(item.get('title') or '').find(word)
            if at<0:continue
            for span in subject_cue_spans(word,units):
                completed=sorted(set(unique)|set(span))
                if (len(span)==2 and all(i in guest_ids for i in span)
                        and set(span)&set(unique) and not set(span)<=set(unique) and len(completed)<=4):
                    options.append((at,-len(word),word,span,completed))
        if options:
            _,_,word,span,completed=min(options)
            recovered=bind_candidate(item,dict(claim=claim,evidence_ids=completed),units,subjects,
                                    join_spans=split_spans(completed))
            if recovered['subject']:
                result=recovered
                result['source_word_boundary_completion']=dict(word=word,source_ids=span,
                    raw_evidence_ids=unique,completed_evidence_ids=completed)
    if not result['subject'] and 'a_focus' not in item:
        pair=adjacent_guest_sentence(item.get('title'),claim,units,guest_ids,unique)
        if pair:
            proposal=bind_candidate(item,dict(claim=claim,evidence_ids=pair),units,subjects,
                                    join_spans=split_spans(pair))
            if proposal['subject']:
                result=proposal
                result['adjacent_guest_evidence']=dict(shared_ids=unique,source_ids=pair)
    if unique!=ids:result['evidence_id_normalization']=dict(raw=ids,unique=unique)
    return result


def company_subject_context_error(context, transcript, subject, evidence):
    """A named question can identify one company; its premise is not evidence."""
    from publishing_experiment import (future_holding_subject, company_subject_error,
        company_past_event_error, company_holding_detail_error, company_holding_context_error)
    if (not isinstance(context,dict) or type(context.get('version')) is not int or context['version']!=1
            or context.get('subject')!=subject or not isinstance(transcript,str) or not transcript):
        return '公司对象上下文必须绑定完整原始问答'
    q,event,detail=(context.get(k) for k in ('question_quote','event_quote','detail_quote'))
    if (any(not isinstance(v,str) or not v or v not in transcript for v in (q,event,detail))
            or not future_holding_subject(q)
            or company_subject_error(dict(kind='company_case',subject_quote=q))
            or subject not in q or company_past_event_error(event)
            or company_holding_detail_error(detail) or company_holding_context_error(transcript)
            or event in detail or detail in event):
        return '公司名只能来自明确问题，实际持仓和后续选择必须另有嘉宾原话'
    import jieba.posseg
    other_names=[w.word for w in jieba.posseg.cut(event+detail)
                 if w.flag in {'nr','ns','nt','nz','eng'} and len(w.word)>=2 and w.word not in subject]
    if other_names:
        return '嘉宾持仓回答另有具名对象，不能只靠提问自动补足公司：'+','.join(other_names)
    if (not isinstance(evidence,list) or not evidence
            or any(not isinstance(v,str) or not (v in event or v in detail) for v in evidence)
            or company_past_event_error(''.join(evidence))
            or compact(detail) not in compact(''.join(evidence))):
        return '公司问题只补足对象；标题事实证据仍须是嘉宾真实过去持仓与当前选择，不能使用主持人推断'
    return None


def holding_title_guest_ids(focus, units, guest_ids):
    if not focus or not focus.get('holding_subject_context'):return list(guest_ids)
    quotes=(focus.get('source') or [])[1:]
    # Intersect with the independent reader; never turn a host/unknown cue
    # into guest speech. Full dialogue and raw reading remain unchanged.
    return [i for i in guest_ids if any(units[i] in q for q in quotes)]


def bind_story_company_context(item, focus, units):
    if not focus or not focus.get('holding_subject_context'):return item
    sources=focus.get('source') or [];names=focus.get('subjects') or []
    if len(sources)!=3 or len(names)!=1 or focus['holding_subject_context']!=[sources[0]]:
        raise ValueError('公司问题上下文不是唯一绑定的原句对象')
    subject=names[0]
    if subject not in str(item.get('title') or ''):
        return item  # Ordinary subject/early-object checks will reject it.
    context=dict(version=1,subject=subject,question_quote=sources[0],
                 event_quote=sources[1],detail_quote=sources[2])
    error=company_subject_context_error(context,''.join(units),subject,item.get('evidence'))
    if error:raise ValueError(error)
    return {**item,'subject':subject,'subject_context':context}


# A shortened metric can still be a real word with a different meaning.
# Compare clause endings with the full title before the independent review.
_COVER_TERMS = (
    '新生儿', '老年人', '消费者', '投资者', '持有人', '借款人', '房地产',
    '市盈率', '市净率', '股息率', '毛利率', '净利率', '收益率', '负债率',
    '现金流', '净利润', '可转债', '医疗器械', '资产负债表', '出生人口',
)


def truncated_cover_term(title, cover):
    clauses = re.split(r'[，,。；;：:！？!?]', cover)
    for term in _COVER_TERMS:
        stem = term[:-1]
        if term not in title or stem in title.replace(term, ''):
            continue
        for clause in clauses:
            if clause.strip().endswith(stem):
                return term
    return None


def bind_candidate(item, focus, units, subjects, join_spans=()):
    title=re.sub(r'\s+',' ',str(item.get('title') or '')).strip()
    cover=re.sub(r'\s+',' ',str(item.get('cover_title') or '')).strip()
    speaker=title.split('：',1)[0] if '：' in title else ''
    if speaker and cover.startswith(speaker+'：'):
        cover=cover[len(speaker)+1:].strip()
    elif speaker and re.match(re.escape(speaker)+r'(?:听说|认为|表示|重点选择|选择|看好|不看好|没参与|没买|没有买|不买|不会买|买入|卖出)',cover):
        # Actual 8B drafts repeated the speaker label without a colon. Remove
        # only this attributed reporting prefix, before length/meaning review;
        # never strip names inside entities such as 林园投资公司.
        cover=cover[len(speaker):].strip()
    bound=bind_evidence(dict(title=title,cover_title=cover,evidence_ids=focus.get('evidence_ids')),units,
                        join_spans=join_spans)
    # Derive the exact shared anchor instead of asking the model to perform
    # literal string matching. The full claim still needs independent review.
    anchors=[word for word in subjects if word in title and any(word in q for q in bound['evidence'])]
    bound['subject']=max(anchors,key=len) if anchors else ''
    source_text=''.join(units)
    scope_lost_on_cover=(research_scope_error(title,cover,source_text)
                         and not research_scope_error(title,title,source_text))
    hearsay_lost=(reported_claim_error(title,cover,source_text)
                 and not reported_claim_error(title,title,source_text))
    if (truncated_cover_term(title, cover) or copy_fragment(cover)
            or summary_heading(cover.removeprefix(speaker)) or scope_lost_on_cover or hearsay_lost
            or not copy_length_ok(cover,18)):
        # An exact complete title clause can serve as the cover without a
        # second factual rewrite. The independent reviewer sees this final
        # clause and all original source context before approving anything.
        from headline_policy import cover_fits
        clauses=re.split(r'[，,。；;：:！？!?]',title.split('：',1)[-1])
        complete_spans=clauses+['，'.join(clauses[i:i+2]) for i in range(len(clauses)-1)]
        choices=[c.strip() for c in complete_spans if copy_length_ok(c,18)
                 and not copy_fragment(c) and bound['subject'] and bound['subject'] in c
                 and not summary_heading(c) and not truncated_cover_term(title, c)
                 and not research_scope_error(title,c,source_text)
                 and not reported_claim_error(title,c,source_text)
                 and cover_fits(c)]
        if choices:
            bound['cover_title']=min(choices,key=lambda c:abs(len(compact(c))-13))
            print('[标题观点] 封面采用完整标题子句：'+bound['cover_title'],flush=True)
    return bound


def copy_fragment(text):
    from headline_policy import verbal_fragment
    if verbal_fragment(text):
        return True
    from headline_policy import dangling_tail
    text=str(text or '').strip(' ，,。；;！？!?')
    # Actual fixed100 / 99 ended its cover with “别急着加”: the object
    # 杠杆 disappeared although it remained in the title. Keep a full clause
    # available for bind_candidate's existing pre-review cover repair.
    if re.search(r'(?:别|不要)(?:急着|急于)加$',text):
        return True
    if re.search(r'(?:才|就)是好$',text):
        return True
    # Production deployment 35946591309: the reviewer approved a cover
    # ending “未来可能成为” and a title ending “成为龙头的要时间看”.
    # Neither supplies a complete, naturally ordered clause.
    if re.search(r'成为$|成为[^，,。；;！？!?]{1,12}的要时间(?:找|看)$',text):
        return True
    return dangling_tail(text)


def dividend_negation_error(title,cover,source):
    body=compact(source)
    if ('分红' not in body or not re.search(r'全部给我分|都要去分掉|全部分掉|都分红了',body)
            or re.search(r'不分钱|不分现金|不发现金',body)):
        return None
    for phrase in (title,cover):
        if re.search(r'分红(?:但|却|而|就是)?不(?:分钱|分现金|发现金)',compact(phrase or '')):
            return '原话要求分掉利润，不能把不融资改写为分红不分钱'
    return None


def detached_claim_error(title,cover,source,evidence=None):
    """Reject dangling negations and exclusivity detached from the cited answer."""
    for phrase in (title,cover):
        body=re.sub(r'^[^：:]{1,12}[：:]','',str(phrase or '')).strip()
        if re.match(r'^(?:嗯|啊)?(?:不对的|这是不对的|是错的)[，,。；;！!]\s*\S',body):
            return '不能把上一句的否定移到另一判断前面，标题须写明否定的对象或只写后面的完整观点'
        words=re.findall(r'(?<![A-Za-z])[A-Za-z]{4,}(?![A-Za-z])',body)
        for word in words:
            if (word.islower() and not re.search(r'(?<![A-Za-z])'+re.escape(word)+r'(?![A-Za-z])',
                                                 source or '',re.I)):
                return '标题混入原话没有的英文单词，请保留原有中文表述'
        if '唯一' not in body or re.search('不是唯一|并非唯一|不唯一|未必唯一',body):
            continue
        if evidence is not None and not re.search(r'唯一|(?:就(?:这|那)?一|只有一|仅有一|只此一)家',
                                                    compact(''.join(evidence))):
            return '所选证据没有唯一判断，不能将其他句子的排他限定加到标题或封面'
        if (re.search(r'唯一.{0,12}快乐',compact(body))
                and re.search(r'唯一.{0,15}快乐.{1,34}也能.{0,8}快乐',compact(source))):
            return '原话紧接着列举其他也能带来快乐的事物，不能摘成唯一的绝对判断'
    return None


def relation_error(title, cover, source):
    issue=detached_claim_error(title,cover,source)
    if issue:return issue
    issue=dividend_negation_error(title,cover,source)
    if issue:return issue
    # The real 165 CPU review approved the opposite of "没有龙头" even
    # with correctly attributed guest evidence. Preserve this explicit phase
    # distinction; an already chosen leader is not an emerging future leader.
    body=compact(source)
    if re.search(r'你去买一些(?:就是)?没有龙头的(?:东西|行业)',body):
        for candidate in (title,cover):
            if re.search(r'别急(?:着)?买|没(?:有)?龙头就等|(?:等|找到).{0,12}龙头.{0,8}再买',compact(candidate)):
                return '原话买尚未形成龙头的行业，不能反转成别急着买或等龙头形成才买'
    if re.search(r'买(?:他的)?公司或者去调研',body):
        for candidate in (title,cover):
            copy=compact(candidate)
            definite_buy=re.search(r'(?:就|才)(?:会)?(?:去)?(?:买(?:他的)?公司|投资(?:相关)?公司)',copy)
            definite_research=re.search(r'(?:就|才)(?:会)?(?:去)?调研',copy)
            if ((definite_buy and '调研' not in copy)
                    or (definite_research and not re.search(r'买|投资',copy))):
                return '原话买公司或者去调研不能缩成单一确定行动；保留选择关系或只写亲身体验判断'
    # A decision remaining unchanged does not imply that the underlying
    # activity or its outcomes are unaffected. Preserve the decision object.
    decision_object=r'(?:决策|决定|安排|计划|选择|方案)'
    if re.search(r'不影响[^。！？；]{0,30}'+decision_object,source):
        for candidate in (title,cover):
            if '不影响' in candidate and not re.search(decision_object,candidate):
                return '不影响决策或安排不能扩大成不影响活动本身；标题和封面分别保留原判断对象'
    if re.search(r'喜欢危机|倾向于买危机',body) and not re.search(r'不是危机|并非危机',body):
        if any(re.search(r'不是危机|并非危机',copy) for copy in (title,cover)):
            return '原话明确喜欢或买危机，不能为制造反差改写成不是危机；可保留本人原话和实际对象'
    if re.search(r'没有龙头|龙头还?没(?:有)?(?:走|跑|分)出来|尚未.{0,4}龙头',body):
        qualifier=r'没有|还没|尚未|未定|未出|未来|以后|最终|最后|真正|成为|成长|形成|走出|跑出|分出|等|可能'
        for candidate in (title,cover):
            if '龙头' in candidate and not re.search(qualifier,candidate):
                return '原文龙头尚未形成，标题不能反转成选择现成龙头；须保留原有阶段和限定'
    return None


def cover_qualifier_error(title, cover):
    """Catch explicit conditions lost in compression, even after model approval.

    This deliberately checks only unambiguous condition constructions. It is
    not a substitute for reviewing negation, attribution, or the full source.
    A question asking for the condition makes no unconditional promise.
    """
    # Actual all-output case28 kept a future belief in the title but turned
    # it into an accomplished fact on the cover, despite two positive reviews.
    if (re.search(r'我(?:相信|觉得|判断|认为).{0,12}(?:未来|将来|今后).{0,20}增长', title)
            and '增长' in cover
            and not re.search(r'我(?:相信|觉得|判断|认为)|预计|有望|可能|能否|会不会|是否|[？?]', cover)):
        return '封面把个人的未来增长判断写成事实；保留我相信等原有判断语气，或提出完整问题'
    # Actual 14B replay kept MY standards in the title but made the cover
    # sound like an objective company qualification. Do not require a reason
    # when a cover only states the speaker's sourced choice (e.g. 没买中石油).
    if (re.search(r'不符合(?:我|我们)(?:自己)?的?(?:投资)?标准', compact(title))
            and re.search(r'不符合.{0,8}标准', compact(cover))
            and not re.search(r'不符合(?:我|我们)(?:自己)?的?(?:投资)?标准', compact(cover))):
        return '封面遗漏个人标准的范围；保留我的标准，或仅写有原文依据的本人选择'
    conditions = re.findall(r'(?:前提是|前提为|条件是|只要)([^，。；！？,;!?]+)', title)
    conditions += re.findall(
        r'(?:^|[，,；;])(?:但)?([^，。；！？,;!?]+?)(?:才是|是)前提', title)
    if not conditions:
        return None
    asks_condition = re.search(
        r'(?:什么|哪些|怎样的|何种)(?:前提|条件)|(?:前提|条件)(?:是什么|有哪些)', cover)
    if not asks_condition and any(compact(c) not in compact(cover) for c in conditions):
        return '封面遗漏标题的明确前提；保留完整条件，或改成询问该条件的完整问题，不能直接承诺结果'
    return None


def citation_cut_off(reason):
    return isinstance(reason,str) and bool(re.search(
        r'(?:原话|原文|字幕)(?:中|里)?(?:为|是|写道|提到|说)[：:，,。\s“‘「『"]*$',reason))


def review_source_quote_error(reason, transcript):
    """A judge's purported verbatim source quotes must exist in the source.

    Candidate quotes and ordinary paraphrases remain allowed. Only quoted
    spans explicitly attributed to the original text are checked here.
    """
    if not isinstance(reason,str) or not transcript:
        return None
    if citation_cut_off(reason):
        return '复核说明在引述原文前中断，需完整理由和原句编号'
    quote = r'''[“‘「『"']([^”’」』"'\n]{2,160})[”’」』"']'''
    attributed = (r'(?:原文|原话|字幕)(?:中|里)?(?:的|提到|写道|说道|说|是|为)?'
                  r'\s*[：:]?\s*' + quote +
                  r'(?:\s*(?:和|、|以及|及|与)\s*' + quote + r')*')
    source=compact(transcript)
    for match in re.finditer(attributed,reason):
        for literal in re.findall(quote,match.group(0)):
            if compact(literal) not in source:
                return '复核说明引用了原文中不存在的话：'+literal+'；须重新核对原文，不能用模型自评代替证据'
    return None


def subject_attribute_error(title, cover, transcript):
    """Keep the source's evaluated attribute when compressing a noun phrase.

    Ground this narrow identity check in an explicit X的Y source phrase.
    It is not a list of countries, companies, or individual bad titles.
    """
    attributes = r'经济|现金流|利润|收入|负债|股价|估值|业绩|需求|竞争力|增长率|股息率|价格|质量'
    source = compact(transcript)
    for copy in (title, cover):
        clauses = re.split(r'[：:，,。；;！？!?]', str(copy or ''))
        for clause in clauses:
            match = re.fullmatch(rf'(.{{2,16}}?)是.{{0,18}}?({attributes})', clause.strip())
            if not match:
                continue
            owner, attribute = match.groups()
            if compact(owner + '的' + attribute) in source:
                return ('标题或封面压缩时丢失被评价的对象：原文讨论的是'
                        + owner + '的' + attribute + '，不能把' + owner + '本身写成' + attribute)
    return None


def source_payback_condition_error(title, cover, transcript):
    """Source7 can omit the income premise from BOTH title and evidence.

    Inspect the complete transcript, not just model-selected snippets. This
    narrow observed construction does not claim general entailment checking.
    """
    source=compact(transcript)
    if not re.search(r'(?:基于|前提).{0,65}人均收入.{0,14}不(?:减少|下降|降低)',source):
        return None
    for copy in (title,cover):
        if '回本' not in copy:
            continue
        question=re.search(r'(?:什么|哪些|怎样的|何种)(?:前提|条件)|(?:前提|条件)(?:是什么|有哪些)',copy)
        income_floor=re.search(r'(?:人均)?收入.{0,8}(?:不减|不降|持平|至少不低)',compact(copy))
        if not question and not income_floor:
            return '回本判断遗漏完整原文中的收入前提；标题与封面不能一起省掉条件，证据选句也不能避开限定'
    return None


def _quantity_intervals(text):
    """Conservative reading of small Chinese quantities, including 十二三年.

    Unrecognized numerals are left to semantic review. Parse whole tokens so
    a year such as 二零零三年 cannot accidentally become 三年.
    """
    digits = {c: n for n, c in enumerate('零一二三四五六七八九')}
    def integer(raw):
        raw = raw.replace('两', '二').replace('〇', '零')
        if raw.isdigit():
            return int(raw)
        if raw in digits:
            return digits[raw]
        match = re.fullmatch(r'([一二三四五六七八九]?)十([一二三四五六七八九]?)', raw)
        if match:
            return (digits.get(match[1], 1) * 10) + digits.get(match[2], 0)
        return None
    number = r'(?:[零〇一二两三四五六七八九十百千万亿]+|[0-9]+)'
    pattern = rf'(?<![零〇一二两三四五六七八九十百千万亿0-9])({number})(?:(?:到|至|[~～—-])({number}))?(年|倍|个月|月|天)'
    rows = []
    for match in re.finditer(pattern, text):
        a, b, unit = match.groups()
        low, high = integer(a), integer(b) if b else integer(a)
        if not b and low is None:
            approx = re.fullmatch(r'([一二三四五六七八九]?十)?([一二两三四五六七八九])([一二三四五六七八九])', a)
            if approx:
                prefix, first, second = approx.groups()
                base = integer(prefix) if prefix else 0
                low = base + integer(first)
                high = base + integer(second)
                if high != low + 1:
                    continue
        if low is not None and high is not None and low <= high:
            rows.append((unit, low, high, match[0]))
    return rows


def quantity_range_error(title, cover, source):
    source_rows = _quantity_intervals(source)
    # This catches an observed model-approved precision change, not all
    # possible numerical errors or whether a quantity supports the claim.
    for text in (title, cover):
        for unit, low, high, raw in _quantity_intervals(text):
            if low != high or any(u == unit and a == b == low for u, a, b, _ in source_rows):
                continue
            enclosing = next((q for u, a, b, q in source_rows if u == unit and a < b and a <= low <= b), None)
            if enclosing:
                return f'原文“{enclosing}”是范围，不能在标题或封面中缩成确定的“{raw}”'
    return None


def reported_position_error(title,cover,transcript):
    """Keep a speaker's position separate from a reported sale or joke."""
    pending=re.search(r'(?:要不要|需不需要|是否|考虑)[^。！？]{0,18}加仓',transcript)
    decision=re.search(r'(?:决定|明确|我就|最后|放弃|不再)[^。！？]{0,6}加仓',transcript)
    metrics=re.search(r'(?:门诊|就诊量|销售额)[^。！？]{0,18}(?:增加一倍|翻倍)',transcript)
    for copy in (title,cover):
        if pending and not decision and re.search(r'(?:放弃|决定|停止|不再|取消|拒绝)加仓|加仓.{0,3}工厂',copy):
            return '考虑是否加仓不能写成决定，参观工厂不代表交易对象是工厂'
        if metrics and not re.search(r'(?:药需|药物需求|用药量)[^。！？]{0,8}(?:增加一倍|翻倍)',transcript):
            if re.search(r'(?:药需|药物需求|用药量|用药需求)[^。！？]{0,10}(?:翻倍|增加一倍)',copy):
                return '不能将销售额、就诊量的变化归给药物需求'
    disengaged=re.search(r'(?:没(?:有)?|不再)关注.{0,70}?我(?:们)?(?:还(?:有|持有)|仍持有)',transcript,re.S)
    sale=re.search(r'(?:我|我们)(?:当时|就|已经|曾经|全部|后来|又|都|早就|把它|把股票){0,4}(?:清仓|退出|卖光|卖完|卖了|卖掉)',transcript)
    jokes=re.findall(r'(?:逗[他她你]|开玩笑|说笑)[^。！？]{0,24}?赚(?:到)?([零〇一二两三四五六七八九十百千万亿0-9]+倍)',transcript)
    for line in (title,cover):
        if (disengaged and not sale and re.search(r'退出|清仓|卖光|卖完',line)
                and not re.search(r'(?:没有|没|未|并非|并不|是否)(?:全部|真的)?(?:退出|清仓|卖光|卖完)',line)):
            return '原话停止关注后仍有持仓，不能推断本人退出或清仓'
        if any(re.search(r'赚(?:到)?'+re.escape(n),line) for n in jokes) and not re.search(r'玩笑|逗[他她你]|说笑|打趣',line):
            return '收益倍数出现在玩笑中，必须保留玩笑语气'


def earnings_intent_error(title, cover, transcript):
    """Do not turn an explicit numerical earnings goal into a return claim.

    This catches the actual source46 full-run regression. It is deliberately
    confined to the same literal multiple; general intent/entailment and
    alternative number spellings still require the independent reviewer.
    """
    number = r'[零〇一二两三四五六七八九十百千万亿0-9]+'
    targets = re.findall(rf'(?:我|我们)(?:就是|一定|还)?(?:要|想|希望)(?:能)?赚(?:到|够)?(?:这)?({number}倍)', transcript)
    for target in targets:
        literal = re.escape(target)
        # A genuine completed-result statement elsewhere is a different
        # source claim, not automatically negated by the stated future goal.
        if re.search(rf'(?:已经|曾经|过去)[^。！？!?]{{0,10}}赚(?:了|到|过|够)?{literal}|赚(?:(?:到|够)?了|过){literal}', transcript):
            continue
        for copy in (title, cover):
            if not re.search(rf'赚(?:到|够|得)?(?:这)?{literal}', copy):
                continue
            if not re.search(r'目标|希望|想赚|(?:我|我们)(?:就|还)?要赚|能否|能不能|[？?]', copy):
                return '原话的收益倍数是本人目标；标题和封面不能把我要赚改成企业能赚或确定回报'
    return None


def negative_actor_error(title, cover, transcript):
    """Do not transfer a speaker's nonparticipation to a named actor.

    This deliberately checks explicit negative actions, not arbitrary semantic
    entailment. Countries, people and institutions come from the actual copy;
    there is no source or country whitelist. Ordinary topic-fronted objects
    such as '黄金不买' are left to the independent semantic review.
    """
    negative = r'(?:没有|没|不会|从不|不曾|不)(?:再|去|继续)?'
    action = r'(?:买入|卖出|购买|持有|参与|投资|借钱|贷款|买|卖)'
    source = transcript or ''
    personal = set(re.findall(r'(?:我|我们)(?:自己|也|都|一直|从来|现在|目前|就|还)*'
                              + negative + '(' + action + ')', source))
    if not personal:
        return None
    import jieba.posseg
    speaker = re.match(r'^([^：:]+)[：:]', title)
    speaker = speaker[1] if speaker else ''
    clauses = re.split(r'[，,。！？!?；;\n]', source)
    for copy in (title, cover):
        body = re.sub(r'^[^：:]+[：:]', '', copy or '')
        for clause in re.split(r'[，,。！？!?；;]', body):
            match = re.match(r'^(.{2,20}?)(?:也|都|仍然|还|一直|从来|现在|目前)*'
                             + negative + '(' + action + ')', clause.strip())
            if not match:
                continue
            actor, verb = match.groups()
            if actor in ('我们', speaker) or verb not in personal:
                continue
            tags = list(jieba.posseg.cut(actor))
            named = tags and all(t.flag in ('nr','ns','nt') for t in tags)
            institution = re.search(r'(?:公司|企业|银行|机构|政府|基金|集团|家庭)$', actor)
            if not (named or institution):
                continue
            # The same named actor must own the action in a source clause.
            # A nearby first-person statement or question is not that evidence.
            pattern = re.escape(actor) + r'([^，,。！？!?；;]{0,12}?)' + negative + re.escape(verb)
            supported = any(not re.search(r'我|你|他|她|谁|是否|怎么|为什么|如果|假如', m[1])
                            for unit in clauses for m in re.finditer(pattern, unit))
            if not supported:
                return '不能把嘉宾本人的否定行动转移给其他主体；标题和封面的主体与行动须有同一原文分句支持'
    return None


def human_condition_actor_error(title, cover, transcript):
    """Do not turn a human-demand hypothesis into investor identity/obligation.

    This rejects observed false approvals; it never certifies source meaning.
    The complete source and independent attribution/qualifier review remain.
    """
    if not re.search(r'除非(?:这|那)?个人[^。！？!?]{0,40}(?:吃|喝|机器人)',transcript or ''):
        return None
    for copy in (title, cover):
        value=re.sub(r'^[^：:]+[：:]', '',copy or '')
        necessity=r'(?:少不了|必须|不得不)(?:投|买|持有)|(?:我|人|大家|人人)[^，,。！？!?]{0,4}就得(?:投|买|持有)'
        if (re.search(r'(?:他|她|人|大家)[^。！？!?，,]{0,6}少不了',transcript)
                and re.search(necessity,value) and not re.search(necessity,transcript)):
            return '原话少不了的是人对吃喝的需求，不是我不得不投资；不能拼接不同主体的动作'
        for condition in re.findall(r'除非[^，,。！？!?；;]{1,32}',value):
            if (re.search(r'吃|喝|机器人',condition)
                    and not re.match(r'除非(?:(?:这|那|每)个|所有|全体)?(?:人(?:们|类)?|大家|消费者)',condition)):
                return '原话条件的主体是人是否仍需吃喝；不能变成投资者本人变机器人'
        if (re.search(r'机器人(?:之)?前[^。！？!?]{0,12}(?:绝不|不(?:会)?(?:投|买|动手))',value)
                and not re.search(r'机器人(?:之)?前',transcript)):
            return '不能把人的需求假设改成机器人出现之前一概不投资；原文没有这项时间承诺'
        avoidance=r'(?:避开|远离|躲开)[^。！？!?]{0,20}(?:不吃不喝|机器人|怪人)'
        if re.search(avoidance,value) and not re.search(avoidance,transcript):
            return '人的需求假设不是避开某类人的投资策略；不能新增回避行为'
    return None


def hypothetical_clause_error(title, cover, transcript):
    """Keep an explicit hypothesis attached to a literally reused premise.

    Only compare complete comma-delimited clauses, not keywords or inferred
    paraphrases. A separate unconditional occurrence is independent evidence.
    This also catches a title and cover dropping the same source condition.
    """
    marker = r'如果|假如|假设|要是'
    padding = r'^(?:(?:说|这个|那个)|[呃啊嗯\s])+'

    def clean(value):
        return compact(re.sub(padding, '', value.strip()))

    premises = set()
    independent = set()
    for sentence in re.split(r'[。！？!?；;\n]', transcript or ''):
        matches = list(re.finditer(marker, sentence))
        if not matches:
            independent.update(clean(c) for c in re.split(r'[，,:：]', sentence))
            continue
        for match in matches:
            premise = clean(re.split(r'[，,]', sentence[match.end():], 1)[0])
            if 6 <= len(premise) <= 52:
                premises.add(premise)
    premises -= independent
    for copy in (title, cover):
        for clause in re.split(r'[，,。！？!?；;：:]', copy or ''):
            if clean(clause) in premises:
                return '原文中的完整分句仅是假设；标题和封面须各自保留如果等条件，不能把假设前提写成事实'
    return None


def hypothetical_exclusivity_error(title, cover, transcript):
    """Preserve source13's hypothetical sole supplier, including in questions.

    This bounded check covers the observed 'only one company' construction;
    it is not a general verifier of counterfactual reasoning or causality.
    """
    exclusive = r'(?:就(?:这|那)?一|只有一|仅有一|只此一)家|(?:全球|全世界)唯一'
    condition = r'如果|假如|假设|要是'
    sentences = re.split(r'[。！？!?；;]', transcript)
    hypothetical = [s for s in sentences if re.search(condition, s) and re.search(exclusive, s)]
    if not hypothetical:
        return None
    # Do not let a hypothetical about one company block a different subject.
    subjects = {name for s in hypothetical for name in subject_catalog([s])
                if name not in {'全世界', '全球', '世界', '公司', '企业', '说法'}}
    for copy in (title, cover):
        if not re.search(exclusive, copy) or re.search(condition, copy):
            continue
        named = [name for name in subjects if name in copy]
        if not named:
            continue
        if any(name in s and re.search(exclusive, s) and not re.search(condition, s)
               for name in named for s in sentences):
            continue
        return '全球唯一只是原文假设，标题和封面须保留如果；不能把假设当事实或已确认的没买原因，问号也不能消除这个错误前提'
    return None


def example_duration_error(title, cover, transcript):
    """An explicitly illustrative waiting period is not a definite deadline."""
    from title_quantity_context import number
    duration = r'([0-9零〇一二两三四五六七八九十百千万]+)(个?月|年|天)'
    examples = re.findall(r'(?:比如|例如|比方)(?:说)?[，,\s]*(?:通过|经过|等待|等|花|用|需要)' + duration, transcript)
    illustrated = {(number(n), unit.removeprefix('个')) for n, unit in examples if number(n) is not None}
    if not illustrated:
        return None
    realized = re.findall(r'(?:实际|确实|已经|最终|当时)(?:等了|花了|用了|经历了)' + duration, transcript)
    illustrated -= {(number(n), unit.removeprefix('个')) for n, unit in realized}
    for copy in (title, cover):
        for clause in re.split(r'[。！？!?；;]', str(copy or '')):
            if re.search(r'比如|例如|比方|举例|假设', clause):
                continue
            if not re.search(r'要|需要|得|等|才|年后|月后|天后', clause):
                continue
            if any((number(n), unit.removeprefix('个')) in illustrated for n, unit in re.findall(duration, clause)):
                return '原文期限只是举例，标题和封面不能写成确定等待期限；保留举例语气，或不用这个具体数字'
    return None


def allocation_condition_error(title,cover,transcript):
    """A small-per-position hypothesis is not a blanket useless-winner claim."""
    if not re.search(r'(?:如果|要是)[^。！？!?]{0,20}每(?:个|只|家)[^。！？!?]{0,8}投[^。！？!?]{0,4}(?:一点|一些|少)',transcript):
        return None
    for value in (title,cover):
        if (re.search(r'[零〇一二三四五六七八九十百千万亿0-9]+倍',value or '')
                and re.search(r'(?:没|无)[^。！？!?，,]{0,6}(?:用|意义|价值)',value or '')
                and not re.search(r'分散|仓位|投[一得的很]*点|投[得的]?少|少投|每(?:个|只|家)[^，,。！？!?]{0,8}投',value or '')):
            return '原文的收益作用判断以每个只投一点为前提；标题和封面不能删掉仓位或分散持仓条件，泛化成万倍股没有用'
    return None


def income_boom_error(title, cover, transcript):
    """Income reaching a level does not establish an income-boom claim.

    The real company Q&A was misapproved in both treatment and baseline.
    Keep this source-bound check common to drafting, inventory and publishing.
    """
    boom=r'收入(?:水平)?(?:将|会|要|已|即将|到了?|达(?:到)?|正处于)?爆发'
    if (re.search(boom,str(title or '')+'\n'+str(cover or ''))
            and not re.search(boom,transcript or '')):
        return '不能把收入达到某个水平的背景压成收入爆发；用本段明确说出的实际理由'
    return None


def named_choice_boom_error(title, cover, transcript):
    """Do not assign an unnamed boom to a separately named decision standard."""
    standards=re.findall(r'(?:理论|标准|策略|思路)(?:就)?(?:是|叫|为)[，,\s]*[“「]?([\u4e00-\u9fff]{2,12})',transcript or '')
    for phrase in standards:
        phrase=phrase.rstrip('啊呢呀')
        if len(phrase)<2:continue
        boom=re.escape(phrase)+r'(?:的)?(?:将|会|要|已|即将|到了?|达(?:到)?|正处于)?爆发'
        if (re.search(boom,str(title or '')+'\n'+str(cover or ''))
                and not re.search(boom,transcript or '')):
            return '不能把已命名的理论或标准与另一句未明确主体的爆发拼成新断言；保留原话明确命名的选择理由'
    return None


def rare_sale_scope_error(title, cover, transcript):
    """Few historical sales do not establish a rule for every other holding."""
    source=str(transcript or '')
    rare=re.search(r'基本[^。！？!?]{0,24}(?:卖出|卖)[^。！？!?]{0,16}(?:很少|不多)',source)
    rare=rare or re.search(r'基本(?:上)?[^。！？!?]{0,5}没有[^。！？!?]{0,10}卖出',source)
    blanket=r'(?:其他|其它|其余|剩下)[^。！？!?；;，,]{0,16}(?:都|一律|全部)(?:不卖|不会卖)'
    if not rare:return None
    years=re.findall(r'([0-9零〇一二三四五六七八九]{4})年(?:以后|之后|后)'
        r'[^。！？!?]{0,16}基本(?:上)?[^。！？!?]{0,12}(?:没|不)[^。！？!?]{0,8}卖',source)
    digits=str.maketrans('零〇一二三四五六七八九','00123456789')
    years={variant for year in years for variant in (year,year.translate(digits))}
    for copy in (str(title or ''),str(cover or '')):
        if any(word in copy and word not in source for word in ('特例','例外')):
            return '原话没有这种特例或例外的判断，不能把举例持仓改成另一种例外关系'
        for clause in re.split(r'[。！？!?；;，,]',copy):
            qualified=re.search(r'基本|几乎|大体上|很少',clause)
            if re.search(blanket,clause) and not re.search(blanket,source) and not qualified:
                return '原话是基本很少卖出，不能扩大成其他持仓都不卖；标题和封面各自保留频率、范围限定'
            if not qualified and any(re.search(re.escape(year)+r'年(?:以后|之后|后)'
                    r'[^。！？!?；;，,]{0,10}(?:没|不)[^。！？!?；;，,]{0,6}卖',clause)
                    for year in years):
                return '原话只说这一时期基本没有卖出，标题和封面不能删去基本或很少，改成确定没有卖出'
    return None


def lifetime_holding_hedge_error(title, cover, transcript):
    """A possible lifetime holding is not an unconditional permanent pledge."""
    pattern=re.compile(r'(?:终身|永久|永远|一辈子)[^。！？!?；;，,]{0,4}'
        r'(?:持有|持股|拿着|拿住|不卖|不会卖)|'
        r'(?:持有|持股|拿着|拿住|拿)[^。！？!?；;，,]{0,3}(?:终身|永久|永远|一辈子)')
    copies=[str(title or ''),str(cover or '')]
    if not any(pattern.search(copy) for copy in copies):return None
    source=str(transcript or '')
    occurrences=list(pattern.finditer(source))
    if not occurrences:
        return '原话没有终身或永久持有的表述，不能把长期、很少卖出改成永远不卖'
    def tentative(text,match):
        return bool(re.search(r'(?:(?<!不)可能|也许|或许)[^。！？!?；;，,]{0,12}$',
                              text[max(0,match.start()-16):match.start()]))
    # Different unqualified lifetime statements need ordinary full-context
    # review; do not borrow another object's hedge or force invented caution.
    if not all(tentative(source,match) for match in occurrences):return None
    for copy in copies:
        if any(not tentative(copy,match) for match in pattern.finditer(copy)):
            return '原话只说可能终身持有；标题和封面各自保留可能等限定，不能写成确定终身持有不卖'
    return None


def personal_cause_qualifier_error(title, cover, transcript):
    """The observed qualified personal explanation is not a sole cause."""
    source=str(transcript or '')
    if not re.search(r'(?:也)?不全是基因',source) or '乐观' not in source:return None
    for copy in (str(title or ''),str(cover or '')):
        if (re.search(r'基因[^。！？!?，,]{0,8}(?:决定|导致|造成)',copy)
                and not re.search(r'可能|也许|或许|不全|不完全|之一',copy)):
            return '原话对本人乐观心态只说可能与基因有关、也不全是基因；不能压成基因决定的确定因果，也不能移成市场风险的原因'
    return None


def market_order_scope_error(title, cover, transcript):
    """The observed first/second market example must keep its negated object."""
    source=str(transcript or '')
    if not (re.search(r'一级市场(?:就)?(?:该|应该|应当)比二级市场贵[。！!，,\s]*我说(?:那)?是瞎扯',source)
            and re.search(r'二级市场是有定价权',source)):
        return None
    for copy in (str(title or ''),str(cover or '')):
        reversed_price=re.search(r'二级(?:市场)?(?:的价格)?比一级(?:市场)?(?:更)?(?:贵|高)',copy)
        if reversed_price and re.search(r'别信|不是|瞎扯|错误|扯淡|不对',copy):
            return '原话反对把一级市场应该比二级贵当成常识，不能交换一级与二级后再否定'
        if re.search(r'二级市场(?:的)?定价权[^。！？!?，,]{0,8}(?:瞎扯|错误|不对|不存在)',copy):
            return '原话明确说二级市场有定价权，不能把对一级更贵说法的否定移给二级市场定价权'
    return None


def quoted_refusal_error(title, cover, transcript):
    """A verbatim invitation is not the answer immediately rejecting it."""
    for copy in (title,cover):
        quote=re.sub(r'^[^：:]{1,12}[：:]','',copy).strip('“”「」 ，,。！!？?')
        if not re.search(r'(?:让|劝|叫|建议)我(?:们)?(?:去|来)?(?:买|卖|买入|卖出|投|投资|加仓|减仓|参与)$',quote):
            continue
        if re.search(re.escape(quote)+r'[，,。！!？?\s]+(?:我|我们)(?:听都不听|想都不想|看都不看|不干|不去|不买|不卖|不会|不可能|绝不|拒绝)',transcript):
            return '截取了被嘉宾拒绝的提议，必须保留本人紧接着说出的否定回答'
    return None


def forecast_copy_error(title, cover, transcript):
    """Preserve duration units and uncertainty in the observed point forecast.

    This narrow rule catches the actual source58 failure. It neither invents a
    missing index level/date nor claims to solve general semantic entailment.
    """
    from title_market_impression import impression_error
    refusal=quoted_refusal_error(title,cover,transcript)
    if refusal:return refusal
    market_issue=market_order_scope_error(title,cover,transcript)
    if market_issue:return market_issue
    cause_issue=personal_cause_qualifier_error(title,cover,transcript)
    if cause_issue:return cause_issue
    sale_issue=rare_sale_scope_error(title,cover,transcript)
    if sale_issue:return sale_issue
    holding_issue=lifetime_holding_hedge_error(title,cover,transcript)
    if holding_issue:return holding_issue
    actor_issue = negative_actor_error(title, cover, transcript)
    if actor_issue:
        return actor_issue
    human_condition_issue = human_condition_actor_error(title, cover, transcript)
    if human_condition_issue:
        return human_condition_issue
    allocation_issue=allocation_condition_error(title,cover,transcript)
    if allocation_issue:return allocation_issue
    income_issue=income_boom_error(title,cover,transcript)
    if income_issue:return income_issue
    named_boom_issue=named_choice_boom_error(title,cover,transcript)
    if named_boom_issue:return named_boom_issue
    clause_issue = hypothetical_clause_error(title, cover, transcript)
    if clause_issue:
        return clause_issue
    example_issue = example_duration_error(title, cover, transcript)
    if example_issue:
        return example_issue
    impression_issue = impression_error(title, cover, transcript)
    if impression_issue:
        return impression_issue
    position_issue = reported_position_error(title, cover, transcript)
    if position_issue:
        return position_issue
    intent_issue = earnings_intent_error(title, cover, transcript)
    if intent_issue:
        return intent_issue
    hypothetical_issue = hypothetical_exclusivity_error(title, cover, transcript)
    if hypothetical_issue:
        return hypothetical_issue
    # Actual source99 explicitly says the bull market has not arrived yet.
    # A rhetorical question mark after an earnings multiple is no qualifier.
    if re.search(r'牛市[，,\s]*(?:还)?没来之前', transcript):
        for copy in (title, cover):
            if (re.search(r'牛市(?:已经)?来了', copy)
                    and re.search(r'[挣赚][^。！？!?]{0,12}倍', copy)
                    and not re.search(r'(?:等(?:到)?|到|如果|假如|若|一旦)牛市|牛市来了(?:之后|以后|时|后)', copy)):
                return '原文说牛市没来之前说不清楚；标题和封面不能删去到、等或如果，把未来情境中的收益倍数写成已发生的行情'
    # Real source28 lost 我相信 in BOTH fields after the cover-only repair.
    # Match the same distinctive growth claim in the source, rather than
    # treating every nearby personal opinion as a qualifier for all claims.
    beliefs=re.findall(r'我(?:相信|觉得|判断|认为)[^。！？!?]{0,16}(?:未来|将来|今后)[^。！？!?]{0,24}(爆发性增长)',transcript)
    for claim in beliefs:
        for copy in (title,cover):
            if claim in copy and not re.search(r'我(?:相信|觉得|判断|认为)|预计|有望|可能|能否|会不会|是否|[？?]',copy):
                return '个人的未来增长判断丢失原有判断语气；标题和封面都须保留我相信等限定，不能一起改成事实'
    # Actual source34 says 空间应该在一百倍到五百倍之间. Both model
    # reviews approved a cover asserting the range as established fact.
    # Bound this check to a quantified market-space estimate, not every
    # occurrence of 应该 (which can also express an instruction).
    estimated_space=re.search(r'空间[^。！？!?]{0,8}(?:应该|应当|可能|估计|预计)[^。！？!?]{0,24}倍',transcript)
    if estimated_space:
        for copy in (title,cover):
            if (re.search(r'空间[^。！？!?]{0,20}倍',copy)
                    and not re.search(r'应该|应当|应有|应在|可能|估计|预计|有望|或有|能否|是否',copy)):
                return '市场空间倍数是原话的估计，标题和封面都须保留应该、可能或估计的语气'
    quantities=_quantity_intervals(transcript)
    durations={(a,b) for unit,a,b,_ in quantities if unit=='个月'}
    calendars={(a,b) for unit,a,b,_ in quantities if unit=='月'}
    for copy in (title,cover):
        rows=_quantity_intervals(copy)
        if any(unit=='月' and (a,b) in durations and (a,b) not in calendars for unit,a,b,_ in rows):
            return '原文的月份时长不能变成日历月份；十二个月不是十二月，标题与封面都须保留单位'
        if re.search(r'这个点(?:位)?|此点(?:位)?',copy) and not re.search(r'[0-9]{3,5}点',copy):
            return '点位指代没有解释，标题与封面不能让观众猜“这个点”；不得擅自补点位'
        if (durations and re.search(r'点位|这个点|牛市',transcript)
                and re.search(r'个月.{0,5}可能性',copy)
                and not re.search(r'市场|指数|牛市|突破|涨到|回本',copy)):
            return '时间概率缺少具体事件；“十二个月可能性大”没有说明什么可能发生，不能仅删除不明点位'
        # A short qualifier in another ASR cue is still part of this prediction.
        forecast=bool(rows and re.search(r'市场|指数|点位|牛市|突破|涨到',copy))
        uncertain=re.search(r'可能性.{0,8}(?:大|存在)|不好预测|判断不了',transcript)
        qualified=re.search(r'可能|不确定|不好预测|判断不了|(?:我|个人)(?:的)?(?:判断|预测|估计)|多久|何时|什么时候|能否|[？?]',copy)
        if forecast and uncertain and not qualified:
            return '点位或牛市的时间判断丢失原文不确定性；标题和封面都不能写成确定的时间承诺'
    return None


def unresolved_subject_error(title, cover):
    for copy in (title,cover):
        body=re.sub(r'^[^：:]{1,12}[：:]','',copy).strip()
        if re.match(r'^(?:又|后来|还|才|再|最近|就)?(?:发现|知道|看到|觉得|认为|看出|看好)它(?:有|能|会|是|的|还|就|在|比|不|，|。|$)',body):
            return '标题直接引用了未点明对象的“它”，须改用独立可读的原句'
        # Exact quotations also need a self-contained object on the cover.
        # Preserve explicit apposition (例如“这些医药公司”) and first-person voice.
        vague=re.search(r'这(?:些|类|种|几个|几家)(?:公司|企业|东西|有关系|相关)',copy)
        # Real source46 already names 龙头 before qualifying these companies
        # as rare. Do not reject the qualifier we need the editor to preserve.
        antecedent=(vague and re.search(
            r'龙头(?:公司|企业)?|(?:医药|白酒|科技|半导体|食品|光伏|能源)(?:公司|企业)',
            copy[:vague.start()]))
        if vague and not antecedent:
            return '标题或封面的讨论对象只有未解释的指代；写明具体对象，不能把原文中的“这些”单独摘成标题'
        if (re.search(r'这(?:两|三|几)种病',copy)
                and not re.search(r'心脏病|糖尿病|高血压|并发症',copy)):
            return '文案只有“这几种病”的未解释指代；写出疾病或实际讨论的并发症产品，不复制问题残句'
        body=re.sub(r'^[^：:]+[：:]', '', copy)
        if (re.search(r'(?:我|我们)?(?:没买|没有买|不买)[，,。；;]', body)
                and re.search(r'(?:它|这|那).{0,8}(?:不符合|符合).{0,6}标准', body)
                and not subject_catalog([body])):
            return '没买什么没有说清；不能用它和标准代替具体对象，须从已确认嘉宾上下文补足并引用证据'
        if re.search(r'这原因那原因|(?:这|那)(?:个)?原因',body) and not subject_catalog([body]):
            return '原因没有具体对象；原话虽真实，也不能把离开上下文的泛指句当成标题'
        if re.search(r'(?:这个|那个|这一个)(?:位置|价位)',body) and not re.search(
                r'A股|股市|市场|上证|沪指|指数|牛市|熊市|估值|股价|股息|医药|消费|白酒|光伏|中石油|茅台|片仔癀',body):
            return '标题或封面的这个位置没有具体对象；须说明原文所指市场或产品，不能让观众猜位置'
        if re.search(r'(?:新|旧|这个|那个)东西',body) and not re.search(
                r'人工智能|AI|新能源(?:汽车)?|医药|白酒|半导体|制造业|服务业|技术|产品|企业|公司',body):
            return '标题或封面只写新东西、旧东西，没有具体对象；不能用泛指词充当标题主题'
        if (re.match(r'要有时间|不排除(?:十|十二|12)个月', body)
                and not re.search(r'市场|指数|牛市|突破|回本|收益|盈利|投资', body)):
            return '时间原话缺少发生什么的对象；摘录真实短句也不能让观众猜十二个月指什么'
    return None


def unsupported_hedge_error(title, cover, evidence):
    """An invented hedge also changes the speaker's claim, even if cautious.

    The real source28 review twice approved uncertainty absent from its
    selected guest evidence. This narrow check catches that family, not every
    paraphrase or semantic error; ambiguous cases still need review.
    """
    # Library220's reviewer treated “就是这么个规律” as support for
    # “但得看它是不是规律”. A nearby 可能 about luck is not uncertainty
    # about this separate claim. Keep this object-specific, not a blanket ban
    # on question titles or on the word 可能 elsewhere in the answer.
    source = compact(''.join(evidence))
    claim=compact(title+'。'+cover)
    # Real replay 35564387599: the critic checked only the first clause and
    # approved an invented efficacy assessment in the second. A discussion of
    # disease-related products does not itself support a claim about efficacy.
    if (re.search(r'疗效|(?:药物|药品|产品).{0,4}(?:效果|是否有效)', claim)
            and not re.search(r'疗效|效果|有效|无效|起作用|管用', source)):
        return '原文未评价药物或产品效果，标题不能新增疗效好坏、待验证或不确定的判断'
    if '空间估值' in claim and not re.search(r'估值|市盈率|PE|pe', source):
        return '原文讨论市场空间，不能改成估值倍数'
    questioning_rule = re.search(r'(?:得|要|需)看.{0,5}(?:是不是|是否).{0,4}规律', title+'。'+cover)
    if (questioning_rule and re.search(r'就是.{0,6}规律', source)
            and not re.search(r'(?:是不是|是否|算不算|不一定|未必).{0,6}规律', source)):
        return '标题把原文明确说的规律改成待确认的规律；不能新增嘉宾没有提出的怀疑'
    invented = re.search(r'(?:未来|后市|趋势|走势).{0,8}(?:不确定|需(?:要)?观察|(?:仍|还)?要看.{0,4}(?:变化|情况|走势))|仍(?:需|要)观察',
                         title + '。' + cover)
    stated = re.search(r'可能|也许|未必|不确定|不一定|不好说|难说|说不准|判断不了|无法判断|不能判断|不能确定|不敢判断|不知道|需.{0,3}观察|再看看|要看.{0,4}(?:变化|情况|走势)',
                       ''.join(evidence))
    if invented and not stated:
        return '标题新增了嘉宾证据中没有的不确定判断；不能用审慎套话改写原话的明确观点'
    return None


def product_contrast_error(title, cover, transcript):
    source=compact(transcript)
    # The actual short source95 says 科技成分 (technological content),
    # not drug ingredients. The model invented an opposing selection rule
    # from the shared word 成分 despite a positive independent verdict.
    if ('科技成分' in source and '成分' not in source.replace('科技成分','')):
        for copy in (title, cover):
            if re.search(r'(?:不(?:能|要|应|该)|别).{0,4}看(?:药物|药品|中药)?成分', compact(copy)):
                return '原文科技成分不是药物成分，不能据此编造不看成分的选药或投资规则'
    if (re.search(r'看好的不是治疗.{0,18}药物',source) and '并发症' in source):
        for copy in (title,cover):
            # Actual 35616565071: the critic approved “看好的不是药物而是
            # 并发症”. A drug mentioned only on the negated side cannot
            # supply the missing product object on the affirmative side.
            positive=re.split(r'而是|不是.+?[，,](?:是)?',copy)[-1]
            if ('并发症' in positive
                    and not re.search(r'产品|药物|药品|器械|用品',positive)):
                return '原文看好的是并发症相关产品，标题和封面须保留产品对象，不能变成看好疾病或诊疗建议'
            if re.search(r'药物|药品|三(?:种|大)病',copy) and '并发症' not in copy:
                return '原文明确转向并发症相关产品，不能把被排除的药物写成看好对象或只留下否定的半句'
            for clause in re.split(r'[，,。；;！？!?]',copy):
                if (re.search(r'(?:药物|药品)(?:的)?(?:市场)?空间',clause)
                        and '并发症' not in clause and not re.search(r'不是|并非|不看好',clause)):
                    return '不能在前半句把被排除的药物写成空间很大的对象；后半句补上并发症不能修正前半句的关系'
    return None


def incremental_cost_error(title, cover, evidence):
    """Do not turn low incremental business investment into no-cost profit."""
    source=compact(''.join(evidence))
    incremental=re.search(r'不(?:需要|用|必).{0,3}再.{0,8}(?:花钱|投资|投入)|不(?:需要|用|必).{0,3}追加',source)
    absolute=re.search(r'不花钱|(?:不靠|不用|无需|不需要)(?:我|去)?花钱|不(?:用|需|需要)投入|零(?:成本|投入)',title+'。'+cover)
    if incremental and absolute:
        return '原文说不必追加投入，标题不能丢掉“再、追加”的范围变成无需成本或投入'
    return None


def personal_action_error(title, cover, evidence):
    """A contrast in what the guest favors is not a stated refusal to invest."""
    claim=title+'。'+cover
    refusal=re.search(r'(?:我(?:们)?(?:就|也|从来|绝对)?|^|[，。：])不(?:投(?:资)?|买(?:入)?)',claim)
    source=compact(''.join(evidence))
    stated=re.search(r'不(?:会|想|去|再|愿|能)?(?:投(?:资)?|买(?:入)?|碰)|没(?:有)?(?:投|买|参与)',source)
    if refusal and not stated:
        return '原文未明确说不投或不买，不能把偏好或讨论对象的对比改成投资行动'
    return None


def loss_claim_error(title, cover, transcript):
    """A directional choice is not an explicit no-loss outcome.

    Observed source68: the 9B critic approved 不亏 on a cover from 不会错.
    Exact source support only bypasses this narrow guard; normal attribution,
    time/condition and independent review still apply afterwards.
    """
    for term in ('不亏', '不会亏', '不会赔', '不赔钱', '保本'):
        if term in compact(title + '。' + cover) and term not in compact(transcript):
            return '不能把选方向不会错改成不亏或保本；标题与封面的损益判断须有原话支持'
    return None


def participation_phase_error(title,cover,transcript):
    # Actual 9B full replay changed 没参与 to 退出, implying a prior position.
    source=compact(transcript)
    if re.search(r'没(?:有)?(?:参与|投(?:资)?|买(?:入)?)',source):
        for action in ('退出','撤资','清仓','卖出','减仓'):
            if action in title+'。'+cover and action not in source:
                return '原文未参与不等于先参与再退出；不得新增退出、卖出或减仓的行动经历'
    return None


def research_scope(text):
    """Observed-company qualifiers must not become industry-wide results."""
    return re.search(r'(?:我|我们)(?:所)?(?:研究|调研|跟踪|考察)(?:过|的)?(?:这些|这几家|的)?公司',compact(text))


def unresearched_reports(transcript):
    """Identify the explicit 'not researched, someone told me' construction.

    This is a bounded safeguard for observed source17, not a general claim
    entailment model. Preserve sentence scope rather than treating every
    statement in a long interview as hearsay.
    """
    reports=[]
    for sentence in re.split(r'[。！？!?；;]',transcript):
        for match in re.finditer(r'(?:听别人说|听说|听闻|有人(?:给|跟|对)我(?:们)?说)(.{4,160})',sentence):
            before=sentence[:match.start()]
            if re.search(r'(?:没|没有)(?:没有)?(?:特意|专门|亲自)?(?:去)?(?:研究|调研|核实|调查|验证)',before):
                reports.append(match[1])
    return reports


def reported_claim_error(title,cover,transcript):
    reports=unresearched_reports(transcript)
    if not reports:return None
    import jieba
    import jieba.posseg
    # Search segmentation exposes a verbal component inside a noun compound
    # such as 环境污染; ordinary POS segmentation emits only the whole noun.
    predicates={word for report in reports for token in jieba.cut_for_search(report)
                for word,tag in jieba.posseg.cut(token)
                if tag.startswith('v') and len(compact(word))>=2
                and word not in {'研究','调研','认为','知道','告诉','说过','参与'}}
    for text in (title,cover):
        if (any(word in text for word in predicates)
                and not re.search(r'听说|听闻|听别人说|有人.{0,6}说|转述|据说',text)):
            return '原话未研究且仅转述他人说法；涉及该判断时标题与封面都须保留听说，未研究不能替代转述限定'
    return None


def population_scope_error(title,cover,transcript):
    """Do not turn an age-group increase into total-population growth."""
    from title_quantity_context import error as quantity_context_error
    issue=quantity_context_error(title,cover,transcript)
    if issue:return issue
    source=compact(transcript)
    if not re.search(r'老龄|老人|老年|年龄越来越大|[五六七八九十0-9]{1,3}岁以上',source):
        return None
    # An explicit total-population claim in the source needs normal review.
    if re.search(r'(?:总人口|人口总量|人口数量|人口)(?:在|持续|不断)?(?:增长|增加|扩大)',source):
        return None
    for copy in (title,cover):
        if re.search(r'(?<!老年)(?<!老龄)人口(?:的)?(?:增长|增加|扩大)',copy):
            return '原文讨论老龄人口或年龄增长，不能改写成总人口增长；标题与封面分别保留对象范围'
    return None


def research_scope_error(title, cover, transcript):
    source=compact(transcript)
    # Do not transfer a claim about a new indication to the original one.
    contrast = re.search(r'(?:本来|原来|最初)(?:是|比较|用来|用于)*治(?:疗)?([\u4e00-\u9fff]{1,7}?病)(?:的)?'
                         r'.{0,20}?(?:又发现|后来|还可以).{0,12}?(?:别的病|其他病|其它病|另一种病)'
                         r'.{0,16}?(?:有效|效果)',source)
    if contrast:
        for copy in (title,cover):
            text=compact(copy)
            if re.search(re.escape(contrast[1])+r'(?:的|有|很|非常|特别|疗效|治疗){0,3}(?:效果|有效|疗效|特效)',text):
                return '原话评价的是另一种用途，不得把疗效归到原来的适应症'
            if re.search(r'老药新用.{0,5}(?:不用|无需|不需要|不必|免去)研发',text):
                return '保留原话里的个例范围，不能把老药新用概括为无需研发'
            if ('老药新用' in source and re.search(r'有些|有的|比如|举例',source)
                    and re.search(r'老药|旧药|新用途|新用法',text)):
                if re.search(r'疗效|效果|有效|治愈|无需研发|不用研发|不需要研发',text):
                    return '个案用途不能作为疗效或研发承诺，须回到发现新用途的原话'
                if not re.search(r'有些|有的|部分|有时|可能|举例|个别|一种|这款|这类',text):
                    return '仅举例说明部分老药可能有新用途，标题与封面都须保留个例限定'
    # Oct10 real 9B control: “我跑的/我去的都还不错” was reviewed
    # as “上市企业整体不错，经营压力不大，大家信心很足”.
    # Keep this observed company-visit qualifier in each independent surface.
    if (re.search(r'(?:我|我们)(?:去|跑|走访|考察)(?:过)?的(?:都|公司|企业)',source)
            and re.search(r'公司|企业',source)):
        for copy in (title,cover):
            if (re.search(r'经营压力|信心',copy)
                    and not re.search(r'走访|调研|考察|跑过|去过|到访|我(?:去|跑)的',copy)):
                return '经营压力或信心判断须保留走访公司范围；不能把我去的公司推广为全部上市企业'
    if re.search(r'普通消费.{0,30}(?:没有|没|不如|不及)预期(?:的)?好',source):
        for copy in (title,cover):
            if re.search(r'普通消费.{0,20}(?:符合|达到|超出|超过|超)预期',compact(copy)):
                return '普通消费没有预期好不能反转为符合或超出预期'
    # Actual source95 said 我们研究的公司. Both 8B and 14B reviewers
    # approved a sector-wide rewrite, omitting that short standalone cue.
    if not research_scope(transcript):
        return None
    for copy in (title, cover):
        if (re.search(r'业绩|营收|利润|股价',copy)
                and not re.search(r'(?:研究|调研|跟踪|考察)(?:过)?的?[\u4e00-\u9fff]{0,6}(?:公司|企业|药企)',copy)):
            return '业绩或股价判断须保留研究公司范围；不能把有限样本改成整个行业，标题与封面分别保留范围'
    return None


def named_domain_scope_error(title, cover, transcript):
    """Do not turn a deictic personal circle into a named investment domain.

    A nearby topic (including a host's question) is not an assertion that it
    belongs to the speaker's circle. Require a positive scope assertion when
    expanding an explicitly deictic/familiar scope into a concrete domain.
    """
    action = r'(?:留意|关注|研究|专注|看|做)'
    domain = r'(?:圈圈|圈子|圈|领域|行业|板块|赛道)'
    generic = r'(?:(?:我|我们|自己)(?:的)?(?:这个|那个)?|这个|那个|熟悉的|了解的|能力范围内的)'
    if not re.search(r'只' + action + generic + r'.{0,8}?' + domain, transcript):
        return None
    pattern = re.compile(
        r'(?:只(?:留意|关注|研究|看|做)|专注(?:于)?)'
        r'(?:(?:我|我们|自己)?(?:所)?(?:熟悉|了解)的)?'
        r'(?P<name>[\u4e00-\u9fff]{2,8}?)(?:圈子|圈|领域|行业|板块|赛道)')
    clauses = re.findall(r'[^，。！？!?；;\n]+[，。！？!?；;\n]?', transcript)
    for copy in (title, cover):
        for match in pattern.finditer(copy):
            name = match['name']
            if re.fullmatch(r'(?:(?:我|我们|自己)(?:的)?|这个|那个|熟悉的|了解的|能力范围内的)+', name):
                continue
            # A positive first-person scope, or an explicit definition of that
            # circle, supports a named rewrite. Negated/question clauses do not.
            supported = False
            for clause in clauses:
                if re.search(r'不|没|别|未|吗|呢|是否|什么|您|你|如果|假如|假设|[？?“”「」]', clause):
                    continue
                target = re.escape(name) + r'(?:股|圈圈|圈子|圈|领域|行业|板块|赛道)'
                assertion = (r'(?:我|我们)(?:的)?(?:只|主要|一直)?' + action +
                             r'(?:的是|于)?' + target)
                definition = (r'(?:我|我们|自己)(?:的|这个)?' + domain +
                              r'(?:就)?是' + target)
                if re.search(assertion, clause) or re.search(definition, clause):
                    supported = True
                    break
            if not supported:
                return '个人熟悉的圈子不能借相邻话题改写为具体行业；标题与封面须有本人明确的领域归属原文'
    return None


def unsupported_trade_directive_error(title,cover,transcript):
    """A descriptive comparison or personal choice is not a trading command."""
    actions=(r'买卖|买入|卖出|投资|加仓|减仓|清仓|抄底|追涨|接盘|做多|做空|持有|'
             r'投(?![机票诉稿保靠影])|买|卖|碰')
    negative=r'(?:千万)?别|(?:千万)?不要|切勿|不建议|不应该|不应|不该|不能|不宜|禁止|避免'
    positive=r'必须(?:要)?|务必(?:要)?|一定要|赶紧|马上|快|建议|应该|应当'
    pattern=re.compile(r'(?P<prefix>'+negative+'|'+positive+r')'
        r'(?:(?:轻易|再|去|继续|随便|盲目)){0,3}(?P<action>'+actions+r')')
    aliases={'投资':'投','买入':'买','卖出':'卖'}
    def commands(text):
        result={}
        for match in pattern.finditer(str(text or '')):
            # Preserve the speaker's own stated choice/obligation as such.
            # It cannot supply evidence for an instruction to the viewer.
            before=str(text)[:match.start()]
            if (re.search(r'(?:我|我们)(?:自己)?$',before)
                    and match['prefix'] not in ('建议','不建议')):continue
            prefix=match['prefix'];negative_action=bool(re.fullmatch(negative,prefix))
            strength=(1 if prefix in ('建议','应该','应当','不建议','不宜') else
                      3 if prefix.startswith('千万') or prefix in ('赶紧','马上','快') else 2)
            key=(negative_action,aliases.get(match['action'],match['action']))
            result[key]=max(result.get(key,0),strength)
        return result
    supported=commands(transcript)
    for text in (title,cover):
        if any(strength>supported.get(key,0) for key,strength in commands(text).items()):
            return '不能把风险比较或本人选择推导成原话未作出的买卖指令；保留原条件和语气'
    return None


def _candidate_error(item, transcript, speaker, existing_titles, check_layout=True):
    from speaker_attribution import other_guest_indices
    if other_guest_indices([transcript],speaker):
        return '片段包含指名其他嘉宾的轮次，不能把多位嘉宾的原声统一归给主讲人'
    title, cover = item.get('title'), item.get('cover_title')
    if not isinstance(title, str) or not title.startswith(speaker + '：'):
        return '标题缺少主讲人前缀'
    if summary_heading(title):
        return '标题必须呈现一个具体观点，不能是主题目录或残句'
    if not copy_length_ok(title.split('：',1)[-1],52):
        return '标题正文须4~52个有效字；短于8字须有明确对象和完整动作，不能写成标签或凑字数'
    if not isinstance(cover, str) or not copy_length_ok(cover,18):
        return f'封面有效字数为{len(compact(cover))}，须4~18字；短于8字须有明确对象和完整动作，不能只写名词标签'
    if summary_heading(cover.removeprefix(speaker)):
        return '封面仍是主题目录；要写出这个片段的具体判断或完整问题'
    if copy_fragment(title) or copy_fragment(cover):
        return '标题或封面截成残句；补全宾语和判断，不能停在真正的、成为龙头的等半句话'
    attribute_issue = subject_attribute_error(title, cover, transcript)
    if attribute_issue:
        return attribute_issue
    qualifier_issue = cover_qualifier_error(title, cover)
    if qualifier_issue:
        return qualifier_issue
    source_condition_issue = source_payback_condition_error(title, cover, transcript)
    if source_condition_issue:
        return source_condition_issue
    directive_issue=unsupported_trade_directive_error(title,cover,transcript)
    if directive_issue:return directive_issue
    domain_issue=named_domain_scope_error(title,cover,transcript)
    if domain_issue:return domain_issue
    range_issue = quantity_range_error(title, cover, transcript)
    if range_issue:
        return range_issue
    forecast_issue = forecast_copy_error(title,cover,transcript)
    if forecast_issue:
        return forecast_issue
    subject_issue = unresolved_subject_error(title,cover)
    if subject_issue:
        return subject_issue
    contrast_issue = product_contrast_error(title,cover,transcript)
    if contrast_issue:
        return contrast_issue
    scope_issue = research_scope_error(title,cover,transcript)
    if scope_issue:
        return scope_issue
    hearsay_issue=reported_claim_error(title,cover,transcript)
    if hearsay_issue:return hearsay_issue
    population_issue=population_scope_error(title,cover,transcript)
    if population_issue:return population_issue
    loss_issue=loss_claim_error(title,cover,transcript)
    if loss_issue:return loss_issue
    phase_issue=participation_phase_error(title,cover,transcript)
    if phase_issue:return phase_issue
    if check_layout:
        incomplete = truncated_cover_term(title, cover)
        if incomplete:
            return f'封面把标题中的“{incomplete}”截成了别的含义，请保留完整对象或换成完整短句'
        from headline_policy import cover_fits
        if not cover_fits(cover):
            return '封面短标题不能截断词语'
    if re.search(r'必涨|稳赚|翻倍秘籍|震惊|暴富|内幕曝光|不看后悔|http|@', title + cover):
        return '标题含收益诱导或空洞夸张'
    if any(difflib.SequenceMatcher(None, compact(title), compact(old)).ratio() >= .84 for old in existing_titles):
        return '标题与已有稿件重复'
    evidence = item.get('evidence')
    if not isinstance(evidence, list) or not 1 <= len(evidence) <= 4:
        return '必须提供支撑观点的完整原文句子'
    source = compact(transcript)
    if any(not evidence_usable(q) or compact(q) not in source for q in evidence):
        return '观点证据不是这段真实原文'
    hedge_issue = unsupported_hedge_error(title, cover, evidence)
    if hedge_issue:
        return hedge_issue
    cost_issue = incremental_cost_error(title, cover, [transcript])
    if cost_issue:
        return cost_issue
    action_issue = personal_action_error(title, cover, evidence)
    if action_issue:
        return action_issue
    # An observed 4B-model false positive inferred "更安全" from position sizing.
    # Such financial claims need explicit evidence even if a reviewer says true.
    risk_claims=('更安全','更稳妥','更稳健','风险更低','风险小','降低风险','避险',
                 '收益更高','回报更高','更赚钱','最赚钱','稳赚','保证收益',
                 '盈利的保障','盈利保障','赚钱的保障','赚钱保障','收益的保障','收益保障',
                 '确保盈利','确保赚钱','保证盈利','保证赚钱',
                 '不用怕','不用担心','不必担心','无需担心','放心买','没风险','让我安心','让人安心',
                 '粘性强','粘性更强','黏性强','黏性更强','超预期','不值',
                 '最容易','更容易')
    stated=compact(''.join(evidence))
    detached=detached_claim_error(title,cover,transcript,evidence)
    if detached:return detached
    relation_issue=relation_error(title,cover,transcript)
    if relation_issue:return relation_issue
    if any(term in compact(title+cover) and term not in stated for term in risk_claims):
        return '标题新增了所选嘉宾原文没有的比较或经营判断'
    subject = item.get('subject')
    if not isinstance(subject, str) or not 2 <= len(compact(subject)) <= 12 or subject in ABSTRACT_ANCHORS:
        return '缺少具体讨论对象'
    context=item.get('subject_context')
    if context is not None:
        context_issue=company_subject_context_error(context,transcript,subject,evidence)
        if context_issue:return context_issue
    if compact(subject) not in compact(title) or (context is None and not any(compact(subject) in compact(q) for q in evidence)):
        return '标题对象与原文证据不对应'
    if any(compact(subject)*2 in compact(copy) for copy in (title,cover)):
        return '标题或封面重复写了同一对象，不能把转写口吃当标题'
    # The semantic review also checks written numbers, attribution and negation.
    for number in re.findall(r'\d+(?:\.\d+)?[%％]?', title + cover):
        if number not in re.findall(r'\d+(?:\.\d+)?[%％]?', transcript):
            return '标题或封面添加了原文没有的数字'
    return None


def _binding(title, cover, subject, evidence, subject_context=None):
    data=[title,cover,subject,evidence]
    if subject_context is not None:data.append(subject_context)
    return hashlib.sha256(json.dumps(data,ensure_ascii=False).encode()).hexdigest()


# Conservative, observable title cues. Never reconstruct copy from these matches.
_DECISION = re.compile(
    r'不敢买|不愿买|只敢买|不再买|不买|不投(?!机)|不卖|不碰|不持有|不参与|不增仓|'
    r'只买|只投(?!机)|只持有|只选|宁可不买|买入|卖出|持有|减仓|加仓|空仓|'
    r'我(?:们)?(?:就|会|仍|还|才|再|也)?(?:买|卖|投(?!机)|选|拿着)|'
    r'(?<!不)(?:要|才|再|仍然|改|转而|就)(?:买|卖|投(?!机))|不用杠杆|不加杠杆')
_CIRCUMSTANCE = re.compile(
    r'牛市|熊市|大跌|暴跌|大灾|下跌|回调|低迷|震荡|高位|低位|套牢|被套|越跌|涨了|跌了|'
    r'太贵|太便宜|再便宜|打折|高估|低估|估值[高低]|亏损|亏钱|老龄化|'
    r'看不懂|看不清|不确定|说不清|收不回|经营不好|没有竞争力|供不应求|供过于求|供大于求|'
    r'负债太高|赚不到钱|离不开|需求稳定|现金流稳定|因为|除非|确定性高|收回本钱|[一二三四五六七八九十\d]{2,}岁')
_INVESTMENT = re.compile(
    r'股|债|龙头|垄断|资产|企业|公司|行业|市场|仓位|估值|现金流|分红|'
    r'杠杆|基金|证券|银行|医药|药企|制药|医疗|牙科|白酒|茅台|消费|生意|投资|回款|利润|房产|均价')


def _decision_terms(text):
    # Only for comparison after review. Preserve actor, negation, time,
    # conditions and modality. Never turn 没买 into 不买 or 只买 into 只敢买.
    text = re.sub(r'(?<=[就才会还也我])把它(?=买|卖)', '', text)
    text = re.sub(r'不去(?=买|卖)', '不', text)
    terms = set()
    for m in _DECISION.finditer(text):
        prefix = text[max(0, m.start()-3):m.start()]
        if re.search(r'(?:不|没|没有|不能|不要|别|不想|不再|不是|并非|从未|没去|拒绝|是否|要不要)$', prefix):
            continue
        terms.add(m[0])
    return terms


def decision_context(title, evidence=None):
    """Tag explicit choices in context. Draft credit requires the cited words too.

    A label for observation is never an attribution or a quality verdict.
    Publication data has no quotes, so only the draft path passes evidence.
    """
    body = str(title or '').split('：', 1)[-1]
    if re.search(r'[?？]|是否|要不要|能不能|该不该|买不买|卖不卖|能否|为什么|为何|建议你|劝你|不要买|不要卖|你应该|必须买|必须卖', body):
        return False
    subject = _INVESTMENT.search(body)
    choices = _decision_terms(body)
    conditions = list(_CIRCUMSTANCE.finditer(body))
    if not (subject and choices and conditions):
        return False
    if evidence is None:
        return True
    # Never create a match by concatenating pieces across quote boundaries.
    quotes = [q for q in evidence if isinstance(q, str)]
    actions = {term for q in quotes for term in _decision_terms(q)}
    return choices <= actions and all(any(m[0] in quote for quote in quotes)
                                      for m in [subject, *conditions])


def editorial_features(item):
    """Tie-break fact-checked copy, not a prediction of clicks or factuality."""
    title = item['title'].split('：', 1)[-1]
    evidence = ''.join(item.get('evidence') or [])
    subject = item.get('subject') or ''
    # Only reward an observable contrast/first-person choice also in evidence.
    contrast = r'但是|但|却|不是|不买|不卖|不能|不要|而是'
    first_person = r'我(?:们)?(?:买|不买|不卖|持有|看|投)'
    actions = ('买入','不买','不卖','持有','分红','派息','试吃','吃一吃','尝一尝','亲身体验',
               '现金流','毛利','净值','供不应求','供小于求','经营不好')
    sourced_details = [word for word in actions if word in title and word in evidence]
    return dict(
        subject_early=bool(subject and 0 <= title.find(subject) < 12),
        sourced_contrast=bool(re.search(contrast, title) and re.search(contrast, evidence)),
        sourced_voice=bool(re.search(first_person, title) and re.search(first_person, evidence)),
        concise=copy_length_ok(title,24),
        sourced_detail=bool(sourced_details),
        decision_in_context=decision_context(title, item.get('evidence') or []),
        sourced_detail_terms=sourced_details,
        generic=bool(re.search(r'坚持投资理念|抓住机遇|核心策略|深度解读|投资逻辑解析', title)
                     or (re.search(r'很重要|基本的?判断方式|宏观现象|核心逻辑|配置策略',title)
                         and not any(word!='亲身体验' for word in sourced_details))),
    )


def _draft_date_conflict(copy, source):
    """Retry only unambiguous changes of a dated action or population forecast."""
    from title_quantity_context import NUMBER, number
    line = re.sub(r'\s+', '', copy)
    dates = list(re.finditer(rf'({NUMBER})年', line))
    if len(dates) != 1 or re.search(r'[?？]', line):
        return None
    date = dates[0]
    claimed = number(date[1])
    if not claimed:
        return None
    before, after = line[:date.start()], line[date.end():]
    years = list(re.finditer(rf'({NUMBER})年', source))
    if re.search(rf'{NUMBER}(?:个月|月|日|天|周|季度)|去年|明年|今年|前年|后年', source + ' ' + line):
        return None
    # A cutoff for the last trade does not date the trade itself. Allow
    # repeated cutoffs, including a spoken two-digit form of the same year.
    trade = re.search(r'最后(?:一次)?(买入?|卖出?)(?:的?时间)?(?:是)?(?:在)?$', before)
    if trade and 1000 <= claimed <= 9999 and re.match(r'(?:底|末)?(?:[，,。；;！!]|$)', after):
        verb = trade[1][0]
        if not re.search(rf'最后(?:一次)?{verb}', source) or re.search('卖' if verb == '买' else '买', source):
            return None
        cutoff = False
        for y in years:
            tail = source[y.end():]
            if not re.match(r'(?:底|末)?(?:以|之)?前', tail):
                # Ignore a garbled short repeated year only immediately before
                # its fully spoken expansion.
                if len(y[1]) == 3 and number(y[1][-2:]) == claimed % 100 and re.match(rf'[。，,、]?{NUMBER}年', tail):
                    continue
                return None
            if number(y[1]) != claimed and not (len(y[1]) == 2 and number(y[1]) == claimed % 100):
                return None
            if number(y[1]) == claimed and re.match(rf'(?:底|末)(?:以|之)?前[，,]?(?:就)?{verb}(?:入|出)?的', tail):
                cutoff = True
        if cutoff:
            return '原文只说最后一次交易在年底以前，不能确定为当年或年底。请保留“以前”或删去具体年份'
    # Require a single explicit elapsed horizon and the same unit and quantity
    # close to the population forecast. An abbreviated year alone is ambiguous.
    if len(years) != 1 or not re.search(r'人口|老人|老年人', source):
        return None
    y = years[0]
    horizon = number(y[1])
    if not horizon or horizon >= 100 or claimed == horizon:
        return None
    if not (re.fullmatch(r'[一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九]', y[1])
            or re.search(r'(?:未来|再过|经过)$', source[:y.start()])):
        return None
    tail = source[y.end():]
    if not re.match(r'(?:以|之)?后', tail) or not (before.endswith('未来') or re.match(r'(?:以|之)?后', after)):
        return None

    def amounts(text, subject):
        clause = re.split(r'[。；;！？!?]', text[:36])[0]
        clause = re.sub(rf'(?<=倍)[，,、](?={NUMBER}(?:亿|万))', '', clause)
        metric = re.search(subject + rf'(?:数量)?[将能达到增有为是现在的]*((?:{NUMBER}(?:亿|万|倍)){{1,2}})', clause)
        if not metric:
            return set()
        return {(number(m[1]), m[2]) for m in re.finditer(rf'({NUMBER})(亿|万|倍)', metric[1]) if number(m[1])}

    prediction = amounts(tail, r'(?:人口|老人|老年人|这个数量|该数量)')
    if prediction & amounts(after, r'(?:人口|老人|老年人)'):
        return '人口预测的相对年限与原文不符，请保留原来的年数，不要改成公历年份或其他时长'


_REALIZED_LOSS = re.compile(r'亏损了|亏钱了|赔钱了|亏了|赔了')


def _possible_loss(text, start):
    lead = text[max(0, start-22):start]
    return bool(re.search(r'(?:万一|假如|假设|如果|要是|哪怕|即使|就算|假使|会不会|有没有|'
                          r'没(?:有)?(?:想过|考虑过|料到)|担心|可能|好像|怕|并未|不会|没(?:有)?)'
                          r'[^。！？?；，,]{0,12}$', lead))


def risk_without_outcome(transcript):
    """Only when loss is discussed as a risk, with no independent realized outcome."""
    text = re.sub(r'\s+', '', transcript)
    if not re.search(r'(?:没(?:有)?(?:去)?(?:想|考虑|担心)[^。！？?；]{0,17}(?:亏|赔)'
                     r'|(?:亏|赔)[^。！？?；]{0,17}没(?:有)?(?:去)?(?:想|考虑|担心))', text):
        return False
    losses = list(_REALIZED_LOSS.finditer(text))
    return all(_possible_loss(text, m.start()) for m in losses)


_SECTOR_TARGET = re.compile(r'(?:攻击|进攻|围攻|狙击|收割|打击)')
_SECTOR_CONTEXT = re.compile(r'赛道|市场|消费|投资|行业|板块|需求|领域|产品|服务|产业|业务')


def has_sector_metaphor(transcript):
    return any(re.search(r'赛道|消费市场|消费人群|消费需求|消费领域|消费行业',
                         transcript[m.end():m.end()+28]) for m in _SECTOR_TARGET.finditer(transcript))


def draft_sector_issue(item, transcript):
    """Investment shorthand must not turn a consumer segment into a human target."""
    if not has_sector_metaphor(transcript):
        return None
    for key in ('title', 'cover_title'):
        for clause in re.split(r'[，。！？；、,;!?：:…]', str(item.get(key) or '')):
            target = _SECTOR_TARGET.search(clause)
            if not target or re.search(r'(?:不要|不应|不能|禁止|不该|别|不|勿)$',clause[:target.start()]):
                continue
            tail = clause[target.end():].strip()
            if (re.search(r'(?:人|人群|群体|群众|儿童|妇女|孩子|学生|婴幼儿|患者|用户|消费者|客户|家庭|居民)(?:们)?$',tail)
                    and not _SECTOR_CONTEXT.search(tail)):
                return '原话讨论消费市场，不能写成攻击人群，请保留具体赛道或改写为关注相关消费需求'
    return None


def draft_loss_issue(item, transcript):
    if not risk_without_outcome(transcript):
        return None
    for key in ('title', 'cover_title'):
        text = str(item.get(key) or '')
        for m in _REALIZED_LOSS.finditer(text):
            if not _possible_loss(text, m.start()) and not re.match(r'(?:吗|没有|没|怎么办|会怎样|的话|[？?])', text[m.end():]):
                return '原话讨论的是没有考虑亏损的可能，不能改写为已亏损，请写当时的想法或保留条件'
    return None


def draft_attribution_issue(item, transcript):
    """Check new copy only. The interviewer's tag question is not a direct assertion."""
    title, cover = item.get('title'), item.get('cover_title')
    question = re.compile(r'(?:您|你)(?:是认为|认为|觉得|的意思是|是说)'
                          r'[^。！？?]{1,56}?(?P<claim>(?:而不是|不是|而非)[^，,。！？?]{2,18}?)'
                          r'[，,]?(?:是吧|对吧|对吗|是不是)[？?]')
    text = re.sub(r'\s+', '', transcript)
    outside = compact(question.sub('。', text))
    for match in question.finditer(text):
        claim = compact(match['claim'])
        if claim.startswith('而不是'):
            claim = claim[1:]
        if claim in outside:
            continue
        for copy in (title, cover):
            if isinstance(copy, str) and not re.search(r'[？?]', copy) and claim in compact(copy):
                return '否定判断仅出现在采访者的反问中，请改用嘉宾明确说出的理由'
    # “就该买” has the force of “应该买”. Preserve the existing policy for archived copy.
    if any('就该' in str(s) for s in (title, cover)):
        return unsupported_trade_directive_error(
            *(str(s or '').replace('就该', '应该') for s in (title, cover, transcript)))
    return None


def draft_time_issue(item, transcript):
    """New drafts only. Keep historical comparisons out of forward guidance."""
    text = re.sub(r'\s+', '', transcript)
    for copy in (item.get('title'), item.get('cover_title')):
        if not isinstance(copy, str):
            continue
        conflict = _draft_date_conflict(copy, text)
        if conflict:
            return conflict
        if re.search(r'[一二三四五六七八九十百千万亿]%',copy):
            return '数字和百分号混排，请用原文的百分之几或阿拉伯数字加百分号'
        if (re.search(r'(?:现在|当前|当下)(?:还是|是|处于|进入|已经是|就是)?(?:牛市|熊市|低位|高位)',copy)
                and re.search(r'(?:20[0-9]{2}|二[〇零一二三四五六七八九]{3})年(?:开年|年初|初|上半年|下半年)',text[:90])
                and not re.search(r'(?:20[0-9]{2}|二[〇零一二三四五六七八九]{3})年',copy)):
            return '提问明确提到年份，不用无日期的现在代替当时语境，请保留原问题的时间背景'
        for metric in ('股息率','分红率','市盈率','净利率','毛利率'):
            if (re.search(metric+r'.{0,6}将(?:从|升至|涨到|增加到|降至|达到)',copy)
                    and re.search(r'(?:过去|以前|年前).{0,24}'+metric+r'.{0,22}(?:百分之|%)',text)
                    and re.search(r'(?:现在|目前).{0,16}'+metric+r'.{0,15}(?:百分之|%)',text)
                    and not re.search(metric+r'.{0,6}将(?:从|升至|涨到|增加到|降至|达到)',text)):
                return '原话比较过去与访谈当时的比率，请按原文回顾，不能写成未来预测'
    return None


def reader_copy_key(title, cover):
    """Prefer readable, concrete pairs; never splice or invent a quote."""
    copy = title.split('：',1)[-1]
    subject = r'核心资产|港股|转债|估值|股息|医药|中药|中成药|牙科|眼科|白酒|杠杆|现金流|分红|茅台|券商|满仓|垄断|老龄化|药企|护城河'
    malformed = re.search(r'[一二三四五六七八九十百千万亿]%|[，、][，、]',copy+cover)
    hype = re.search(r'必出大问题|一定翻倍|一定赚钱|稳赚|必创新高|不会错|跑赢大盘|疗效明确|全球最便宜',copy+cover)
    return (not malformed, not hype, bool(re.search(subject,copy[:12])),
            bool(re.search(subject,cover)), 4<=len(compact(cover))<=12)


def select_reviewed_candidate(accepted, candidates):
    """Retain the review gate; resolve ubiquitous 4/5 ties by explicit features."""
    def key(row):
        f = editorial_features(candidates[row['index']])
        item = candidates[row['index']]
        clean, measured, concrete, named_cover, short_cover = reader_copy_key(
            item['title'], item.get('cover_title') or '')
        return (clean, measured, not f['generic'], row['appeal'],
                measured and f['decision_in_context'], f['sourced_detail'], f['sourced_contrast'], f['sourced_voice'],
                concrete, f['subject_early'], named_cover, short_cover, f['concise'])
    # Lexical final tie-break makes candidate order irrelevant.
    return sorted(accepted, key=lambda r: (tuple(-int(x) for x in key(r)),
                  candidates[r['index']]['title']))[0]


def _package(item, transcript, review, candidates):
    title, cover = item['title'], item['cover_title']
    review = {**review, 'copy_sha256':_binding(title, cover, item['subject'], item['evidence'],item.get('subject_context'))}
    proof = dict(version=VERSION, kind='editorial_claim', title=title, cover=cover,
                 subject=item['subject'], evidence=item['evidence'], review=review,
                 cover_qualifier_policy=2026092101,
                 quantity_range_policy=2026092101,
                 source_hedge_policy=2026092101,
                 source_sha256=hashlib.sha256(compact(transcript).encode()).hexdigest())
    if item.get('subject_context') is not None:proof['subject_context']=item['subject_context']
    return dict(title=title, cover_title=cover, title_rewrite=proof,
                title_candidates=[c['title'] for c in candidates], title_quality_verified=True,
                packaging_method='source_claim_editor', desc='本段讨论：' + title.split('：', 1)[1])


def _extractive(transcript, speaker, existing_titles, preferred=None, guest_passages=None,
                only_preferred=False, reviewer=None):
    from headline_policy import title_candidates, body, cover_copy, complete
    # Never stitch across a host turn or pick a host's more fluent question.
    from speaker_attribution import other_guest_indices
    if guest_passages is None and other_guest_indices([transcript],speaker):
        raise ValueError('包含明确指名其他嘉宾的回答，不能用全文摘句归给主讲人')
    passages = [transcript] if guest_passages is None else guest_passages
    titles = [title for passage in passages
              for title in title_candidates(passage, speaker, existing_titles)]
    if reviewer and not only_preferred:
        # The old ten-character extractor discarded complete short speech
        # such as “我是一个不吃亏的人”, leaving three longer ASR repairs.
        # Add at most three intact short alternatives, with the SAME review;
        # do not shorten the long claim or drop its contrast to fit a cover.
        from headline_policy import quote_candidates, score
        extras=sorted({quote for passage in passages
                       for quote in quote_candidates(passage,min_chars=4,max_chars=18)
                       if copy_length_ok(quote,18)},
                      key=lambda q:(bool(re.search(r'[，,；;]',q)),-score(q),q))
        added=0
        for quote in extras:
            title=f'{speaker}：{quote}'
            if title not in titles and not any(
                    difflib.SequenceMatcher(None,compact(title),compact(old)).ratio()>=.84
                    for old in existing_titles):
                titles.append(title);added+=1
                if added==3:break
    if reviewer and not only_preferred:
        from headline_policy import personal_dividend_receipt
        for passage in passages:
            for clause in re.split(r'[，。！？；]',passage):
                if personal_dividend_receipt(clause):
                    title=speaker+'：'+clause
                    if not any(difflib.SequenceMatcher(None,compact(title),compact(old)).ratio()>=.84
                               for old in existing_titles):
                        titles=[title]+[t for t in titles if t!=title]
    if preferred and preferred not in titles:
        titles.append(preferred)
    if only_preferred:
        titles = [preferred] if preferred else []
    eligible=[]
    for title in titles:
        if only_preferred and any(difflib.SequenceMatcher(None, compact(title), compact(old)).ratio() >= .84
                                  for old in existing_titles):
            continue
        quote = body(title, speaker)
        if re.fullmatch(r'(?:就|只)?投了[一二三四五六七八九十百千万亿零两多余0-9]+(?:元)?[啊呀]?',quote):
            continue
        if not complete(quote) or compact(quote) not in compact(transcript) or summary_heading(title):
            continue
        if not any(compact(quote) in compact(passage) for passage in passages):
            continue
        cover = cover_copy(title, quote, speaker)
        if cover.get('reason') == 'needs_editorial_copy':
            continue
        if (copy_fragment(cover['text']) or subject_attribute_error(title, cover['text'], transcript)
                or research_scope_error(title, cover['text'], transcript)
                or reported_claim_error(title,cover['text'],transcript)):
            continue
        if cover_qualifier_error(title, cover['text']):
            continue
        if source_payback_condition_error(title, cover['text'], transcript):
            continue
        if quantity_range_error(title, cover['text'], transcript):
            continue
        if (forecast_copy_error(title, cover['text'], transcript)
                or unresolved_subject_error(title, cover['text'])
                or population_scope_error(title, cover['text'], transcript)
                or loss_claim_error(title, cover['text'], transcript)
                or participation_phase_error(title, cover['text'], transcript)
                or incremental_cost_error(title, cover['text'], [transcript])
                or product_contrast_error(title, cover['text'], transcript)
                or unsupported_hedge_error(title, cover['text'], [quote])):
            continue
        # Whole source claims are the fallback; not a list of detected subjects.
        item = dict(title=title, cover_title=cover['text'], evidence=[quote], subject=quote)
        if not copy_length_ok(title.split('：',1)[-1],52):
            continue
        review = dict(method='source_quote', quote=quote)
        if guest_passages is not None:
            review['attribution'] = 'reader_guest_passage'
        eligible.append((item,review))
    if reviewer and eligible:
        # Prefer intact, standalone copy that is identical on the cover.
        # This is only review ordering, never automatic semantic approval.
        eligible.sort(key=lambda row:(body(row[0]['title'],speaker)!=row[0]['cover_title'],
                                     bool(re.search(r'[，,；;]',body(row[0]['title'],speaker)))))
        # A literal match proves provenance, not natural Chinese. Review up
        # to three alternatives in ONE bounded call, without rewriting them.
        # Compare the actual wording, not the attribution prefix. A small
        # model otherwise calls a cover incomplete solely for omitting 林园：.
        options=[dict(index=i,title=body(item['title'],speaker),cover_title=item['cover_title'])
                 for i,(item,_) in enumerate(eligible[:3])]
        schema=dict(type='object',additionalProperties=False,required=['reviews'],properties={
            'reviews':dict(type='array',minItems=len(options),maxItems=len(options),items=dict(
                type='object',additionalProperties=False,
                required=['index','title_readable','cover_readable','same_claim','reason'],properties={
                    'index':dict(type='integer',minimum=0,maximum=len(options)-1),
                    'title_readable':dict(type='boolean'), 'cover_readable':dict(type='boolean'),
                    'same_claim':dict(type='boolean'),'reason':dict(type='string',minLength=12,maxLength=200)}))})
        prompt=f'''独立检查原话备用标题，不改写，不猜错字，不添加新标题。主讲人是{speaker}。
下方title已经去掉页面显示的人名标签；只比较观点正文，封面不需要再写主讲人姓名。
每个title和cover_title都要分别让陌生观众独立读懂具体对象与完整判断。封面每个分句都要保留对象和指标的完整名称，不能为省字截掉词尾。空间不足时改写整个分句，保留原来的条件、语气和判断。
逐字摘录不等于可读：转写错词、口吃、口头重起、指代不明、语义拼接应判不可读。
保留有意义的口语和强调；不要仅因句子普通而退回。same_claim检查封面是否与标题同一判断且未丢条件。
标题正文和封面完全相同时，二者没有删改差异，same_claim应为true；仍须核对原文与可读性，不得臆造封面少了标题中的半句话。
每个编号必须且只能返回一次。reason说明实际文案的具体问题或完整表达，不臆造原文引号。
待检查文案：'''+json.dumps(options,ensure_ascii=False)+'\n完整原文：'+transcript
        rows=_json(reviewer(prompt,schema)).get('reviews')
        if (not isinstance(rows,list) or len(rows)!=len(options)
                or any(not isinstance(r,dict) or type(r.get('index')) is not int for r in rows)
                or sorted(r['index'] for r in rows)!=list(range(len(options)))):
            raise ValueError('备用标题可读性审核编号缺失或重复；保留原文重试')
        for row in sorted(rows,key=lambda r:r['index']):
            if (all(row.get(k) is True for k in ('title_readable','cover_readable','same_claim'))
                    and isinstance(row.get('reason'),str) and len(compact(row['reason']))>=12):
                item,review=eligible[row['index']]
                review['readability_review']={**row,'policy':'literal-copy-readability-v1',
                    'copy_sha256':_binding(item['title'],item['cover_title'],item['subject'],item['evidence'])}
                return _package(item,transcript,review,[entry[0] for entry in eligible[:3]])
        raise ValueError('备用标题没有通过独立可读性审核；保留素材换选完整观点')
    if eligible:
        item,review=eligible[0]
        return _package(item,transcript,review,[item])
    raise ValueError('未提炼出有原文支撑的完整观点标题；保留素材和转写，等待标题重试')


def bind_turns(turns, units):
    """Keep every original cue and reject overlaps, omissions, or invented roles."""
    if not isinstance(turns,list) or not turns:
        raise ValueError('先按原始字幕边界区分完整问答轮次')
    roles=[]
    for turn in turns:
        start,end=turn.get('a_start'),turn.get('b_end');role=turn.get('c_role')
        if (type(start) is not int or type(end) is not int or start!=len(roles)
                or end<start or end>=len(units) or role not in ('host','guest','unknown')):
            raise ValueError('问答轮次必须按顺序完整覆盖字幕，不能遗漏或交叠')
        roles.extend([role]*(end-start+1))
    if len(roles)!=len(units) or 'guest' not in roles:
        raise ValueError('问答轮次未覆盖全部字幕或没有明确嘉宾回答')
    return roles


def story_literal_candidates(focus, transcript, guest_passages, speaker='林园'):
    """Compile intact tails of this selected story, never another topic.

    Only a discourse/example opener may be skipped. Conditions, reported
    speech and contrasts keep the whole sentence; no word is rewritten and
    no internal qualifier/negation is removed to fit the length budget.
    """
    from headline_policy import complete,cover_copy
    from publishing_experiment import title_focus_error
    result=[]
    protected=re.compile(r'如果|假如|除非|虽然|只要|只有|但|不过|然而|可是|却|否则|而是|听说|据说|以为|别人说|有人说')
    for original in focus.get('source') or []:
        if original not in transcript or not any(original in passage for passage in guest_passages):continue
        starts=[0]
        if not protected.search(original):
            starts += [m.end() for m in re.finditer(r'[，,]',original)]
        for start in starts:
            tail=original[start:].strip(' ，,。！？!?；;')
            tail=re.sub(r'^(?:比如说|例如|譬如说)\s*','',tail)
            if not tail or tail not in original or not 4<=len(tail)<=28 or not complete(tail):continue
            title=speaker+'：'+tail
            cover=cover_copy(title,tail,speaker)
            if cover.get('reason')=='needs_editorial_copy':continue
            if title_focus_error(title,focus,speaker,cover.get('text')):continue
            if title not in result:result.append(title)
    # Prefer a whole, independently readable clause that fits unchanged on
    # both surfaces. This is proposal ordering, not approval or a CTR claim.
    return sorted(result,key=lambda t:(cover_copy(t,t.split('：',1)[-1],speaker).get('text')!=t.split('：',1)[-1],
                                      len(t),t))[:3]


def bound_story_literal_candidates(focus,units,subjects,guest_ids,speaker,attempted):
    """Propose source copy for observed qualifier-sensitive holding stories.

    Reuse the SAME evidence-ID binder and later complete independent review.
    This is not the looser quote fallback, an approval, or a new model profile.
    """
    if not focus:return []
    source=''.join(focus.get('source') or [])
    sensitive=(rare_sale_scope_error('其他都不卖','',source) or re.search(
        r'(?:可能|也许|或许)[^。！？!?]{0,16}(?:终身|永久|永远|一辈子)(?:持有|不卖)',source))
    if not sensitive:return []
    passages=[];current=[]
    for i,unit in enumerate(units):
        if i in guest_ids:current.append(unit)
        elif current:passages.append(''.join(current));current=[]
    if current:passages.append(''.join(current))
    transcript=''.join(units);result=[]
    from headline_policy import cover_copy
    for title in story_literal_candidates(focus,transcript,passages,speaker):
        if title in attempted:continue
        quote=title.split('：',1)[-1]
        spans=[span for span in subject_cue_spans(quote,units)
               if 1<=len(span)<=4 and all(i in guest_ids for i in span)]
        if not spans:continue
        try:
            item=bind_guest_candidate(dict(title=title,cover_title=cover_copy(title,quote,speaker)['text']),
                dict(a_claim=quote,b_evidence_ids=spans[0]),units,subjects,guest_ids)
        except ValueError:continue
        if not item.get('subject') or item['title']!=title:continue
        result.append({**item,'proposal_method':'same_story_intact_quote_v1'})
    return result


def story_draft_instructions(focus, guest_cues):
    """Give the writer the same length and detail constraints as the reviewer."""
    if not focus:return ''
    guest=''.join(guest_cues.values())
    details=[term for term in focus.get('details',[]) if term in guest]
    subjects=[term for term in focus.get('subjects',[]) if term in guest]
    if not details and not subjects:return ''
    rules=['本次是现场故事。每条标题去掉人名前缀后连标点最多28字，尽量18至23字。',
           '只选嘉宾一件亲历或一个判断，配一条直接细节。不要把年龄、背景、现在的选择都串进一句。',
           '保留可能、约、当时、否定等必要限定。若超长就改选更小的完整事实，不能截短原话或拼接因果。']
    if subjects:rules.append('前12字明确一个对象，原文候选词为'+json.dumps(subjects,ensure_ascii=False)+'。')
    if details:rules.append('每个标题至少含一个具体细节原词，候选词为'+json.dumps(details,ensure_ascii=False)+'。')
    rules.append('以上词只供定位。逐条以嘉宾原话为准，引用支持标题事实的原始编号。')
    return ''.join(rules)+'\n'


def generate(transcript, speaker='林园', existing_titles=(), model=None, preferred=None,
             structured_model=None, source_cues=None, answer_focus=False, answer_subject=False,
             prefer_reviewed_quote=False, editorial_focus=None):
    if editorial_focus is not None:
        if (not isinstance(editorial_focus,dict) or any(
                not isinstance(values,list) or any(not isinstance(v,str) or not v or v not in transcript for v in values)
                for values in editorial_focus.values())):
            raise ValueError('故事标题对象与细节必须是本段原文字词')
    if prefer_reviewed_quote and (not preferred or not structured_model or answer_focus):
        raise ValueError('核对过的金句须提供原句并先完成完整嘉宾归属阅读')
    if answer_subject and not answer_focus:
        raise ValueError('对象交接仅适用于独立阅读主要回答的实验配置')
    if model is None and structured_model is None:
        return _extractive(transcript, speaker, existing_titles, preferred)
    units = list(source_cues) if source_cues else source_units(transcript)
    if any(not isinstance(u,str) for u in units) or ''.join(units)!=transcript:
        raise ValueError('标题原始字幕边界与完整原文不一致')
    if answer_focus:
        units=answer_reading_units(units,speaker)
    subjects = subject_catalog(units) if structured_model else {}
    def call(prompt, schema):
        return structured_model(prompt, schema) if structured_model else model(prompt)
    from speaker_attribution import other_guest_indices
    host_ids=sorted(explicit_host_cues(units) | other_guest_indices(units,speaker))
    reader_prompt=f'''只做访谈原文阅读，不拟标题，不比较吸引力。主讲嘉宾是{speaker}。
根据明确的提问、主持人复述与指名其他嘉宾的轮次，以下编号不能归为{speaker}回答：{host_ids}。
这些只是排除项；其余编号的说话人仍须通读全文判断，不能自动视为嘉宾。
先通读全部字幕，找主持人的完整问题和嘉宾实际回复。主持人提问前的背景、假设、举例仍属于主持人；嘉宾短答不等于确认问题全部前提。
同一人的连续讲话是一个轮次，不能因为换了一条字幕或出现问号就换说话人。字幕标点可能不准，必须连贯理解上下文。
先在a_guest_answer用最多三句概括嘉宾明确回答的主要判断及限定条件，不抄整篇字幕，不混入主持人的总结。
再用b_question_premise概括主持人问题和未确认假设。两个概括各不超过240字。
读清问答后，最后在c_guest_spans标出嘉宾每段明确回答的原文范围：a_start为回答第一条字幕编号，b_end为回答最后一条字幕编号，两端都包含。
只列嘉宾的实际回答，不能只列主持人的提问起点。连续回答合为一段，区间按顺序、不重叠；主持人的追问、第三人称概括及结束语必须留在范围外。
其他字幕全部保留给独立复核，但不会作为嘉宾原话。说话人不清楚的句子不要选入嘉宾范围，不要为了覆盖全文而把主持人算进来。
“您觉得”“你怎么看”通常是主持人的提问；“我听懂了”“我来总结”通常是主持人复述，不能当嘉宾原话。
没有主持人时写“无主持人提问”。必须阅读所有字幕，不因某段提问较长就把它当嘉宾观点。只输出JSON。
按原顺序编号的完整字幕：{json.dumps(dict(enumerate(units)),ensure_ascii=False)}'''
    reading=None;roles=None
    main_ids=[];bound_subject=None
    if answer_focus:
        reader_prompt=f'''完整阅读这段访谈，主讲嘉宾是{speaker}。此时不拟标题、不评价吸引力。
显示换行已合并到原有句末，文字一个未改。先读到全文结尾，区分问题、回答、理由与举例。
先在a_guest_answer用最多三句说清嘉宾实际回答的主要判断与限定，b_question_premise说明主持人问什么、哪些前提嘉宾没有确认；无主持人则写无主持人提问。主要回答不一定在开头。
然后在c_sentence_roles逐句标出说话人：guest仅指{speaker}本人，host是提问者、主持人或其他嘉宾，unknown表示不能确认。每个u编号都要判断，不只标主要回答；明确的其他回答、理由和例子也须按说话人保留，不能因不适合做标题就省略。
主持人提问的背景、假设和复述仍是主持人；嘉宾短答不等于确认全部前提。相邻句可能属于同一人，不因问号就换人；不清楚时保留unknown，不能猜身份。
以下编号已有明确提问或其他嘉宾轮次证据，不能作为{speaker}原话：{host_ids}。其他编号仍须独立判断。
最后在d_main_answer_quote选一段最直接回答主要问题的连续原句，保留否定、条件和语气。不能用例子代替回答，也不能改写原句。选出的原句必须属于已确认的guest。
先分清主要问题是在问实际选择、经历、判断，还是理由。问买没买、参没参与，而嘉宾明确回答了买或没买、参与或没参与时，这项实际选择就是直接回答；后面的原因和行业解释用于说明它，不能自动替代它。只有原文确实回答了个人选择才按此处理，不能从看好前景推断已经买入。
从直接回答与解释中，选择最能说明嘉宾实际答复的一句。含代词的直接答复仍可按原句保留，拟稿时再从已确认的嘉宾上下文补足对象；不能为了句子更像书面总结而跳过这句回答。“我讲一下为什么”等开场预告不是实际回答。
完整原文：{json.dumps({f'u{i:04d}':u for i,u in enumerate(units)},ensure_ascii=False)}
精确原句选项（包含主持人原句，并不代表归属已确认）：{json.dumps(main_answer_quotes(units),ensure_ascii=False)}
仅输出JSON。'''
        if answer_subject:
            reader_prompt+='''\n在e_subject_name写明这项主要回答实际讨论的具体对象（产品、公司、行业或市场的名称），不能用它、原因、标准等泛词。须逐字摘取原文中的名称，不自行扩成整个行业。
程序会在已确认的嘉宾原句中逐字定位这个名称，可以出现在同一问答的后续解释。主持人问题只帮助理解指代，不能作为名称证据，也不能把主持人的假设附加到名称上。拿不准时不要猜。'''
    reading_repair_note=''
    literal_attempted=set()
    def fallback(only_preferred=False):
        if editorial_focus:
            raise ValueError('故事标题尚未通过对象和理由检查，保留重试；不回退到其他话题摘句')
        if answer_focus:
            raise ValueError('主要回答标题尚未通过，保留重试；不回退到旁枝摘句')
        if not structured_model:
            return _extractive(transcript, speaker, existing_titles, preferred)
        if reading is None or roles is None:
            raise ValueError('未确认嘉宾原话归属，不能用全文摘句代替标题审核；保留素材等待重试')
        from speaker_attribution import other_guest_indices
        blocked = explicit_host_cues(units) | other_guest_indices(units,speaker)
        passages=[]; current=[]
        for i, unit in enumerate(units):
            if roles[i] == 'guest' and i not in blocked:
                current.append(unit)
            elif current:
                passages.append(''.join(current)); current=[]
        if current:
            passages.append(''.join(current))
        return _extractive(transcript, speaker, existing_titles, preferred,
                           guest_passages=passages, only_preferred=only_preferred,
                           reviewer=None if only_preferred else call)
    prompt = f'''你是B站视频编辑，要写自然、有看点、忠于访谈的中文标题。
先分清主持人的提问、猜测与嘉宾已经回答的内容。中心观点按嘉宾回答的信息量选择，不能按主持人的发言长度或关键词频率选择。
嘉宾没有确认的新品表现、未来变化和问题前提，不能写成嘉宾的观点。优先写嘉宾明确表达的观察和判断，保留转折后的限定条件。
同一对象同时有正反两面判断时，应一起保留；相对预期的比较不能替代实际情况的程度限定，标题和封面都不能只摘其中一面。
问答轮次已由单独的原文阅读步骤划分，不能为了写标题而改动说话人。只能根据列出的嘉宾原话选择中心观点。
再在b_focus.a_claim用一句完整的话写出上述嘉宾回答里信息最充分的核心判断、做法及限定条件，
“不是A，而是B”的回答要写清B，不能只摘否定的前半句。市场空间不等于估值；提到药物不等于评价疗效，不能自行加“效果待观察”。
用b_focus.b_evidence_ids选1~4条支撑它的guest原文编号；不能选host或unknown。不要把主持人的猜测或一处举例当成中心观点。
最后在c_candidates为同一观点写3个不同角度的标题：原话中的鲜明判断、具体做法、这段确实回答的问题。不要三个角度都写成“为什么”。
文风像嘉宾在当面说话，不像编辑在写研究报告。优先保留嘉宾原话里有辨识度的动词、语气和具体对象，把最有看点的判断放在前半句。
嘉宾明确说自己的选择时，可以保留“我买”“我不卖”“我看的是”等第一人称；原文没说，不能为了像林园而编一句“金句”，也不能把主持人的话改成“我”。
不要在原话之外补“投资逻辑解析”“深度解读”“核心策略”“价值重估”等总结包装；原文确实讨论这些概念时，可以用，但仍要说出具体判断。
吸引力来自原文里真实的分歧、选择或反问，不来自收益承诺、吓人字眼或故意藏起讨论对象。转折、否定、条件和“可能”等限定必须保留。
每条title以“{speaker}：”开头，正文4~52个汉字；cover_title为4~18个汉字，不加姓名。
完整短句不凑字数；短于8字时须明确说出对象和动作，不能仅列名词。封面不强求填满两行。
每条标题必须明确说出讨论对象，并包含至少一个嘉宾原文对象词：__TITLE_SUBJECTS__。
保留这些词本身及其关系，不把原文对象换成“潜力股”等含义不同的金融标签。
{COPY_FACT_CONSTRAINTS}
用日常说话的完整句子。禁止“谈A、B与C”等关键词目录，禁止术语堆砌、换行、空格和无意义尾巴凑字数。
例如原文说“利润涨了但货款收不回，暂时不买”，标题可以问“利润在增长，为什么还要先看回款？”
这个例子只说明文风，不能套用它的事实。不得夸大收益、安全性、因果或删掉否定和不确定性。
只输出JSON。__TITLE_SOURCE__'''
    if re.search(r'(?:逗[他她你]|开玩笑|说笑)[^。！？]{0,24}?赚',transcript):
        prompt = prompt.replace(COPY_FACT_CONSTRAINTS, '停止关注不能推断清仓。区分本人持仓和他人卖出。不要把玩笑里的收益倍数写成真实目标，优先选其他完整观点。\n'+COPY_FACT_CONSTRAINTS)
    last_error = ''
    repair_checks=set()
    structural_repairs=[]
    for attempt in range(3):
        try:
            # Finish with the source, not three repetitions of a rejected claim.
            # In run 147 the retry feedback outweighed the actual guest answer
            # and the same host hypothesis returned in every round.
            retry_note = (f'第{attempt + 1}轮重新阅读；以下是已退回的错误稿，不能当作原文事实：'
                          + last_error + '\n\n请回到下面完整原文重新判断：\n' if last_error else '')
            if structured_model and reading is None:
                proposed_reading=_json(call((reading_repair_note or retry_note)+reader_prompt,
                    reading_schema(len(units),answer_focus,units if answer_focus else None,answer_subject)))
                reading_repair_note=''
                roles=bind_reading(proposed_reading,units)
                reading=proposed_reading
            guest_ids=guest_evidence_ids(units,roles,speaker) if structured_model else []
            guest_ids=holding_title_guest_ids(editorial_focus,units,guest_ids)
            if answer_focus:
                try:
                    main_ids=bind_answer_focus(reading,units,roles,speaker)
                    if answer_subject:
                        bound_subject=bind_answer_subject(reading,units,roles,speaker)
                except ValueError:
                    reading=None;roles=None
                    raise
            if structured_model and not guest_ids:
                reading=None
                raise ValueError('嘉宾回答中没有达到原文证据长度的条目，不能选主持人或短语凑证据')
            if prefer_reviewed_quote:
                return fallback(only_preferred=True)
            if structured_model:
                subjects=subject_catalog(units,allowed_ids=guest_ids)
                if editorial_focus and editorial_focus.get('holding_subject_context'):
                    # These IDs name question CONTEXT only. Proposal factual
                    # evidence IDs remain constrained to guest_ids below.
                    for name in editorial_focus.get('subjects',[]):
                        subjects.setdefault(name,sorted({i for span in subject_cue_spans(name,units) for i in span}))
            draft_prompt=prompt.replace('__TITLE_SUBJECTS__',json.dumps(list(subjects),ensure_ascii=False) if subjects else '用原文中的讨论对象')
            draft_retry=retry_note
            if structured_model:
                # Run 164 selected real guest evidence yet copied "粘性强"
                # from the host/raw reading summary into every rejected draft.
                # The reader and independent reviewer retain the full dialogue;
                # factual drafting receives only guest source statements. Keep
                # short guest cues too: they may contain a negation/qualifier.
                blocked=explicit_host_cues(units)
                draft_source={i:u for i,u in enumerate(units) if roles[i]=='guest' and i not in blocked}
                source_heading='以下是可用于标题事实的嘉宾原话，按原始编号排列。保留短句中的转折和限定；不得补充问题假设或常识推断：\n'
                if answer_focus:
                    source_heading+=f'独立阅读在未看到候选标题时选出的主要回答编号：{main_ids}。主要回答原话：{reading["d_main_answer_quote"]}。三个候选都围绕这个判断换说法，每个候选必须表达它并引用至少一条对应编号，不能只往旁枝标题附上编号。保留该判断自己的应该、可能、我相信等语气，不能只摘后面的例子或解释。其他原文只用于理解和补足同一判断的限定；阅读步骤的概括不作为新事实。\n'
                    source_heading+='以下原文对象词及编号只用于定位上下文，不代表已经确定主回答对象；补足代词时须读取对应完整嘉宾句子并列入证据：'+json.dumps(subjects,ensure_ascii=False)+'\n'
                    if bound_subject:
                        source_heading+='阅读阶段确认的本回答对象及嘉宾原句：'+json.dumps(bound_subject,ensure_ascii=False)+'。每个候选的标题和封面都写明此对象，并引用主要回答和对象原句；不能只留下没买、这个位置等片段。\n'
                if editorial_focus and '故事标题把过多背景' in last_error:
                    source_heading+=story_draft_instructions(editorial_focus,draft_source)
                if research_scope(''.join(draft_source.values())):
                    source_heading+='原话限定的是自己研究、调研的公司。若写业绩或股价，标题和封面各自保留研究公司范围，不能说成整个行业。短字幕里的范围也是事实，不能因字数短省掉。\n'
                guest_text=''.join(draft_source.values())
                if '老药新用' in compact(guest_text) and re.search(r'有些|有的|比如|举例',guest_text):
                    source_heading+='这段以部分老药为例。标题和封面分别保留“有些”或“部分”，围绕使用中发现新用途的过程，不宣称疗效、不说无需研发、不推荐治疗方法。\n'
                if rare_sale_scope_error('其他都不卖','',guest_text):
                    source_heading+='原文对卖出的回顾含有基本、很少等频率范围，不能改成除某项外其他都不卖。标题与封面各自保留同一判断的原有限定，也可以只写原文明确的具体选择，不得扩大到全部持仓。\n'
                if lifetime_holding_hedge_error('终身持有','',guest_text):
                    if re.search(r'(?:可能|也许|或许)[^。！？!?]{0,16}终身持有',guest_text):
                        source_heading+='原话对终身持有使用了可能等限定。若写到这种持有期限，标题与封面都分别保留该限定；不得把可能的计划写成确定永远不卖的承诺。\n'
                if unresearched_reports(''.join(draft_source.values())):
                    source_heading+='原话明确未研究，并只转述别人说法。涉及这条转述的判断时，标题与封面各自保留“听说”；仅写“未研究”不等于保留转述。也可以只写本人明确的做法，不把转述写成已证实的结论。“没参与”是没有参加，不是先参加再“退出”，不可新增持仓经历。\n'
                if relation_error('选择龙头','选择龙头',''.join(draft_source.values())):
                    source_heading+='原文明确说龙头尚未形成。写到龙头时，标题与封面必须保留“没有、尚未、未来、可能成为”等原有阶段；不能写成选定现成龙头，不能只添加限定词却保留相反做法。\n'
                if re.search(r'(?:要不要|需不需要|是否|考虑)[^。！？]{0,18}加仓',transcript):
                    source_heading+='只写文中明确表达的投资思路。考虑加仓不是决定买卖。不要写交易动作或收益倍数。优先引用嘉宾最后的理由和实际案例。\n'
                if re.search(r'(?:门诊|就诊量|销售额)[^。！？]{0,18}(?:增加一倍|翻倍)',transcript):
                    source_heading+='聚焦人口结构和医药开支之间的联系，保留历史时间。不要把就诊量、销售额当作用药需求量。不要写成现在的买入信号。\n'
                if re.search(r'分红[^。！？]{0,6}(?:本钱|本金)[^。！？]{0,6}回来了',transcript):
                    source_heading+='优先聚焦嘉宾举例的分红和本人实际回本经历，保留第一人称，不能推断未来收益。不要使用没有主语的投资金额片段。封面建议不超过12字。\n'
                draft_retry=(f'第{attempt+1}轮重新拟稿；上轮未通过原文或文案检查。只从下方嘉宾原话重新提炼判断，不延续上轮措辞。\n' if last_error else '')
                # Preserve actionable failed checks, without injecting the old
                # fabricated claim into factual drafting. Run169 discarded all
                # qualifier feedback and repeated the same omission three times.
                repairs={
                    'preserves_qualifiers':'同一对象的正反两面判断必须一起保留，包括相对预期的比较和对实际情况的限定；不能只写其中一面，也不能扩大讨论对象的范围。',
                    'source_supported':'逐项删除原话没有明说的比较、因果和结论，不从主持人问题或常识补事实。',
                    'attribution_correct':'只写明确属于嘉宾回答的判断，不能把提问里的假设归给嘉宾。',
                    'central_point':'重新选择有完整解释支持的主要判断，不能只摘旁枝例子。',
                    'cover_consistent':'封面必须对应标题同一个对象与判断，不能比标题更肯定。',
                    'readable':'用自然完整的中文短句，保留对象、动作和宾语，不能拼术语或截半句。',
                }
                corrections=[k+'：'+repairs[k] for k in CHECKS if k in repair_checks]
                if answer_focus or editorial_focus:
                    corrections += ['structural：'+issue for issue in structural_repairs]
                if corrections:
                    draft_retry+='上轮退回的检查项及本轮必须执行的修正（不是事实来源）：\n'+'\n'.join(corrections)+'\n'
            else:
                draft_source=dict(enumerate(units))
                source_heading='下面是按原顺序编号的完整字幕，未删改：\n'
            if '唯一' in transcript or '不对的' in transcript:
                source_heading+='遇到口语自我修正，先看后文。不得将上句话的“不对的”放在新判断之前。后文给出其他例子时不要摘成“唯一”。只提出证据句能独立支持的完整观点。\n'
            draft_prompt=draft_prompt.replace('__TITLE_SOURCE__',source_heading+json.dumps(draft_source,ensure_ascii=False))
            candidates=(bound_story_literal_candidates(editorial_focus,units,subjects,guest_ids,
                speaker,literal_attempted) if structured_model and not answer_focus else [])
            if candidates:
                literal_attempted.update(c['title'] for c in candidates)
            else:
                proposal = _json(call(draft_retry + draft_prompt,
                                      proposal_schema(len(units), subjects,guest_ids if structured_model else None)))
                candidates = proposal.get('c_candidates' if structured_model else 'candidates')
                if not isinstance(candidates, list) or len(candidates) != 3:
                    raise ValueError('必须提供三个不同角度的候选标题')
                # A structured production call never accepts model-authored evidence.
                if structured_model:
                    raw_focus=proposal.get('b_focus') or {}
                    # One malformed sibling must not discard source-bound drafts.
                    bound = []
                    for candidate in candidates:
                        try:
                            item=bind_guest_candidate(candidate,raw_focus,units,subjects,guest_ids)
                            item=bind_story_company_context(item,editorial_focus,units)
                            if bound_subject:
                                item=require_answer_subject(item,bound_subject)
                            bound.append(require_answer_focus(item,main_ids) if answer_focus else item)
                        except (ValueError, TypeError, KeyError, AttributeError):
                            bound.append({})
                    candidates = bound
            from publishing_experiment import title_focus_error
            errors = [((title_focus_error(c.get('title'),editorial_focus,speaker,c.get('cover_title')) if editorial_focus else None)
                       or draft_sector_issue(c, transcript)
                       or draft_loss_issue(c, transcript)
                       or draft_attribution_issue(c, transcript)
                       or draft_time_issue(c, transcript)
                       or _candidate_error(c, transcript, speaker, existing_titles)
                       if isinstance(c, dict) else '候选不是JSON对象') for c in candidates]
            # Review every distinct, structurally valid draft in this attempt.
            # A malformed sibling is not a reason to regenerate good copy.
            # These are proposals, never approvals or cross-source cache data.
            candidate_pool={}
            for candidate,issue in zip(candidates,errors):
                if not issue:
                    candidate_pool[compact(candidate['title'])]=candidate
            valid = list(candidate_pool.values())[:3]
            if not valid:
                # Real source13 retried the same missing-object draft three
                # times. Feed back the program's checks, not its failed copy.
                if answer_focus or editorial_focus:
                    structural_repairs=list(dict.fromkeys(issue for issue in errors if issue))[:3]
                # Real replay 35613314961: reading omitted the guest's earlier
                # 牛市 / 不好预测 cues, so three writers could not name the
                # forecast event. Request a fresh reading; never relabel the
                # omitted cues as guest ourselves or bypass attribution review.
                guest_text=''.join(draft_source.values())
                if (structured_model
                        and any(issue and '时间概率缺少具体事件' in issue for issue in errors)
                        and re.search(r'牛市|指数|市场',transcript)
                        and not re.search(r'牛市|指数|市场',guest_text)):
                    reading=None;roles=None
                    reading_repair_note=(f'第{attempt+2}轮重新阅读：可用嘉宾范围缺少时间判断的具体事件，'
                        '拟稿无法独立说明发生什么。请重新通读完整问答，检查是否误把回答前半段当成问题；'
                        '不能因需要对象而把主持人假设归给嘉宾。若确实缺少语境，应保留未知，不补写事实。\n')
                issues=[f"{c.get('title','')} / {c.get('cover_title','')}"
                        f"（对象={c.get('subject')},证据编号={c.get('evidence_ids')}）：{issue}"
                        for c,issue in zip(candidates,errors) if issue]
                raise ValueError('没有可送独立复核的候选；需修正：' + '；'.join(issues))
            # If semantic review rejects the set (or fails to return a valid
            # verdict), the next attempt must not silently reuse rejected copy.
            dialogue_context = (json.dumps([dict(id=i,text=u) for i,u in enumerate(units)],
                                ensure_ascii=False) if structured_model else transcript)
            judge = f'''独立核对这些视频标题与完整字幕，只评价下方实际候选的标题和封面，不重做选段或字幕审核。
先完成a_analysis：a_guest_answer只概括嘉宾实际回答，b_question_premise列出主持人的问题前提；
然后c_reason引用本候选实际出现的短语，与原文中对应的嘉宾回答比较。最后才填b_verdict中的各个判定。
标为“原文”“原话”“字幕”的引号内容必须逐字复制实际字幕，不能把自己的概括放进原文引号；概括须明确写为概括。
不得指出候选没有写过的词，不能空填全部true。原文出现某个词不能证明是嘉宾的观点，主持人长段提问中的假设也不算嘉宾确认。
区分主持人提问中的猜测和嘉宾明确给出的回答，标题不能把前者归为嘉宾观点。
不合格时说明原文实际的做法或判断，再指出标题偏差，供下一轮修正中心观点和措辞。
严格寻找实际标题/封面新增的比较、因果、收益和安全性判断。只有候选确实写出了新增判断，才能以此判source_supported=false。
保留原文中的否定、程度、转折和不确定性，不把有限的肯定扩大成整体乐观，不改变讨论对象间的关系。
同时检查是否凭空添加审慎结尾：明确判断不能被改写成不确定判断。更谨慎的句子也可能不忠于原话。
逐个判断核对语气：别处出现“可能”不代表整段观点都不确定。“就是这么个规律”不支持“得看是不是规律”。
如果全段没有主持人讲话，b_question_premise写“无主持人提问”，不要补出一段未出现的问题或引导。
判断限定是否保留要比较实际含义，不能仅因使用等义的日常表达而拒绝。完整问句可以是标题或封面；不能仅因它未提前揭示答案就判不完整，但问题前提仍必须有原文支持。
拗口的术语堆砌、主体关系错误、把有限的肯定扩大成整体乐观，分别判readable、source_supported、preserves_qualifiers=false。
逐条检查：source_supported原文支持；central_point抓住中心而不是举例或旁枝；
attribution_correct没有把主持人的猜测归为嘉宾断言；preserves_qualifiers保留条件否定和不确定性；
cover_consistent封面和标题同一观点且没有更强断言；readable自然好懂。
appeal按具体看点和想点开的程度评1~5，空泛目录只能1分。相同事实下优先嘉宾原话式的鲜明判断和自然短句；研究报告式总结、模板套话、三个角度重复的问题句应低分。
第一人称必须是嘉宾自己的选择，不能把主持人问题包装成嘉宾金句。口语化不能省略原文的否定、条件、比较对象或不确定性。严格输出布尔值，不因文字流畅而放过编造。
返回JSON的reviews数组，每项先a_analysis（a_guest_answer、b_question_premise、c_reason），
再b_verdict（index、source_supported、central_point、attribution_correct、preserves_qualifiers、cover_consistent、readable、appeal）。
待独立核对的标题和封面：{json.dumps([dict(title=c['title'],cover_title=c['cover_title']) for c in valid], ensure_ascii=False)}
原文编号只帮助定位，依据中也可能含主持人的问题，必须与上下文分清说话人。若嘉宾确实说出了某个判断，不能仅因主持人也提到它就判归属错误。
不提供上游模型的说话人标签或所选证据，必须从前后问答独立判断谁说了什么。
只提供由明确提问/复述句式得到的排除编号：{host_ids}。这些句子及延续的问题不能当成嘉宾原话；其他句子仍须独立判断。
只用guest真正说出的内容支撑标题事实；host只提供问题背景，不能把未被回答确认的假设写进标题。
完整字幕：{dialogue_context}'''
            reviews = _json(call(judge, review_schema(len(valid)))).get('reviews', [])
            if not isinstance(reviews, list) or len(reviews) != len(valid):
                raise ValueError('独立复核必须逐一覆盖实际送审候选')
            if structured_model:
                normalized=[]
                for row in reviews:
                    analysis=row.get('a_analysis') or {}; verdict=row.get('b_verdict') or {}
                    if (not isinstance(analysis,dict) or not isinstance(verdict,dict)
                            or len(compact(analysis.get('a_guest_answer')))<12
                            or len(compact(analysis.get('b_question_premise')))<4
                            or len(compact(analysis.get('c_reason')))<12):
                        raise ValueError('独立复核必须先说明嘉宾回答、主持人问题和本候选的原文依据')
                    normalized.append({**verdict,'reason':analysis['c_reason'],'source_reading':analysis})
                reviews=normalized
            indices = [row.get('index') if isinstance(row, dict) else None for row in reviews]
            if (any(type(i) is not int for i in indices)
                    or sorted(indices) != list(range(len(valid)))):
                raise ValueError('独立复核编号重复、遗漏或越界，不能据此选稿')
            accepted = []
            for row in reviews:
                if isinstance(row,dict):
                    quote_issue=review_source_quote_error(row.get('reason'),transcript)
                    if quote_issue:
                        row['source_supported']=False
                        row['reason']=quote_issue
                    index=row.get('index')
                    if type(index) is int and 0<=index<len(valid):
                        from publishing_experiment import price_signal_scope_error
                        copy=valid[index]
                        scope_issue=price_signal_scope_error(copy['title'],copy['cover_title'],transcript)
                        if scope_issue:
                            # Preserve the actual model output in the request
                            # evidence; a true model flag cannot waive this
                            # deterministic source-condition check.
                            row['programmatic_rejection']=scope_issue
                            row['source_supported']=False
                            row['reason']=scope_issue
                if (isinstance(row, dict) and type(row.get('index')) is int and 0 <= row['index'] < len(valid)
                        and all(row.get(k) is True for k in CHECKS)
                        and isinstance(row.get('reason'),str) and len(compact(row['reason'])) >= 12
                        and type(row.get('appeal')) is int and 3 <= row['appeal'] <= 5):
                    accepted.append(row)
            if not accepted:
                repair_checks={k for row in reviews if isinstance(row,dict)
                               for k in CHECKS if row.get(k) is not True}
                if structured_model and any(row.get('attribution_correct') is not True for row in reviews if isinstance(row,dict)):
                    reading=None
                feedback=[]
                for row in reviews:
                    if not isinstance(row,dict):continue
                    i=row.get('index')
                    if type(i) is not int or not 0<=i<len(valid):continue
                    feedback.append(dict(title=valid[i]['title'],cover_title=valid[i]['cover_title'],
                        reason=row.get('reason'),
                        failed_checks=[k for k in CHECKS if row.get(k) is not True],
                        appeal=row.get('appeal')))
                raise ValueError('独立复核退回：先按原文修正中心观点，再重写三个角度；具体意见：'
                                 +json.dumps(feedback,ensure_ascii=False))
            winner = select_reviewed_candidate(accepted, valid)
            item = valid[winner['index']]
            result = _package(item, transcript, dict(method='cpu_text_review', **winner), valid)
            if answer_focus:
                result['answer_focus_reading']=dict(main_answer_ids=main_ids,
                    main_answer_quote=reading['d_main_answer_quote'],
                    exact_source=[units[i] for i in main_ids],reader=reading,
                    transcript_sha256=hashlib.sha256(transcript.encode()).hexdigest(),
                    reading_unit_policy='exact_continuations_preserve_exclusions_v1',
                    independent_review_unchanged=True,
                    limitation='Source-bound main-answer proposal, not a human editorial approval')
                if bound_subject:
                    result['answer_focus_reading']['subject']=bound_subject
            programmatic_rejections={r['index']:r['programmatic_rejection'] for r in reviews
                                     if r.get('programmatic_rejection')}
            result['editorial_selection'] = dict(
                policy='review_then_source_decision_v3', attempt=attempt+1,
                proposal_method=item.get('proposal_method','model_draft'),
                reviewed_count=len(valid), accepted_count=len(accepted),
                selected_index=winner['index'],
                candidates=[dict(title=c['title'], features=editorial_features(c),
                    accepted=i in {r['index'] for r in accepted},
                    **({'programmatic_rejection':programmatic_rejections[i]}
                       if i in programmatic_rejections else {}))
                    for i,c in enumerate(valid)],
                note='仅排序已通过事实复核的候选；同分优先原话支持的场景和取舍，不代表涨粉预测')
            return result
        except (ValueError, TypeError, KeyError, AttributeError, RuntimeError) as exc:
            if getattr(exc,'retryable_service',False):
                # A timed-out model is not editorial feedback. Do not enqueue
                # three full-transcript requests behind the still-busy server.
                # Preserve the existing complete-source-quote fallback; it must
                # pass its own evidence/readability checks before use.
                if structured_model:
                    # Do not queue another full-source review behind a timed
                    # out model, or publish unchecked ASR as a replacement.
                    raise
                try:
                    return fallback(only_preferred=prefer_reviewed_quote)
                except ValueError:
                    raise exc
            last_error = str(exc)
            print(f'[标题观点] 第{attempt + 1}次生成待修正：{last_error}', flush=True)
    return fallback(only_preferred=prefer_reviewed_quote)


def metadata_error(title, proof, speaker='林园'):
    """Check the copy envelope; actual delivery must still replay raw subtitles.

    A question may supply a company name missing from the guest's evidence.
    Metadata has those bound excerpts but cannot authenticate them. Keep the
    full-source error() strict and replay it in artifact_subtitle_error before
    stock admission or publication.
    """
    context=proof.get('subject_context') if isinstance(proof,dict) else None
    if context is None:return error(title,proof,speaker=speaker)
    if not isinstance(context,dict):return '公司对象上下文格式不合法'
    quotes=[context.get(k) for k in ('question_quote','event_quote','detail_quote')]
    if any(not isinstance(q,str) or not q for q in quotes):
        return '公司对象上下文缺少原始问答摘录'
    return error(title,proof,''.join(quotes),speaker)


def error(title, proof, transcript=None, speaker='林园'):
    from speaker_attribution import other_guest_indices
    if transcript and other_guest_indices([transcript],speaker):
        return '标题原文包含指名其他嘉宾的轮次，须重新核对发言归属'
    if (not isinstance(proof, dict) or proof.get('version') != VERSION
            or proof.get('kind') != 'editorial_claim' or summary_heading(title)):
        return '标题需重新提炼具体观点，不能使用旧的关键词拼盘'
    if title != proof.get('title') or not isinstance(proof.get('cover'), str):
        return '标题或封面与观点证明不一致'
    if copy_fragment(title) or copy_fragment(proof['cover']):
        return '标题或封面截成残句，旧审核证明不能替代完整对象'
    qualifier_issue = cover_qualifier_error(title, proof['cover'])
    if qualifier_issue:
        return qualifier_issue
    source_condition_issue = source_payback_condition_error(title, proof['cover'], transcript or '')
    if source_condition_issue:
        return source_condition_issue
    evidence = proof.get('evidence')
    if not isinstance(evidence, list) or not evidence or any(not isinstance(q, str) for q in evidence):
        return '标题缺少完整原文证据'
    detached=detached_claim_error(title,proof['cover'],transcript or ''.join(evidence),evidence)
    if detached:return detached
    dividend_issue=dividend_negation_error(title,proof['cover'],transcript or ''.join(evidence))
    if dividend_issue:return dividend_issue
    directive_issue=unsupported_trade_directive_error(title,proof['cover'],transcript or ''.join(evidence))
    if directive_issue:return directive_issue
    domain_issue=named_domain_scope_error(title,proof['cover'],transcript or ''.join(evidence))
    if domain_issue:return domain_issue
    range_issue = quantity_range_error(title, proof['cover'], transcript or title + ''.join(evidence))
    if range_issue:
        return range_issue
    for issue in (forecast_copy_error(title, proof['cover'], transcript or ''.join(evidence)),
                  subject_attribute_error(title, proof['cover'], transcript or ''.join(evidence)),
                  unresolved_subject_error(title, proof['cover']),
                  product_contrast_error(title, proof['cover'], transcript or ''.join(evidence)),
                  research_scope_error(title, proof['cover'], transcript or ''.join(evidence)),
                  reported_claim_error(title, proof['cover'], transcript or ''.join(evidence)),
                  population_scope_error(title, proof['cover'], transcript or ''.join(evidence)),
                  loss_claim_error(title, proof['cover'], transcript or ''.join(evidence)),
                  participation_phase_error(title, proof['cover'], transcript or ''.join(evidence)),
                  incremental_cost_error(title, proof['cover'], [transcript or ''.join(evidence)]),
                  unsupported_hedge_error(title, proof['cover'], evidence)):
        if issue:
            return issue
    if transcript is not None and any(compact(q) not in compact(transcript) for q in evidence):
        return '标题观点不能回溯真实字幕'
    review = proof.get('review') or {}
    if review.get('copy_sha256') != _binding(title, proof['cover'], proof.get('subject'), evidence,proof.get('subject_context')):
        return '核验后标题、封面或证据发生变化'
    if review.get('method') == 'source_quote':
        from headline_policy import body, complete
        quote = review.get('quote') or ''
        if (body(title, speaker) != quote or evidence != [quote] or not complete(quote)):
            return '原话标题的观点或限定条件已变化'
        readability=review.get('readability_review')
        if readability is not None and (
                not isinstance(readability,dict)
                or readability.get('policy')!='literal-copy-readability-v1'
                or readability.get('copy_sha256')!=review['copy_sha256']
                or any(readability.get(k) is not True for k in ('title_readable','cover_readable','same_claim'))
                or not isinstance(readability.get('reason'),str)
                or len(compact(readability['reason']))<12):
            return '原话备用标题的独立可读性证明不完整或已变化'
    elif review.get('method') == 'cpu_text_review':
        if not all(review.get(k) is True for k in CHECKS) or type(review.get('appeal')) is not int or not 3 <= review['appeal'] <= 5:
            return '标题尚未通过独立原文核验'
        if not isinstance(review.get('reason'),str) or len(compact(review['reason'])) < 12:
            return '标题审核缺少原文依据说明'
        # A cached proof's selected evidence may omit other real source lines.
        # Only declare a source quote absent when the full transcript is given.
        quote_issue=review_source_quote_error(review['reason'], transcript)
        if quote_issue:
            return quote_issue
        item = dict(title=title, cover_title=proof['cover'], subject=proof.get('subject'), evidence=evidence,
                    **({'subject_context':proof['subject_context']} if 'subject_context' in proof else {}))
        issue = _candidate_error(item, transcript or ''.join(evidence), speaker, (), check_layout=False)
        if issue:
            return issue
    else:
        return '标题审核方法缺失'
    return None
