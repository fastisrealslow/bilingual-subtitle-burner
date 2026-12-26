from pathlib import Path
import sys
import cv2
import numpy as np
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from story_window import closeup_window,closeup_track

marks=[(.832,.057,.973,.115),(.886,.121,.973,.157),(.02,.8,.13,.89)]
face=[650,10,250,355,697,155,832,155,747,200,717,276,800,275]


def test_avoid_side_panels_and_leave_top_untouched():
    (x,y,w,h),zones,band=closeup_window(1280,720,marks)
    assert y==0 and x>=.13*1280 and h<.8*720
    assert len(zones)==1 and w>h+band and 80<band<100
    assert not closeup_window(1280,720,marks+[(.6,.06,.7,.16)])
    assert not closeup_window(1280,720,marks+[(.15,.5,.18,.65)])
    assert not closeup_window(640,360,marks)


@pytest.mark.parametrize('last',[face,[],[face[0],-1,*face[2:]],face[:4],
                                [1000,*face[1:]],face[:5]+[11]+face[6:]])
def test_band_never_repairs_missing_source_pixels(tmp_path,last):
    path=tmp_path/'frames.mp4'
    sink=cv2.VideoWriter(str(path),cv2.VideoWriter_fourcc(*'mp4v'),2,(1280,720))
    image=np.full((720,1280,3),110,np.uint8)
    for _ in range(24):sink.write(image)
    sink.release()
    crop,zones,band=closeup_window(1280,720,marks)
    detections=iter([[face]]*23+([[last]] if last else [[]]))
    proof=closeup_track(path,crop,zones,lambda f:next(detections),band)
    if last==face:
        assert proof['samples']==24 and proof['source_min_top_px']==10
        assert not proof['final_quality_approved']
    else:assert not proof



def test_two_line_corner_credit_includes_inner_icon_on_both_sides():
    for left in (False, True):
        boxes = [(1-r,t,1-l,b) for l,t,r,b in marks] if left else marks
        (_,_,w,h), [(a,b,c,d)], _ = closeup_window(1280,720,boxes)
        assert c*d <= .05*w*h
        assert (a < 992 < 1246 < a+c) if not left else (a < 34 < 288 < a+c)
        assert b < 34 < 113 < b+d
