from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import qwen_asr_evidence as q


def chunks():
    return [dict(core_start=a,core_end=a+30,offset=627,duration=6,words=[
        dict(text=t,start=s,end=e) for t,s,e in zip('先你都怕你不怕',starts,ends)])
        for a,starts,ends in (
        (600,[629.48,629.72,629.8,629.96,630.52,630.6,630.6],
             [629.72,629.8,629.96,630.44,630.6,630.6,631.08]),
        (630,[629.48,629.72,629.8,630.04,630.52,630.6,630.68],
             [629.72,629.8,629.96,630.52,630.6,630.68,631.08]))]


def test_actual_field_story_boundary():
    pair=chunks()
    spans,proof=q.ownership_ranges(pair)
    assert spans==[(600,630.52),(630.52,660)]
    assert proof[0]['method']=='shared_crossing_word'
    assert ''.join(w['text'] for c,(a,b) in zip(pair,spans) for w in c['words']
                   if a<=w['start']<b)=='先你都怕你不怕'
    assert pair==chunks()


@pytest.mark.parametrize('index,key,value',[(5,'text','也'),(3,'text','敢'),
    (4,'start',630.53),(3,'end',630.14),(0,'start',629.12)])
def test_disagreement(index,key,value):
    a,b=chunks()
    b['words'][index][key]=value
    assert q.shared_crossing_word(a,b,630) is None


def test_ambiguous_repetition():
    pair=chunks()
    for chunk in pair:chunk['words'][2]['text']='怕'
    assert q.shared_crossing_word(*pair,630) is None
