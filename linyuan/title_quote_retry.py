"""Repeat a malformed citation review once, never turn a veto into approval."""
from copy import deepcopy
import json

from title_rewrite import CHECKS, compact, review_source_quote_error


def retry_request(raw, schema, transcript, units, messages):
    if ''.join(units)!=transcript or not units:return
    try:
        n=schema['properties']['reviews']['minItems']
        rows=json.loads(raw)['reviews']
        if (not isinstance(rows,list) or len(rows)!=n or
                sorted(row['b_verdict']['index'] for row in rows)!=list(range(n))):return
        for row in rows:
            verdict=row['b_verdict']
            if (any(verdict[k] is not True for k in CHECKS)
                    or type(verdict['appeal'])!=int or not 3<=verdict['appeal']<=5
                    or not review_source_quote_error(row['a_analysis']['c_reason'],transcript)):
                return
    except (KeyError,IndexError,TypeError,ValueError):return
    # All sentences are available. Do not tell the reviewer which speaker,
    # evidence or verdict to choose. Keep the first response for inspection.
    revised=deepcopy(schema)
    analysis=revised['properties']['reviews']['items']['properties']['a_analysis']
    analysis['properties']['d_source_id']=dict(type='integer',minimum=0,maximum=len(units)-1)
    analysis['required'].append('d_source_id')
    query=deepcopy(messages)
    query[-1]['content']+=(
        '\n独立逐项核对，不参考之前任何结果。每一项在 d_source_id 填最相关的完整字幕编号，'
        '由程序逐字引用该句。c_reason 保留候选短语并用自己的话分析它与该句及上下文是否一致。'
        '直接引述原声只使用编号，不自行抄写或用省略号连接不同句。'
        '不能确认或有相反证据仍须判相应项为 false。')
    return query,revised


def bind_response(raw,units):
    data=json.loads(raw)
    for row in data['reviews']:
        analysis=row['a_analysis']
        i=analysis['d_source_id']
        why=analysis['c_reason']
        if (type(i)!=int or not 0<=i<len(units) or len(compact(units[i]))<3
                or not isinstance(why,str) or len(compact(why))<12):
            raise ValueError('复核依据编号或说明无效')
        # Keep any model-authored quote verbatim for the regular checker.
        analysis['c_reason']=why+'。核对字幕第'+str(i)+'句，原文“'+units[i]+'”'
    return json.dumps(data,ensure_ascii=False)
