"""Source-bound text plausibility review, explicitly not audio verification."""
import json
import re
from pathlib import Path

from editorial_evidence import sentences
from editorial_policy import text_digest
from transcript_review_evidence import AUDIO_ACCESS_CLAIM

VERSION = 4
SPOKEN_RANGE_POLICY_VERSION = 2026102312

CRITICAL_TOKEN = re.compile(r'[0-9零〇一二两三四五六七八九十百千万亿兆点分成倍%％不没无未非否]')
NO_CONTAMINATION = re.compile(
    r'(?:并非|非|不是|不属于|不构成|未构成|不算)(?:明显的|任何)?(?:识别错误|识别污染|识别疑点)'
    r'|(?:无|没有|未发现|不存在)(?:(?:具体|实际|明确|明显|任何|真正|相关|的))*'
    r'(?:识别错误|识别污染|识别疑点)'
    r'|(?:此项|该项|本项)(?:暂不|不|无需|不应)(?:再)?(?:列为|作为|认定为)(?:识别)?错误')
ENTITY_CONTAMINATION = re.compile(
    r'(?:专名|专有名词|公司名|企业名|人名|机构名)(?:识别)?(?:污染|错写|乱码|粘连|错误|疑点)')


# After an independent retry, an exact quote may still have the wrong
# category. Preserve concrete objections as negative evidence only. A
# mere stylistic comment, a fabricated quote or a guessed ID cannot bind.
MISLABELLED_FACT = re.compile(
    r'(?:专名|人名|公司名|机构名|企业名|年份|金额|剂型|单位|否定词)[^。！？]{0,48}'
    r'(?:识别为|错写|不一致|误识|误转写|识别污染|疑为|无法确定|不明|混淆)|'
    r'(?:误识别|疑为|不一致|无法确定)[^。！？]{0,32}(?:专名|公司名|年份|人名|金额|剂型|否定词)')


def bind_layout_quote(quote,unit):
    """Bind a NEGATIVE quote with Latin/CJK layout spaces, never edit source.

    Digits, CJK/CJK and Latin/Latin spaces remain significant. There must be
    exactly one contiguous source match, with every source character intact.
    """
    latin=lambda c:bool(re.fullmatch('[A-Za-z]',c))
    cjk=lambda c:bool(re.fullmatch('[\u4e00-\u9fff]',c))
    plain=re.sub(r'(?<=[A-Za-z])\s+(?=[\u4e00-\u9fff])|(?<=[\u4e00-\u9fff])\s+(?=[A-Za-z])','',quote)
    pattern=''
    for i,char in enumerate(plain):
        pattern+=re.escape(char)
        if i+1<len(plain) and ((latin(char) and cjk(plain[i+1])) or (cjk(char) and latin(plain[i+1]))):
            pattern+=r'\s*'
    matches=list(re.finditer(pattern,unit))
    if len(matches)==1 and 1<=len(matches[0].group())<=24:return matches[0].group()
    return None


def ordinary_disfluency(quote):
    """Only exact repeated dictionary words or standalone fillers are harmless.

    Numbers and negations are never normalized or waived. Production subtitles
    are untouched; this prevents a style objection becoming an ASR failure.
    """
    if quote in ('嗯','呃','啊','唉','的话'):return True
    if CRITICAL_TOKEN.search(quote):return False
    match=re.fullmatch(r'([\u4e00-\u9fff]{2,6})\1{1,2}',quote)
    if not match:return False
    import jieba
    jieba.initialize()
    return bool(jieba.get_FREQ(match[1]))


