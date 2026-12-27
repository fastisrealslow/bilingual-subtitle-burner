import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import dialogue_roles
import field_framing as framing
import produce_cn as pc
from production_diagnostics import failure_category


def test_no_insert_requires_the_same_two_independent_anchors_and_verified_host():
    guest = (.68, (300, 80, 145, 170), 'guest')
    host = (.05, (120, 70, 111, 142), 'host')
    rows = [[host]] * 4 + [[guest, host]] * 2 + [[guest]] * 24
    def check(frames, opt=True):
        return dialogue_roles.classify(frames, 1, lambda a,b: .8 if a == b else .1,
                                       .45, allow_no_insert=opt)
    assert check(rows)['counts'] == dict(guest=24, participant=4, pair=2, insert=0)
    with pytest.raises(ValueError):
        check(rows, False)
    for bad in ([], [(.1, host[1], 'unknown')], [guest, host, host]):
        with pytest.raises(ValueError):
            check([bad] + rows[1:])
    for invalid in (rows[5:], rows[:19], rows*5, rows[:6] + [[]]*3 + rows[9:],
                    rows[:7]+[[]]+rows[8:11]+[[]]+rows[12:], rows[:6]+[[host]]*12+rows[18:]):
        with pytest.raises(ValueError):
            check(invalid)


def test_selected_lower_band_preserves_full_width_and_crop_budget(tmp_path):
    path = tmp_path / 'native-plan.json'
    def measure(row, **overrides):
        values = [0.0]*100
        values[row:row+2] = [.5, .6]
        proof = dict(passed=False, source_start=20, source_end=80, source_resolution=[1576,886],
                     reason='裁切后仍有持续原字幕或大标题', raw_row_coverage=values)
        path.write_text(json.dumps({**proof, **overrides}))
        return framing.lower_band_crop(path, 1576, 886, 20, 80)
    assert measure(73) == (1576, 622, 0, 0)
    assert measure(72) is None
    assert measure(90) is None
    assert measure(73, source_start=18) is None
    assert measure(73, passed=True) is None
    assert measure(73, reason='OCR实际抽帧不足') is None


def test_routing_scope():
    args = dict(report=dict(passed=True, source_sha256='a'*64), picks=[{}],
                story=True, speaker='林园', width=1576, height=886, live=True,
                review=False, portrait=False, repair=None, duration=45)
    assert framing.eligible(**args)
    for key, value in [('story', False), ('picks', [{},{}]), ('speaker','other'),
                       ('width',720), ('live',False), ('review',True), ('portrait',True),
                       ('repair','BV1'), ('duration',121), ('report',dict(passed=False))]:
        assert not framing.eligible(**{**args,key:value})
    assert failure_category('该镜头未核实林园，不能切换到其他人') == 'identity'


