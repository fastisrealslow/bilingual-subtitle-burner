import sys
from pathlib import Path
import cv2
import numpy as np
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from story_motion import pair,recheck
from live_motion import VERSION

R=dict(x=0,y=0,width=480,height=300)
def detector(frame):
    return [(96,82,120,150)]


def test_pan_zoom_and_animated_footer_do_not_count():
    a=np.random.default_rng(87).integers(0,255,(360,480,3),dtype=np.uint8)
    a=cv2.GaussianBlur(a,(13,13),3)
    b=cv2.warpAffine(a,cv2.getRotationMatrix2D((188,120),0,1.008),(480,360))
    b[303:]=255
    assert not pair(a,b,detector,R)['moving']
    assert not pair(a,b,lambda f:[],R)['moving']
    assert not pair(a,b,lambda f:[(96,191,100,118)],R)['moving']
    assert not pair(a,b,lambda f:[(96 if f is a else 258,82,120,150)],R)['moving']


def test_photo_never_supplies_motion(tmp_path):
    path=tmp_path/'still.mp4'
    sink=cv2.VideoWriter(str(path),cv2.VideoWriter_fourcc(*'mp4v'),3,(480,360))
    a=np.random.default_rng(3).integers(0,255,(360,480,3),dtype=np.uint8)
    a=cv2.GaussianBlur(a,(9,9),2)
    for i in range(60):
        a[308:]=i%2*255
        sink.write(a)
    sink.release()
    original=dict(passed=False,version=VERSION,window=R,samples=[{}]*12)
    proof=recheck(path,R,detector,original)
    assert not proof['passed'] and proof['original']==original
    assert len(proof['samples'])==24
    with pytest.raises(ValueError):
        recheck(path,R,detector,dict(original,window={}))
