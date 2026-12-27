from pathlib import Path
import sys
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import guest_panel
import live_motion
import story_motion
import produce_cn as pc
from presentation import PORTRAIT_LARGE_LIVE_REGION as REGION


def run(tmp_path, monkeypatch, events, *, face=True, full=False, fit=True,
        changed=False, missing=0, prior_pass=False):
    f=tmp_path/'test.mp4'
    f.write_bytes(b'test')
    tracking=dict(passed=True,frames=42,matched_frames=42-missing,encoded_frames=42,
                  decoded_frames=42,framing={'held_frames':41})
    prior=dict(passed=prior_pass,source_sha256=pc._file_sha256(f))
    if changed:
        f.write_bytes(b'changed')
    def verify(path,rect):
        assert rect==dict(x=0,y=0,width=680,height=632)
        events.append('source' if path==f else 'refit')
        return dict(passed=full if path==f else fit,window=rect)
    def recheck(path,rect,detector,original):
        events.append('face')
        assert not original['passed']
        return dict(passed=face)
    def clear(path,output,t,region,top):
        assert path==f and t is tracking and top==region['y']+632
        events.append('captions')
        output.write_bytes(b'new-layout')
    monkeypatch.setattr(live_motion,'verify_window',verify)
    monkeypatch.setattr(pc,'native_landscape_detector',lambda:object())
    monkeypatch.setattr(story_motion,'recheck',recheck)
    monkeypatch.setattr(pc,'verify_live_region_after_render',lambda *a,**kw:events.append('image'))
    monkeypatch.setattr(guest_panel,'clear_caption_band',clear)
    return pc._portrait_motion_retry(f,tracking,REGION,prior,tmp_path,'1')


def test_same_visible_motion_gate_applies_after_refit(tmp_path,monkeypatch):
    events=[]
    output=run(tmp_path,monkeypatch,events)
    assert output.read_bytes()==b'new-layout'
    assert events==['source','face','captions','image','refit']


def test_face_only_cannot_pass_actual_motion(tmp_path,monkeypatch):
    with pytest.raises(pc.VisualQualityError,match='局部动作'):
        run(tmp_path,monkeypatch,[],fit=False)


@pytest.mark.parametrize('kwargs',[dict(changed=True),dict(missing=1),dict(prior_pass=True),dict(face=False)])
def test_weak_or_stale_evidence_is_not_retried(tmp_path,monkeypatch,kwargs):
    events=[]
    assert run(tmp_path,monkeypatch,events,**kwargs) is None
    assert 'captions' not in events


def test_full_visible_motion_avoids_second_encode(tmp_path,monkeypatch):
    events=[]
    assert run(tmp_path,monkeypatch,events,full=True).name=='test.mp4'
    assert events==['source']
