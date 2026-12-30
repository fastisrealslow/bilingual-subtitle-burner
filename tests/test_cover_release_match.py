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
