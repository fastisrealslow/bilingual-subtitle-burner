"""One-character orthography proposal for a spoken share conversion question.

No share count is inferred. The primary transcript and the archive stay immutable.
The producer must bind the same PCM again, then select and review the new text.
"""
from copy import deepcopy
import hashlib
import json
import re
import wave

import editorial_policy as policy
import publishing_experiment as story
from audio_consensus import _pair
from editorial_evidence import sentences
from source_readback import _bounds, _spans

MONEY=r'[零〇一二三四五六七八九十百千万亿两0-9]+(?:点[零一二三四五六七八九0-9]+)?(?:块钱|元|块)'
QUESTION=re.compile(
    r'^(?:你|您)(?:最开始|当时|那时|起初|一开始)(?:用|拿)?(?P<amount>'+MONEY+r')(?P<action>买了|买入)[，,]?(?:呃|嗯)?[，,]?'
    r'(?P<company>[一-鿿]{2,8})[，,](?P<price>(?:那时候|那时|当时|每股)'+MONEY+r')[，,]'
    r'(?P<term>(?:那|这|那一共|一共)和多少股)(?:呢)?[？?]$')
CONFLICT=re.compile('金额|数字|数值|公司名|股票名|专名|实体|交易方向|否定|买卖|单位|时间|股价|矛盾|具体股数|风险|条件')
FILES=('batch_report.json','_tmp/cues_raw.json','_tmp/story_selection.json','_tmp/source_quality.json',
       '_tmp/asr_recheck.json','_tmp/asr_raw_chunks.json','_tmp/asr_cache.json')


def _plain(text):
    return re.sub(r'[，。？！,!?、\s]','',text)


def _heard(m,answer,rows,span,obs):
    i,j,extra=_bounds(rows,span)
    if extra or len(obs)!=2 or any(x['i']!=i or 'sentence_end' in x for x in obs):
        return False
    pair=_pair(obs,rows[i:j],round(rows[-1]['end']*16000))
    if not pair:
        return False
    needle=re.compile(re.escape(m['price']+m['term'].replace('和','合'))+r'呢?'+re.escape(_plain(answer)))
    # Bind both amounts, both actions and the response verbatim, except for
    # the optional spoken particle. The stock name is never rewritten.
    company=m['company']
    if re.search('不|没|未|无|买|卖|涨|跌|股数|[零〇一二三四五六七八九十百千万亿]',company):
        return False
    for window in pair:
        names=[]
        for decoder in ('sv','para'):
            reading=_plain(window[decoder])
            hits=list(needle.finditer(reading))
            if len(hits)!=1 or reading.count('合多少股')!=1 or reading.count(m['amount'])!=2:
                return False
            before=reading[:hits[0].start()]
            context=re.search(re.escape(m['amount']+m['action'])+r'(?:呃|嗯)?([一-鿿]{2,8})$',before)
            if not context or re.search('不|没|未|无|卖',before[-len(context[0])-2:]):
                return False
            names.append(context[1])
        # At least one recognizer in each window must retain the original
        # entity. A disagreement may not introduce a different trade or figure.
        if company not in names or any(len(n)!=len(company) or n[1:]!=company[1:]
                or re.search('不|没|未|无|买|卖|涨|跌|[零〇一二三四五六七八九十百千万亿]',n) for n in names):
            return False
    return True


def _edit(rows,selection,record,sha,pcm):
    text=''.join(row['text'] for row in rows)
    digest=policy.text_digest(text)
    proof=record['first']
    audit=record['independent']
    evidence=record['observations']
    if (sha!=record['source_sha256'] or evidence['sha']!=sha or evidence['pcm']!=pcm
            or any(not re.fullmatch('[a-f0-9]{64}',s) for s in (sha,pcm))
            or record['decision']!='unresolved' or record.get('readback_error')
            or record.get('readback_context') or evidence.get('unresolved_issue_indices')
            or any(r['transcript_sha256']!=digest for r in (record,proof,audit,evidence))
            or audit['passed'] is not True or audit['issues']!=[] or audit.get('invalid_issue_evidence')
            or audit['verdict']!='clear' or audit['model_verdict']!='clear'
            or audit['method']!='independent_cpu_text_plausibility' or audit['speaker']!='林园'
            or not audit['model_digest'] or not audit['model']
            or audit['model_digest']!=proof['review_model_digest'] or audit['model']!=proof['review_model']
            or proof['automatic_only'] is not True or proof['review_protocol']!=2
            or proof['evidence_protocol']!='source_sentence_ranges_v1'
            or proof['requires_audio_review'] is not True
            or policy.review_error(dict(proof,requires_audio_review=False))
            or selection['transcript_sha256']!=story.digest(text)
            or selection['kind']!='personal_story' or selection['version']!=story.VERSION
            or len(record['issues'])!=1 or record['issues']!=proof['audio_issues']):
        return
    item=record['issues'][0]
    q=item['quote']
    m=QUESTION.fullmatch(q)
    if (not m or proof['issues']!=[q] or proof['opening_quote']!=q or item['sentence_id']!=0
            or not text.startswith(q) or text.count(q)!=1 or text.count('和多少股')!=1
            or q!=selection['subject_quote'] or '和多少股' not in item['reason']
            or proof['issue_details']!=[item['reason']] or CONFLICT.search(item['reason'])):
        return
    answer=sentences(text)[1]
    if (not re.fullmatch('那?我(?:没注意|不记得|没算过)，(?:反正)?(?:就)?'+m['amount']+'全部买完了。',answer)
            or selection['event_quote']!=answer or selection['detail_quote'] not in text[len(q)+len(answer):]):
        return
    span=_spans(rows,[item])[0]
    if span!=(0,len(q)) or not _heard(m,answer,rows,span,evidence['obs']):
        return
    offset=q.index('和多少股')
    trial=deepcopy(rows)
    for k,row in enumerate(trial):
        if offset>=len(row['text']):
            offset-=len(row['text'])
            continue
        chars=row['caption_chars']
        if ''.join(x[0] for x in chars)!=row['text']:
            return
        ch,a,b=chars[offset]
        if ch!='和' or not row['start']<=a<b<=row['end']:
            return
        chars[offset]=['合',a,b]
        row['text']=row['text'][:offset]+'合'+row['text'][offset+1:]
        break
    new=''.join(r['text'] for r in trial)
    if new!=text.replace('和多少股','合多少股') or policy.transcript_integrity_error(new):
        return
    return trial,dict(cue=k,offset=offset,interval=[a,b],original='和',replacement='合',
                      original_digest=digest,revised_digest=policy.text_digest(new))


