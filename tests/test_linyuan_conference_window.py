import cv2
import numpy as np
import story_window as window


def test_footer_crop_scales_and_does_not_remove_people_or_inpaint():
    for w,h in [(1280,720),(1920,1080),(1600,900)]:
        (x,y,a,b),zones=window.conference_window(w,h,[(.85,.84,.98,.96)])
        assert not zones and a>b and x<w/2<x+a<.85*w and .9*h<y+b<.94*h
        assert window.conference_window(w,h,[(.02,.82,.16,.94)])[0][0]>x
    for bad in [[],[(.5,.85,.67,.95)],[(.91,.09,.97,.16)],[(.89,.9,1.02,1)]]:
        assert not window.conference_window(1280,720,bad)
    assert not window.conference_window(720,1280,[(.86,.8,.94,.9)])


def test_full_track_and_strict_second_pass(tmp_path,monkeypatch):
    src=tmp_path/'source-sample.mp4'
    out=cv2.VideoWriter(str(src),cv2.VideoWriter_fourcc(*'mp4v'),2,(1280,720))
    for _ in range(24):out.write(np.full((720,1280,3),112,np.uint8))
    out.release()
    monkeypatch.setattr(window.subprocess,'run',lambda *a,**kw:None)
    def run(faces=((540,240,310,400),),text=False,mark=False):
        def logos(path,*,frames,strict):
            assert frames==12 and strict
            return [(.87,.90,.98,.96)] if path==src or mark else []
        return window.propose(tmp_path,dict(passed=True,source_sha256='a'*64),1280,720,0,12,
                              lambda:lambda frame:faces,lambda *a,**kw:text,logos)
    result=run()
    assert result['use_caption_footer'] and result['clean_video_filter'].startswith('crop=')
    assert result['native_context_proof']['fixed_camera_check']['people']==24
    assert not run(text=True)
    assert not run(mark=True)
    assert not run(((535,278,320,420),))
    assert not run(((540,240,310,400),(1040,350,80,100)))
