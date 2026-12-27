import sys
from pathlib import Path
import cv2
import numpy as np
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from story_window import check,window,propose
from story_replay import task


def test_layout_requires_exact_master_and_resolution():
    sha=task('ly-story-replay-63c96ad9e3')['sha']
    assert window(sha,1278,720)
    assert not window('0'*64,1278,720)
    assert not window(sha,1280,720)


@pytest.mark.parametrize('bad',[None,[],[(220,30,90,110)],[(32,35,70,100)],[(302,5,120,130)]])
def test_full_interval_and_corner_intersection(tmp_path,bad):
    path=tmp_path/'source-sample.mp4'
    sink=cv2.VideoWriter(str(path),cv2.VideoWriter_fourcc(*'mp4v'),2,(640,480))
    for i in range(24):sink.write(np.full((480,640,3),100,np.uint8))
    sink.release()
    crop=(0,0,600,480)
    zones=[(0,0,120,100)]
    good=[(220,30,90,110)]
    samples=iter([good]*19+[bad]*5)
    proof=check(path,crop,zones,lambda frame:next(samples))
    if bad==good:
        assert proof['people']==24 and proof['final_quality_approved'] is False
    else:
        assert not proof


def test_failed_source_never_authorizes_a_reframe(tmp_path):
    row=task('ly-story-replay-13e2c0dcae')
    assert not propose(tmp_path,dict(source_sha256=row['sha'],passed=False),1280,720,
                       0,60,None,None,None)



def test_interview_preserves_both_seats_and_stops_above_original_name_banner():
    row=task('ly-story-replay-13e2c0dcae')
    (x,y,w,h),zones=window(row['sha'],1280,720)
    assert x<=120 and x+w>=1120 and y+h<580
    assert h>=560 and abs(w-h*16/9)<2
    assert zones and window(row['sha'],1280,710) is None


@pytest.mark.parametrize('right,possible',[(.018,True),(.098,False)])
def test_only_fully_cropped_corner_marks_are_outside_the_repair_budget(right,possible):
    from story_window import measured_window
    marks=[(.001,.06,right,.09),(.135,.06,.18,.09),(.83,.06,.95,.11)]
    plan=measured_window(1600,900,marks)
    assert bool(plan) is possible
    if possible:
        (x,y,w,h),zones=plan
        assert len(zones)==2 and all(a<x+w and a+c>x for a,b,c,d in zones)
        assert x>right*1600 and sum(c*d for a,b,c,d in zones)<.05*1600*900
        assert measured_window(1600,900,marks+[(.31,.07,.42,.10)]) is None
