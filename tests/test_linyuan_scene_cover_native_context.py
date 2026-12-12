"""A usable 1080p scene must not inherit a 632x470 portrait-body limitation."""
from pathlib import Path
import sys
import pytest
from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import produce_cn as P
import publishing_experiment as E


def test_ordinary_scene_uses_original_pixels_and_exact_absolute_source_interval(tmp_path,monkeypatch):
    original=tmp_path/'mother.jpg';tracked=tmp_path/'portrait-body.jpg'
    Image.new('RGB',(1920,1080),'#789798').save(original)
    Image.new('RGB',(632,470),'#789798').save(tracked)
    calls=[]
    def cover(src,start,end,title,speaker,out,**kw):
        calls.append((src,start,end,kw))
        # The old ordinary route fails this real native-size boundary.
        with Image.open(src) as image:
            if image.width<960 or image.height<540:
                raise P.VisualQualityError('现场封面原始像素不足')
        assert kw['clean_scene_crop'] and kw['video_filter']==''
        assert kw['preferred_time']==950 and not kw['allow_editorial_fallback']
    monkeypatch.setattr(P,'make_cover',cover)
    monkeypatch.setenv('LINYUAN_EDITORIAL_PROFILE','baseline')
    old,lo,hi,_=P.cover_sample_context(original,tracked,926,1038,'crop=632:470')
    with pytest.raises(P.VisualQualityError):cover(old,lo,hi,'原审核标题','林园',tmp_path/'old.jpg',
        clean_scene_crop=False,video_filter='',preferred_time=950,allow_editorial_fallback=False)
    style,reason=P.make_live_clip_cover(original,tracked,926,1038,'原审核标题','林园',tmp_path/'new.jpg',
        clean_filter='crop=632:470',preferred_time=950,allow_editorial_fallback=True)
    assert style=='scene' and reason is None
    assert calls[-1][0:3]==(original,926,1038)
    assert E.profile()=='baseline'  # Better cover does not invent a story experiment.


def test_automatic_failed_native_scene_uses_verified_editorial_relative_body_context(tmp_path,monkeypatch):
    calls=[]
    def cover(src,start,end,title,speaker,out,**kw):
        calls.append((src,start,end,kw))
        if kw['style']=='scene':raise P.VisualQualityError('原画存在无法避开的角标')
        assert kw['style']=='editorial' and not kw['clean_scene_crop']
        assert (src,start,end)==('tracked.mp4',0,112)
        assert kw['preferred_time'] is None and kw['video_filter']==''
    monkeypatch.setattr(P,'make_cover',cover)
    style,reason=P.make_live_clip_cover('mother.mp4','tracked.mp4',926,1038,'原标题','林园',tmp_path/'new.jpg',
        preferred_time=950,allow_editorial_fallback=True)
    assert style=='editorial' and '角标' in reason and len(calls)==2


def test_explicit_scene_failure_never_falls_back_or_changes_its_verdict(tmp_path,monkeypatch):
    calls=[]
    def cover(*a,**kw):
        calls.append(kw);raise P.VisualQualityError('人脸原始像素不足96')
    monkeypatch.setattr(P,'make_cover',cover)
    with pytest.raises(P.VisualQualityError,match='不足96'):
        P.make_live_clip_cover('mother.mp4','tracked.mp4',926,1038,'原标题','林园',tmp_path/'new.jpg')
    assert len(calls)==1 and calls[0]['clean_scene_crop']


def test_explicit_photo_keeps_existing_cleaned_body_context(tmp_path,monkeypatch):
    calls=[]
    monkeypatch.setattr(P,'make_cover',lambda *a,**kw:calls.append((a,kw)))
    assert P.make_live_clip_cover('mother.mp4','tracked.mp4',926,1038,'原标题','林园',tmp_path/'new.jpg',
        style='photo',preferred_time=950)==('photo',None)
    assert calls[0][0][:3]==('tracked.mp4',0,112)
    assert not calls[0][1]['clean_scene_crop'] and calls[0][1]['preferred_time'] is None


def test_new_video_tries_later_retained_segment_before_editorial(monkeypatch,tmp_path):
    attempts=[]
    def live(src,tracked,start,end,title,speaker,out,**options):
        attempts.append((start,end,options['style'],options['preferred_time']))
        if start==20:
            raise P.VisualQualityError('第一个选段有角标')
        return 'scene',None
    monkeypatch.setattr(P,'make_live_clip_cover',live)
    assert P.make_new_video_cover('video.mp4',None,[(20,45),(80,100)],'标题','林园',
        tmp_path/'cover.jpg',preferred_time=31)==('scene',None)
    assert attempts==[(20,45,'scene',31),(80,100,'scene',None)]


