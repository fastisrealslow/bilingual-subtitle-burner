from pathlib import Path
import sys

import pytest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'linyuan'),str(ROOT/'linyuan'/'fc')]
import close_camera as camera
import spoken_dispatch
import spoken_recovery

FACE=[350,-4,340,470,440,154,587,178,513,240,443,331,567,355]
LOGO=[(.83,.06,.97,.11),(.89,.12,.97,.16)]


def windows(f=(FACE,),marks=LOGO,row=80):
    return list(camera.shots(1280,720,marks,[[FACE]]*29+[f],(0,0),[0]*row+[1]*(100-row),{}))


def test_keep_top_and_avoid_old_titles():
    assert windows()
    for (x,y,w,h),band,track in windows():
        assert y==band==0 and h<.80*720 and x<=350 and x+w>=690
        assert track['close_up'] and not track['final_quality_approved']
        assert track['minimum_mouth_margin_px']>.13*470
    assert not windows(row=58)


def test_one_bad_frame_blocks_new_plan():
    for f in ([],[FACE,FACE],[FACE[:4]]):
        assert not windows(f)
    for i,value in [(1,-50),(0,-1),(5,77),(6,445),(8,1150),(8,float('nan')),(9,135),(12,442),(13,521)]:
        f=FACE.copy()
        f[i]=value
        assert not windows([f])
    assert not windows(marks=[(.45,.04,.99,.1)])
    assert not windows(marks=[(.81,.06,.97,.30)])


def test_corner_near_the_hair_is_not_a_full_height_exclusion():
    f=[n+541 if i==0 or i>=4 and i%2==0 else n for i,n in enumerate(FACE)]
    assert windows([f])
    f[5]=131
    assert not windows([f])
    mirror=[1280-f[0]-f[2],*f[1:4],1280-f[6],f[7],1280-f[4],f[5],
            1280-f[8],f[9],1280-f[12],f[13],1280-f[10],f[11]]
    assert not windows([mirror],marks=[(.03,.06,.17,.11)])


def test_retry_requires_same_shots_and_failed_receipt():
    sha='a'*64
    last=dict(production_dispatch_run_id=81,failed=True,output_layout='landscape',
        experiment_mother_sha256=sha,spoken_discovery_only=True,
        production_failure_summary=dict(run_id=81,accepted=0))
    cues=[dict(start=10,end=25),dict(start=25,end=40)]
    item=dict(start=0,end=1,selection_method='continuous_experience_v1',
              story_selection=dict(transcript_sha256='b'*64))
    result=dict(source_context=dict(passed=True,source_sha256=sha),accepted=0,
                rejected=[dict(category='framing',part=1)])
    def retry():
        return spoken_dispatch.camera_retry([last],sha,81,lambda a,b:dict(cues=cues,
                batch_report=result,story_selection=dict(selected=[item])))
    proof=retry()
    assert proof['shots']==[[0,1,10,40,'b'*64]]
    assert proof['shots']!=spoken_recovery.camera_scope(cues,[dict(item,start=1)])
    with pytest.raises(ValueError):spoken_recovery.camera_scope(cues,[item,item])
    with pytest.raises(ValueError):spoken_recovery.camera_scope(cues,[dict(item,story_selection={})])
    for key,value in [('failed',False),('output_layout','portrait'),('production_dispatch_run_id',71),
                      ('publication_quarantined',True),('experiment_mother_sha256','c'*64)]:
        before=last.get(key)
        last[key]=value
        assert not retry()
        last[key]=before
    for key,value in [('accepted',1),('retryable',True),('accepted_finals',['movie.mp4']),
                      ('rejected',[dict(category='asr_transcript',part=1)])]:
        before=result.get(key)
        result[key]=value
        assert not retry()
        result[key]=before


def test_per_frame_landmarks_and_missing_decode():
    shot=(120,0,800,555)
    def check(g,total=3,zones=()):
        return camera.verify_track(iter([[FACE],g,[FACE]]),total,1280,720,shot,zones)
    assert check([FACE])['frames']==3
    assert check([FACE])['minimum_mouth_margin_px']==200
    assert not check([FACE])['final_quality_approved']
    for g in ([],[FACE,FACE]):
        with pytest.raises(ValueError):check(g)
    with pytest.raises(ValueError):check([FACE],total=4)
    with pytest.raises(ValueError):check([FACE],zones=[(420,110,65,95)])
    shifted=FACE.copy()
    shifted[0]=120
    for i in (4,6,8,10,12):shifted[i]-=230
    shifted[8]=119
    assert camera.intact(shifted,1280,720)
    with pytest.raises(ValueError):check([shifted])
