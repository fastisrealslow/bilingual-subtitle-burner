"""Small-panel approval is independent of native scene acceptance."""
import hashlib
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'linyuan'))
import cover_rendition as cr
import presentation
import produce_cn as producer


def identity(score):
    return dict(sharpness=score, cosine_score=.7,face_box=[20,30,160,200],
                inset_detail=dict(native_value=score,value=45,native_size=[160,200],
                    measured_size=[128,160],downsample_only=True,
                    metric='face_laplacian_downsample_only_128_v1'))


@pytest.mark.parametrize('detail,ok',[(39.99,False),(40,True),(43.87,True),(59.99,True),(60,True)])
def test_editorial_bands(detail,ok):
    assert presentation.editorial_detail_ok(identity(detail)) is ok
    assert presentation.editorial_detail_ok(dict(sharpness=detail)) is (detail>=60)


@pytest.mark.parametrize('change',[dict(value=39.99),dict(native_value=39.99),dict(downsample_only=False),
                                    dict(native_size=[94,200]),dict(measured_size=[]),dict(measured_size=[256,320])])
def test_inset_requires_native_and_display_detail(change):
    ident=identity(43.87)
    ident['inset_detail'].update(change)
    assert not presentation.editorial_detail_ok(ident)
    assert not presentation.editorial_detail_ok({**identity(55),'cosine_score':.54})


@pytest.mark.parametrize('domain',['media.bilivideo.com','upos-hz-mirrorakam.akamaized.net'])
def test_page_and_track_binding(monkeypatch,tmp_path,domain):
    class Reply(io.BytesIO):
        status=200
        headers={'Content-Length':'4'}
    track=dict(size=4,length=100000,url='https://'+domain+'/clip')
    calls=[]
    def fetch(url,**kwargs):
        url=getattr(url,"full_url",url)
        calls.append(url)
        if url.startswith('https://api.'):
            return Reply(json.dumps(dict(code=0,data=dict(quality=64,durl=[track]))).encode())
        return Reply(b'film')
    monkeypatch.setattr(cr.urllib.request,'build_opener',lambda:SimpleNamespace(open=fetch))
    monkeypatch.setattr(cr,'via_pagelist',lambda op,bvid,page,**kw:dict(cid=page+90,expected_duration=100))
    url='https://www.bilibili.com/video/BV1AA111AAAA?p=2'
    out=tmp_path/'file'
    receipt=cr.public_copy(url,100,out)
    assert receipt==dict(bvid='BV1AA111AAAA',cid=92,page=2,rendition_sha256=hashlib.sha256(b'film').hexdigest())
    assert 'cid=92&' in calls[0] and out.read_bytes()==b'film'
    for changes in [dict(url='https://example.org/foreign'),dict(url='https://other.akamaized.net/wrong'),dict(length=97900),dict(size=cr.MAX_BYTES+1)]:
        original=track.copy()
        track.update(changes)
        with pytest.raises(ValueError):
            cr.public_copy(url,100,tmp_path/'invalid')
        track.update(original)
    with pytest.raises(ValueError):
        cr.public_copy(url,107,tmp_path/'invalid')


def test_face_mismatch_blocks_otherwise_matching_frame(monkeypatch):
    import numpy as np
    import cv2
    alternate=np.full((720,1280,3),128,dtype=np.uint8)
    def frame(cmd,**options):
        pix=alternate if 'small' in cmd else np.full((1080,1920,3),128,dtype=np.uint8)
        return SimpleNamespace(stdout=cv2.imencode('.png',pix)[1].tobytes())
    monkeypatch.setattr(cr.subprocess,'run',frame)
    assert cr.same_frame('full','small',2,[100,100,100,100])['face_mae']==0
    alternate[100:200,100:200]=50
    with pytest.raises(ValueError,match='speaker'):
        cr.same_frame('full','small',2,[100,100,100,100])


@pytest.mark.parametrize('score,attempts',[(43,1),(60,0)])
def test_prefer_same_page_720_before_borderline_inset(monkeypatch,tmp_path,score,attempts):
    calls=[]
    out=tmp_path/'candidate.jpg'
    def cover(*args,style,**kwargs):
        if style=='scene':
            raise producer.VisualQualityError('scene failed')
        out.write_bytes(b'primary')
        Path(str(out)+'.proof.json').write_text(json.dumps(dict(source_identity=identity(score))))
        return style,None
    def unavailable(*args):
        calls.append(args)
        return False
    monkeypatch.setattr(producer,'make_live_clip_cover',cover)
    monkeypatch.setattr(cr,'try_public_portrait',unavailable)
    style,_=producer.make_new_video_cover('original',None,[(10,20)],'标题','林园',out,
              source_url='https://www.bilibili.com/video/BV1AA111AAAA')
    assert style=='editorial' and len(calls)==attempts and out.read_bytes()==b'primary'