def _audio_identity(chunks,sha):
    if not chunks or any(r['source_video_sha256']!=sha for r in chunks):
        raise ValueError('原片与转写来源不一致')
    pcm,={r['source_pcm_sha256'] for r in chunks}
    return pcm


def _plan(cues,gap,sha,selection,record,pcm,slug,url):
    pick,=gap['picks']
    lo,hi=pick['start'],pick['end']
    if (type(lo) is not int or type(hi) is not int or not 0<=lo<hi<len(cues)
            or pick['selection_method']!='source_question_answer_v2'
            or story.digest(cues)!=gap['transcript_sha256']):
        raise ValueError('原始候选不匹配')
    result=_edit(cues[lo:hi+1],selection,record,sha,pcm)
    if not result:
        raise ValueError('原声折算问句证据不足')
    rows,edit=result
    revised=cues[:lo]+rows+cues[hi+1:]
    correction=dict(version=1,retry_of=slug,source_url=url,source_sha256=sha,pcm_sha256=pcm,
                    selection=selection,record=record,edit=edit,corrected_sha256=story.digest(revised))
    return correction,revised


def proposal(files,gap,sha):
    """Only a single unresolved question from the original failed run can retry."""
    try:
        batch,cues,review,source,record,chunks,cache=(files[k] for k in FILES)
        ctx=batch['source_context']
        failure,=batch['rejected']
        pick,=review['selected']
        if (gap.get('version')!=1 or 'correction' in gap or 'retry_of' in gap
                or not batch['slug'].startswith('ly-story-gap-') or batch['accepted']!=0
                or batch['selection_completed'] is not True or batch['retryable'] is not False
                or failure['category']!='asr_transcript' or failure['retryable'] is not False
                or failure['stage']!='part-quality' or failure['part']!=1
                or not failure['reason'].startswith('原话存在影响观点的识别歧义')
                or source['passed'] is not True or source['speaker']!='林园'
                or ctx['passed'] is not True or not ctx['source_url']
                or sha!=source['source_sha256'] or sha!=ctx['source_sha256']
                or cache['identity']['source_sha256']!=sha or cache['identity']['automatic_only'] is not True
                or review['selection_completed'] is not True or review['unresolved']!=[]
                or review['requested_profile']!=story.TREATMENT or review['candidates']!=gap['picks']
                or review['transcript_sha256']!=gap['transcript_sha256']
                or [{k:v for k,v in pick.items() if k!='story_selection'}]!=gap['picks']):
            return
        return _plan(cues,gap,sha,pick['story_selection'],record,_audio_identity(chunks,sha),
                     batch['slug'],ctx['source_url'])[0]
    except (ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError):
        return


def _verify_pcm(src,work,sha,pcm,observations):
    from number_readback import MODELS
    from source_readback import _session, _file_key, asr_args, policy as audio_policy
    src=src.resolve()
    identity=_file_key(src)
    _,wav,stamp,size,_cache=_session(work.resolve(),src,identity,sha,pcm,
        tuple(asr_args(audio_policy(sha))),tuple(sorted(MODELS.items())))
    with wave.open(str(wav)) as audio:
        for r in observations:
            if not 0<=r['lo']<r['hi']<=size:
                raise ValueError('复听时窗超出原声')
            audio.setpos(r['lo'])
            data=audio.readframes(r['hi']-r['lo'])
            if hashlib.sha256(data).hexdigest()!=r['hash']:
                raise ValueError('复听时窗与当前母片不匹配')
    if _file_key(src)!=identity or _file_key(wav)!=stamp:
        raise ValueError('复核期间原片已变化')


def apply(src,work,cues,gap,sha,url):
    """Bind the archived four reads to current audio. Never alter the raw cache."""
    proof=gap['correction']
    pcm=_audio_identity(json.loads((work/'asr_raw_chunks.json').read_text()),sha)
    expected,revised=_plan(cues,gap,sha,proof['selection'],proof['record'],pcm,gap['retry_of'],url)
    if story.digest(expected)!=story.digest(proof):
        raise ValueError('折算校对回执与原始转写不一致')
    _verify_pcm(src,work,sha,pcm,proof['record']['observations']['obs'])
    return revised
