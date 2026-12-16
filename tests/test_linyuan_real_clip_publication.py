from pathlib import Path
import sys
import pytest
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/p) for p in ('linyuan','linyuan/fc')]
import index as fc
from presentation import editorial_detail_ok


def clip():
    identity=dict(engine='opencv_yunet_sface_cpu',cosine_score=.65,threshold=.363,source_second=42)
    cover=dict(style='scene',source_kind='verified_source_frame',source_identity=identity,
               face_fully_visible=True,feed_safe_face=True,automatic_cover_policy=2026121201)
    final=dict(engine=identity['engine'],primary_face=True,media_sha256='a'*64,speaker='林园',
               same_person_frames=[1,2,3,4,5],sample_count=6,motion={'passed':True},
               confidence=.9,sampling_scope='whole_timeline')
    return dict(cover_proof=cover,cover_style='scene',cover_person_image_verified=True,
                cover_person_image_source='verified_source_frame',render_mode='direct',
                segments=[dict(start=30,end=60)],fingerprints=dict(sha256='a'*64),final_live_identity=final)


@pytest.mark.parametrize('mode',['direct','crop','crop_delogo','delogo','stage_context','live_video_card'])
def test_delivery_needs_actual_window_and_in_segment_face(mode):
    p=dict(clip(),render_mode=mode)
    now=fc.REAL_CLIP_SINCE+1
    assert fc.automatic_cover_policy_current(p,now)
    assert not fc.automatic_cover_policy_current(dict(p,cover_person_image_source='authority_reference'),now)
    assert not fc.final_person_verified(dict(p,final_live_identity=None),delivery=True)
    p['cover_proof']['source_identity']['source_second']=60
    assert not fc.automatic_cover_policy_current(p,now)


@pytest.mark.parametrize('change',[dict(primary_face=False),dict(media_sha256='b'*64),
    dict(same_person_frames=[1,1,2,3,4]),dict(motion={'passed':False}),dict(speaker='其他嘉宾')])
def test_whole_mother_or_poster_cannot_replace_actual_primary_face(change):
    p=clip()
    p['visual_identity']=p['final_live_identity'].copy()
    p['final_live_identity'].update(change)
    assert not fc.final_person_verified(p,delivery=True)


def test_feed_size_only_for_large_confirmed_faces_with_measured_detail():
    proof=dict(sharpness=24,cosine_score=.66,face_box=[11,20,160,200],
        inset_detail=dict(detail_at_96=59,native_value=24,value=30,downsample_only=True,
                          metric='face_laplacian_downsample_only_128_v1',native_size=[160,200],measured_size=[128,160]))
    assert editorial_detail_ok(proof)
    assert not editorial_detail_ok(dict(proof,cosine_score=.58))
    assert not editorial_detail_ok(dict(proof,inset_detail=dict(proof['inset_detail'],detail_at_96=39)))