@pytest.mark.parametrize('case', ['pass','story','roles','marks','caption','logo','runtime','mismatch','truncated'])
def test_wide_before_portrait_only_after_native_checks(tmp_path, monkeypatch, case):
    import stage_context, source_geometry, presentation, wide_dialogue
    monkeypatch.setenv('LINYUAN_EDITORIAL_PROFILE','field-story-v1' if case=='story' else 'baseline')
    pick=dict(start=0,end=0,field_dialogue={'v':1})
    if case=='story':
        import story_window
        pick=dict(start=0,end=0,story_selection=dict(kind='personal_story'))
        monkeypatch.setattr(story_window,'propose',lambda *args:None)
        monkeypatch.setattr(pc,'make_new_video_cover',lambda *a,**kw: a[5].write_bytes(b'fixture'))
    for key in ('REPAIR_BVID','LINYUAN_LAYOUT_REVIEW'):
        monkeypatch.delenv(key,raising=False)
    monkeypatch.setattr(pc,'_argument_with_readback',lambda *a: {})
    monkeypatch.setattr(pc,'_download_speaker_reference',lambda *a: None)
    monkeypatch.setattr(pc,'_local_face_models',lambda: None)
    monkeypatch.setattr(stage_context,'plan',lambda *a,**k: None)
    monkeypatch.setattr(pc.subprocess,'run',lambda *a,**k: None)
    monkeypatch.setattr(source_geometry,'refine_native_crop',lambda src,vf,w,h,*a,**k:(vf,w,h,{}))
    monkeypatch.setattr(source_geometry,'landscape_crop_plan',
                        lambda *a,**k:(None,dict(reason='subject_crosses_crop')))
    monkeypatch.setattr(presentation,'verify_render',lambda *a,**k: None)
    monkeypatch.setattr(pc,'has_existing_subtitles',lambda *a,**k: case=='caption')
    monkeypatch.setattr(pc,'detect_corner_logos',lambda *a,**k: case=='logo')
    def clean(src,directory,w,h,start,end,**kwargs):
        if case=='story' and 'proposed_crop' not in kwargs:
            directory.mkdir()
            proof=dict(source_start=start, source_end=end, source_resolution=[w,h], passed=False,
                       reason='裁切后仍有持续原字幕或大标题', raw_row_coverage=[0]*78+[.6]*4+[0]*18)
            (directory/'native-plan.json').write_text(json.dumps(proof))
            return None
        if case=='story':
            assert kwargs==dict(proposed_crop=(1576,666,0,0),caption_footer=True)
        return dict(clean_strategy='crop',clean_video_filter='crop=1576:666:0:0',
                    clean_output_resolution=dict(width=1576,height=666))
    monkeypatch.setattr(pc,'selected_native_clean_plan',clean)
    calls=[]
    def plan(*a):
        calls.append('plan')
        return dict(samples=35 if case=='truncated' else 40,pairs=3)
    def roles(*a,**kw):
        calls.append('roles')
        assert kw['preview'] and kw['allow_no_insert'] and a[4]>=.45
        if case=='roles': raise ValueError('无法确认同场对谈者')
        if case=='runtime': raise RuntimeError('model unavailable')
        return dict(samples=35 if case=='truncated' else 40,scope='preview_1fps',counts=dict(pair=2 if case=='mismatch' else 3,insert=0))
    def marks(*a):
        calls.append('marks')
        if case=='marks': raise pc.VisualQualityError('斜铺来源水印')
    def stop(label):
        def fail(*a,**k):
            calls.append(label)
            raise RuntimeError(label)
        return fail
    monkeypatch.setattr(wide_dialogue,'plan',plan)
    monkeypatch.setattr(dialogue_roles,'audit',roles)
    monkeypatch.setattr(pc,'verify_review_tiled_source_marks',marks)
    monkeypatch.setattr(pc,'audio_card_live_crop',stop('portrait'))
    monkeypatch.setattr(pc,'copywrite_for_render',stop('copy'))
    monkeypatch.setattr(pc,'automatic_only',lambda:False)
    expected = {'pass':'copy','story':'copy','runtime':'model unavailable'}.get(case,'portrait')
    with pytest.raises(RuntimeError,match=expected):
        pc._produce_one(tmp_path/'video.mp4',tmp_path,tmp_path,[dict(start=30,end=70,text='访谈')],
            '林园','','',False,1576,886,'',preselected_picks=[pick],
            require_live_video=True,source_report=dict(clean_strategy='audio_card',source_sha256='a'*64,passed=True))
    dst=tmp_path/'dialogue-route.json'
    if case in ('caption','logo'):
        assert calls==['portrait'] and not dst.exists()
    else:
        record=json.loads(dst.read_text())
        assert record['selected'] == (case in ('pass','story'))
        assert record['final_quality_approved'] is False
        assert calls[:2]==['plan','roles']
        if case in ('pass','story'):
            assert calls==['plan','roles','marks','copy']
        if case in ('roles','mismatch','truncated'):
            assert calls==['plan','roles','portrait']


def test_independent_dialogue_never_skips_encoded_review(tmp_path,monkeypatch):
    monkeypatch.setattr(pc,'probe',lambda *a:40)
    monkeypatch.setattr(pc,'_download_speaker_reference',lambda *a:None)
    monkeypatch.setattr(pc,'_local_face_models',lambda:None)
    def audit(*a,**kw):
        assert kw.get('allow_no_insert') is True and not kw.get('preview')
        return dict(samples=500,fps=30)
    monkeypatch.setattr(dialogue_roles,'audit',audit)
    args = dict(dialogue_footer=True, independent_dialogue=True,
                identity_region=dict(x=0,y=0,width=1576,height=804))
    with pytest.raises(pc.VisualQualityError,match='原画复核区域'):
        pc.verify_final_live_identity('final',tmp_path,'林园','',**args)
    with pytest.raises(pc.VisualQualityError,match='时长不完整'):
        pc.verify_final_live_identity('final',tmp_path,'林园','',dialogue_region=dict(width=1576,height=668),**args)
