"""Check the two-minute preference separately from actual delivery evidence."""
import sys
from pathlib import Path

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'linyuan'))
import source_selection as selection
import keynote_proposals as keynote
from visual_selection import candidate_order
from mother_yield import clip_mix


@pytest.fixture(autouse=True)
def current_policy(monkeypatch):
    monkeypatch.setattr(selection.editorial,'CONTENT_POLICY','reference_v1')
    monkeypatch.setattr(selection.editorial,'MIN_SECONDS',20)


def interview():
    return [dict(start=0,end=8,text='您对医药股有什么判断？'),
            dict(start=8,end=65,text='人口老龄化让医药需求持续增加，所以我一直看好这些企业。'),
            dict(start=65,end=71,text='那您怎么判断医药股的风险呢？'),
            dict(start=71,end=125,text='医药行业也要看价格，价格过高会影响长期回报。')]


def test_followup_preserves_short_choices():
    cues=interview()
    def spans(flag):
        return {(p['start'],p['end']) for p in selection.select(
            cues,limit=None,whole_source=True,prefer_complete=flag)}
    assert (0,3) not in spans(False)
    assert spans(True)==spans(False)|{(0,3)}
    for question in ['您看好医药行业吗？','那您对医药和科技股怎么看？','另外您对医药怎么看？']:
        cues[2]['text']=question
        assert (0,3) not in spans(True)


def test_preview_risk_precedes_length_then_original_rank():
    picks=[dict(editorial_rank=i) for i in range(4)]
    rows=[[dict(status=s)] for s in ('possible','possible','risk','possible')]
    assert candidate_order(picks,rows)==[0,1,3,2]
    assert candidate_order(picks,rows,complete=[False,True,True,True])==[1,3,0,2]


def test_only_disjoint_continuous_gap_and_one_read():
    cues=interview()+[dict(start=125,end=195,text='我当年买过这家公司，看过产品后才作出这个选择。'),
                      dict(start=195,end=260,text='因为产品需求稳定，我们一直持有。')]
    calls=[]
    def read(prompt,schema):
        calls.append(prompt)
        return dict(picks=[dict(start=4,end=5)])
    picks=[dict(start=0,end=1),dict(start=2,end=3)]
    result=keynote.complete_gap_candidates(cues,picks,read,{})
    assert [(r['start'],r['end']) for r in result]==[(4,5)]
    assert len(calls)==1 and '医药股' not in calls[0]
    assert not keynote.complete_gap_candidates(cues,result,read,{})
    assert not keynote.complete_gap_candidates(cues,[dict(start=2,end=4)],read,{})
    assert len(calls)==1
    diag={}
    assert not keynote.complete_gap_candidates(cues,picks,lambda *a:1/0,diag)
    assert diag['complete_gap']['error']=='ZeroDivisionError'


def test_mix_boundary_duplicates_unknowns():
    def row(k,seconds):
        return dict(accepted_files=[dict(sha256=k,duration_sec=seconds)])
    assert not clip_mix([])['achieved']
    rows=[row('a',120),row('a',120),row('b',121),row('c',180),row('d',119.999),row('e',None)]
    stats=clip_mix(rows)
    assert stats['accepted']==5 and stats['share']==.6 and stats['achieved']
    assert stats['unknown_or_conflicting']==1
    assert not clip_mix(rows+[row('a',119)])['achieved']


def test_real_keynote_two_complete_chapters_before_short_fallback():
    import json
    cues=json.loads((Path(__file__).parent/'fixtures/linyuan_keynote_topic_questions.json').read_text())['cues']
    picks=selection.select(cues,limit=None,whole_source=True,prefer_complete=True)
    seconds=[round(cues[p['end']]['end']-cues[p['start']]['start'],2) for p in picks]
    assert seconds==[178.08,111.68,138.24]
    order=candidate_order(picks,[[] for _ in picks],complete=[v>=120 for v in seconds])
    assert all(seconds[i]>=120 for i in order[:2])
    assert seconds[order[2]]==111.68
