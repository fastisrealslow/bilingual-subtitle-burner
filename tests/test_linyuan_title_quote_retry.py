import sys,json,pytest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from title_quote_retry import retry_request,bind_response,CHECKS,review_source_quote_error
from title_rewrite import review_schema


def test_recheck_only_when_every_other_verdict_was_positive():
    units=['时间是怎么说的？','我记得那是春天的时候。']
    text=''.join(units)
    bad='提到当时的时间，原文“我记得...就是春天的时候”可以说明。'
    row=dict(a_analysis=dict(c_reason=bad),b_verdict=dict.fromkeys(CHECKS,True))
    row['b_verdict'].update(index=0,appeal=4)
    schema=review_schema(1)
    def run():
        return retry_request(json.dumps(dict(reviews=[row])),schema,text,units,[dict(content='审核全文')])
    query,form=run()
    assert 'd_source_id' in str(form) and 'd_source_id' not in str(schema)
    assert bad not in str(query)
    for key in CHECKS:
        row['b_verdict'][key]=False
        assert not run()
        row['b_verdict'][key]=True
    row['a_analysis']['c_reason']='原文“我记得那是春天的时候”支持当时的时间。'
    assert not run()


def test_quote_id_cannot_repair_a_negative_verdict_or_hide_false_words():
    units=['具体情况如何？','现在还没有做出决定。']
    def bind(i,extra=''):
        row=dict(a_analysis=dict(c_reason='这个说法忽略了尚未决定的前提。'+extra,d_source_id=i),
                 b_verdict=dict(source_supported=False))
        return json.loads(bind_response(json.dumps(dict(reviews=[row])),units))['reviews'][0]
    assert bind(1)['b_verdict']['source_supported'] is False
    assert units[1] in bind(1)['a_analysis']['c_reason']
    assert review_source_quote_error(bind(1,'原文“已经确认”')['a_analysis']['c_reason'],''.join(units))
    for i in (True,2,-1):
        with pytest.raises(ValueError):bind(i)
