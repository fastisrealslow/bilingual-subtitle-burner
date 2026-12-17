from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import live_motion
import landscape
import produce_cn
from historical_queue import followup_batch, task


def test_only_requeue_the_layout_failure():
    rows=[r for r in followup_batch() if r.get('previous_followup')]
    assert len(rows)==1
    r=rows[0]
    assert task(r['child'])['ranges']==task(r['previous_followup'])['ranges']
    assert not r.get('number_recheck')


def test_actual_delivery_rectangle_before_replacing_portrait(monkeypatch):
    spec=dict(live_region=dict(x=156,y=0,width=968,height=720),
              subtitle_region=dict(y=584))
    full=dict(window=spec['live_region'],passed=True)
    faces=dict(motion=full)
    measured=[]
    def verify(path,rect):
        measured.append(rect)
        return dict(window=rect,passed=False)
    monkeypatch.setattr(live_motion,'verify_window',verify)
    with pytest.raises(produce_cn.VisualQualityError,match='动作不足'):
        landscape.delivery_motion('target.mp4',spec,faces)
    assert measured==[dict(x=156,y=0,width=968,height=584)]
    assert faces['motion']==full
    monkeypatch.setattr(live_motion,'verify_window',lambda p,r:dict(window=r,passed=True))
    checked=landscape.delivery_motion('target.mp4',spec,faces)
    assert checked['motion']['window']==measured[0] and checked['full_window_motion']==full
