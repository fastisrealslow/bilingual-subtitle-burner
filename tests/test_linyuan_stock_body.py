import json
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'linyuan'))
import replay_stock_body as body
import portrait_replay as portrait


@pytest.mark.parametrize('width,height,win,expected', [
    (720,1280,dict(x=44,y=360,width=632,height=470),True),
    (720,1280,dict(x=44,y=360,width=632,height=350),True),
    (720,1280,dict(x=20,y=256,width=680,height=632),False),
    (1280,720,{},False),
])
def test_pending(width,height,win,expected):
    part=dict(resolution=dict(width=width,height=height),motion=dict(window=win),render_mode='live_video_card')
    assert body.pending(part) is expected
    assert not body.pending(dict(part,render_mode='crop'))


def test_stock_disallows_manual_turns_crops_and_review(monkeypatch):
    monkeypatch.setenv('LINYUAN_LAYOUT_RELEASE','1')
    for opt in [dict(enlarged_crop=(2,0,424,470)),dict(turn_plan='path'),dict(output_window=(0,0,680,752))]:
        with pytest.raises(ValueError,match='自动取景'):
            portrait.reframe({'corner_review':{'passed':True}},None,None,stock_release=True,**opt)
    monkeypatch.setenv('LINYUAN_LAYOUT_REVIEW','1')
    with pytest.raises(ValueError,match='自动取景'):
        portrait.reframe({'corner_review':{'passed':True}},None,None,stock_release=True)


def test_track_extremes_respect_clearance():
    crop=portrait.fixed_window([(55,70,180,200),(180,70,270,200)],body.producer.LIVE_REGION,body.LARGE)
    assert crop[1:]==(0,424,470) and 34<=crop[0]<=47 and crop[0]%2==0
    with pytest.raises(ValueError,match='固定取景'):
        portrait.fixed_window([(30,70,150,200),(420,70,150,200)],body.producer.LIVE_REGION,body.LARGE)


def test_retrieve_clean_delivery_never_overlay_in_picture(monkeypatch,tmp_path):
    current=dict(slug='ly-example',layout_proof=dict(subtitle_position='in_picture'),
                 fingerprints=dict(sha256='current'),source_sha256='source')
    with pytest.raises(ValueError,match='定位'):
        body.clean_input(current,None,tmp_path)
    current.update(stock_body_replay=dict(original_artifact_id=123,original_run_id=456,
                          original_video_sha256='old',output_video_sha256='current',source_sha256='source'),
                   portrait_reframe=dict(input_sha256='old',audio_stream_verified_unchanged=True,
                                         subtitle_text_and_timing_preserved=True))
    old=dict(current,fingerprints=dict(sha256='old'),layout_proof={})
    def get(slug,run,art,path):
        assert (slug,run,art)==('ly-example',456,123)
        path.mkdir(exist_ok=True)
        (path/'meta.json').write_text(json.dumps([old]))
    monkeypatch.setattr(body,'download',get)
    monkeypatch.setattr(body,'validate_input',lambda row,path:None)
    assert body.clean_input(current,None,tmp_path)[0]==old
    old['source_sha256']='other'
    with pytest.raises(ValueError,match='不匹配'):
        body.clean_input(current,None,tmp_path)


def test_batch_preserves_other_parts_and_validates_whole_delivery(monkeypatch,tmp_path):
    rows=[dict(slug='ly-example',title=str(i),source_sha256='s',segments=[i],
               subtitle_text_sha256='t',fingerprints=dict(sha256=str(i))) for i in range(3)]
    targets=[dict(index=i,sha256=str(i),source_sha256='s',segments=[i],subtitle_sha256='t') for i in (0,2)]
    (tmp_path/'meta.json').write_text(json.dumps(rows))
    def render(row,*args):
        if row['title']=='0':
            raise ValueError('unsafe')
        return dict(row,fingerprints=dict(sha256='changed'),portrait_reframe=dict(enlargement={'sampled_frames':20}))
    seen=[]
    monkeypatch.setattr(body,'upgrade',render)
    monkeypatch.setattr(body,'compact',lambda path,slug:seen.extend(json.loads((path/'meta.json').read_text())))
    assert body.replay(tmp_path,dict(slug='ly-example',parts=targets))
    assert seen[:2]==rows[:2] and body.digest(seen[2])=='changed'
    assert [e['status'] for e in json.loads((tmp_path/'stock-body-report.json').read_text())]==['retained','updated']


def test_older_delivery_blocked_when_newer_exists(monkeypatch):
    monkeypatch.setattr(body,'api',lambda _:dict(artifacts=[
        dict(name='deliver-ly-example',expired=False,id=i,created_at=date)
        for i,date in ((5,'2026-12-01'),(3,'2026-12-05'))]))
    with pytest.raises(ValueError,match='变更'):
        body.check_latest(dict(slug='ly-example',artifact_id=5))
    body.check_latest(dict(slug='ly-example',artifact_id=3))


def test_two_people_never_leave_a_cut_guest_or_partial_host():
    import live_tracking
    import numpy as np
    guest=[512,90,230,288]
    box=(440,0,430,470)
    live_tracking.check_guest_crop(box,guest,np.array([guest,[60,75,240,240]]))
    with pytest.raises(ValueError,match='其他人物'):
        live_tracking.check_guest_crop(box,guest,np.array([guest,[263,75,240,240]]))
    with pytest.raises(ValueError,match='裁切'):
        live_tracking.check_guest_crop((520,0,430,470),guest,[guest])


