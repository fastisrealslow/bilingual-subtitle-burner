from pathlib import Path
import sys

import cv2
import numpy as np
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import produce_cn as producer
import story_window as window
import live_motion
import story_motion

CREDIT=[(.82,.01,.92,.09),(.82,.095,.92,.18)]


def test_measured_wide_layout_changes_with_source_and_keeps_two_seats():
    for w,h in [(1280,720),(1920,1080)]:
        (x,y,a,b),zones=window.measured_window(w,h,CREDIT)
        assert a%2==b%2==x%2==y%2==0 and abs(a-b*16/9)<2
        assert x<.14*w and x+a>.85*w and y+b<.81*h
        assert len(zones)==1
        l,t,c,d=zones[0]
        assert .72*w<l<.78*w and l+c>.92*w and t+d>.18*h
        left=window.measured_window(w,h,[(1-r,t,1-l,b) for l,t,r,b in CREDIT])
        assert left[0][0]>x and left[1][0][0]<w*.1
    for bad in [[(.2,.1,.8,.2)],[(.9,.2,.98,.5)],[(.8,.1,1.1,.2)]]:
        assert not window.measured_window(1280,720,bad)
    assert not window.measured_window(720,1280,[])


def test_unlisted_master_needs_clean_frame_and_interval(tmp_path,monkeypatch):
    src=tmp_path/'source-sample.mp4'
    sink=cv2.VideoWriter(str(src),cv2.VideoWriter_fourcc(*'mp4v'),2,(1280,720))
    for _ in range(24):sink.write(np.full((720,1280,3),112,np.uint8))
    sink.release()
    monkeypatch.setattr(window.subprocess,'run',lambda *a,**kw:None)
    source=dict(passed=True,source_sha256='3'*64)
    def attempt(face=(250,220,110,118),text=False,mark=False,end=12):
        def logos(path,*,frames,strict):
            assert frames==12 and strict
            return CREDIT if path==src or mark else []
        return window.propose(tmp_path,source,1280,720,0,end,lambda:lambda frame:[face],
                              lambda *a,**kw:text,logos)
    assert not attempt(text=True)
    assert not attempt(mark=True)
    assert not attempt(face=(980,60,85,85))
    assert not attempt(end=16)
    proof=attempt()['native_context_proof']
    assert proof['source_sha256']==source['source_sha256']
    assert proof['fixed_camera_check']['people']==24
    assert not proof['fixed_camera_check']['final_quality_approved']


def test_only_identified_native_story_may_recheck_off_center_motion(tmp_path,monkeypatch):
    monkeypatch.setenv('RUN_SLUG','ly-new-daily')
    monkeypatch.setattr(producer,'probe',lambda *a:'40')
    monkeypatch.setattr(producer.subprocess,'run',lambda *a,**kw:None)
    monkeypatch.setattr(producer,'_download_speaker_reference',lambda *a:None)
    verdict=dict(same_person_frames=list(range(1,6)),confidence=.9)
    monkeypatch.setattr(producer,'_local_identity_verdict',lambda *a,**kw:verdict)
    monkeypatch.setattr(producer,'_file_sha256',lambda *a:'1'*64)
    monkeypatch.setattr(producer,'native_landscape_detector',lambda:None)
    monkeypatch.setattr(live_motion,'verify_window',lambda *a:dict(passed=False))
    calls=[]
    def motion(*args):
        calls.append(True)
        return dict(passed=True,moving_by_third=[4,5,4])
    monkeypatch.setattr(story_motion,'recheck',motion)
    def verify(**opts):
        rect=dict(x=0,y=0,width=1280,height=720)
        return producer.verify_final_live_identity('sample',tmp_path,'林园',None,
            live_region=rect,identity_region=rect,**opts)
    with pytest.raises(producer.VisualQualityError):verify()
    assert verify(story_motion_review=True)['motion']['passed']
    verdict['same_person_frames']=[1,2,3,4]
    with pytest.raises(producer.VisualQualityError):verify(story_motion_review=True)
    assert len(calls)==1

