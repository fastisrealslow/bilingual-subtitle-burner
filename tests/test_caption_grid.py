import numpy as np
import pytest
from source_caption_reframe import caption_grid,measured_footer,refit
from live_tracking import crop_box,check_guest_crop


def setup():
    rows=[dict(frame=i,image_height=720,confidence=.99,text=s,rect=[.25,(640+i%3)/720,.75,.94])
          for i,s in enumerate(['这是一段原始发言','企业经营有周期','考察它的经营情况','也要结合当时背景'])]
    m=measured_footer(rows,720)
    fixed=(.84,.80,.93,.93)
    marks=refit([(0,640/720-.015,1,1),fixed],m,[fixed])
    frame=np.full((720,1280,3),140,np.uint8)
    for x in range(330,890,44):
        frame[639:678,x:x+22]=0
        frame[642:675,x+3:x+19]=[45,169,246]
    return frame,[610,350,210,283],m,marks,[fixed]


def test_grid_saves_one_row_alignment_without_moving_face():
    f,face,m,marks,immutable=setup()
    revised,proof=caption_grid(f,face,m,marks,immutable)
    assert proof==dict(ocr_min=640,first_ink=642,original_edge=635,exclusive_edge=636,columns=[0,1280])
    assert revised[1]==immutable[0] and marks[0][1]*720==635
    box=crop_box(face,1280,720,680/752,revised,(680,752))
    check_guest_crop(box,face,[face])
    assert box[1]+box[3]<=636


def test_only_ink_in_the_locked_shot_can_reach_the_output():
    f,face,m,marks,fixed=setup()
    f[635,250:410]=[45,169,246]
    assert not caption_grid(f,face,m,marks,fixed)
    revised,proof=caption_grid(f,face,m,marks,fixed,(535,240,356,394))
    assert proof['columns'][0]>410 and proof['columns'][1]>891
    f[635,550:710]=[45,169,246]
    assert not caption_grid(f,face,m,marks,fixed,(535,240,356,394))


@pytest.mark.parametrize('case',['logo','too_low','missing','unknown','overlap','outline','already_clear'])
def test_reject(case):
    f,face,m,marks,immutable=setup()
    if case=='logo':immutable.extend(marks)
    if case=='too_low':face[3]+=3
    if case=='missing':f[:]=0
    if case=='unknown':marks=marks[1:]
    if case=='overlap':f[637,455:585]=[45,169,246]
    if case=='outline':f[639:642]=135
    if case=='already_clear':face[3]-=4
    assert not caption_grid(f,face,m,marks,immutable)