def test_mother_recovery_is_bound_to_source_bytes(tmp_path,monkeypatch):
    import mother_media_cache
    import hashlib
    calls=[]
    def restore(url,folder,repo):
        calls.append(url)
        (folder/'video.mp4').write_bytes(b'same')
        return True
    monkeypatch.setattr(mother_media_cache,'restore',restore)
    job=dict(source_url='https://m.weibo.cn/detail/12345678')
    assert body.recover_mother(job,tmp_path,hashlib.sha256(b'same').hexdigest()).read_bytes()==b'same'
    with pytest.raises(ValueError,match='指纹'):
        body.recover_mother(job,tmp_path,'other')
    with pytest.raises(ValueError,match='地址'):
        body.recover_mother(dict(source_url='https://example.org/video'),tmp_path,'other')
    assert len(calls)==1


def test_original_timeline_drift_rejected_before_tracking(tmp_path,monkeypatch):
    mother=tmp_path/'mother.mp4'
    mother.write_bytes(b'track')
    meta=dict(source_sha256=body.producer._file_sha256(mother),segments=[dict(start=9,end=29)],duration_sec=20)
    monkeypatch.setattr(portrait,'audio_alignment',lambda *args:([.09,.09,.09],[]))
    with pytest.raises(ValueError,match='时间偏移'):
        portrait.track_original(mother,None,meta,tmp_path,body.LARGE,888)


def test_recheck_only_new_siblings_and_retry_after_seven_days(tmp_path,monkeypatch):
    from datetime import datetime, timezone
    now=datetime(2026,12,12,13,tzinfo=timezone.utc)
    def fetch(path):
        if 'workflows' in path:
            return dict(workflow_runs=[dict(id=7,head_branch='main',conclusion='success',
                        path='.github/workflows/linyuan-stock-body-replay.yml',updated_at=stamp)])
        return dict(artifacts=[dict(name='stock-body-replay-ly-test',expired=False)])
    def download(cmd,**kwargs):
        assert cmd[3]=='7'
        report=Path(cmd[-1])/'stock-body-report.json'
        report.write_text(json.dumps([dict(status='retained',video_sha256='first',policy=body.POLICY),
                                     dict(status='retained',video_sha256='legacy',policy=2026121901,reason='画内字幕在第 1 帧'),
                                     dict(status='retained',video_sha256='blocked',policy=2026121901,reason='原片缺失'),
                                     dict(status='updated',video_sha256='other')]))
    monkeypatch.setattr(body.subprocess,'run',download)
    stamp='2026-12-12T10:00:00Z'
    seen=body.recent_attempts(now,fetch)
    jobs=[dict(slug='ly-test',parts=[dict(sha256='first'),dict(sha256='second')])]
    assert seen=={'first','blocked'}
    assert body.fresh_parts(jobs,seen)==[dict(slug='ly-test',parts=[dict(sha256='second')])]
    assert len(jobs[0]['parts'])==2
    assert not body.fresh_parts(jobs,seen|{'second'})
    stamp='2026-12-05T13:00:00Z'
    assert not body.recent_attempts(now,fetch)


@pytest.mark.parametrize('side',[0,1])
def test_locked_pane_uses_later_anchors_without_assuming_a_guest_side(side):
    import cv2
    import numpy as np
    import guest_panel
    class Source:
        def set(self, prop, pos):
            self.pos=pos
        def read(self):
            frame=np.zeros((720,1280,3),np.uint8)
            for start in (280,662):
                frame[80:635,start:start+340]=150
            return True,frame
    cap=Source()
    def people(image):
        x1,x2=(380,760) if not side else (760,380)
        # No useful identity in the opening. Later samples locate the panel.
        return [(x1,330,140,180,.2 if cap.pos==12 else .62),(x2,300,145,182,.1)]
    box=guest_panel.propose(cap,12,240,people,lambda _,f:f[4],.363)
    assert cap.pos==12 and box and (box[0]>640)==bool(side)
    assert guest_panel.propose(cap,12,240,people,lambda _,f:.21,.363) is None
    assert guest_panel.propose(cap,12,240,people,lambda _,f:.61,.363) is None
    assert cap.pos==12


def test_archive_reduces_zoom_once_for_low_chin_without_reusing_old_caption():
    live=body.producer.LIVE_REGION
    boxes=[(145,60,230,240),(155,120,230,345)]
    crop,area,sx,sy=portrait.archive_fit(boxes,live,body.LARGE,888)
    assert crop[1]==0 and crop[3]==470 and 632<=area['height']<752
    assert 1<sx<=2 and abs(sx-sy)<.015 and 256+465*sy+4<888
    vf=portrait.archive_scale_filter(body.LARGE,dict(active_height=area['height']))
    assert 'fillborders' in vf and 'gblur' in vf
    assert 'gblur' not in portrait.archive_scale_filter(body.LARGE,None)
    assert portrait.archive_fit(boxes[:1],live,body.LARGE,888)[1]==body.LARGE
    with pytest.raises(ValueError):
        portrait.archive_fit([(145,120,230,355)],live,body.LARGE,888)
    with pytest.raises(ValueError):
        portrait.archive_scale_filter(body.LARGE,dict(active_height=630))
