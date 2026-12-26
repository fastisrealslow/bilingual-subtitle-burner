import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from dialogue_roles import classify,midpoints
from native_corner_recovery import proposal,eye_detail


class Detector:
    def __init__(self,*rows):
        self.rows=rows
    def setInputSize(self,size):
        self.size=size
    def detect(self,image):
        assert image.shape[1::-1]==self.size
        return True,self.rows


def corner(score=.75,detail=90,extra=(),second=(),size=200):
    frame=np.full((720,1280,3),100,np.uint8)
    frame[42:90,1010:1220]=230
    face=(520,155,size,230)
    badge=dict(frame=0,confidence=.97,rect=[.85,.055,.97,.12],text='微博视频号')
    found=proposal(frame,0,face,dict(cosine_score=score,sharpness=detail),
                   [badge,*extra],[],dict(active_crop=[0,0,1280,720]),Detector(face,*second))
    assert frame[50,1100,0]==230
    return found


def test_corner_native_pixels_and_proof():
    result,box,zones,proof=corner()
    assert result.size==(960,540) and box[2:]==result.size and zones
    assert proof['raw_face_detail']==90 and not proof['bounded_luminance_contrast']
    assert corner(detail=46)[3]['bounded_luminance_contrast']
    assert corner(detail=39) is None
    assert corner(score=.48) is None
    assert corner(score=.64,detail=54) is None
    assert corner(size=120,detail=54) is None
    assert corner(second=[(994,70,90,110)]) is None
    assert corner(extra=[dict(frame=1,text='未经授权禁止转载')]) is None
    assert corner(extra=[dict(frame=0,confidence=.9,text='@账号名称',rect=(.86,.03,.98,.09)),
                         dict(frame=1,confidence=.9,text='账号名称',rect=(.42,.40,.61,.52))]) is None
    assert corner(extra=[dict(frame=0,confidence=.97,text='原字幕',rect=(.40,.80,.60,.85))]) is None


def test_eye_detail_needs_both_eyes_and_one_matching_face():
    image=np.full((230,220,3),150,np.uint8)
    row=np.array([0,0,200,200,60,100,150,100])
    image[99:104,50:70]=20
    assert not eye_detail(image,row[:4],Detector(row))
    image[99:104,140:160]=20
    assert eye_detail(image,row[:4],Detector(row))>80
    assert not eye_detail(image,row[:4],Detector(row,row))


def interview():
    guest=(.68,(300,80,145,170),'guest')
    host=(.05,(120,70,111,142),'host')
    return [[host]]*4+[[guest,host]]*2+[[guest]]*8+[[]]*2+[[guest]]*14


def review(rows):
    return classify(rows,1,lambda a,b:.8 if a==b else .1,.45)


def test_audit_preserves_guest_host_and_insert_separately():
    result=review(interview())
    assert result['counts']==dict(guest=22,participant=4,pair=2,insert=2)
    assert result['roles'][-1]['end_frame']==30
    assert result['final_quality_approved'] is False
    assert midpoints(60)==[5,15,25,35,45,55]


@pytest.mark.parametrize('case',['opening','end','disjoint','long','host','unknown','pair','small','crowd'])
def test_unverified_roles_cannot_rescue_a_dialogue(case):
    rows=interview()
    if case=='opening':rows=[[]]+rows
    if case=='end':rows.append([])
    if case=='disjoint':rows[12]=[]
    if case=='long':rows[16]=[]
    if case=='host':rows[16:24]=rows[:4]*2
    if case=='unknown':rows[0]=[(.04,(20,20,130,149),'stranger')]
    if case=='pair':rows[5]=rows[6]
    if case=='small':rows[16]=[(.7,(20,20,51,59),'guest')]
    if case=='crowd':rows[16]=rows[4]+rows[0]
    with pytest.raises(ValueError):review(rows)

