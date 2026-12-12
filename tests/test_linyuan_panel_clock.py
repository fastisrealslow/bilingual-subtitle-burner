from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from source_panel_clock import clock,recurring

def test_stable_distinct_source_frames():
    a=(.63,.07,.72,.16)
    b=(.632,.072,.722,.166)
    assert not recurring({33:a,34:a,35:None})
    assert not recurring({33:a,34:a,35:(.58,.07,.68,.16)})
    assert recurring({33:a,34:a,35:b})==[(.63,.07,.722,.166)]

def test_vertical_anchor_and_time_syntax():
    pytest.importorskip('cv2')
    np=pytest.importorskip('numpy')
    frame=np.zeros((720,1484,3),dtype='uint8')
    def read(text='22:30',score=.96,shift=0,left=.715,top=.075):
        rect=[left,top,left+.03,top+.21]
        pts=[(x+shift,y) for x,y in [(226,56),(400,56),(400,132),(226,132)]]
        return clock(frame,[dict(rect=rect,confidence=.95,text='本期话题')],
                     lambda patch: ([(pts,text,score)],None))
    mark=read()
    assert .63<mark[0]<.64 and .72<mark[2]<.73
    assert read('22：29')==mark
    for q in ['22:65','24:30','2020','12:','22时','22:30分']:
        assert not read(q)
    assert not read(score=.82)
    assert not read(shift=-120)
    assert not read(left=.3)
    assert not read(top=.6)
