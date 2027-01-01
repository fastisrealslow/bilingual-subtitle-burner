from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import hashlib
import json
import sys
import pytest
import yaml

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'linyuan'))
import stock_cover_queue as q
import replay_stock_cover as replay

NOW=1797076500
URL='https://www.bilibili.com/video/BV1AA111AAAA'
SHA='b'*64


def stock():
    part=dict(index=0,segments=[dict(start=5,end=60)],source_sha256='a'*64,
              sha256=SHA,fingerprints=dict(sha256=SHA),status='verified',
              title='林园：公司经营',render_mode='crop_delogo',resolution=dict(width=1280,height=720))
    record=dict(slug='ly-batch',source_url=URL,artifact_id=234,run_id=567,parts=[part])
    state=dict(dispatched=[dict(slug='ly-batch',source_url=URL)],published={})
    payload=dict(artifacts=[record],updated_at=NOW,quality_gate_version=q.fc.QUALITY_GATE_VERSION,
                 editorial_policy_version=q.fc.editorial.VERSION)
    return state,payload


def test_precision_and_dedup(monkeypatch):
    monkeypatch.setattr(q.fc.time,'time',lambda:NOW)
    state,data=stock()
    row=data['artifacts'][0]
    state['dispatched'].append(dict(slug='ly-old',source_url=URL))
    data['artifacts'].append(dict(row,slug='ly-old',artifact_id=123))
    old=deepcopy(data)
    jobs=q.eligible(state,data,[],NOW)
    assert len(jobs)==1 and jobs[0]['artifact_id']==234 and data==old
    assert not q.eligible(state,data,[],NOW+10800)
    assert not q.eligible(state,data,[dict(bvid=URL.split('/')[-1],no_reprint=1)],NOW)
    row['parts'][0]['cover_proof']={'automatic_cover_policy':2026121201}
    assert not q.eligible(state,data,[],NOW)


@pytest.mark.parametrize('case',['uploaded','busy','bad','unverified','expired','url','quarantine'])
def test_unavailable_never_enters_replay(monkeypatch,case):
    monkeypatch.setattr(q.fc.time,'time',lambda:NOW)
    state,data=stock()
    row=data['artifacts'][0]
    if case=='uploaded':state['published']['ly-batch']={'parts_total':1}
    if case=='busy':state['dispatched'][0]['uploading']=True
    if case=='quarantine':state['dispatched'][0]['publication_quarantined']=True
    if case=='bad':row['parts'][0]['fingerprints']={'sha256':'c'*64}
    if case=='unverified':row['parts'][0]['status']='rejected'
    if case=='expired':row['expired']=True
    if case=='url':row['source_url']='https://example.org'
    assert not q.eligible(state,data,[],NOW)


