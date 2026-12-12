"""Bad source geometry must not consume the bounded CPU copy budget."""
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import produce_cn as p
import live_tracking
import transcript_audit


@pytest.mark.parametrize('failure', ['no_crop', 'source_overlay', 'face_or_crop', 'final_window', 'static_window',
                                   'repaired_corner', 'unclean_repair', 'moving_corner', 'combined', 'still_dirty', 'same_corner', 'caption_ok', 'caption_dirty', 'caption_static', None])
@pytest.mark.parametrize('automatic',[False,True])
def test_actual_window_is_checked_before_any_title_request(monkeypatch, tmp_path, failure, automatic):
    monkeypatch.setenv('LINYUAN_STATIC_CORNER_REPAIR','1')
    monkeypatch.setattr(p,'automatic_only',lambda:automatic)
    calls = []
    def audit(text,speaker,model,call,path):
        assert text=='完整来源原话' and speaker=='林园'
        assert path==tmp_path/'transcript_audit.json'
        calls.append('independent ASR audit')
        return dict(passed=True,issues=[],audio_verified=False)
    monkeypatch.setattr(transcript_audit,'review',audit)
    monkeypatch.setattr(p, 'argument_record_for_render', lambda *a: {})
    monkeypatch.setattr(p, 'selected_native_clean_plan', lambda *a: None)
    monkeypatch.setattr(p, 'reviewed_source_live_crop',
                        lambda *a: None if failure == 'no_crop' else 'crop=632:470:0:0')
    monkeypatch.setattr(p, 'audio_card_live_crop', lambda *a: None)
    monkeypatch.setattr(p, '_render_clean_preview', lambda *a, **k: tmp_path / 'preview.mp4')
    monkeypatch.setattr(p, 'detect_corner_logos',
                        lambda *a, **k: ['source logo'] if failure == 'source_overlay' else [])
    monkeypatch.setattr(p, '_download_speaker_reference', lambda *a: tmp_path / 'reference.jpg')
    monkeypatch.setattr(p, '_local_face_models', lambda: ('detector', 'recognizer'))
    def exclusions(*args):
        if str(failure).startswith('caption_'):
            args[-1].extend(dict(frame=i,confidence=.96,rect=[.2,.64,.8,.68],
                text='标识固定' if failure=='caption_static' else text)
                for i,text in enumerate(['资本市场','经济发展','医疗行业']))
        return []
    monkeypatch.setattr(p, 'selected_segment_exclusions', exclusions)

    def track(source, start, duration, output, *args, **kwargs):
        assert (start, duration) == (120, 180)
        if 'caption-repair' in output.name:
            assert kwargs['exclusions']==[(0,.634,1,.686)]
        calls.append('actual moving window')
        if failure == 'face_or_crop':
            raise p.VisualQualityError('来源角标无法避开且保留完整人脸')
        if failure in ('repaired_corner', 'unclean_repair', 'moving_corner','combined','still_dirty','same_corner'):
            if 'corner-repair' in output.name:
                assert kwargs['exclusions']  # The second crop must actually avoid the finding.
            if 'combined' in output.name:
                assert len(kwargs['exclusions'])==2
            return dict(engine='yunet_sface_per_frame_cpu',passed=True,frames=3,
                decoded_frames=3,encoded_frames=3,first_crop=[200,200,400,300],last_crop=[200,200,400,300],
                framing=dict(held_frames=2,pan_frames=int(failure=='moving_corner'),cut_frames=[],
                    geometry_reframes=[],crop_samples=[dict(crop=[200,200,400,300])]))
        return {'framing': {'validated': True}}

    class CopyReached(Exception):
        pass

    def copy(*args, **kwargs):
        calls.append('CPU title request')
        raise CopyReached()

    monkeypatch.setattr(live_tracking, 'render_tracked', track)
    def verify_window(path,**kwargs):
        assert path.name in ('tracked1.mp4','tracked1-corner-repair.mp4','tracked1-corner-repair-combined.mp4','tracked1-caption-repair.mp4')
        assert kwargs['live_region']==dict(x=0,y=0,width=632,height=470)
        calls.append('prepared window checked')
        if str(failure).startswith('caption_') and (path.name=='tracked1.mp4' or failure!='caption_ok'):
            raise p.VisualQualityError('真人动态区检出跨帧变化的原素材字幕')
        if failure=='final_window':raise p.VisualQualityError('原字幕仍然残留')
        if failure in ('repaired_corner','unclean_repair','moving_corner','combined','still_dirty','same_corner'):
            if path.name=='tracked1.mp4':
                import json
                evidence=path.parent/'_tmp'/'live-region-tracked1';evidence.mkdir(parents=True)
                (evidence/'corner_ocr.json').write_text(json.dumps({'logos':[[.02,.02,.12,.12]]}))
                raise p.VisualQualityError('真人动态区仍有稳定来源角标：fixture')
            if failure in ('combined','still_dirty','same_corner'):
                if 'combined' not in path.name:
                    import json
                    evidence=path.parent/'_tmp'/('live-region-'+path.stem)
                    evidence.mkdir(parents=True)
                    box=[.02,.02,.12,.12] if failure=='same_corner' else [.82,.02,.92,.12]
                    (evidence/'corner_ocr.json').write_text(json.dumps({'logos':[box]}))
                    raise p.VisualQualityError('真人动态区仍有稳定来源角标：second')
                if failure=='still_dirty':raise p.VisualQualityError('真人动态区仍有稳定来源角标：third')
            if failure=='unclean_repair':raise p.VisualQualityError('原字幕仍然残留')
        return {}
    monkeypatch.setattr(p,'verify_live_region_after_render',verify_window)
    def motion(path,proof_path):
        assert path.name==('tracked1-corner-repair-combined.mp4' if failure=='combined' else 'tracked1-caption-repair.mp4' if failure=='caption_ok' else 'tracked1-corner-repair.mp4' if failure=='repaired_corner' else 'tracked1.mp4')
        calls.append('prepared motion checked')
        if failure=='static_window':raise p.VisualQualityError('疑似照片/背景板')
        return {}
    monkeypatch.setattr(p,'verify_prepared_live_motion',motion)
    monkeypatch.setattr(p, 'copywrite', copy)
    expected = CopyReached if failure in (None,'repaired_corner','caption_ok','combined') else p.VisualQualityError
    with pytest.raises(expected):
        p._produce_one(tmp_path / 'source.mp4', tmp_path, tmp_path,
            [dict(start=120, end=300, text='完整来源原话')], '林园', '', '', False, 720, 1280, '',
            source_report={'clean_strategy': 'audio_card'},
            preselected_picks=[dict(start=0, end=0)], require_live_video=True)
    if failure and failure not in ('repaired_corner','caption_ok','combined'):
        assert 'CPU title request' not in calls
        assert 'independent ASR audit' not in calls
    else:
        prefix=['actual moving window', 'prepared window checked']
        assert calls == prefix*(3 if failure=='combined' else 2 if failure in ('repaired_corner','caption_ok') else 1)+['prepared motion checked']+(
            ['independent ASR audit'] if automatic else [])+['CPU title request']


