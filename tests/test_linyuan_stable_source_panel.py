from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from stable_source_panel import candidate,exclusion


def test_panel_consensus_requires_all_six_frames():
    pytest.importorskip('cv2')
    np=pytest.importorskip('numpy')
    def frame(shift=0,colour=(20,15,220),left=False):
        f=np.zeros((720,960,3),np.uint8)
        f[10:85,720-shift:960-shift]=245
        f[24:75,730-shift:948-shift:5]=colour
        return candidate(f[:,::-1] if left else f)
    sample=frame()
    assert sample is not None
    evidence=dict.fromkeys(range(6),sample)
    assert exclusion(evidence)==[(.735,0,1,85/720+.015)]
    assert exclusion(dict.fromkeys(range(6),frame(left=True)))[0][0]==0
    assert not exclusion(dict.fromkeys(range(5),sample))
    for other in [None,frame(shift=6),frame(colour=(220,20,15)),frame(colour=(0,0,100))]:
        assert not exclusion({**evidence,3:other})
    assert frame(colour=(255,255,255)) is None
