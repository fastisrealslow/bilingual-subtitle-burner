from pathlib import Path
import json, hashlib,zipfile,sys
from datetime import datetime,timezone
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import private_bundle as b

def asset():
    name='101-ly-ok-'+'a'*64+'.zip'
    return dict(name=name,id=987,state='uploaded',size=234,digest='sha256:'+'a'*64,
        created_at=datetime.now(timezone.utc).isoformat(),uploader={'login':'github-actions[bot]'},
        browser_download_url=f'https://github.com/{b.REPO}/releases/download/{b.TAG}/'+name)

@pytest.mark.parametrize('bad',[{'id':0},{'size':0},{'state':'starter'},{'digest':'sha256:'+'b'*64},
    {'browser_download_url':'https://example.org/elsewhere'},{'uploader':{'login':'other'}},{'name':'../x.zip'}])
def test_private_asset_rejected(bad):
    with pytest.raises(ValueError):b.record({**asset(),**bad})

def test_merge():
    a=b.record(asset())
    assert a['workflow_run']==dict(id=101) and a['id']==b.BASE+987
    rows={}
    b.merge(rows,{},[a])
    assert not rows
    b.merge(rows,{'ly-ok'},[a])
    assert rows['ly-ok']==a
    b.merge(rows,{'ly-ok'},[dict(a,id=8,created_at='1999')])
    assert rows['ly-ok']==a

@pytest.mark.parametrize('bad',[{'publishable':False},{'final_clean_verified':False},{'slug':'other'},{'fingerprints':{'sha256':'bad'}},{}])
def test_bundle(tmp_path,bad):
    data=dict(slug='ly-ok',final='real.mp4',fingerprints={'sha256':hashlib.sha256(b'original').hexdigest()})
    with zipfile.ZipFile(tmp_path/'a.zip','w') as z:
        z.writestr('meta.json',json.dumps({**data,**bad}));z.writestr('real.mp4',b'original')
    with zipfile.ZipFile(tmp_path/'a.zip') as z:
        if bad:
            with pytest.raises(ValueError):b.validate(z,'ly-ok')
        else:b.validate(z,'ly-ok')

def test_private_only(monkeypatch):
    monkeypatch.setenv('GITHUB_REPOSITORY',b.REPO)
    monkeypatch.setenv('GITHUB_REF','refs/heads/main')
    monkeypatch.setattr(b,'api',lambda path:{'private':False})
    with pytest.raises(ValueError):b.private()

@pytest.mark.parametrize('hour,receipts,skip',[(8,[],True),(10,[],False),(13,[10],True),
        (16,[10,16],False),(21,[10,14,16,21],True),(22,[10,14,16],False)])
def test_cheap_preflight(hour,receipts,skip):
    from private_slot_check import idle
    now=datetime(2026,12,21,hour)
    assert idle(now,{'date':'2026-12-21','published_hours':receipts})==skip


def test_rotation(monkeypatch):
    today=datetime.now(timezone.utc).date()
    tag=b.bucket(today)
    assert b.bucket(today-today.weekday()*b.timedelta(days=1))==tag
    assert b.bucket(today-b.timedelta(days=7))!=tag
    monkeypatch.setattr(b,'private',lambda:None)
    monkeypatch.setattr(b,'api',lambda path:[{'ref':'refs/tags/'+t} for t in (tag,b.TAG,b.TAG+'-19990101','irrelevant')])
    monkeypatch.setattr(b,'release_items',lambda name:iter([name]))
    assert set(b.items())=={tag,b.TAG}
    item=asset()
    item['browser_download_url']=item['browser_download_url'].replace(b.TAG,tag)
    assert b.record(item)['id']==b.BASE+987