@pytest.mark.parametrize('verdict',['passed','negative','unavailable'])
def test_stage_route_cannot_write_or_render_without_the_same_source_audit(monkeypatch,tmp_path,verdict):
    import stage_context
    from editorial_policy import text_digest
    calls=[]
    monkeypatch.setattr(p,'automatic_only',lambda:True)
    monkeypatch.setattr(p,'argument_record_for_render',lambda *a:dict(unchanged='argument_proof'))
    monkeypatch.setattr(p,'_download_speaker_reference',lambda *a:tmp_path/'reference.jpg')
    monkeypatch.setattr(p,'_local_face_models',lambda:('detector','recognizer'))
    monkeypatch.setattr(stage_context,'plan',lambda *a,**k:calls.append('picture') or dict(actual='stage'))
    text='完整而未经改写的原始讲话。'
    def audit(actual,speaker,model,call,path):
        assert actual==text and path==tmp_path/'transcript_audit_3.json'
        calls.append('audit')
        if verdict=='unavailable':raise ValueError('bad evidence')
        return dict(passed=verdict=='passed',issues=[] if verdict=='passed' else ['real issue'],
                    transcript_sha256=text_digest(text),audio_verified=False)
    monkeypatch.setattr(transcript_audit,'review',audit)
    monkeypatch.setattr(p,'copywrite',lambda *a,**k:calls.append('copy') or dict(title='原话标题'))
    monkeypatch.setattr(p,'cue_caption_entry',lambda *a:{})
    monkeypatch.setattr(stage_context,'render',lambda *a,**k:calls.append('render') or dict(duration_sec=50))
    def produce():
        return p._produce_one(tmp_path/'source.mp4',tmp_path,tmp_path,
            [dict(start=120,end=170,text=text)],'林园','','',False,1920,1080,'_3',
            source_report=dict(source_sha256='a'*64),preselected_picks=[dict(start=0,end=0)],
            require_live_video=True)
    if verdict=='passed':
        result=produce()
        assert calls==['picture','audit','copy','render']
        assert result['editorial_review']['unchanged']=='argument_proof'
        proof=result['editorial_review']['transcript_audit']
        assert proof['passed'] and proof['transcript_sha256']==text_digest(text)
    else:
        error=p.VisualQualityError if verdict=='negative' else p.EditorialReviewUnavailable
        with pytest.raises(error):produce()
        assert calls==['picture','audit']


def test_prepared_motion_failure_keeps_byte_bound_rejection_evidence(tmp_path,monkeypatch):
    import json
    import hashlib
    import live_motion
    tracked=tmp_path/'tracked.mp4';tracked.write_bytes(b'fixture')
    proof=tmp_path/'motion.json'
    def verify(path,rect):
        assert path==tracked and rect==dict(x=0,y=0,width=632,height=470)
        return dict(passed=False,moving_by_third=[0,0,0],version=live_motion.VERSION)
    monkeypatch.setattr(live_motion,'verify_window',verify)
    with pytest.raises(p.VisualQualityError,match='疑似照片'):
        p.verify_prepared_live_motion(tracked,proof)
    saved=json.loads(proof.read_text())
    assert saved['source_sha256']==hashlib.sha256(b'fixture').hexdigest()
    assert saved['passed'] is False and saved['final_checks_required'] is True
