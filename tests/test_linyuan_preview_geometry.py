from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import source_picture_windows as w


def test_source_pixels_and_normalized_corner_marks():
    shape=(700,1280,3)
    assert w.has_room([300,110,210,350],shape,())
    assert not w.has_room([300,72,210,350],shape,())
    assert not w.has_room([300,110,210,350],shape,[(0,0,.5,.18)])
    assert w.has_room([300,110,210,350],shape,[(.75,0,1,.18)])
    assert not w.has_room([500,500,180,212],shape,())


def test_probe_same_interval_and_ocr_failure_is_optional(monkeypatch):
    calls=[]
    def sample(*args,**kw):
        calls.append((kw['offset'],args[-1],kw['marks']))
        return [(kw['offset']+1,True)]
    monkeypatch.setattr(w,'sample',sample)
    cues=[dict(start=1400,end=1430)]
    groups=[[dict(start=0,end=0)]]
    def run(probe):
        return w.try_sample(None,None,None,.4,2100,cues=cues,groups=groups,mark_probe=probe)
    seen=[]
    def probe(offset,length):
        seen.append((offset,length))
        return [(0,0,.3,.1)]
    assert run(probe)
    assert calls[0][:2]==seen[0] and calls[0][2]==((0,0,.3,.1),)
    assert run(lambda *_:1/0)
    assert calls[1]==(*seen[0],())