def test_new_video_reuses_verified_crop_before_text_fallback(monkeypatch,tmp_path):
    attempts=[]
    def live(src,tracked,start,end,title,speaker,out,**options):
        attempts.append((options['style'],start))
        if options['style']=='scene':
            raise P.VisualQualityError('原片角标挡住可用区域')
        return 'editorial',None
    def cleaned(src,start,end,title,speaker,out,**options):
        assert options['video_filter']=='crop=1280:720:80:0'
        assert options['clean_scene_crop'] and options['style']=='scene'
        attempts.append(('clean scene',start))
    monkeypatch.setattr(P,'make_live_clip_cover',live)
    monkeypatch.setattr(P,'make_cover',cleaned)
    assert P.make_new_video_cover('video.mp4',None,[(20,45),(80,100)],'标题','林园',
        tmp_path/'cover.jpg',clean_filter='crop=1280:720:80:0')==('scene',None)
    assert attempts==[('scene',20),('scene',80),('clean scene',20)]


def test_new_video_keeps_editorial_as_last_live_fallback(monkeypatch,tmp_path):
    attempts=[]
    def live(src,tracked,start,end,title,speaker,out,**options):
        attempts.append(options['style'])
        if options['style']=='scene':
            raise P.VisualQualityError('完整人脸无法保留')
        return 'editorial',None
    monkeypatch.setattr(P,'make_live_clip_cover',live)
    assert P.make_new_video_cover('video.mp4',None,[(20,45)],'标题','林园',
        tmp_path/'cover.jpg')==('editorial','完整人脸无法保留')
    assert attempts==['scene','editorial']


def test_new_video_recovers_from_adjacent_original_before_adding_text(monkeypatch,tmp_path):
    def retained(*args,**options):
        assert options['style']=='scene'
        raise P.VisualQualityError('人脸原始像素不足96')

    checked=[]
    def original(src,start,end,*args,**options):
        assert src=='original.mp4'
        assert options['style']=='scene' and options['clean_scene_crop']
        checked.append((start,end,options['adjacent_to']))

    monkeypatch.setattr(P,'make_live_clip_cover',retained)
    monkeypatch.setattr(P,'make_cover',original)
    assert P.make_new_video_cover('original.mp4','tracked.mp4',[(5,20)],'标题','林园',
        tmp_path/'cover.jpg',source_duration=23)==('scene',None)
    assert checked==[(0,5,(5,20))]


def test_reference_fallback_preserves_both_rejection_reasons(monkeypatch,tmp_path):
    def fail(*args,**options):
        raise P.VisualQualityError('人脸不足96' if options['style']=='scene' else '清晰度不足60')

    monkeypatch.setattr(P,'make_live_clip_cover',fail)
    with pytest.raises(P.VisualQualityError,match='人脸不足96.*清晰度不足60'):
        P.make_new_video_cover('original.mp4',None,[(5,20)],'标题','林园',tmp_path/'cover.jpg')


def test_optional_neighbor_errors_do_not_block_existing_editorial_cover(monkeypatch,tmp_path):
    def retained(*args,**options):
        if options['style']=='scene':
            raise P.VisualQualityError('选段无可用的现场帧')
        return 'editorial',None

    def broken(*args,**options):
        raise OSError('邻近抽帧失败')

    monkeypatch.setattr(P,'make_live_clip_cover',retained)
    monkeypatch.setattr(P,'make_cover',broken)
    style,reason=P.make_new_video_cover('original.mp4',None,[(5,20)],'标题','林园',
        tmp_path/'cover.jpg',source_duration=23)
    assert style=='editorial' and '邻近抽帧失败' in reason


def test_story_cover_tries_all_source_intervals_without_adding_a_title(monkeypatch,tmp_path):
    checked=[]

    def live(src,tracked,start,end,title,speaker,out,**options):
        assert src=='mother.mp4'
        checked.append((start,end,options['style']))
        raise P.VisualQualityError('原片现场封面无法避开角标')

    monkeypatch.setattr(P,'make_live_clip_cover',live)
    with pytest.raises(P.VisualQualityError,match='无法避开角标'):
        P.make_new_video_cover('mother.mp4',None,[(20,45),(80,100)],'标题','林园',
            tmp_path/'cover.jpg',allow_editorial_fallback=False)
    assert checked==[(20,45,'scene'),(80,100,'scene')]


def test_unsafe_black_border_is_a_cover_rejection_rather_than_a_job_error(monkeypatch,tmp_path):
    from cover_scene_geometry import border_exclusions
    import cover_scene_geometry
    def frame(cmd,**options):
        Image.new('RGB',(1280,720),'#8899aa').save(cmd[-1])

    def ocr(frames):
        (frames[0].parent/'corner_ocr.json').write_text('{"evidence":[]}')
        return []

    def reject(_):
        raise ValueError('持续黑区超过安全裁边范围')

    monkeypatch.setattr(P.subprocess,'run',frame)
    monkeypatch.setattr(P,'detect_corner_logos_in_images',ocr)
    monkeypatch.setattr(cover_scene_geometry,border_exclusions.__name__,reject)
    with pytest.raises(P.VisualQualityError,match='持续黑区超过安全裁边范围'):
        P.make_cover('mother.mp4',0,10,'标题','林园',tmp_path/'cover.jpg',
                     style='scene',clean_scene_crop=True)
