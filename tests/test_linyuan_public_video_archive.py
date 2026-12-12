import json
import sys
from pathlib import Path
from urllib.error import HTTPError
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import public_video_archive as A
from seed_manager import publisher_counts

VID='abCde_f-G01'


def page(vid=VID, **kwargs):
    details=dict(videoId=vid, title='林园：投资者怎么控制风险', author='访谈中心',
                 channelId='channel', lengthSeconds='1200')
    details.update(kwargs)
    return 'ytInitialPlayerResponse = '+json.dumps(dict(playabilityStatus=dict(status='OK'),
        videoDetails=details, streamingData=dict(url='secret')))+';'


def test_only_exact_watch_metadata_counts():
    row=A.watch(VID,page())
    assert 'secret' not in json.dumps(row) and not row['direct_dispatch']
    assert not A.watch('Z'+VID[1:],page())
    assert not A.watch(VID,page().replace('OK','LOGIN_REQUIRED'))
    for change in [dict(isLive=True),dict(isPrivate=True),dict(author='园来滚雪球'),
                   dict(title='林园：解读新政策'),dict(lengthSeconds='0'),
                   dict(lengthSeconds='5401'),dict(channelId='')]:
        assert not A.watch(VID,page(**change))
    assert publisher_counts([dict(type='publisher_catalog',seeds=[
        row,row,dict(row,media_id='12345678900'),dict(row,url='https://www.youtube.com/watch?v=FAKE'),
        dict(row,source_role='mother_candidate')])])==dict(youtube=1)
    assert not publisher_counts([dict(type='publisher_catalog',seeds=[dict(row,url='https://www.youtube.com/other')])])


@pytest.fixture
def archive(tmp_path, monkeypatch):
    for filename,key in [('weibo','urls'),('netease','vcodes'),('yicai','ids'),('douyin','urls'),('haokan','vids')]:
        (tmp_path/(filename+'_seeds.json')).write_text(json.dumps({key:[]}))
    (tmp_path/'up_videos.json').write_text('[]')
    (tmp_path/'public_video_seeds.json').write_text('{"seeds":[]}')
    (tmp_path/'monitor_v2_config.json').write_text(json.dumps([
        dict(type='publisher_catalog', archive_file='public_video_seeds.json')]))
    monkeypatch.setattr(A.time,'sleep',lambda _:None)
    return tmp_path


def test_search_results_are_only_leads_and_target_stops_checks(archive):
    calls=[]
    def fetch(url):
        calls.append(url)
        if '/results?' in url:
            return 'var ytInitialData = '+json.dumps(dict(contents=dict(items=[
                dict(videoRenderer=dict(videoId=vid,title=dict(runs=[dict(text='林园：投资者怎么控制风险')])))
                for vid in (VID,VID,'12345678900')])))
        return page()
    result=A.grow(archive,1,fetch)
    assert result['added_count']==result['pending_count']==1 and len(calls)==2
    assert A.census(archive)['counts']['youtube']==1
    assert not A.grow(archive,1,fetch)['exact_checks'] and len(calls)==2
    assert 'secret' not in (archive/'public_video_seeds.json').read_text()


def test_cooldown_is_independent(archive):
    calls=[]
    def blocked(url):
        calls.append(url)
        raise HTTPError(url,429,'limited',{},None)
    assert A.grow(archive,5,blocked)['error']=='HTTPError'
    assert A.grow(archive,5,blocked)['paused_until'] and len(calls)==1
    assert A.census(archive)['total']==0


def test_matching_archive_and_video_identity():
    row=A.watch(VID,page())
    assert A.possible_repost(row,[dict(title='林园：投资者怎么控制风险？',duration_sec=1201)])
    assert not A.possible_repost(row,[dict(title='林园：投资者怎么控制风险？',duration_sec=700)])
    x=dict(row,source='xueqiu_video',id='5001834808838601649',media_id='5001834808838601649',
           url='https://xueqiu.com/vod/5001834808838601649/397131270',evidence='xueqiu_public_vod_info_v1')
    assert list(A.archive_seeds(dict(seeds=[x,dict(x,url=x['url']+'/other')])))==[x]


def test_skip_seen_searches_and_verify_video_cards(archive):
    def card(kind,vid):
        return dict(lockupViewModel=dict(contentType='LOCKUP_CONTENT_TYPE_'+kind,contentId=vid,
            metadata=dict(lockupMetadataViewModel=dict(title=dict(content='林园：投资者怎么控制风险')))))
    calls=[]
    def fetch(url):
        calls.append(url)
        if '/watch?' in url:
            assert url.endswith(VID)
            return page()
        rows=[card('PLAYLIST','12345678900')]
        if len(calls)==3:
            rows += [card('VIDEO', VID)]*2
        return 'var ytInitialData = '+json.dumps(dict(contents=dict(items=rows)))
    result=A.grow(archive,10,fetch)
    assert len(calls)==4 and len(result['queries'])==3
    assert result['exact_checks']==result['added_count']==1
    assert not A.relevant('林园最新演讲音频资料')


