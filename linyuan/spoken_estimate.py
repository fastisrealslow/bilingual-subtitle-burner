"""Provide repeated, approximate price evidence to a fresh reviewer only."""
import re

from audio_consensus import _pair
from source_readback import _bounds, _spans


PRICE = re.compile(r'[零〇一二两三四五六七八九十百千万亿几多来0-9]+(?:块钱?|元)')
OTHER = re.compile(r'百分点|百分之|[%％]|港币|美元|人民币|美金|[负点角毛分]|(?:不|没|非|未|别|无|错|否|倍|亏|至少|至多|以上|以下|不到|超过)')


def _compact(text):
    return re.sub(r'[\s，、。！,]', '', text)


def _connectors(text):
    # Preserve every syllable of numbers, units, direction and qualifications.
    return re.sub(r'(?<=[买卖]的)[话还和啊呃嗯](?=[一二两三四五六七八九十0-9])','',text)


def price_context(rows, proof, audit, obs):
    """Never pick one price, edit a subtitle or decide whether it is true."""
    if (not proof or proof.get('review_prompt_version')!=11
            or audit.get('verdict')!='clear' or audit.get('model_verdict')!='clear'
            or audit.get('passed') is not True or audit.get('issues')!=[]
            or audit.get('minor_issues') or audit.get('invalid_issue_evidence')):
        return
    items=proof.get('audio_issues') or []
    spans=_spans(rows, items)
    if len(spans)!=1 or spans[0] is None or type(items[0].get('sentence_id'))!=int:
        return
    why=items[0]['reason']
    quote=items[0]['quote']
    if (not re.search('金额|价[格位]|[买卖]入?价',why)
            or re.search('方向|币种|主体|否定|实体|单位|收益|比例|日期|年份|人名|公司名|量级|倍数',why)
            or OTHER.search(quote) or quote not in proof.get('reasoning_quote','')):
        return
    raw=_compact(quote)
    # Require an explicit estimate, same-unit repetitions, same direction,
    # and a final approximate value. Do not treat different orders as matches.
    marker=re.search('我记得|印象中|大概|大约|差不多',raw)
    prices=PRICE.findall(raw)
    if (not marker or not 2<=len(prices)<=5 or PRICE.search(raw[:marker.start()])
            or len({v[-1] for v in prices})!=1 or not re.search('[几多来]',prices[-1])):
        return
    tail=raw[marker.start():]
    verbs=set(re.findall('[买卖]',tail))
    if (len(verbs)!=1 or len(tail)>65 or not tail.endswith(('买的','卖的','买入','卖出'))
            or re.search('[0-9零〇一二两三四五六七八九十百千万亿]|[.．]',PRICE.sub('',tail))):
        return
    i,end,extra=_bounds(rows,spans[0])
    pair=_pair([r for r in obs if r.get('i')==i and r.get('sentence_end')==(end if extra else None)],
               rows[i:end],round(rows[-1]['end']*16000))
    if not pair:
        return
    samples=[]
    for r in pair:
        for k in ('sv','para'):
            read=_compact(r[k])
            if read.count(marker[0])!=1 or PRICE.findall(read)!=prices:
                return
            start=read.index(marker[0])
            if start<3 or read[start-3:start]!=raw[marker.start()-3:marker.start()]:
                return
            if not _connectors(read[start:]).startswith(_connectors(tail)):
                return
            samples.append(read)
    return dict(quote=quote,reason=why,readings=samples,spoken_prices=prices)


def price_in_copy(copy):
    return any(re.search(r'[\d零〇一二两三四五六七八九十百千万亿几多来]+(?:块|元)|每股|买入价|卖出价',
                         str(copy.get(key) or '')) for key in ('title','cover_title','desc'))
