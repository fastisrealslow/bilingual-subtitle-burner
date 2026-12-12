from pathlib import Path
import sys
sys.path.append(str(Path(__file__).resolve().parents[1]/'linyuan'))
import produce_cn as producer
from live_tracking import geometry_obstruction, crop_box


def credit(left=.584,top=.03,text='视频来源：2021红周刊投资峰'):
    return dict(frame=0,text=text,confidence=.95,rect=[left,top,.97,.118])


def test_right_credit_limited_to_crop_not_final_review():
    rows=[credit()]
    strict=producer.source_edge_text_exclusions(rows)
    assert strict and all(r[:3]==(0,0,1) for r in strict)
    marks=producer.source_edge_text_exclusions(rows,shot_crop=True)
    assert len(marks)==1 and .56<marks[0][0]<.57 and marks[0][1:3]==(0,1)
    face=[534.28,162.09,254.11,332.16]
    assert geometry_obstruction(face,1920,1080,strict)
    assert not geometry_obstruction(face,1920,1080,marks)
    x,y,w,h=crop_box(face,1920,1080,exclusions=marks)
    assert x+w<=marks[0][0]*1920
    assert geometry_obstruction([1043,202,249,287],1920,1080,marks)


def test_uncertain_clipped_or_centered_headers_keep_conservative_band():
    for row in (credit(left=.41),credit(top=0),credit(text='投资有风险入市需谨慎')):
        marks=producer.source_edge_text_exclusions([row],shot_crop=True)
        assert any(m[:3]==(0,0,1) for m in marks)


def test_short_right_credit_remains_excluded_when_split():
    marks=producer.source_edge_text_exclusions([dict(credit(text='视频来源：2021红'),rect=[.59,.05,.81,.1])],shot_crop=True)
    assert marks and marks[0][0]<.59 and marks[0][2]==1 and marks[0][3]>.1
