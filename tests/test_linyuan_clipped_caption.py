from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from source_caption_reframe import clipped_caption


def test_lower_crop_edge_intersects_source_caption():
    rows = [dict(text=t,confidence=.99,frame=i,rect=[.15,.734,.85,.777])
            for i,t in enumerate(['这是市场的规律','从过去的历史来看','大家对行业的认识'])]
    proof = dict(passed=True, first_crop=[4,478,646,480])
    assert clipped_caption(rows,proof,1280)
    assert not clipped_caption(rows[:2],proof,1280)
    assert not clipped_caption([dict(r,frame=1) for r in rows],proof,1280)
    assert not clipped_caption([dict(r,text='固定背景文字') for r in rows],proof,1280)
    for y in [420,457,480+100]:
        safe = dict(passed=True,first_crop=[4,y,646,480])
        assert not clipped_caption(rows,safe,1280)
        assert clipped_caption(rows,dict(safe,last_crop=proof['first_crop']),1280)
