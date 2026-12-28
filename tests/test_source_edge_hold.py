from pathlib import Path
import sys
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1] / "linyuan"))
from source_edge_hold import bottom_window


def sample(**kw):
    base=dict(face=[700,300,300,440,800,430,950,435,870,555,820,640,905,645,.95],
              previous=(300,56,880,656),size=(1280,720),marks=[(.1,0,.25,.05)],
              fps=15,frames=1050,n=513,used=0)
    base.update(kw)
    return bottom_window(**base)


def test_locked_scale_preserves_last_source_line():
    assert sample()==(300,64,880,656)
    assert sample(used=14)==sample()


@pytest.mark.parametrize('bad',[dict(previous=None),dict(n=0),dict(n=1036),dict(used=15),
    dict(frames=600,used=12),dict(marks=[(.73,.97,.80,1.)]),
    dict(previous=(300,0,880,656)),dict(previous=(300,64,680,656))])
def test_forbidden_window(bad):
    assert sample(**bad) is None


@pytest.mark.parametrize('index,value',[(3,500),(3,395),(14,.4),(1,64),(2,70),(4,34),
                                        (12,114),(13,699),(9,710),(7,float('nan'))])
def test_all_landmarks_still_required(index,value):
    f=[700,300,300,440,800,430,950,435,870,555,820,640,905,645,.95]
    f[index]=value
    assert not sample(face=f)


def test_only_stable_large_guest_preserves_native_pixels():
    from source_edge_hold import proposal
    data=[dict(status='not_excluded',face=(720,250,280,400)) for _ in range(12)]
    (x,y,w,h),(a,b)=proposal(data,1280,720)
    assert x<712 and x+w>1008 and 0<y<150 and y+h==720
    assert 384<=a<=680 and 510<=b<=612 and abs(w/h-a/b)<.005
    assert not proposal(data[:-1],1280,720)
    data[1]['face']=(300,250,280,400)
    assert not proposal(data,1280,720)
    data[1]=dict(status='identity_inconclusive')
    assert not proposal(data,1280,720)


def test_edge_exception_cannot_hide_another_participant():
    from live_tracking import check_guest_crop
    guest=[700,300,300,440]
    crop=(600,64,540,656)
    with pytest.raises(ValueError):
        check_guest_crop(crop,guest,[guest])
    with pytest.raises(ValueError):
        check_guest_crop(crop,guest,[guest,[534,200,110,200]],measured_edge=720)
    with pytest.raises(ValueError):
        check_guest_crop((600,62,540,656),guest,[guest],measured_edge=720)
    check_guest_crop(crop,guest,[guest],measured_edge=720)
