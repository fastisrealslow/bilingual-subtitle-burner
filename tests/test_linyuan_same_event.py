from pathlib import Path
import sys
import pytest
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from same_event import evidence,locate,select
from story_replay import task,select_ranges,digest


def test_unique_consistent_offset_required():
    pytest.importorskip('scipy.signal')
    a=np.random.default_rng(3).normal(0,150,5000)
    b=np.r_[np.zeros(490),a*.75,np.zeros(440)]
    proof=locate(a,b,20,rate=100)
    assert proof['start']==24.9 and len(proof['hits'])==10
    for bad in (np.r_[b,b],np.roll(b,1800),np.r_[b[:2600],np.zeros(52),b[2600:]],np.zeros_like(b)):
        with pytest.raises(ValueError):locate(a,bad,20,rate=100)


def test_alternate_needs_actual_cues_and_master():
    row=task('ly-story-replay-0e494a6351')
    report=dict(passed=True,source_sha256=row['sha'],duration_sec=2578)
    with pytest.raises(ValueError):select_ranges(row,report,row['url'],[],[])
    with pytest.raises(ValueError):select_ranges(row,dict(report,source_sha256=row['reference_sha']),row['url'],[],[])
    with pytest.raises(ValueError):select_ranges(row,report,'another',[],[])


def test_rebind_quotes_from_new_mother_only():
    parts=['您是从什么时候开始关注贵州茅台这家企业的？','我在十多年前就买过茅台的股票。',
           '当时去过几次公司，了解了它的产品和当时的销售情况。']
    text=''.join(parts)
    rows=[dict(start=i*10,end=(i+1)*10,text=t) for i,t in enumerate(parts)]
    span=dict(start=0,end=30,kind='company_case',text_sha=digest(text),
              quotes=[[text.index(q),text.index(q)+len(q)] for q in parts])
    r=evidence(rows,span,dict(start=4,end=34,hits=[[4,.91]]*10))
    other=[dict(c,start=c['start']+4,end=c['end']+4) for c in rows]
    other[1]['text']=other[1]['text'].replace('十多年','十几年')
    result=select(other,r)
    assert result['story_selection']['event_quote']==other[1]['text']
    assert result['story_selection']['transcript_sha256']!=span['text_sha']
    with pytest.raises(ValueError):select(other[:2],r)
    with pytest.raises(ValueError):select(other,dict(r,hits=[[5,.99]]*10))

