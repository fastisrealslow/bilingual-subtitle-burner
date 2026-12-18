from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import keynote_proposals as k


def test_two_unused_passages(monkeypatch):
    monkeypatch.setattr(k.editorial,'CONTENT_POLICY','reference_v1')
    word='我当年买过这家公司，看过产品后才作出这个选择。'
    cues=[dict(start=i*66,end=i*66+65,text=word) for i in range(10)]
    short=[dict(start=i,end=i) for i in (0,3,6,9)]
    for second in (False,True):
        diag={}
        calls=[]
        def read(prompt,schema):
            assert '每段120至330秒' in prompt and '每段20至330秒' not in prompt
            props=schema['properties']['picks']['items']['properties']
            a,=props['start']['enum']
            b,=props['end']['enum']
            calls.append((a,b))
            return dict(picks=[dict(start=a,end=b)] if second and len(calls)==2 else [])
        found=k.complete_gap_candidates(cues,short,read,diag)
        assert calls==[(1,2),(4,5)]
        assert bool(found)==second
        assert len(diag['complete_gap_attempts'])==2
