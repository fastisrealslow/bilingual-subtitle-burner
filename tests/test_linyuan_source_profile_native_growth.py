import json
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlsplit
from urllib.error import HTTPError

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'linyuan'))
import seed_growth as growth
import seed_campaign
from source_profile import ROOT, load_source_profile, require_review_workspace
from source_profile_review import initialize

PROFILE = load_source_profile('munger')
LINYUAN = load_source_profile('linyuan')
PARENT, OTHER, DENIED, SIBLING = 'BV0000000001', 'BV0000000002', 'BV0000000003', 'BV0000000004'


def test_config_preserves_native_queries_and_rotations():
    assert (len(LINYUAN.queries),len(LINYUAN.long_queries),len(LINYUAN.archive_queries),
            len(LINYUAN.interview_queries),len(LINYUAN.broad_archive_queries)) == (56,26,92,20,40)
    for priority in (False,True):
        legacy, configured = {},{}
        for _ in range(50):
            assert list(growth.discovery_queries(None, priority, legacy)) == list(
                growth.discovery_queries(None, priority, configured, profile=LINYUAN))
        assert legacy == configured
    for broaden in (False,True):
        legacy, configured = {},{}
        for _ in range(25):
            assert list(growth.archive_batch(None,legacy,9,broaden=broaden)) == list(
                growth.archive_batch(None,configured,9,broaden=broaden,profile=LINYUAN))
        assert legacy == configured


def test_profile_identity_and_noise_filters():
    assert PROFILE.title_allowed('Charlie Munger full interview')
    assert PROFILE.title_allowed('芒格书院：芒格与李录对话')
    assert not PROFILE.title_allowed('林园 专访')
    assert not PROFILE.title_allowed('The Mungersaurus interview')
    assert not PROFILE.title_allowed('芒格观点 AI生成')
    assert growth.discovery_exclusion({'catalog_title':'林园访谈'},profile=PROFILE)
    assert PROFILE.speaker_title_hint('芒格 完整访谈')
    assert not PROFILE.speaker_title_hint('芒格')


def test_review_workspace_refuses_production_and_cross_profile(tmp_path):
    base=initialize(tmp_path/'munger',PROFILE)
    with pytest.raises(ValueError,match='profile mismatch'):
        initialize(base,LINYUAN)
    with pytest.raises(ValueError,match='outside'):
        require_review_workspace(ROOT,PROFILE)
    with pytest.raises(ValueError,match='marker'):
        require_review_workspace(tmp_path/'missing',PROFILE)
    (base/'linked').symlink_to(ROOT/'bilibili_seeds.json')
    with pytest.raises(ValueError,match='symlink'):
        require_review_workspace(base,PROFILE)


def test_original_native_search_and_verify_engine_with_munger_profile(tmp_path,monkeypatch):
    base=initialize(tmp_path/'munger',PROFILE)
    calls=[]
    monkeypatch.setattr(growth.time,'sleep',lambda _:None)
    def fetch(url, **kwargs):
        route=urlsplit(url);params=parse_qs(route.query)
        calls.append((route.path,params))
        if 'search/type' in route.path:
            return json.dumps({'code':0,'data':{'result':[
                {'bvid':PARENT,'title':'<em>芒格</em> 完整访谈','author':'访谈制作者','duration':'30:00'},
                {'bvid':OTHER,'title':'林园 完整访谈','author':'其他制作者','duration':'31:00'},
                {'bvid':DENIED,'title':'Charlie Munger full interview','author':'独立制作者','duration':'25:00'}]}})
        bvid=params['bvid'][0]
        pages=[dict(page=1,cid=100,duration=1800,part='访谈')]
        data=dict(bvid=bvid,title='芒格 完整访谈',owner=dict(name='独立核实作者',mid=100),
                  rights=dict(no_reprint=1 if bvid==DENIED else 0),pages=pages)
        if bvid==PARENT:
            data['ugc_season']=dict(sections=[dict(episodes=[dict(bvid=SIBLING,
                arc=dict(title='芒格 第二次访谈',author=dict(name='独立核实作者')),pages=pages)])])
        return json.dumps(dict(code=0,data=data))
    monkeypatch.setattr(seed_campaign,'metadata_session',lambda:fetch)
    report=growth.run(base,target=10,limit=4,profile=PROFILE)
    assert set(report['added_bvids']) == {PARENT,DENIED,SIBLING}
    assert report['accepted_mp4_count']==report['rights_approved_count']==0
    assert not report['production_dispatch']
    rows=json.loads((base/'bilibili_seeds.json').read_text())['seeds']
    assert all(r['profile']=='munger' and not r['direct_dispatch'] and not r['media_verified']
               and r['rights_status']=='not_determined' for r in rows)
    assert next(r for r in rows if r['bvid']==DENIED)['reuse_hold_reason']=='provider_no_reprint'
    search=[p['keyword'][0] for r,p in calls if 'search/type' in r]
    assert all(PROFILE.title_allowed(q) for q in search)
    assert OTHER not in [p['bvid'][0] for r,p in calls if 'view' in r]
    # The exact same native queue resumes without duplicating previously verified parents.
    second=growth.run(base,target=10,limit=4,profile=PROFILE)
    assert second['added_count']==0


