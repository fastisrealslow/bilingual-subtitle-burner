import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import produce_cn as pc
from wide_dialogue import plan,corroborate


def face(score,tag,side=120):
    return score,(20,30,side,side),tag


def test_no_chain_no_host_no_background_face():
    def cosine(a,b):
        return -.01 if 'host' in (a,b) else .65
    guest=face(.42,'guest',54)
    host=face(-.08,'host',49)
    rows=[[face(.55,'left')],[guest,host],[face(.52,'right')],[host],[guest],[host,guest]]
    extra=corroborate(rows,cosine)
    assert set(extra)=={2,5} and extra[2]['anchors']==[1,3]
    for invalid in ([face(.39,'guest')],[face(.44,'guest',47)],[guest,face(.41,'other')],
                    [guest,host,host],[guest,face(.12,'possibly_same')]):
        assert not corroborate([rows[0],invalid,rows[2]],cosine)
    rows[2]=[face(.49,'right')]
    assert not corroborate(rows,cosine)
    rows[2]=[face(.8,'right',80)]
    assert not corroborate(rows,cosine)


def test_no_support_from_a_single_pose_or_identical_features():
    rows=[[face(.57,'a')],[face(.41,'b')],[face(.52,'c')]]
    assert not corroborate(rows,lambda a,b:1)
    assert not corroborate(rows,lambda a,b:.56)
    assert not corroborate(rows,lambda a,b:.53 if 'b' in (a,b) else .77)
    assert not corroborate(rows,lambda a,b:.67,.70)


def test_two_shot_preserves_width_and_requires_every_face(tmp_path):
    path=tmp_path/'preview.mp4'
    writer=cv2.VideoWriter(str(path),cv2.VideoWriter_fourcc(*'mp4v'),1,(1280,504))
    for _ in range(8):writer.write(np.full((504,1280,3),130,dtype=np.uint8))
    writer.release()
    single=[(410,100,125,152)]
    pair=[(210,100,90,116),(845,95,94,132)]
    def proposal(last):
        frames=iter([single,pair]*3+[single,last])
        return plan(path,1280,504,lambda:lambda f:next(frames))
    proof=proposal(pair)
    assert proof['canvas']==dict(width=1280,height=620)
    assert proof['pairs']==4 and proof['final_quality_approved'] is False
    assert proof['source_region']['height']==504
    for bad in ([],None,pair+single,[single[0],(750,2,90,118)],[(1111,65,180,260)]):
        with pytest.raises(ValueError):proposal(bad)
    with pytest.raises(ValueError):plan(path,1500,504,lambda:None)


def test_host_cut_can_retry_native_once_before_copy(monkeypatch):
    monkeypatch.setenv('LINYUAN_EDITORIAL_PROFILE','field-story-v1')
    monkeypatch.setenv('OUTPUT_LAYOUT','portrait')
    case=dict(W=1280,H=720,preselected_picks=[dict(start=0,end=2,story_selection={'kind':'company_case'})])
    calls=[]
    def render(**kw):
        calls.append(kw)
        if kw.get('_portrait_attempt'):
            kw['_picture_phase']['picture_started']=True
            raise ValueError('该镜头未核实林园，不能切换到其他人')
        return 'native'
    monkeypatch.setattr(pc,'_produce_one',render)
    assert pc._produce_with_layout_preference(**case)=='native'
    assert len(calls)==2 and calls[-1]==case


@pytest.mark.parametrize('obstruction', ['guest','caption','runtime'])
def test_only_guest_failure_after_all_native_checks_reaches_footer(monkeypatch,tmp_path,obstruction):
    import source_geometry,stage_context,live_tracking,presentation,wide_dialogue
    for k,v in [('LINYUAN_AUTOMATIC_ONLY','true'),('LINYUAN_EDITORIAL_PROFILE','baseline'),
                ('LINYUAN_LAYOUT_RELEASE','1')]:
        monkeypatch.setenv(k,v)
    monkeypatch.delenv('REPAIR_BVID',raising=False)
    monkeypatch.setattr(pc,'argument_record_for_render',lambda *a:{})
    monkeypatch.setattr(pc,'_download_speaker_reference',lambda *a:None)
    monkeypatch.setattr(pc,'_local_face_models',lambda:None)
    monkeypatch.setattr(stage_context,'plan',lambda *a,**k:None)
    monkeypatch.setattr(pc.subprocess,'run',lambda *a,**k:None)
    monkeypatch.setattr(source_geometry,'refine_native_crop',lambda src,vf,w,h,*a,**k:(vf,w,h,{}))
    monkeypatch.setattr(source_geometry,'landscape_crop_plan',
                        lambda *a,**k:(None,dict(reason='missing_or_multiple_faces')))
    monkeypatch.setattr(presentation,'verify_render',lambda *a,**k:None)
    monkeypatch.setattr(pc,'has_existing_subtitles',lambda *a,**k:obstruction=='caption')
    monkeypatch.setattr(pc,'detect_corner_logos',lambda *a,**k:[])
    monkeypatch.setattr(pc,'selected_native_clean_plan',lambda *a,**k:dict(
        clean_strategy='crop',clean_video_filter='crop=1280:504:0:0',
        clean_output_resolution=dict(width=1280,height=504)))
    monkeypatch.setattr(pc,'audio_card_live_crop',lambda *a:'verified')
    monkeypatch.setattr(pc,'selected_segment_exclusions',lambda *a:[])
    monkeypatch.setattr(live_tracking,'source_reference_samples',lambda *a:[])
    def track(*args,**kw):
        if obstruction=='runtime':raise RuntimeError('timeout')
        raise ValueError('该镜头未核实林园，不能切换到其他人')
    monkeypatch.setattr(live_tracking,'render_tracked',track)
    called=[]
    def propose(*args):
        called.append(args[1:3])
        return dict(pairs=2,samples=9)
    monkeypatch.setattr(wide_dialogue,'plan',propose)
    def reject(*args): raise pc.VisualQualityError('斜铺来源水印')
    monkeypatch.setattr(pc,'verify_review_tiled_source_marks',reject)
    with pytest.raises((RuntimeError,ValueError),match=dict(
            guest='斜铺来源水印',caption='该镜头未核实',runtime='timeout')[obstruction]):
        pc._produce_one(tmp_path/'video.mp4',tmp_path,tmp_path,
            [dict(start=50,end=85,text='对谈')],'林园','','',False,1280,720,'',
            preselected_picks=[dict(start=0,end=0)],require_live_video=True,
            source_report=dict(clean_strategy='audio_card',source_sha256='a'*64))
    assert called==([(1280,504)] if obstruction=='guest' else [])