def test_round_robin_stable_stock_has_no_starvation():
    for n in (0,1,28,33,135):
        jobs=[dict(slug='ly-'+str(i),run_id=i+1,artifact_id=i+10) for i in range(n)]
        got=[q.rotate(jobs,NOW+i*43200) for i in range(max(14,(n+1)//2))]
        assert all(len(batch)<=2 for batch in got)
        assert sorted(j['artifact_id'] for batch in got for j in batch)==list(range(10,10+n))


def test_replay_proofs_and_original_bytes(tmp_path):
    class Rejected(RuntimeError):pass
    def fail(*a,**kw):raise Rejected('人脸不完整')
    producer=SimpleNamespace(probe=lambda *a:110,_download_speaker_reference=lambda *a:'ref',
                             make_new_video_cover=fail,VisualQualityError=Rejected)
    state,data=stock()
    request=data['artifacts'][0]
    source=tmp_path/'original.mp4'
    source.write_bytes(b'fixture-source')
    cover=tmp_path/'old.jpg'
    cover.write_bytes(b'fixture-cover')
    digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    row=dict(request['parts'][0],speaker='林园',slug='ly-batch',cover=cover.name,cover_title='经营',
             cover_proof={'style':'dark','sha256':digest(cover)})
    meta=tmp_path/'meta.json'
    meta.write_text(json.dumps(row))
    packed=[]
    def run():
        return replay.replay(tmp_path,source,request,state,producer=producer,pack=lambda *a:packed.append(a))
    with pytest.raises(ValueError):run()
    assert not packed
    row['source_sha256']=request['parts'][0]['source_sha256']=digest(source)
    meta.write_text(json.dumps(row))
    state['published']={'other':dict(parts=[dict(bvid='BV1234567890',fingerprints={'sha256':SHA})])}
    assert not run()['replayed'] and not packed
    state['published']={}
    assert run()['replayed'][0]['outcome']=='retained_verified_fallback'
    revised=json.loads(meta.read_text())
    assert q.fc.automatic_cover_policy_current(revised,NOW)
    assert len(packed)==1 and revised['cover_proof']['sha256']==digest(cover)
    assert revised['fingerprints']==row['fingerprints'] and cover.read_bytes()==b'fixture-cover'


def test_schedule_and_independent_acceptance():
    path=ROOT/'.github/workflows/linyuan-stock-cover-replay.yml'
    doc=yaml.load(path.read_text(),Loader=yaml.BaseLoader)
    assert doc['on']['schedule'][0]['cron']=='26 5,17 * * *'
    assert doc['jobs']['replay']['strategy']['max-parallel']=='2'
    body=path.read_text()
    assert 'linyuan-source-inventory.yml' in body and '--confirm' in body
    assert 'publish_handler' not in body and 'biliup' not in body


def test_cached_source_must_match_every_requested_part(tmp_path):
    f=tmp_path/'src.mp4'
    request={'parts':[{'source_sha256':hashlib.sha256(b'original').hexdigest()}]}
    assert not q.matches(request,f)
    f.write_bytes(b'original')
    assert q.matches(request,f)
    link=tmp_path/'other.mp4'
    link.symlink_to(f)
    assert not q.matches(request,link)
    request['parts'].append({'source_sha256':'b'*64})
    assert not q.matches(request,f)


def test_source_failure_is_reported_without_approving_or_uploading():
    import subprocess
    text=(ROOT/'.github/workflows/linyuan-stock-cover-replay.yml').read_text()
    assert 'source-download-v1-' in text and 'source_unavailable' in text
    steps=yaml.load(text,Loader=yaml.BaseLoader)['jobs']['replay']['steps']
    assert next(s for s in steps if s.get('id')=='verify')['if']=="env.STOCK_MOTHER != ''"
    for step in steps:
        if 'run' in step:
            subprocess.run(['bash','-n'],input=step['run'],text=True,check=True)


def test_retry_only_legacy_references_and_keep_them_schedulable():
    _,data=stock()
    part=data['artifacts'][0]['parts'][0]
    binding=dict(policy=2026121201,outcome='retained_verified_fallback',
                 source_sha256=part['source_sha256'],video_sha256=SHA)
    for style in ('light','dark','scene','editorial','photo'):
        part['cover_proof']=dict(style=style,stock_cover_replay=binding)
        assert q.fc.automatic_cover_policy_current(part,NOW)
        assert q.needs_replay(part,NOW)==(style in ('light','dark'))
    part['cover_proof']['style']='dark'
    binding['policy']=replay.POLICY
    assert q.fc.automatic_cover_policy_current(part,NOW)
    assert not q.needs_replay(part,NOW)


def test_editorial_replay_binds_source_frame_and_all_assets(tmp_path):
    state,data=stock()
    request=data['artifacts'][0]
    source=tmp_path/'source.mp4'
    source.write_bytes(b'original')
    digest=lambda b:hashlib.sha256(b).hexdigest()
    request['parts'][0]['source_sha256']=digest(source.read_bytes())
    cover=tmp_path/'old.jpg'
    cover.write_bytes(b'old')
    row=dict(request['parts'][0],slug='ly-batch',speaker='林园',cover=cover.name,
             cover_title='公司经营',cover_style='dark',
             cover_proof=dict(style='dark',sha256=digest(b'old')))
    meta=tmp_path/'meta.json'
    meta.write_text(json.dumps(row))
    def make(src,tracked,segments,title,speaker,out,**opts):
        assert opts['allow_editorial_fallback'] and segments==[(5,60)]
        out.write_bytes(b'new')
        (out.parent/'feed.jpg').write_bytes(b'feed')
        (out.parent/'small.jpg').write_bytes(b'small')
        proof=dict(style='editorial',source_kind='verified_source_frame',cover_layout_version=3,
                   feed_safe_crop=[160,0,1120,720],feed_aspect_ratio='4:3',feed_preview='feed.jpg',
                   feed_preview_sha256=digest(b'feed'),sha256=digest(b'new'),thumbnail='small.jpg',
                   headline_lines=[title],text_boxes=[[180,250,650,370]],font_px=112,thumbnail_font_px=14,
                   face_box=[900,150,1050,400],feed_safe_text=True,feed_safe_face=True,
                   face_fully_visible=True,no_overflow=True,text_face_overlap=False,
                   source_identity=dict(engine='opencv_yunet_sface_cpu',cosine_score=.7,threshold=.363,
                                        face_box=[120,225,96,122],sharpness=60,source_second=12))
        Path(str(out)+'.proof.json').write_text(json.dumps(proof))
        return 'editorial','scene rejected'
    producer=SimpleNamespace(probe=lambda *a:75,_download_speaker_reference=lambda *a:'ref',
                             make_new_video_cover=make,VisualQualityError=RuntimeError)
    report=replay.replay(tmp_path,source,request,state,producer=producer,pack=lambda *a:None)
    revised=json.loads(meta.read_text())
    assert report['replayed'][0]['outcome']=='verified_editorial'
    assert revised['cover_style']=='editorial' and q.fc.cover_source_rank(revised)==0
    assert cover.read_bytes()==b'new' and (tmp_path/'small.jpg').read_bytes()==b'small'
    assert not q.fc.artifact_cover_error(revised,tmp_path)
    assert q.fc.automatic_cover_policy_current(revised,NOW) and not q.needs_replay(revised,NOW)
    for field,bad in [('source_second',60),('sharpness',59.99),('cosine_score',.36),('face_box',[0,0,95,121])]:
        changed=deepcopy(revised)
        changed['cover_proof']['source_identity'][field]=bad
        assert not q.fc.automatic_cover_policy_current(changed,NOW)
        with pytest.raises(ValueError):
            replay.validate_candidate(cover,changed['cover_proof'],'editorial',[(5,60)])
    (tmp_path/'feed.jpg').write_bytes(b'swapped')
    with pytest.raises(ValueError):
        replay.validate_candidate(cover,revised['cover_proof'],'editorial',[(5,60)])


def test_shortage_targets_distinct_ready_bodies_only(monkeypatch):
    jobs=[]
    records=[]
    for i in range(20):
        row=dict(slug='ly-'+str(i),artifact_id=i+1,run_id=i+100)
        part=dict(sha256=f'{i:064x}',source_sha256=f'{i:064x}')
        jobs.append(dict(row,parts=[part]))
        records.append(dict(row,parts=[dict(part,status='verified',render_mode='live_video_card')]))
    monkeypatch.setattr(q.fc,'final_person_verified',lambda p:not p.get('person_error'))
    monkeypatch.setattr(q.fc,'portrait_release_ready',lambda p:not p.get('layout_error'))
    monkeypatch.setattr(q.fc,'automatic_cover_policy_current',lambda p,n:p.get('ready'))
    monkeypatch.setattr(q.fc.experiment,'actual_profile',lambda p:p.get('profile',q.fc.experiment.BASELINE))
    monkeypatch.setattr(q.fc.editorial,'framing_hold',lambda p:p.get('hold'))
    def pick(n=14,full=False):
        return q.refill(jobs,dict(artifacts=records),dict(full=full,ordinary_deficits=dict(portrait=n)),NOW)
    assert len(pick(50))==14 and len(pick(1))==1
    assert not pick(0) and not pick(True) and not pick(14,True)
    for i,reason in enumerate(['person_error','layout_error','ready','hold']):
        records[i]['parts'][0][reason]=True
    records[4]['parts'][0]['profile']=q.fc.experiment.TREATMENT
    records[5]['parts'].append(dict(status='verified',sha256='x',ready=True))
    jobs[6]['parts'][0]['source_sha256']=jobs[7]['parts'][0]['source_sha256']
    chosen=pick()
    assert len(chosen)==13 and all(r['artifact_id']>6 for r in chosen)
    assert all(set(r)=={'slug','artifact_id','run_id'} for r in chosen)


def test_legacy_portrait_requires_new_identity_and_layout(monkeypatch):
    monkeypatch.setattr(q.fc,'final_person_verified',lambda row,delivery:delivery and row.get('ok'))
    monkeypatch.setattr(q.fc,'portrait_release_ready',lambda row:row.get('layout'))
    monkeypatch.setattr(q.fc.editorial,'framing_hold',lambda row:row.get('hold'))
    meta=dict(render_mode='live_video_card',ok=True,layout=True)
    for style in ('dark','light'):
        previous=dict(style=style)
        assert replay.fallback_eligible(meta,previous)
        for bad in (dict(ok=False),dict(layout=False),dict(hold=True),dict(render_mode='audio_card')):
            assert not replay.fallback_eligible(dict(meta,**bad),previous)
    assert not replay.fallback_eligible(meta,dict(style='unknown'))


def test_identity_and_motion_use_separate_verified_windows(monkeypatch):
    from presentation import PORTRAIT_LARGE_LIVE_REGION as area, portrait_review_layout
    from live_motion import window_for_meta
    row=dict(layout_proof=portrait_review_layout('contrast',area))
    monkeypatch.setattr(q.fc,'portrait_release_ready',lambda item:True)
    assert replay.identity_window(row)==area
    assert window_for_meta(row)['height']<area['height']
    monkeypatch.setattr(q.fc,'portrait_release_ready',lambda item:False)
    assert replay.identity_window(row)==window_for_meta(row)


def test_mixed_batch_repairs_only_requested_ready_body(monkeypatch):
    prior=dict(index=0,sha256='a'*64,status='verified')
    target=dict(index=1,sha256='b'*64,status='verified',ok=True)
    record=dict(run_id=45,artifact_id=56,slug='ly-old',parts=[prior,target])
    original=deepcopy(record)
    parts=[dict(index=i,sha256=p['sha256'],source_sha256='c'*64) for i,p in enumerate(record['parts'])]
    monkeypatch.setattr(q,'ready_body',lambda p:p.get('ok',False))
    monkeypatch.setattr(q.fc,'automatic_cover_policy_current',lambda p,t:p.get('live'))
    selected=q.repair_parts(record,parts,NOW)
    assert selected==parts[1:] and record==original
    cap=dict(full=False,ordinary_deficits=dict(portrait=1))
    job=dict(record,parts=selected)
    assert len(q.refill([job],dict(artifacts=[record]),cap,NOW))==1
    assert q.repair_parts(record,parts[:1],NOW)==parts[:1]
    prior['live']=True
    assert not q.refill([job],dict(artifacts=[record]),cap,NOW)
    prior.update(live=False,status='pending')
    assert not q.refill([job],dict(artifacts=[record]),cap,NOW)


def test_no_media_work_after_stale_request():
    path=ROOT/'.github/workflows/linyuan-stock-cover-replay.yml'
    doc=yaml.load(path.read_text(),Loader=yaml.BaseLoader)
    steps=doc['jobs']['replay']['steps']
    assert 'request.json ]]; then exit 0' in next(s['run'] for s in steps if s.get('id')=='admission')
    for s in steps:
        if s.get('uses','').startswith(('actions/download-artifact','actions/cache/restore')) or '优先恢复原片' in s.get('name',''):
            assert "steps.admission.outputs.key != ''" in s['if']
