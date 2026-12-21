from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import pytest
import editorial_policy as e

def test_archive():
    assert e.framing_hold(dict(render_mode='crop_delogo',resolution=dict(width=1920,height=778)))
    assert not e.framing_hold(dict(render_mode='crop',resolution=dict(width=1920,height=1080)))

def test_native(monkeypatch):
    import cv2,produce_cn as p
    class Cap:
        def __init__(self,path):self.rows=iter([1,2,None])
        def read(self):
            f=next(self.rows)
            return f is not None,f
        def release(self):pass
    monkeypatch.setattr(cv2,'VideoCapture',Cap)
    for top in (40,0):
        monkeypatch.setattr(p,'native_landscape_detector',lambda:lambda i:[[200,40 if i==1 else top,100,150]])
        if top:p.check_native_headroom('',1280,720)
        else:
            with pytest.raises(p.VisualQualityError):p.check_native_headroom('',1280,720)

def test_short(tmp_path):
    s='Dialogue: 0,0:00:01.00,0:00:04.00,Default,,0,0,0,,手游\nDialogue: 0,0:00:12.00,0:00:15.00,Default,,0,0,0,,茅台'
    (tmp_path/'a.ass').write_text(s)
    m=dict(duration_sec=23.78,subtitle_files=['a.ass'],subtitle_text_sha256=e.text_digest(e.ass_dialogue_text(s)))
    t='林园：手游和茅台'
    assert e.clip_navigation(t,t,m,tmp_path)=='00:01  手游\n00:12  茅台'