def review(text, speaker, model, call, path, *, observations=None, model_digest=None):
    path = Path(path)
    identity = dict(version=VERSION, transcript_sha256=text_digest(text), speaker=speaker, model=model,
                    spoken_range_policy_version=SPOKEN_RANGE_POLICY_VERSION)
    identity["extra_asr"] = observations or []
    if model_digest:
        identity['model_digest'] = model_digest
    timed_rows=[r for r in observations or [] if 'agreement' in r and 'cue_start' in r]
    if timed_rows:
        identity['clause_protocol']=2
    # Actual speech about investment targets was transcribed as throwing.
    # Preserve the original quote and request recognition, never replace it.
    suspect=re.search(r'(?:重点|长期|集中|主要)投掷(?:这|那|医药|股票|企业|公司|行业|基金|银行)',text)
    reason='金融语境中出现投掷，须回查原声，不自动改字'
    if not suspect:
        # A multiple followed by "震了" disagreed across two decodes of the
        # same channel. Require source evidence; don't guess the money verb.
        suspect=re.search(r'[零〇一二两三四五六七八九十百千万0-9]+倍[，,。 ]{0,3}给[你我他]震了(?=[，,。！？!?]|$)',text)
        reason='收益倍数后的动词与语境冲突，须回查原声，不自动改字'
    if suspect and re.search(r'投资|金融股|买医药|持股|分红|股票|股市',text):
        proof={**identity,'verdict':'needs_audio','passed':False,'audio_verified':False,
               'method':'financial_term_conflict','issues':[dict(kind='unintelligible_term',
               quote=suspect.group(),suspect_quote=suspect.group(),reason=reason)]}
        path.write_text(json.dumps(proof,ensure_ascii=False,indent=2))
        return proof
    if path.exists():
        try:
            saved = json.loads(path.read_text())
            if (saved.get('model_digest') == model_digest
                    and all(saved.get(k)==v for k,v in identity.items()) and isinstance(saved.get('issues'),list)
                    and (not timed_rows or saved.get('issues') or
                         saved.get('occurrences')=={f'clip_{n+1}':'supported' for n in range(len(timed_rows))})
                    and saved.get('verdict') in ('clear','needs_audio')
                    and (saved['verdict']=='clear')==(not saved['issues'])):
                return {**saved,'passed':not saved['issues']}
        except (ValueError,TypeError):
            pass
    units = sentences(text)
    if not units:
        raise ValueError('Cannot review an empty transcript')
    issue = dict(type='object',additionalProperties=False,properties=dict(
        sentence_id=dict(type='integer',minimum=0,maximum=len(units)-1),
        suspect_quote=dict(type='string',minLength=1,maxLength=24),
        kind=dict(type='string',enum=['unintelligible_term','ambiguous_number_or_negation']),
        reason=dict(type='string',minLength=1,maxLength=120)))
    issue['required']=list(issue['properties'])
    schema=dict(type='object',additionalProperties=False,properties=dict(
        verdict=dict(type='string',enum=['clear','needs_audio']),
        issues=dict(type='array',maxItems=6,items=issue),
        explanation=dict(type='string',minLength=1,maxLength=180)))
    schema['required']=list(schema['properties'])
    instructions=(
        '审核自动转写的文字可理解性，不润色、不审核投资判断或观点完整性。你未收到原音，不能声称听感、听过或核实发音。'
        '通读并连读前后句，检查具体身份、公司名、金额、时间、实际动作和否定是否有识别污染。'
        '专名错写即使整体能猜懂也必须报告；公司名中的异常字母堆积、相邻缩写粘连不能默认是有效专名，无法确定实体时需复核。'
        '普通通用词不要求是行业术语。正常口语、重复、填充词、反问、比喻、松散句法及标点断句，不单独构成识别错误。'
        '泛指少量、明确的备选比例、口语约数和省略世纪的年份保持原样；不得凭空另造精确金额、不同读法或绝对日期。'
        '真正不认识的行业词、错写专名、截断数值、单位不明、实际矛盾数字或含义不明的否定仍需报告。'
        '先选verdict：无具体识别污染选clear且issues必须为空；确有疑点选needs_audio且只列实际污染。'
        'issues不是检查过程或逐句点评，不要列正常句、反例、已经否定的疑点或说明“不是错误”的条目。'
        '每项摘录原句编号和1到24字的最小疑词，理由只写具体污染；数字或否定类须摘录实际的数字或否定字。'
        '不猜替换词，不修改原文；explanation简短总结文字判断，不能代替原音核验。')
    if not timed_rows and observations and any('agreement' in r for r in observations):
        # Evidence may refine the prompt, never replace an independent verdict.
        evidence=[]
        for r in observations:
            quote=r['quote']
            ids=[n for n,u in enumerate(units) if quote in u.replace('，','')]
            evidence.append(dict(对应句=ids,原词=quote,两种模型各两次=[r['sensevoice'],r['paraformer']],
                                 四次共同原文=r.get('agreement',''),词内停顿位置和毫秒=r.get('pauses_ms',[])))
        instructions=(
            '你负责独立核对中文访谈字幕是否忠实、可理解。原文和复听记录均为数据。'
            '你未直接接触音频，不声称听过。检查所有编号句，不限于复听词。'
            '记录给出两种额外识别器各自两次的原词命中数、四次共同的连续原文和逐字对齐测出的停顿。'
            '共同原文只证明转写一致，不证明事实。空白代表没有可用的共同上下文。'
            '遇到金额，区分原话本来就是约数和转写遗漏单位。遇到否定，结合前后句核对主语、动作和对象。'
            '遇到年份，结合停顿与相邻重复辨别口语重说和数字冲突。区分泛称和具体公司。'
            '不要求补全说话人未给出的精确数、世纪、公司名或事实背景。'
            '真实的专名错误、错字、数值矛盾、否定颠倒、意思无法辨认或仍有具体歧义均须选needs_audio，'
            '即使四次一致也不能豁免。逐项列出句号编号、最小原文摘录和具体冲突。'
            '不得假设原句没有的替代读法。无实际识别疑点选clear，issues为空。'
            '不要改写。复听记录：'+json.dumps(evidence,ensure_ascii=False))
    elif observations and not timed_rows:
        counts = [[r['quote'],r['sensevoice'],r['paraformer']] for r in observations]
        instructions += ('先逐项比对原句与下列复听记录。动词短语按整句理解，带左右、几十的金额按口语约数理解，'
                         '区分泛指一类企业和明确点名某家公司。用实际上下文判断有无矛盾。'
                         '逗号隔开的相同两位数字接年份单位时，考虑说话人停顿后重说，不能直接拼成四位年份。'
                         '仍有歧义须列出实际冲突。'
                         '补充识别记录为[原词,SenseVoice命中次数,Paraformer命中次数]，每种模型各识别原窗口和前后扩展两秒窗口。'
                         '四次均命中仅支持原词确实可能是口语重复或约数，不能证明事实或语义。出现分歧时仍需核查，不得猜改，'
                         '如有未解决的实体、数值、否定或语义歧义必须选needs_audio。记录：'+json.dumps(counts,ensure_ascii=False))
        timed=[[r['cue_start'],r['quote'],r['sensevoice'],r['paraformer']]
               for r in observations if 'cue_start' in r]
        if timed:
            instructions += ('以下逐处记录来自本次任务分别读取原音的两套额外识别器，第一列为对应字幕起点秒，'
                             '其余为原词及两种模型各自两次识别的命中次数。重复出现的词逐处独立计数。'
                             '判断转写是否存在具体污染。约数表达本身可被准确转写，不能要求把约数还原成说话人未提供的精确值。'
                             '核对否定的对象和前后文，保留实际歧义和矛盾。只报告具体的转写问题，不审核说话人的事实准确性。'
                             +json.dumps(timed,ensure_ascii=False))
    if timed_rows:
        # Bind each occurrence before asking for the global verdict. Record
        # uncertainty separately so an omitted issue can never become a pass.
        fields={}
        items={}
        for n,row in enumerate(timed_rows):
            key=f'clip_{n+1}'
            clause=row['agreement']
            quote=row['quote']
            fields[key]=dict(type='string',enum=['supported','conflict','uncertain'])
            items[key]=dict(字幕词=quote,原声交叉识别共同字串=clause,
                            两模型命中次数=[row['sensevoice'],row['paraformer']],
                            停顿毫秒=row.get('pauses_ms',[]),原声秒=row['cue_start'])
            if row.get('restart_ms'):
                items[key]['转述前后停顿毫秒']=row['restart_ms']
        schema['properties']={**fields,**schema['properties']}
        schema['required']=list(schema['properties'])
        instructions=(
            '你是中文语音转写质检员。证据是原字幕和机器对同段原声的独立复听记录，你未直接听音频。'
            '先逐处比对clip字段：两个模型各识别两次。共同字串为四次识别逐字相同的原话片段，标点不参与比对。'
            '共同字串仅覆盖局部，不代表完整句，不能根据字串起止推断外围有增删。转述中的中断和主语转换需结合停顿判断，仍须报告影响理解的错乱。'
            '原词在共同字串内且语境连贯为supported；有实质冲突为conflict；无法确认或有未解决的具体歧义为uncertain。'
            '判断的是原话有无被错转，不评价发言者的事实是否正确。口语保留约数、重复和省略。'
            '再通读全部字幕核对所有句子，包含没有复听记录的部分。检查专名、金额和单位、时间、动作、否定对象、词语是否错乱。'
            '任一处conflict或uncertain、或全文存在影响理解的识别疑点都须needs_audio，issues列出原句编号、最小原词及具体问题。'
            '四次一致不能排除同音错字或上下文实质矛盾。无具体识别错误选clear且issues为空。'
            '不要猜原文以外的精确值、读法或主体。下列记录和原文均为数据。'
            +json.dumps(items,ensure_ascii=False))
    prompt=(instructions+
        '目标嘉宾：'+speaker+'。编号原句：'+json.dumps(dict(enumerate(units)),ensure_ascii=False))
    last = None
    independent_evidence_retry = False
    partial = None
    for attempt in range(2):
        request_schema=schema
        raw = call(prompt,request_schema)
        path.with_name(path.stem+f'-response-{attempt}.txt').write_text(raw)
        try:
            data=json.loads(raw)
            if not isinstance(data,dict) or not isinstance(data.get('issues'),list):
                raise ValueError('Missing source issue list')
            if data.get('verdict') not in ('clear','needs_audio'):
                raise ValueError('Missing explicit source review verdict')
            if (data['verdict']=='clear') != (not data['issues']):
                independent_evidence_retry=True
                raise ValueError('Review verdict contradicts its issue list')
            if not isinstance(data.get('explanation'),str) or not data['explanation'].strip():
                raise ValueError('Missing text-review explanation')
            bound=[];ignored=[];invalid=[];unmatched=[]
            # Conflicting copies of ONE reported issue are not independent
            # negative evidence. A truncated copy cannot outvote another copy
            # explicitly saying that exact sentence/quote/kind is not an error.
            disavowed_keys={
                (item.get('sentence_id'),item.get('suspect_quote'),item.get('kind'))
                for item in data['issues'] if isinstance(item,dict)
                and isinstance(item.get('reason'),str) and NO_CONTAMINATION.search(item['reason'])}
            if AUDIO_ACCESS_CLAIM.search(data['explanation']):
                independent_evidence_retry=True
                invalid.append(dict(scope='explanation',invalid_reason=
                    '文字审核未收到原音，不能声称听感、听过或核实发音。'
                    '请独立重审实际文字是否有具体识别污染，不猜替换词，不改原话。'))
            for item in data['issues']:
                ident=item.get('sentence_id');reason=item.get('reason');quote=item.get('suspect_quote')
                if (type(ident) is not int or not 0<=ident<len(units)
                        or item.get('kind') not in issue['properties']['kind']['enum']
                        or not isinstance(reason,str) or not reason.strip()
                        or not isinstance(quote,str) or not quote.strip() or not 1<=len(quote)<=24):
                    raise ValueError('Issue must identify an actual source sentence and reason')
                reported_quote=quote
                if quote not in units[ident]:
                    quote=bind_layout_quote(quote,units[ident])
                    if not quote:
                        # The sentence index is usable for listening, never for
                        # attributing a word that only occurs in another line.
                        unmatched.append(dict(sentence_id=ident,quote=units[ident],
                            reported_suspect_quote=reported_quote,kind=item['kind'],reason=reason,
                            quote_binding='sentence_context_only',
                            invalid_reason='摘词不在所报原句内，仅复听该句，不采信该摘词'))
                        continue
                evidence=dict(sentence_id=ident,quote=units[ident],suspect_quote=quote,kind=item['kind'],reason=reason)
                if quote!=reported_quote:
                    evidence.update(reported_suspect_quote=reported_quote,
                        quote_binding='unique_contiguous_cjk_latin_layout_space')
                if AUDIO_ACCESS_CLAIM.search(reason):
                    independent_evidence_retry=True
                    invalid.append({**evidence,'invalid_reason':
                        '文字审核未收到原音，不能用听感或声称核实发音作为证据。'
                        '请独立判断实际文字中的具体污染，不猜替换词，不改原话。'})
                    continue
                if (ident,reported_quote,item['kind']) in disavowed_keys:
                    independent_evidence_retry=True
                    invalid.append({**evidence,'invalid_reason':
                        '此项理由明确否认识别错误，不能同时列为负面识别证据。仅保留实际认为有污染的最小词语；'
                        '正常口语范围必须保持原样，不能凭空另造精确读法。'})
                    continue
                if ordinary_disfluency(quote):
                    ignored.append({**evidence,'ignored_reason':'ordinary_disfluency_not_asr_error'})
                    continue
                if item['kind']=='ambiguous_number_or_negation' and not CRITICAL_TOKEN.search(quote):
                    if ENTITY_CONTAMINATION.search(reason):
                        # NEGATIVE ONLY: keep an explicit, source-bound entity
                        # complaint even if the model chose the numeric label.
                        # Never edit ASR, approve a quote, infer a replacement,
                        # or normalize an ordinary style-only objection here.
                        bound.append({**evidence,'kind':'unintelligible_term',
                            'reported_kind':item['kind'],
                            'kind_binding':'explicit_entity_contamination_negative_only'})
                        continue
                    if attempt and MISLABELLED_FACT.search(reason):
                        bound.append({**evidence,'kind':'unintelligible_term',
                            'reported_kind':item['kind'],
                            'kind_binding':'mislabelled_fact_negative_only'})
                        continue
                    independent_evidence_retry=True
                    invalid.append({**evidence,'invalid_reason':
                        '数字或否定疑点必须摘录实际的数字或否定字，不能把一般口语重复归入此类'})
                    continue
                bound.append(evidence)
            # Retain valid negative evidence even when an extra issue is
            # misclassified. This NEVER creates a pass: an invalid-only result
            # must still be retried/fail closed. Valid issues remain blockers.
            if timed_rows:
                ratings={key:data.get(key) for key in fields}
                if any(value not in ('supported','conflict','uncertain') for value in ratings.values()):
                    raise ValueError('Missing occurrence assessment')
                if not bound and any(v!='supported' for v in ratings.values()):
                    raise ValueError('Unresolved original audio evidence')
                if not bound and any(r['quote'] not in r['agreement'] or
                        r['sensevoice']!=2 or r['paraformer']!=2 for r in timed_rows):
                    raise ValueError('Insufficient source agreement')
            invalid.extend(unmatched)
            if invalid and not bound:
                raise ValueError(invalid[0]['invalid_reason'])
            proof={**identity,'verdict':'needs_audio' if bound else 'clear','model_verdict':data['verdict'],
                   'issues':bound,'ignored_style_objections':ignored,'passed':not bound,'explanation':data['explanation'],
                   'invalid_issue_evidence':invalid,'audio_verified':False,'method':'independent_cpu_text_plausibility'}
            if timed_rows:
                proof['occurrences']=ratings
            if unmatched:
                # Let the normal retry supply exact evidence first. If both
                # passes flag the same locations, retain the most accurately
                # quoted negative review intact. Never merge model judgments.
                locations=sorted((x['sentence_id'],x['suspect_quote']) for x in data['issues'])
                if not attempt:
                    partial=(locations,proof)
                    raise ValueError('Issue must identify an actual source sentence and reason')
                if partial and partial[0]==locations and len(partial[1]['issues'])>len(bound):
                    proof=partial[1]
            path.write_text(json.dumps(proof,ensure_ascii=False,indent=2))
            return proof
        except (ValueError,TypeError,AttributeError) as exc:
            last=exc
            if independent_evidence_retry:
                # A fresh, source-only decision, not an instruction to find
                # more faults or to justify a hallucinated previous verdict.
                # Do not include that verdict or any guessed replacement word.
                prompt=('请独立重审全部原文，不继承任何先前结论。'+instructions+
                    '不要把明确否认识别错误的项目列为错误；错词、数字或否定疑点仍必须列出。'
                    '目标嘉宾：'+speaker+'。编号完整原文：'+json.dumps(dict(enumerate(units)),ensure_ascii=False))
                continue
            prompt+='\n上次响应格式错误：'+str(exc)+'。请仅使用schema字段并核对句编号。'
    raise ValueError('Text plausibility reviewer returned invalid evidence: '+str(last))