def test_empty_search_is_bounded(archive):
    result=A.grow(archive,10,lambda url:'var ytInitialData = {"contents":{}}')
    assert len(result['queries'])==3 and not result['exact_checks']
    assert json.loads((archive/'public_video_seeds.json').read_text())['cursor']==3


def test_long_retitled_reuploads():
    row=dict(title='讲座 林园创富要诀',duration_sec=3175)
    assert A.possible_repost(row,[dict(title='林园采访路演全集 (今日证券-创富要诀)',duration_sec=3175)])
    old=[dict(title=t,duration_sec=2155) for t in ('林园新书发布会','林园周日最新演讲','林园分享投资的真谛')]
    assert A.possible_repost(dict(title='林园分享演讲，中国巴菲特',duration_sec=2154),old)
    assert not A.possible_repost(dict(title='林园2021对谈',duration_sec=2154),old)


def test_sina_exact_identity_and_dedup(archive):
    url='https://k.sina.com.cn/article_123456_m1def45.html'
    title='林园：投资者怎么控制风险'
    player=dict(video_id='123456789',title=title,length=45003,videos=[{'url':'SECRET'}])
    def fetch(u):
        if 'search.sina' in u:
            return json.dumps(dict(code=0,data=dict(list=[dict(url=url,title=title,media_show='访谈中心')]*2)))
        if u==url:
            return title+' video_id:123456789,'
        assert 'video_id=123456789' in u
        return json.dumps(dict(code=1,data=player))
    result=A.grow_sina(archive,1,fetch)
    assert result['added_count']==result['exact_checks']==1
    assert A.census(archive)['counts']['sina']==1
    assert 'SECRET' not in (archive/'public_video_seeds.json').read_text()
    assert not A.grow_sina(archive,10,fetch)['exact_checks']
    for change in [dict(video_id='123456788'),dict(is_drm=True),dict(videos=[]),
                   dict(title='林园：内部录音'),dict(length=19000)]:
        original=player.copy()
        player.update(change)
        assert not A.sina_watch(url,'访谈中心',fetch)
        player.update(original)
    assert not A.sina_watch(url+'.fake','访谈中心',fetch)


def test_sina_quota_or_outage_does_not_pause_youtube(archive):
    def blocked(u):
        raise HTTPError(u,429,'limit',{},None)
    assert A.grow_sina(archive,10,blocked)['error']=='HTTPError'
    assert A.grow_sina(archive,10,blocked)['paused_until']
    assert 'cooldown_until' not in json.loads((archive/'public_video_seeds.json').read_text())


def test_playlist_uses_only_third_empty_slot_and_requires_watch(archive):
    original=A.watch(VID,page())
    path=archive/'public_video_seeds.json'
    path.write_text(json.dumps(dict(seeds=[original])))
    other='12345678900'
    calls=[]
    def fetch(url):
        calls.append(url)
        if '/watch?' in url:
            assert url.endswith(other)
            return page(vid=other,lengthSeconds='400')
        items=[]
        if 'playlist?list=' in url:
            items=[dict(playlistVideoRenderer=dict(videoId=vid,
                    title=dict(runs=[dict(text='林园：投资者怎么控制风险')]))) for vid in (other,VID,other)]
        return 'var ytInitialData = '+json.dumps(dict(contents=dict(items=items)))
    report=A.grow(archive,2,fetch)
    assert len(calls)==4 and report['playlist']==A.PLAYLISTS[0]
    assert len(report['queries'])==2 and report['exact_checks']==report['added_count']==1
    assert json.loads(path.read_text())['playlist_cursor']==1


def test_paper_topic_only_accepts_one_exact_video_identity(archive):
    def page_data(obj):
        return '<script id="__NEXT_DATA__" type="application/json">'+json.dumps(dict(props=dict(pageProps=obj)))+'</script>'
    def detail(i):
        video=dict(durationNum=128,playInfos=[dict(videoId=654321,duration=128,url='SECRET')])
        return dict(contId=i,detailData=dict(contentDetail=dict(contId=i,author='澎湃新闻记者',
            name='林园：如何判断市场估值',videos=video)))
    def fetch(url):
        if '/tag/' in url:
            return page_data(dict(data=dict(data=dict(tagInfo=dict(tagId=3036155,tag='林园'),
                list=[dict(contId=i,name='林园访谈') for i in ('12345678','12345679')]))))
        return page_data(detail(url.split('_')[-1]))
    report=A.grow_paper(archive,10,fetch)
    assert report['added_count']==1 and report['exact_checks']==2, report
    assert A.census(archive)['counts']['thepaper']==1
    assert 'SECRET' not in (archive/'public_video_seeds.json').read_text()
    assert not A.grow_paper(archive,10,fetch)['exact_checks']
    assert not A.paper_video('12345678',page_data(detail('12345679')))
    data=detail('12345678')
    data['detailData']['contentDetail']['videos']['durationNum']=90
    assert not A.paper_video('12345678',page_data(data))
