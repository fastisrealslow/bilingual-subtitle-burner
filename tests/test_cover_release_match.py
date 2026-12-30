from pathlib import Path
import sys
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import produce_cn as p
from replay_stock_cover import retained_anchor
from stock_cover_queue import recent_identity_repairs


def test_face_ranking_and_release_share_the_same_minimum():
    assert not p.schedulable_cover_face(dict(cosine_score=.389,threshold=.363))
    assert not p.schedulable_cover_face(dict(cosine_score=.46,threshold=.48))
    assert p.schedulable_cover_face(dict(cosine_score=.45,threshold=.363))
    assert not p.schedulable_cover_face({})


def test_approved_anchor_must_stay_inside_the_original_interval():
    row=dict(fingerprints=dict(sha256='a'*64),final_live_identity=dict(sampling_scope='whole_timeline',
        best_cover_frame=2,same_person_frames=[1,2],media_sha256='a'*64,sample_times=[4,12]))
    assert retained_anchor(row,[(78,100)])==90
    assert retained_anchor(row,[(78,88)]) is None
    assert retained_anchor(row,[(78,100),(145,160)]) is None
    row['final_live_identity']['media_sha256']='b'*64
    assert retained_anchor(row,[(78,100)]) is None


def test_recent_blocked_covers_only_from_existing_unpublished_queue():
    jobs=[dict(slug='x',artifact_id=3,run_id=4,parts=[dict(sha256='a'*64)])]
    proof=dict(style='scene',source_kind='verified_source_frame',automatic_cover_policy=1,
               source_identity=dict(cosine_score=.3999))
    stock=dict(artifacts=[dict(artifact_id=3,created_at='2026-01-01T00:00:00Z',
                              parts=[dict(sha256='a'*64,cover_proof=proof)])])
    assert recent_identity_repairs(jobs,stock,1767225605)==[dict(slug='x',artifact_id=3,run_id=4)]
    assert not recent_identity_repairs(jobs,stock,1767325605)
    assert not recent_identity_repairs([],stock,1767225605)
    proof['source_identity']['cosine_score']=.45
    assert not recent_identity_repairs(jobs,stock,1767225605)


def test_native_crop_rounding_does_not_require_a_second_cut():
    assert p.full_scene_pixels(1280,720,'')
    assert p.full_scene_pixels(1290,726,'crop=1290:726:174:0')
    assert p.full_scene_pixels(984,554,'delogo=x=920:y=6:w=12:h=22,crop=984:554:258:0')
    assert not p.full_scene_pixels(1290,726,'')
    assert not p.full_scene_pixels(1290,726,'pad=1290:726:0:0')
    assert not p.full_scene_pixels(1290,726,'crop=1300:726:0:0')
    assert not p.full_scene_pixels(1420,726,'crop=1420:726:0:0')


def test_new_cover_only_rebinds_cover_and_validates_both(monkeypatch):
    from replay_stock_cover import bind_story_cover,fc
    sha='a'*64
    old=dict(video_sha256='b'*64,cover_sha256=sha,selection={'kind':'personal_story'})
    row=dict(editorial_profile=fc.experiment.TREATMENT,experiment_proof=old,cover_proof={'sha256':'c'*64})
    with pytest.raises(ValueError,match='Prior'):bind_story_cover(row,'d'*64)
    monkeypatch.setattr(fc.experiment,'proof_error',lambda m:'wrong speaker')
    with pytest.raises(ValueError,match='wrong speaker'):bind_story_cover(row,sha)
    assert row['experiment_proof']==old
    monkeypatch.setattr(fc.experiment,'proof_error',lambda m:None)
    bind_story_cover(row,sha)
    assert row['experiment_proof']==dict(old,cover_sha256='c'*64)
    assert old['cover_sha256']==sha
