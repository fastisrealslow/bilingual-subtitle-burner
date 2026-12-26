import sys
from pathlib import Path
import cv2
import numpy as np
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from story_window import physical_flag,check
from story_replay import task


@pytest.mark.parametrize('moves',[True,False])
def test_mic_does_not_suppress_a_subtitle(moves):
    samples=[]
    boxes=[]
    sub=[[70,294],[540,294],[540,316],[70,316]]
    for i in range(12):
        frame=np.zeros((376,640,3),np.uint8)
        j=i if moves else 0
        rect=((114+9*j,282),(88,42),j)
        cv2.fillConvexPoly(frame,cv2.boxPoints(rect).astype(np.int32),(0,0,255))
        samples.append(dict(frame=frame))
        boxes.append([cv2.boxPoints((rect[0],(68,23),rect[2])).tolist(),sub])
    evidence={}
    result=physical_flag(samples,boxes,evidence)
    assert bool(evidence)==moves
    assert result==([[sub]]*12 if moves else boxes)


def test_stage_requires_continuous_guest_in_core(tmp_path):
    path=tmp_path/'stage.mp4'
    sink=cv2.VideoWriter(str(path),cv2.VideoWriter_fourcc(*'mp4v'),2,(480,360))
    for i in range(24):sink.write(np.zeros((360,480,3),np.uint8))
    sink.release()
    def run(holes):
        samples=iter([[] if i in holes else [(110,55,140,200)] for i in range(24)])
        return check(path,(0,0,480,360),[],lambda frame:next(samples),stage=True)
    assert run({0,1,2,21,22,23})
    assert not run({12})
    assert not run({0,1,2,3,21,22,23})


def test_retry_uses_frozen_coordinates():
    slug='ly-story-replay-178a0342f9'
    assert task(slug+'-r2')==task(slug)
    with pytest.raises(ValueError):
        task(slug+'-invalid-r2')
