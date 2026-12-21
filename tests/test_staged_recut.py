import sys
from pathlib import Path
import pytest
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'linyuan/fc'),str(ROOT/'linyuan')]
import private_delivery as d
import index as fc

URL='https://example.org/mother'
ASSET='https://github.com/'+fc.REPO+'/releases/download/staging/old.mp4'
PIN='sha256:'+'b'*64

def asset():
    return dict(name='old.mp4',state='uploaded',browser_download_url=ASSET,
                digest=PIN,size=123456,id=1)

def read(path):
    return dict(tag_name='staging',id=2) if 'tags' in path else [asset()]

def history():
    return dict(source_url=URL,slug='old',asset_url=ASSET,ts=1)

@pytest.mark.parametrize('case',['valid','page','name','foreign','missing','size','digest','ambiguous','changed'])
def test_pin(case):
    h=[history()]
    a=asset()
    if case=='page':h[0]['source_url']+='x'
    if case=='name':h[0]['slug']='other'
    if case=='foreign':h[0]['asset_url']=ASSET.replace('github.com','github.com.example.org')
    if case=='missing':a['digest']=None
    if case=='size':a['size']=0
    if case=='digest':a['digest']='invalid'
    if case=='ambiguous':h.append(dict(history(),slug='b',asset_url=ASSET.replace('old.mp4','b.mp4')))
    def get(p):return read(p) if 'tags' in p else [a]
    pinned=d.archived_source(fc.REPO,dict(page_url=URL),h,get)
    if case not in ['valid','changed']:
        assert pinned is None
        return
    assert pinned==ASSET+'#'+PIN
    if case=='changed':
        a['digest']='sha256:'+'a'*64
        with pytest.raises(ValueError):d.lookup(fc.REPO,pinned,get)
    else:assert d.lookup(fc.REPO,pinned,get)==a

@pytest.mark.parametrize('known,eligible,expected',[(True,True,1),(True,False,0),(False,True,0)])
def test_admission(monkeypatch,known,eligible,expected):
    state=dict(dispatched=[history()],published={},pending_retry=[],rejected=[])
    key='ly-recut-'+'0'*24
    c=dict(page_url=URL,video_url='https://example.org/expired',key=key,
           extra={'duration':1448 if known else 0},title='林园访谈',video_id='v',source='haokan_video')
    stock=dict(inventory_fresh=True,verified_portrait=0,verified_landscape=0,daily_mix_usable=0)
    calls=[]
    monkeypatch.setattr(fc.retired,'recut_slug',lambda url:key if eligible else None)
    monkeypatch.setattr(fc,'load_state',lambda:state)
    monkeypatch.setattr(fc,'_collect_source_rejections',lambda _:0)
    monkeypatch.setattr(fc,'source_inventory',lambda *a:stock)
    monkeypatch.setattr(fc,'reserve_deficits',lambda _:dict(landscape=1,portrait=1))
    monkeypatch.setattr(fc,'landscape_admission_deficit',lambda *a:1)
    monkeypatch.setattr(fc,'obsolete_review_candidates',lambda *a:[])
    monkeypatch.setattr(fc,'weekly_full_request',lambda *a:None)
    monkeypatch.setattr(fc,'save_state',lambda _:None)
    monkeypatch.setattr(fc,'log_event',lambda *a:None)
    monkeypatch.setattr(fc,'_process_retries',lambda _:None)
    def gh(method,path,*args,**kwargs):
        if method=='POST':calls.append(args[0]);return {}
        if path.startswith('/releases/'):return read(path)
        if fc.DATA_JSON in path:return b'[]'
        if fc.SOURCE_INVENTORY_KEY in path:return b'{}'
        return dict(workflow_runs=[])
    monkeypatch.setattr(fc,'gh',gh)
    def pick(items,st,limit,audit):
        audit.update(records=1,candidate_count=1);return [c]
    monkeypatch.setattr(fc,'pick',pick)
    result=fc._dispatch_admitted({'execution_backend':'github','_refill_count':1})
    assert result['dispatched']==expected
    if expected:
        assert calls[0]['inputs']['source']==ASSET+'#'+PIN
        assert calls[0]['inputs']['auto_publish']=='false'
        assert state['dispatched'][-1]['source_url']==URL
    else:assert not calls and result.get('requires_mainland_transfer')
