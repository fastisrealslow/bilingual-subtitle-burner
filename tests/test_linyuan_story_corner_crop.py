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


@pytest.mark.parametrize('mode',['daily','story','replay'])
@pytest.mark.parametrize('blocked',[True,False])
def test_shared_retry_uses_exact_source_and_final_checks(monkeypatch,tmp_path,mode,blocked):
    import cv2
    import json
    import produce_cn as pc
    import live_tracking
    calls=[]
    def extract(cmd,**kw):
        assert cmd[cmd.index('-i')+1]=='source'
        second=float(cmd[cmd.index('-ss')+1])
        assert 20<=second<75
        calls.append(second)
        Image.new('RGB',(1280,720),'#588088').save(cmd[-1])
    def ocr(paths):
        (tmp_path/'corner_ocr.json').write_text(json.dumps(dict(evidence=[
            dict(frame=i,text='合大',rect=[.63,.04,.66,.07],confidence=.99)
            for i in range(len(paths))])))
        return [(.9,0,1,.1)] if blocked and '.scene.' in paths[0].name else []
    face=(352,70,105,129)
    def identify(paths,*args,**kw):
        return paths[0],face,dict(engine='opencv_yunet_sface_cpu',cosine_score=.6,
                                 threshold=.363,sharpness=90,face_box=list(face))
    def proposal(box,w,h,marks,**kw):
        if marks:raise ValueError('原始像素中没有避开来源文字')
        return 0,0,976,548
    monkeypatch.setattr(pc.subprocess,'run',extract)
    monkeypatch.setattr(pc,'detect_corner_logos_in_images',ocr)
    monkeypatch.setattr(pc,'select_verified_cover_face',identify)
    monkeypatch.setattr(pc,'_local_face_models',lambda:('dummy','dummy'))
    monkeypatch.setattr(cv2,'FaceDetectorYN',type('D',(),{'create':lambda *a,**k:Detector([face])}))
    monkeypatch.setattr(live_tracking,'scene_cover_crop',proposal)
    out=tmp_path/'cover.jpg'
    def run():
        if mode=='replay':
            return pc.make_live_clip_cover('source',None,20,75,'','林园',out)
        return pc.make_new_video_cover('source',None,[(20,75)],'','林园',out,
            retained_only=True,allow_editorial_fallback=False,
            story_cues=[dict(start=20,end=75)] if mode=='story' else None)
    if blocked:
        with pytest.raises(pc.VisualQualityError):
            run()
        assert not out.exists()
    else:
        assert run()==('scene',None)
        proof=json.loads(Path(str(out)+'.proof.json').read_text())
        crop=proof['source_identity']['source_frame_crop']
        assert crop['source_interval']==[20,75] and crop['source_second'] in calls
        assert crop['corner_softening_boxes'] and proof['feed_safe_face']
    assert len(calls)==len(set(calls))==14


def test_gap_never_drops_fixed_text_or_credits_and_rereads_output():
    from story_corner_crop import caption_gap,check_caption_gap
    rows=[dict(frame=i,text=t,rect=(.32,.85,.65,.91),confidence=.98)
          for i,t in enumerate(['我是这样看的','当时投资这个行业','为什么这样做呢','未经授权禁止转载'])]
    fixed=[dict(frame=i,text='本场活动主办方',rect=(.32,.85,.65,.91),confidence=.98) for i in range(6)]
    assert caption_gap(rows,0) is rows
    assert caption_gap(rows+fixed,8)==[rows[-1]]+fixed
    assert caption_gap(rows[:2],8)==rows[:2]
    with pytest.raises(ValueError):
        check_caption_gap(np.zeros((540,960,3)),lambda *a,**k:([([], '仍有字幕', .9)],0))
