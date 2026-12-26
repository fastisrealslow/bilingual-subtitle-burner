import sys
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from story_corner_crop import clean_corner, exclusions

class Detector:
    def __init__(self,faces):
        self.faces=faces
    def setInputSize(self,size):
        assert size==(1280,720)
    def detect(self,bgr):
        return None,self.faces


def test_hard_logos_and_captions_are_still_excluded():
    logo=(.78,.04,.99,.14)
    rows=[dict(frame=0,text=t,rect=r,confidence=.99) for t,r in [
        ('微博',(.75,.07,.80,.11)),('频道',(.80,.07,.84,.11)),
        ('合大',(.62,.07,.66,.12)), ('原片字幕',(.33,.85,.67,.93))]]
    hard,minor=exclusions(rows,0,[logo],[logo])
    assert logo in hard and len(hard)==4 and len(minor)==1
    assert not exclusions(rows,2,[logo],[logo])[1]


def test_only_small_corner_changed_and_both_people_protected():
    source=Image.fromarray(np.random.default_rng(2).integers(0,255,(720,1280,3),dtype=np.uint8))
    face=(352,70,105,129)
    args=source,(0,0,976,548),[(.62,.07,.66,.12)],face
    view,boxes=clean_corner(*args,Detector([face]))
    assert len(boxes)==1 and view.size==(976,548)
    diff=np.any(np.asarray(source)[:548,:976]!=np.asarray(view),axis=2)
    assert diff.any()
    a,b,c,d=boxes[0]
    diff[b:d,a:c]=False
    assert not diff.any()
    for other in (None,[face,(801,80,80,130)]):
        with pytest.raises(ValueError):
            clean_corner(*args,Detector(other))


def test_retry_still_requires_a_scene_on_the_same_interval(monkeypatch,tmp_path):
    import produce_cn as pc
    calls=[]
    def attempt(src,start,end,*args,**kw):
        calls.append(kw.get('story_corner_retry'))
        assert (start,end)==(0,55) and kw['clean_scene_crop']
        assert kw['style']=='scene' and not kw['allow_editorial_fallback']
        raise pc.VisualQualityError('未能避开来源文字')
    monkeypatch.setattr(pc,'make_cover',attempt)
    with pytest.raises(pc.VisualQualityError):
        pc.make_new_video_cover('s',None,[(0,55)],'','林园',tmp_path/'test.jpg',
          retained_only=True,allow_editorial_fallback=False,story_cues=[dict(start=0,end=55)])
    assert calls==[None,True]

