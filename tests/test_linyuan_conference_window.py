import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"linyuan"))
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


def test_mother_crop_rejection_reaches_a_fresh_story_interval(monkeypatch,tmp_path,capsys):
    import pytest, presentation, publishing_experiment as exp, source_geometry, produce_cn as p
    monkeypatch.setattr(exp,'profile',lambda:exp.TREATMENT)
    monkeypatch.setattr(exp,'company_subject_error',lambda x:None)
    monkeypatch.delenv('LINYUAN_LAYOUT_REVIEW',raising=False)
    for name in ('make_new_video_cover','_download_speaker_reference','_file_sha256','argument_record_for_render'):
        monkeypatch.setattr(p,name,lambda *a,**k:None)
    monkeypatch.setattr(p.subprocess,'run',lambda *a,**k:None)
    monkeypatch.setattr(source_geometry,'refine_native_crop',lambda src,vf,w,h,*a,**k:(vf,w,h,{}))
    monkeypatch.setattr(source_geometry,'landscape_crop_plan',lambda *a,**k:(None,{}))
    monkeypatch.setattr(presentation,'verify_render',lambda *a,**k:None)
    monkeypatch.setattr(p,'has_existing_subtitles',lambda *a,**k:False)
    monkeypatch.setattr(p,'detect_corner_logos',lambda *a,**k:[])
    class Rechecked(Exception):pass
    def check(src,directory,report,w,h,lo,hi,*args):
        assert (src,w,h,lo,hi)==(tmp_path/'raw.mp4',1280,720,8,47)
        raise Rechecked()
    monkeypatch.setattr(window,'fresh_interval',check)
    def run():
        p._produce_one(tmp_path/'raw.mp4',tmp_path,tmp_path,[dict(start=8,end=47,text='完整原始问答')],
            '林园','','',False,1280,720,'',preselected_picks=[dict(start=0,end=0,story_selection={'kind':'trial'})],
            source_report=dict(passed=True,source_sha256='2'*64,clean_strategy='crop',
                               clean_output_resolution=dict(width=1280,height=570)),require_live_video=True)

    with pytest.raises(Rechecked):run()
    monkeypatch.setattr(window,'fresh_interval',lambda *a:None)
    monkeypatch.setattr(p,'reviewed_source_live_crop',lambda *a:None)
    monkeypatch.setattr(p,'_local_face_models',lambda:None)
    # This synthetic rejected preview has no decoded frames or model files.
    # Exercise the real wide-dialogue rejection without loading a face model.
    monkeypatch.setattr(p,'native_landscape_detector',lambda:lambda frame:[])
    monkeypatch.setattr(p,'audio_card_live_crop',lambda *a:None)
    with pytest.raises(p.VisualQualityError,match='禁用音频卡'):run()
    assert f'strategy=audio_card output={p.AUDIO_CARD_WIDTH}x{p.AUDIO_CARD_HEIGHT}' in capsys.readouterr().out


def test_retry_suffix_never_overrides_a_source_or_interval():
    import pytest,story_replay as replay
    import json
    rows=json.loads(Path(replay.__file__).with_name('story_replay_queue.json').read_text())
    for key,row in rows.items():
        assert replay.task(key+'-r4')==row
        if len(row['ranges'])==2:
            assert replay.task(key+'-p2-r4')['ranges']==row['ranges'][1:]
        with pytest.raises(ValueError):replay.task(key+'-p3-r4')
