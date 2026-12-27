"""Only original failures can enter the byte-pinned portrait route."""
from pathlib import Path
import sys
from copy import deepcopy
import pytest

sys.path[:0]=[str(Path(__file__).resolve().parents[1]/p) for p in ('linyuan','linyuan/fc')]
import index as fc
import portrait_library as lib
import produce_cn as pc


def identify(frames,reference,**kw):
    box=(390,110,255,303)
    return frames[0],box,dict(face_box=list(box),engine='opencv_yunet_sface_cpu',
        cosine_score=.7,threshold=.363,matched_faces=1,sharpness=145,face_turn_ratio=.04)


def example(tmp_path):
    out=tmp_path/'cover.jpg'
    p=lib.render(out,None,'a'*64,'公司的经营','原片不清楚',identify)
    p['automatic_cover_policy']=2026121201
    final=dict(engine='opencv_yunet_sface_cpu',primary_face=True,media_sha256='b'*64,
       speaker='林园',same_person_frames=[1,2,3,4,5],sample_count=6,motion={'passed':True},
       confidence=.9,sampling_scope='whole_timeline')
    m=dict(cover=out.name,source_sha256='a'*64,fingerprints=dict(sha256='b'*64),speaker='林园',
       cover_proof=p,cover_person_image_verified=True,render_mode='direct',final_live_identity=final)
    lib.bind(m)
    return m


def test_approved_library_is_not_a_scene_receipt(tmp_path):
    m=example(tmp_path)
    assert not fc.retained_person_cover(m)
    assert fc.automatic_cover_policy_current(m,fc.REAL_CLIP_SINCE+1)
    assert fc.cover_source_rank(m)>0 and not fc.artifact_cover_error(m,tmp_path)
    assert fc.eligible_person_cover(m)
    (tmp_path/'cover.jpg').write_bytes(b'not original')
    assert fc.artifact_cover_error(m,tmp_path)


@pytest.mark.parametrize('field,value',[
    ('source_sha256','d'*64),('cover_person_image_source','verified_source_frame'),
    ('cover_person_image_verified',False),('render_mode','audio_card'),('speaker','主持人'),
    ('fingerprints',dict(sha256='e'*64)),('final_live_identity',None),
    ('cover_proof.sha256','e'*64),('cover_proof.original_scene_error',''),
    ('cover_proof.archive_key','unknown'),('cover_proof.archive_origin',{}),
    ('cover_proof.feed_safe_face',False),('cover_proof.no_added_text',False),
    ('cover_proof.source_identity.sharpness',32),('cover_proof.source_identity.cosine_score',.42),
    ('cover_proof.source_identity.source_second',12)])
def test_do_not_promote_invalid_archive(tmp_path,field,value):
    m=deepcopy(example(tmp_path))
    obj=m
    for key in field.split('.')[:-1]:
        obj=obj[key]
    obj[field.split('.')[-1]]=value
    assert not fc.automatic_cover_policy_current(m,fc.REAL_CLIP_SINCE+1)


def test_original_first_then_archive_then_editorial(monkeypatch,tmp_path):
    monkeypatch.setenv('LINYUAN_AUTOMATIC_ONLY','true')
    seen=[]
    def generate(*args,style,**kw):
        seen.append(style)
        if style=='scene' and len(seen)>1:
            raise pc.VisualQualityError('原片无清晰画面')
        return style,None
    monkeypatch.setattr(pc,'make_live_clip_cover',generate)
    monkeypatch.setattr(pc,'select_verified_cover_face',identify)
    def cover(**kw):
        return pc.make_new_video_cover(None,None,[(1,15)],'投资','林园',tmp_path/'cover.jpg',
             archive_context=('a'*64,'企业经营'),retained_only=True,**kw)
    assert cover()==('scene',None) and not (tmp_path/'cover.jpg').exists()
    assert cover()[0]=='scene' and (tmp_path/'cover.jpg').exists()
    assert seen==['scene','scene']
    monkeypatch.setattr(lib,'BASE',tmp_path)
    assert cover()[0]=='editorial'
    with pytest.raises(pc.VisualQualityError):
        cover(allow_editorial_fallback=False)


def test_balance_and_reject_same_origin():
    from collections import Counter
    assert lib.order('分红','a'*64,Counter())[0]=='interview'
    assert lib.order('投资','a'*64,Counter())[0]=='market'
    assert lib.order('投资','a'*64,Counter(market=3))[0]!='market'
    assert 'market' not in lib.order('投资',lib.CARDS['market']['origin'],Counter())
