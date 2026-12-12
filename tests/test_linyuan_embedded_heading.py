from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from embedded_heading import frequent_boxes


def heading(i):
    return dict(frame=i,text='市场出现危机时投资不会错',confidence=.9893,rect=[.187,.666,.882,.697])


def test_mid_panel_text_needs_independent_frames():
    assert frequent_boxes([heading(i) for i in range(6)])==[(.187,.666,.882,.697)]
    assert not frequent_boxes([heading(0)]*10)
    assert not frequent_boxes([dict(heading(i),text=str(i)*10) for i in range(6)])


def clipped(i):
    return dict(frame=i,text='仓个云错',confidence=.617,rect=[.003,0,.641,.157])


def test_repeated_half_letters_touching_edge():
    assert frequent_boxes([clipped(i) for i in range(6)],clipped=True)==[(.003,0,.641,.157)]
    assert not frequent_boxes([clipped(i) for i in range(4)],clipped=True)
    assert not frequent_boxes([clipped(i) for i in range(6)])


@pytest.mark.parametrize('change',[dict(confidence=.4),dict(text='云'),
    dict(rect=[.01,.2,.7,.36]),dict(rect=[0,0,.13,.16]),dict(frame=None)])
def test_ignore_unconfirmed_edge(change):
    assert not frequent_boxes([dict(clipped(i),**change) for i in range(6)],clipped=True)