@pytest.mark.parametrize('matched,used',[(False,False),(True,True)])
def test_original_never_replaced_and_only_validated_assets_promoted(monkeypatch,tmp_path,matched,used):
    source=tmp_path/'approved.mp4'
    source.write_bytes(b'original')
    image=tmp_path/'cover.jpg'
    image.write_bytes(b'first choice')
    def download(url,duration,target):
        target.write_bytes(b'same page')
        return dict(cid=123,rendition_sha256=hashlib.sha256(target.read_bytes()).hexdigest())
    def render(alternate,start,end,title,speaker,picture,**kw):
        assert alternate.read_bytes()==b'same page' and (start,end)==(12,27)
        proof=dict(source_identity={**identity(67),'source_second':20},feed_preview='feed.jpg',thumbnail='list.jpg')
        Path(str(picture)+'.proof.json').write_text(json.dumps(proof))
        Path(str(picture)+'.identity.json').write_text(json.dumps(proof['source_identity']))
        for asset in (picture,picture.parent/'feed.jpg',picture.parent/'list.jpg'):
            asset.write_bytes(b'new')
    def check(*args):
        if not matched:
            raise ValueError('Wrong frame')
        return dict(frame_mae=2,face_mae=3)
    monkeypatch.setattr(cr,'public_copy',download)
    monkeypatch.setattr(cr,'same_frame',check)
    impl=SimpleNamespace(video_size=lambda p:(1080,1920) if p==source else (720,1280),
        probe=lambda *a:50,make_cover=render,_file_sha256=producer._file_sha256)
    assert cr.try_public_portrait(source,'https://www.bilibili.com/video/BV1AA111AAAA',50,
        12,27,'标题','林园',image,None,None,impl) is used
    assert source.read_bytes()==b'original'
    assert image.read_bytes()==(b'new' if used else b'first choice')
    assert not list(tmp_path.glob('cover-public-*'))
    if used:
        receipt=json.loads(Path(str(image)+'.proof.json').read_text())['public_rendition']
        assert receipt['mother_sha256']==producer._file_sha256(source)
        assert receipt['source_second']==20


@pytest.mark.parametrize('found',[False,True])
def test_scene_only_retries_without_ever_adding_copy(monkeypatch,tmp_path,found):
    attempts=[]
    def fail(*args,**kw):
        assert kw['style']=='scene'
        raise producer.VisualQualityError('现场原画封面人物身份或清晰度不足')
    def retry(*args,scene_only):
        attempts.append(scene_only)
        assert args[3:5]==(10,20)
        return found
    monkeypatch.setattr(producer,'make_live_clip_cover',fail)
    monkeypatch.setattr(cr,'try_public_portrait',retry)
    def run():
        return producer.make_new_video_cover('original',None,[(10,20)],'','林园',tmp_path/'scene.jpg',
            allow_editorial_fallback=False,source_url='https://www.bilibili.com/video/BV1AA111AAAA')
    if found:
        assert run()==('scene',None)
    else:
        with pytest.raises(producer.VisualQualityError):
            run()
    assert attempts==[True]


@pytest.mark.parametrize('mutation,ok',[({},True),({'no_added_text':False},False),
    ({'no_qr':False},False),({'style':'editorial'},False),({'face_fully_visible':False},False)])
def test_scene_coordinates_and_no_text_proof(tmp_path,monkeypatch,mutation,ok):
    src=tmp_path/'source.mp4'
    src.write_bytes(b'unchanged')
    def render(alt,start,end,title,speaker,picture,**kw):
        assert kw['style']=='scene' and kw['clean_scene_crop']
        crop=dict(source_second=19,source_filter_applied=False,crop=[100,50,960,540])
        proof=dict(style='scene',source_identity={**identity(70),'source_frame_crop':crop},
            feed_preview='feed.jpg',thumbnail='list.jpg',no_added_text=True,no_qr=True,
            no_black_bars=True,face_fully_visible=True,feed_safe_face=True)
        proof.update(mutation)
        Path(str(picture)+'.proof.json').write_text(json.dumps(proof))
        Path(str(picture)+'.identity.json').write_text(json.dumps(proof['source_identity']))
        for f in (picture,picture.parent/'feed.jpg',picture.parent/'list.jpg'):
            f.write_bytes(b'original scene')
    matched=[]
    def check(source,alt,second,face):
        matched.append((second,face))
        return {}
    monkeypatch.setattr(cr,'public_copy',lambda *a:dict(cid=3))
    monkeypatch.setattr(cr,'same_frame',check)
    impl=SimpleNamespace(video_size=lambda p:(1920,1080) if p==src else (1280,720),
        probe=lambda *a:100,make_cover=render,_file_sha256=producer._file_sha256)
    out=tmp_path/'cover.jpg'
    assert cr.try_public_portrait(src,'https://www.bilibili.com/video/BV1AA111AAAA',100,
        10,20,'','林园',out,None,None,impl,scene_only=True) is ok
    assert matched==([(19,[120,80,160,200])] if ok else [])
    assert out.exists()==ok


@pytest.mark.parametrize('error',[None,'version','offset','short','status'])
def test_one_complete_public_track_or_reject_changed_chunk(tmp_path,error):
    original=b'0123456789ABCDEFGHIJK'
    class Response(io.BytesIO):
        status=206
    def get(request,timeout):
        start,end=map(int,request.get_header('Range').split('=')[1].split('-'))
        chunk=original[start:end+1]
        if start:
            assert request.get_header('If-range')=='"123"'
        bad=start==8
        result=Response(chunk[:-1] if bad and error=='short' else chunk)
        if bad and error=='status':
            result.status=200
        if bad and error=='offset':
            start-=1
        result.headers={'ETag':'"456"' if bad and error=='version' else '"123"',
                        'Content-Range':f'bytes {start}-{end}/{len(original)}'}
        return result
    output=tmp_path/'track'
    def run():
        return cr.fetch_track(SimpleNamespace(open=get),'https://example.org/file',len(original),output,block=4)
    if not error:
        assert run()==hashlib.sha256(original).hexdigest()
        assert output.read_bytes()==original
    else:
        with pytest.raises(ValueError):
            run()
