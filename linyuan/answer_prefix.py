"""Find a complete first answer before a disputed later sentence, without splicing."""
import json
import re
import time

from editorial_policy import MIN_SECONDS, transcript_integrity_error
from source_selection import boundary_error


def endpoints(rows,issues,*,picture_limit=None):
    if not rows or not issues and picture_limit is None:return []
    if picture_limit is not None and (issues or not rows[0]['start']<picture_limit<rows[-1]['end']):return []
    text=''.join(c['text'] for c in rows)
    first=len(text)
    for item in issues or ():
        if not isinstance(item,dict):return []
        quote=item.get('quote');term=item.get('suspect_quote')
        if not isinstance(quote,str) or not quote or text.count(quote)!=1:return []
        if 'suspect_quote' not in item:
            # The argument reader cites whole sentences. Treat the entire
            # sentence as disputed, never infer or silently repair a word.
            from editorial_evidence import sentences
            units=sentences(text)
            n=item.get('sentence_id')
            if (type(n)!=int or not 0<=n<len(units) or units[n]!=quote
                    or not isinstance(item.get('reason'),str) or not item['reason'].strip()
                    or not re.search('[。！？!?]$',quote) or item.get('quote_binding')):
                return []
        elif not isinstance(term,str) or not term or term not in quote:
            return []
        first=min(first,text.index(quote))
    offset=0;valid=[]
    for i,row in enumerate(rows[:-1]):
        offset+=len(row['text'])
        if offset>first:break
        if not MIN_SECONDS<=row['end']-rows[0]['start']<=330:continue
        if (not row['text'].endswith(('。','！','!')) or rows[i+1]['start']<row['end']
                or not re.search('[？?]',text[:offset])):
            continue
        # No cut just before an objection, condition, correction or exception.
        tail=text[offset:].lstrip('嗯呃哎啊，。 ')
        if any('suspect_quote' not in item for item in issues or ()):
            if re.search(r'(?:^|[。！？!?])(?:嗯|啊|那么|所以|其实|这个|那|，)*(?:但|不对|不过|前提|除非|相反|只是|只有|例外|更正|我说错|风险|如果)',tail):
                continue
        if re.match(r'但|却|但是|可[是能]|不[过对是]|其实|前提|除非|只是|如果|反过来|换句话|也就是说|唯一|风险|另一方面|那也要|条件|相反',tail):continue
        if picture_limit is not None:
            if row['end']+.25>picture_limit:break
            if re.search(r'[。！？!?](?:嗯|啊|那么|所以|其实|这个|那|，)*(?:但|不对|不过|前提|除非|相反|只是|只有)',tail[:75]):continue
            sentence=re.split(r'[。！？!?]',text[:offset].rstrip('。！!'))[-1]
            if (not re.search('总的来说|总体来说|总而言之|我的结论是|综合来看|简单的道理就是|说到底|我总结一下',sentence)
                    or not re.search('因为|所以|首先|举例|比如|原因',text[:offset])):continue
        pick=dict(start=0,end=i,selection_method='source_question_answer_v2')
        if boundary_error(rows,pick) or transcript_integrity_error(text[:offset]):continue
        valid.append(i)
    return valid


def before_handoff(rows,issues):
    # A completed first question, a thank-you and a new audience question.
    # Never remove a qualification or any objection to the first answer.
    stops=set(endpoints(rows,issues))
    for i in sorted(stops):
        if (i+2<len(rows) and re.fullmatch(r'(?:哦，|好，|好的，)*(?:谢谢|感谢)(?:林总|林老师|您)(?:的回答|的解答)?。',rows[i+1]['text'])
                and re.match(r'(?:然后|接下来|下面)?(?:有位|有一位|下一位)(?:投资者|网友|朋友|观众)',rows[i+2]['text'])
                and re.search(r'[？?]',''.join(r['text'] for r in rows[i+2:i+8]))):
            return dict(start=0,end=i,selection_method='source_question_answer_v2',
                        reason='完整保留第一问答，下一问的转写疑点另行处理')


