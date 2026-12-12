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
