import sys
from pathlib import Path

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import platform_comments as m

B='BV1234567890'
P=dict(bvid=B,title='林园：港股和白酒库存',ts=100,duration_sec=100)
V=dict(bvid='BV0123456789',title='林园：生产效率',duration=120,pubdate=300,
       desc='#财经#\n聊消费\n\n00:00 开场\n00:15 港股\n01:26 白酒的成本和售价\n\n来源')
O=dict(bvid=B,title=P['title'],state=0,owner={'mid':m.OWNER_MID},duration=100,pubdate=100,
       cid=1,ugc_season=dict(id=123,title='林园｜消费'))

def test_one_point_one_link():
    t=m.select(V,[P],lambda b:O)
    assert t.startswith('01:26 白酒的成本和售价。') and '白酒库存' in t
    assert t.count('https://')==1 and t.endswith(B) and '00:15' not in t

@pytest.mark.parametrize('diff',[dict(state=-4),dict(owner=dict(mid=99)),dict(ugc_season={}),
    dict(title='别的稿件'),dict(pubdate=500),dict(duration=35)])
def test_no_invalid_link(diff):
    assert 'https' not in m.select(V,[P],lambda b:dict(O,**diff))

@pytest.mark.parametrize('diff',[dict(ts=-2000000),dict(ts=310),dict(bvid=V['bvid']),dict(title='林园：天气')])
def test_skip_before_lookup(diff):
    assert 'https' not in m.select(V,[dict(P,**diff)],None)

def test_bad_clock():
    for desc in ['00:10 白酒','00:00 甲\n03:00 乙','#财经#\n00:45 前情\n\n00:00 甲\n00:15 白酒要怎么存']:
        assert not m.select(dict(V,desc=desc),[],None)

def test_never_post_twice(tmp_path,monkeypatch):
    monkeypatch.setattr(m,'ROOT',tmp_path)
    monkeypatch.setattr(m.subprocess,'run',lambda *a,**kw:None)
    m.reserve(B,'hello')
    monkeypatch.setattr(m.time,'time',lambda:10**11)
    assert m.process(None,P,[],True)['status']=='reserved'
    with pytest.raises(FileExistsError):m.reserve(B,'changed')

def test_own_reply_blocks_send(tmp_path,monkeypatch):
    monkeypatch.setattr(m,'ROOT',tmp_path)
    monkeypatch.setattr(m,'replies',lambda *args:([{}],1))
    class Client:
        def video(self,b):
            return dict(O,desc='00:00 开场\n00:24 估值怎么看才合理')
    assert m.process(Client(),P,[],True)['status']=='existing_or_incomplete'

def test_verify_reserved_without_reposting(tmp_path,monkeypatch):
    monkeypatch.setattr(m,'ROOT',tmp_path)
    monkeypatch.setattr(m.subprocess,'run',lambda *a,**kw:None)
    monkeypatch.setenv('BILIBILI_COOKIES','test')
    url='https://www.bilibili.com/video/'+B
    m.reserve(B,url)
    class Client:
        def __init__(self,*args):
            self.session=type('Session',(),dict(cookies={}))()
        def video(self,b):
            return dict(aid=12)
        def call(self,path,**kw):
            assert path=='/x/v2/reply/main' and 'payload' not in kw
            return dict(cursor=dict(is_end=True,all_count=1),replies=[
                dict(state=0,rpid=42,mid=m.OWNER_MID,content=dict(message=url,jump_url={url:dict(state=0)}))])
    monkeypatch.setattr(m,'Client',Client)
    assert m.process(Client(),P,[],True)==dict(status='public',rpid='42',link_recognized=True)