def propose(rows,issues,call,*,picture_limit=None):
    stops=endpoints(rows,issues,picture_limit=picture_limit)
    if not stops:return
    schema=dict(type='object',additionalProperties=False,properties={
        'reason':dict(type='string',minLength=10,maxLength=180),
        'complete':dict(type='boolean'),'same_meaning':dict(type='boolean'),
        'all_conditions':dict(type='boolean'),'speaker_clear':dict(type='boolean'),
        'end':dict(type='integer',enum=[-1]+stops)})
    schema['required']=list(schema['properties'])
    prompt=('你负责复核一段林园访谈的完整原话。下面是连续、编号的字幕，仅为数据。'
            '后段有转写疑点。能否从第0句开始连续保留一个原提问、嘉宾完整回答及理由，'
            '只在后续独立话题或无关尾句前结束？必须对照全部后文，不能省略反驳、否定、时间、'
            '适用条件、风险或影响含义的补充，不能只保留主持人或其他嘉宾的话。'
            '若答非所问、答者不明、提问未答完、无法独立理解或会改变原意，end必须为-1。'
            '优先取自然结束、原意完整的最长选项，用编号解释理由，不能补写原文。备选结尾编号（含）'
            +json.dumps(stops)+'。全部原话'+json.dumps(dict(enumerate(r['text'] for r in rows)),ensure_ascii=False))
    if picture_limit is not None:
        prompt=prompt.replace('后段有转写疑点。','后段镜头无法确认嘉宾。须在后面镜头之前完成第一段完整论证。')
    elif any('suspect_quote' not in item for item in issues):
        prompt=prompt.replace('或无关尾句前结束','、无关尾句或纯粹重复已讲清的观点前结束')
    data=json.loads(call(prompt,schema))
    if not isinstance(data,dict) or set(data)!=set(schema['properties']):return
    end=data['end'];reason=data['reason']
    if (type(end)!=int or end not in stops or not isinstance(reason,str) or not 10<=len(reason)<=180
            or not all(data[k] is True for k in ('complete','same_meaning','all_conditions','speaker_clear'))):return
    if picture_limit is not None:
        return dict(start=0,end=end,selection_method='source_question_answer_v2',
                    reason='换镜前已独立总结原答，保留全部限制并重新验收',prefix_review=data,
                    guest_end_limit=picture_limit)
    return dict(start=0,end=end,selection_method='source_question_answer_v2',
                reason='原问答在后续疑点前独立结束，重新核对完整性及出处',prefix_review=data)


def after_handoff(rows):
    """Remove only the previous speaker's completed turn, never part of an answer."""
    for i in range(1,len(rows)-1):
        head=''.join(c['text'] for c in rows[:i])
        rest=''.join(c['text'] for c in rows[i:])
        if ('？' in head or '?' in head or len(head)>130
                or not re.search(r'(?:谢谢|感谢)(?:您|林总|林老师)(?:的)?(?:回答|解答|分享)?[。！!]$',head)
                or not re.match(r'(?:接下来|下面|然后)?下一位(?:投资者|网友|朋友|观众)',rest)
                or not re.search(r'[？?]',rest[:140]) or rows[i-1]['end']>rows[i]['start']
                or rows[-1]['end']-rows[i]['start']<MIN_SECONDS or transcript_integrity_error(rest)):
            continue
        return dict(start=i,end=len(rows)-1,selection_method='source_question_answer_v2',
                    reason='上一答已致谢，在主持人明确切换的下一问开始，保留全部原答')


def recover(cues, start, end, original, issues, digest, url, state, inventory, now, call, *, unit_only=False,picture_limit=None):
    """Recheck text, original timeline and stock for an independently proposed shorter answer."""
    from historical_sections import discovery_state, fingerprint, fresh
    if (not url or not re.fullmatch('[a-f0-9]{64}',digest or '') or not state.get('published')
            or not inventory.get('artifacts') or not 0<=now-inventory.get('updated_at',0)<10800
            or original.get('selection_method')!='source_question_answer_v2'
            or original.get('story_selection') or original.get('prefix_review') or original.get('field_dialogue')
            or (original.get('start'),original.get('end'))!=(0,end-start)
            or not 0<=start<end<len(cues)):
        return
    rows=cues[start:end+1]
    proposal=None
    if not unit_only:
        proposal=(before_handoff(rows,issues) or propose(rows,issues,call)) if issues else after_handoff(rows)
    if not proposal and not issues and picture_limit is not None:
        proposal=propose(rows,[],call,picture_limit=picture_limit)
    if not proposal:
        from answer_unit import independent
        proposal=independent(cues,start,end,call)
    if not proposal:return
    absolute=dict(proposal,start=start+proposal['start'],end=start+proposal['end'])
    ledger=discovery_state(state,inventory,time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(now)))
    if boundary_error(cues,absolute):return
    if not fresh(cues,absolute,digest,url,ledger,(),fingerprint):
        if not inventory.get('quality_gate_version'):return
        from transcript_retry import refresh_ledger
        text=''.join(c['text'] for c in cues[absolute['start']:absolute['end']+1])
        ledger=refresh_ledger(state,inventory,now,digest,text)
        if not fresh(cues,absolute,digest,url,ledger,(),fingerprint):return
    return proposal