def test_restriction_stops_native_profile_without_fallback(tmp_path,monkeypatch):
    base=initialize(tmp_path/'m',PROFILE)
    calls=[]
    def blocked(url,**kw):
        calls.append(url)
        raise HTTPError(url,412,'restricted',{},None)
    monkeypatch.setattr(seed_campaign,'metadata_session',lambda:blocked)
    report=growth.run(base,target=10,limit=4,profile=PROFILE)
    assert len(calls)==1 and report['verification_paused']['http_status']==412
    again=growth.run(base,target=10,limit=4,profile=PROFILE)
    assert len(calls)==1 and again['verification_paused']['http_status']==412
    assert again['after']['total']==0


def test_review_rejects_production_credentials_even_before_requests(tmp_path,monkeypatch):
    base=initialize(tmp_path/'m',PROFILE)
    monkeypatch.setenv('BILIBILI_COOKIES','fixture-not-real')
    with pytest.raises(ValueError,match='production Bilibili cookies'):
        growth.run(base,profile=PROFILE)


def test_weibo_profile_native_search_verify_and_durable_dedup(tmp_path,monkeypatch):
    import seed_pool_growth as pool
    base=initialize(tmp_path/'m',PROFILE)
    monkeypatch.setattr(pool.time,'sleep',lambda _:None)
    first='5355011066565501';wrong='5355011066565502'
    calls=[]
    def record(mid, title):
        return dict(mid=mid,text_raw=title,user=dict(screen_name='访谈制作方'),
            page_info=dict(object_id=f'1034:{mid}',media_info=dict(duration=1800,
                 stream_url_hd=f'https://cdn.example.com/{mid}.mp4?Expires=1234567890')))
    def request(url,headers):
        p=urlsplit(url);args=parse_qs(p.query);calls.append((p.path,args))
        if 'search' in p.path:
            return json.dumps(dict(statuses=[record(first,'芒格 真实访谈'),record(wrong,'林园 真实访谈')]))
        return json.dumps(dict(data=record(args['id'][0],'芒格 真实访谈')))
    report=pool.grow_weibo(base,target=10,limit=4,session=lambda:(request,'synthetic-token'),profile=PROFILE)
    assert report['added_count']==1 and report['added_mids']==[first]
    assert report['accepted_mp4_count']==report['rights_approved_count']==0 and not report['production_dispatch']
    data=json.loads((base/'weibo_seeds.json').read_text())
    assert data['verified_sources'][0]['profile']=='munger'
    assert data['verified_sources'][0]['direct_dispatch'] is False
    assert not data['verified_sources'][0]['media_verified']
    assert not any('cdn.example.com' in p.read_text() or 'synthetic-token' in p.read_text()
                   for p in base.rglob('*.json'))
    assert all(PROFILE.title_allowed(args['q'][0]) for path,args in calls if 'search' in path)
    assert pool.grow_weibo(base,target=10,limit=4,session=lambda:(request,'synthetic-token'),profile=PROFILE)['added_count']==0


def test_weibo_profile_requires_explicit_session_and_keeps_cooldown(tmp_path):
    import seed_pool_growth as pool
    base=initialize(tmp_path/'m',PROFILE)
    with pytest.raises(ValueError,match='explicit permitted review session'):
        pool.grow_weibo(base,profile=PROFILE)
    calls=[]
    def blocked(url,headers):
        calls.append(url)
        raise HTTPError(url,403,'restricted',{},None)
    report=pool.grow_weibo(base,target=10,limit=4,session=lambda:(blocked,'fixture'),profile=PROFILE)
    assert len(calls)==1 and not report['added_count']
    again=pool.grow_weibo(base,target=10,limit=4,session=lambda:(blocked,'fixture'),profile=PROFILE)
    assert len(calls)==1 and again['paused_until']>0


