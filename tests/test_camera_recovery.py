import sys
from pathlib import Path
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"linyuan"))
from live_tracking import crop_box, geometry_obstruction, avoid_overlays


def test_gap_between_two_zoom_levels():
    # The old 1.3x preset is too wide, but the face still fits in this corridor.
    face=(560,200,160,230)
    marks=[(0,0,444/1280,1),(836/1280,0,1,1)]
    crop=crop_box(face,1280,720,exclusions=marks)
    x,y,w,h=crop
    assert 444<=x and x+w<=836 and 316<=w and 235<=h
    assert y+.22*230<=200 and y+h>=432 and all(p%2==0 for p in crop)
    assert avoid_overlays(crop,face,1280,720,marks)==crop


@pytest.mark.parametrize("face,marks",[
    ((560,200,160,230),[(0,0,.48,1)]),
    ((560,32,160,230),[(0,0,.12,1)]),
    ((560,200,160,230),[(0,0,500/1280,1),(790/1280,0,1,1)]),
    ((560,200,160,230),[(0,0,1,.24)]),
])
def test_no_resize_or_padding_over_a_real_obstruction(face,marks):
    with pytest.raises(ValueError,match="来源角标无法避开"):
        crop_box(face,1280,720,exclusions=marks)


import camera_recovery as camera

def face(x=405,y=60,w=300,h=395):
    return (x,y,w,h,x+.3*w,y+.3*h,x+.7*w,y+.3*h,x+.5*w,y+.5*h,
            x+.3*w,y+.72*h,x+.7*w,y+.72*h)


def shots(groups=None, marks=None):
    if groups is None:groups=[[face()],[face(574,122,316,367)]]*13
    if marks is None:marks=[(.81,.03,.98,.13),(.88,.135,.98,.16)]
    return list(camera.windows(1280,720,marks,groups))


def test_preserve_both_camera_angles_and_top_pixels():
    assert shots()
    for (x,y,w,h),band,proof in shots():
        assert not proof['final_quality_approved']
        assert proof['people']==proof['samples']==26
        assert y==0 and x+w<=1280*.81 and x<=405 and x+w>=890
        assert 60+band>=395*.22 and 0<band<115 and 528<=h<590
        assert not any(i%2 for i in (x,y,w,h,band))


def test_no_extra_band_on_centered_face_and_mirror():
    assert shots([[face(450,133,260,305)]]*24,[(.03,.04,.16,.12)])
    assert all(not band and x>=.16*1280 for (x,y,w,h),band,_ in
               shots([[face(450,133,260,305)]]*24,[(.03,.04,.16,.12)]))


@pytest.mark.parametrize('bad',[[],[face(y=-1)],[face(x=945)],[face(h=538)],
    [face(x=420),face(x=1040,w=170)],[face()[:4]],[face(x=float("nan"))]])
def test_one_failed_camera_can_never_be_cropped_away(bad):
    assert not shots([[face()]]*24+[bad])


@pytest.mark.parametrize('mark',[(0,.01,1,.12),(.72,.02,.69,.04),(.3,.23,.65,.38),(.16,.42,.66,.75)])
def test_never_cover_a_face_or_crop_through_a_title(mark):
    assert not shots(marks=[(.81,.03,.96,.13),mark])


def test_retry_scope_does_not_include_text_or_identity():
    assert camera.recoverable(ValueError('整段取景预检：源 4.80s，原始画面不足以保留完整人脸及头顶余量'))
    for error in ['该镜头未核实林园，不能切换到其他人','原话存在影响观点的识别歧义','封面人物核验失败','字幕校验失败','任务超时']:
        assert not camera.recoverable(ValueError(error))
