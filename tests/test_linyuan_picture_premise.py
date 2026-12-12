import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import keynote_proposals as k
from source_picture_windows import stable_groups


import pytest


@pytest.fixture(autouse=True)
def current_daily_policy(monkeypatch):
    monkeypatch.setattr(k.editorial,'CONTENT_POLICY','reference_v1')
    monkeypatch.setattr(k.editorial,'MIN_SECONDS',20)


def cues():
    texts=['茅台是消费品嘛，消费品呢还要。','这是产生大牛股的一种基因，是吧？',
           '还有一个就是我们说的，就是。','和人口有关，一健康医疗。',
           '嗯，至于很多会在短期内甚至超过很多茅','台的这个涨幅的啊，这种公司。',
           '应该会很多，包括我们说人工智能，','是不是？','新能源，这都是大的行业，它能改变我们','生活，都会出现。',
           '我们再来看其余的问题。']
    times=[(1.28,3.28),(4.96,8.08),(8.4,10),(11.52,13.36),(14.72,19.2),(19.2,21.92),
           (23.68,26.56),(27.2,27.36),(29.44,32.2),(32.2,33.4),(36.84,39.64)]
    return [dict(text=t,start=a,end=b) for t,(a,b) in zip(texts,times)]


def test_picture_retry_needs_both_the_premise_and_the_predicate():
    c=cues()
    samples=[(.64,False)]+[(1.88+1.25*i,True) for i in range(27)]
    groups=stable_groups(c,k.windows(c),samples,20,k.measured_request)
    assert len(groups)==1
    _,schema=k.measured_request(c,groups[0])
    assert schema['properties']['picks']['items']['enum']==['0-9']
    picks,errors=k.validate_measured(c,groups[0],schema,{'picks':['0-9']})
    assert not errors and [(x['start'],x['end']) for x in picks]==[(0,9)]


def test_no_borrowing_excluded_premise_or_predicate():
    c=cues()
    assert not k.measured_request(c,k.remaining_windows(c,[(0,0),(10,10)])[0])
    assert not k.measured_request(c,k.remaining_windows(c,[(6,10)])[0])
    assert not k.opening_error('我们还有一个就是行业选择的问题。')
    assert not k.opening_error('和大家交流一下今年的投资思路。')
    assert not k.pending_subject(c,0,9)
