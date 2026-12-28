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