def test_shared_pool_entry_reports_review_provider_without_session(tmp_path,monkeypatch):
    import seed_pool_growth as pool
    base=initialize(tmp_path/'m',PROFILE)
    calls=[]
    def blocked(url,**kw):
        calls.append(url)
        raise HTTPError(url,412,'restricted',{},None)
    monkeypatch.setattr(seed_campaign,'metadata_session',lambda:blocked)
    r=pool.run(base,profile=PROFILE,limit=4)
    assert len(calls)==1 and r['providers']['bilibili']['verification_paused']
    assert r['providers']['weibo']['status']=='review_access_not_configured'
    assert r['profile']=='munger' and r['added_count']==0 and not r['production_dispatch']
    assert r['accepted_mp4_count']==0


def test_native_publisher_discovery_and_exact_metadata_profiles(tmp_path,monkeypatch):
    import public_video_archive as arch
    from seed_campaign import census
    base=initialize(tmp_path/'m',PROFILE)
    monkeypatch.setattr(arch.time,'sleep',lambda _:None)
    vid='abCde_f-G01'; other='12345678900'
    url='https://k.sina.com.cn/article_123456_m1def45.html'
    calls=[]
    def yt(u):
        calls.append(u)
        if '/results?' in u:
            return 'var ytInitialData = '+json.dumps(dict(contents=dict(items=[
                dict(videoRenderer=dict(videoId=vid,title=dict(runs=[dict(text='Charlie Munger full interview')]))),
                dict(videoRenderer=dict(videoId=other,title=dict(runs=[dict(text='林园访谈')])))])))
        assert u.endswith(vid)
        return 'ytInitialPlayerResponse = '+json.dumps(dict(playabilityStatus=dict(status='OK'),
            videoDetails=dict(videoId=vid,title='Charlie Munger full interview',author='访谈制作者',
                             channelId='channel',lengthSeconds='1200'),streamingData=dict(url='NOT_PERSISTED')))
    def sina(u):
        if 'search.sina' in u:
            return json.dumps(dict(code=0,data=dict(list=[dict(url=url,title='芒格 投资对话',media_show='采访机构')])))
        if u==url:
            return '芒格 投资对话 video_id:123456789,'
        return json.dumps(dict(code=1,data=dict(video_id='123456789',title='芒格 投资对话',length=1800000,
                                                videos=[{'url':'NOT_PERSISTED'}])))
    assert arch.grow(base,10,yt,profile=PROFILE)['added_count']==1
    assert len(calls)==2 and '林园' not in calls[0]
    assert arch.grow_sina(base,10,sina,profile=PROFILE)['added_count']==1
    assert census(base,profile=PROFILE)['counts']['youtube']==1
    assert census(base,profile=PROFILE)['counts']['sina']==1
    rows=json.loads((base/'public_video_seeds.json').read_text())['seeds']
    assert all(r['profile']=='munger' and not r['direct_dispatch'] and not r['media_verified']
               and not r['editorial_approved'] and r['rights_status']=='not_determined' for r in rows)
    assert 'NOT_PERSISTED' not in (base/'public_video_seeds.json').read_text()
    # The existing Lin Yuan admission path cannot count these review-only records.
    assert census(base)['total']==0
    with pytest.raises(ValueError,match='explicit permitted review fetcher'):
        arch.grow(base,10,profile=PROFILE)


def test_archive_provider_cooldown_does_not_poison_other_provider(tmp_path,monkeypatch):
    import public_video_archive as arch
    base=initialize(tmp_path/'m',PROFILE)
    calls=[]
    def blocked(url):
        calls.append(url)
        raise HTTPError(url,403,'restricted',{},None)
    assert arch.grow_sina(base,10,blocked,profile=PROFILE)['error']=='HTTPError'
    assert arch.grow_sina(base,10,blocked,profile=PROFILE)['paused_until']
    assert len(calls)==1
    assert 'cooldown_until' not in json.loads((base/'public_video_seeds.json').read_text())
