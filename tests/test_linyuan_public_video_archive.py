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


def test_truncated_caption_against_older_undated_page(archive):
    title='林园总最新访谈，我听了还是收获不少啊，大家来听听'
    (archive/'bilibili_seeds.json').write_text(json.dumps({'seeds':[{'title':title}]}))
    history=A.catalogue_history(archive)
    assert A.possible_repost(dict(title=title[:-4],duration_sec=619), history)
    assert not A.possible_repost(dict(title='林园总最新访谈',duration_sec=619),history)
    assert not A.possible_repost(dict(title=title[:9]+'讲的是医药行业的投资机会',duration_sec=619),history)


@pytest.mark.parametrize('byline,heading,accepted', [
    ('访谈中心','林园：投资者怎么控制风险',1),
    ('另一发布者','林园：投资者怎么控制风险',0),
    ('访谈中心','林园：如何判断行业前景',0)])
def test_finance_article_requires_matching_author_heading_and_player(archive,byline,heading,accepted):
    title='林园：投资者怎么控制风险'
    url='https://cj.sina.com.cn/articles/view/123456/m1def45'
    watch='https://k.sina.com.cn/article_123456_m1def45.html'
    def fetch(u):
        if 'search.sina' in u:
            return json.dumps(dict(code=0,data=dict(list=[dict(url=url,title=title,media_show='访谈中心')])))
        if u==watch:
            return byline+' '+heading+' video_id:123456789,'
        assert accepted and 'video_id=123456789' in u
        return json.dumps(dict(code=1,data=dict(video_id='123456789',title=title,length=51002,videos=[{}])))
    report=A.grow_sina(archive,1,fetch)
    assert 'error' not in report and report['added_count']==accepted
    assert A.census(archive)['counts'].get('sina',0)==accepted


def test_syndication_closing_card_needs_specific_shared_caption():
    candidate=dict(title='林园：英伟达市值太大了，早晚得倒霉#凤凰', duration_sec=146.008)
    older=dict(title='林园：英伟达市值太大了，早晚得倒霉。 http://t.cn/abc',duration_sec=151)
    assert A.possible_repost(candidate,[older])
    assert not A.possible_repost(candidate,[dict(older,duration_sec=201)])
    assert not A.possible_repost(candidate,[dict(older,title='林园：英伟达市值太大了，投资要看基本面')])


def test_different_clips_with_identical_topic_footers():
    old=dict(title='林园讲述涨和跌的仓位管理！#投资思维##资本市场# @乐游养生',duration_sec=104)
    new=dict(title='股神林园讲述不投高科技的理由！#投资思维##资本市场# @乐游养生',duration_sec=104)
    assert not A.possible_repost(new,[old])
    assert A.possible_repost(dict(new,title='林园讲述不投高科技的理由！#财经#'),[new])
    assert A.possible_repost(dict(new,title='【#林园讲述不投高科技的理由#】'),[new])


def test_invalid_result_page_resumes_after_cooldown(archive,monkeypatch):
    clock=[1000]
    monkeypatch.setattr(A.time,'time',lambda:clock[0])
    calls=[]
    def failed(url):
        calls.append(url)
        return 'var ytInitialData = {'
    assert A.grow(archive,10,failed)['error_stage']=='search'
    assert A.grow(archive,10,failed)['paused_until']==4600 and len(calls)==1
    clock[0]=4601
    assert A.grow(archive,10,failed)['query']==A.QUERIES[1]
    assert len(set(calls))==2 and A.census(archive)['total']==0


def test_failed_watch_moves_to_tail_without_losing_video(archive):
    path=archive/'public_video_seeds.json'
    ids=[f'{n:011d}' for n in range(12)]
    path.write_text(json.dumps(dict(seeds=[],pending=ids)))
    report=A.grow(archive,20,lambda _: 'no player')
    assert report['error_stage']=='watch' and report['exact_checks']==1
    assert json.loads(path.read_text())['pending']==ids[1:]+ids[:1]
    assert report['added_count']==0


def test_short_repost_ignores_case_and_signed_caption():
    old=dict(title='中国股神林园：趋势是研究不了的，看k线炒股都是瞎猜',duration_sec=35)
    new=dict(title='林园：趋势是研究不了的，看K线炒股都是瞎猜＠你不知道的乐游',duration_sec=31)
    assert A.possible_repost(new,[old])
    assert not A.possible_repost(dict(new,duration_sec=29),[old])
    assert not A.possible_repost(dict(new,title='林园：趋势是研究不了的，应该怎样做投资'),[old])


def test_long_verbatim_caption_with_different_publisher_bumpers():
    quote='【林园：炒股有什么技巧？】投资技巧就是两字——垄断，所有的风险都来自于竞争，把握住这两个字就可以了'
    prior=dict(title='#股市#'+quote+' http://t.cn/abc',duration_sec=29)
    new=dict(title='#致敬巴菲特# '+quote+' http://t.cn/def',duration_sec=23)
    assert A.possible_repost(new,[prior])
    assert not A.possible_repost(dict(new,title=new['title'].replace('垄断','耐心')),[prior])
    assert not A.possible_repost(dict(prior,duration_sec=34),[new])
    short=dict(title='林园谈股票投资的风险',duration_sec=23)
    assert not A.possible_repost(short,[dict(short,duration_sec=29)])


@pytest.mark.parametrize('resolved', [False,True])
def test_same_pending_long_title_waits_once_then_rechecks_watch(archive,monkeypatch,resolved):
    clock=[2000000000]
    monkeypatch.setattr(A.time,'time',lambda:clock[0])
    title='林园：过去20年产品不降价的公司才是真正的好公司'
    queue=archive/'.automation/seed_growth_leads.json'
    queue.parent.mkdir()
    queue.write_text(json.dumps(dict(version=1,leads=[dict(bvid='BV1t4iLB2EkA',
        catalog_title=title,catalog_author='访谈',catalog_duration=4820)])))
    path=archive/'public_video_seeds.json'
    path.write_text(json.dumps(dict(seeds=[],pending=[VID])))
    calls=[]
    def fetch(url):
        if '/watch?' in url:
            calls.append(url)
            return page(title=title,lengthSeconds='4820')
        return 'var ytInitialData = {"contents":{}}'
    r=A.grow(archive,10,fetch)
    assert r['pending_title_matches']==1 and r['added_count']==0
    assert A.census(archive)['total']==0
    assert not A.grow(archive,10,fetch)['exact_checks']
    if resolved:
        config=archive/'monitor_v2_config.json'
        config.write_text(json.dumps(json.loads(config.read_text()) + [
            dict(type='bilibili_series',seeds_file='bilibili_seeds.json')]))
        (archive/'bilibili_seeds.json').write_text(json.dumps(dict(seeds=[
            dict(bvid='BV1t4iLB2EkA',title=title,pages=[dict(duration=4820)])])))
    clock[0]+=86401
    r=A.grow(archive,10,fetch)
    assert len(calls)==2 and r['added_count']==int(not resolved)
    assert not json.loads(path.read_text())['awaiting_bilibili']
    assert A.census(archive)['total']==1


def test_short_playlist_exact_check_stays_within_existing_budget(archive):
    path=archive/'public_video_seeds.json'
    path.write_text(json.dumps(dict(seeds=[A.watch(VID,page())],playlist_cursor=len(A.PLAYLISTS)-1)))
    def fetch(url):
        if '/watch?' in url:
            return page(vid=url.split('=')[-1],title='林园：谈价值投资',lengthSeconds='10')
        items=[]
        if 'playlist?list=' in url:
            assert url.endswith('PL1MtZBTJ2WVl7WRqphkDQtZNIvWAjkS9r')
            items=[dict(playlistVideoRenderer=dict(videoId=str(10000000000+i),
                title=dict(runs=[dict(text='林园：谈价值投资')]))) for i in range(11)]
        return 'var ytInitialData = '+json.dumps(dict(contents=dict(items=items)))
    r=A.grow(archive,100,fetch)
    assert r['added_count']==0 and r['exact_checks']==8 and r['pending_count']==3


def test_retitled_youtube_clip_needs_runtime_publisher_and_shared_terms(archive):
    row=dict(source='youtube_video',title='股神林园：投资组合中要有成长股，胆大最重要',duration_sec=61,author='访谈中心')
    old=dict(title='林园说投资组合 一个成长一个派息 市场趋势向上的话需要胆大',
             observed_author='访谈中心',pages=[dict(duration=62)])
    path=archive/'bilibili_seeds.json'
    path.write_text(json.dumps(dict(seeds=[old])))
    history=A.catalogue_history(archive)
    assert A.possible_repost(row,history)
    assert not A.possible_repost(dict(row,author='其他作者'),history)
    assert not A.possible_repost(dict(row,duration_sec=59),history)
    assert not A.possible_repost(dict(row,title='股神林园：投资股票需要耐心和时间'),history)
    path.write_text(json.dumps(dict(seeds=[dict(old,pages=[dict(duration=62),dict(duration=400)])])))
    assert not A.possible_repost(row,A.catalogue_history(archive))


def test_shorts_tab_is_a_lead_only_and_advances_to_channel_search(archive):
    path = archive/'public_video_seeds.json'
    path.write_text(json.dumps(dict(seeds=[A.watch(VID, page())],
                                   playlist_cursor=len(A.PLAYLISTS)+len(A.SHORTS_CHANNELS)-1)))
    calls = []
    def card(vid, title='林园：医药投资'):
        return dict(shortsLockupViewModel=dict(
            onTap=dict(innertubeCommand=dict(reelWatchEndpoint=dict(videoId=vid))),
            overlayMetadata=dict(primaryText=dict(content=title))))
    def fetch(url):
        calls.append(url)
        if '/watch?' in url:
            vid = url.split('=')[-1]
            return page(vid=vid, title='林园：医药投资', lengthSeconds='141' if vid=='12345678901' else '12')
        items = []
        if url.endswith('/shorts'):
            items = [card(VID), card('12345678901'), card('12345678901'), card('12345678902'),
                     card('12345678903', '风景'), card('bad'), dict(shortsLockupViewModel=dict(onTap=None))]
        return 'var ytInitialData = '+json.dumps(dict(contents=dict(items=items)))
    r = A.grow(archive, 10, fetch)
    assert len(calls)==5 and calls[2].endswith('/'+A.SHORTS_CHANNELS[-1]+'/shorts')
    assert r['exact_checks']==2 and r['added_count']==1
    data = json.loads(path.read_text())
    assert data['playlist_cursor']==len(A.PLAYLISTS)+len(A.SHORTS_CHANNELS) and data['seeds'][-1]['id']=='12345678901'


def test_reworded_short_same_uploader_needs_matching_duration_and_content():
    a = dict(source='youtube_video', author='访谈发布者', duration_sec=45,
             title='林园：股市向上的趋势正在明朗#财经 #股票')
    b = dict(a, title='林园：现在估值在合理的区间，趋势正在向上')
    assert A.possible_repost(b, [a])
    assert not A.possible_repost(b, [dict(a, author='其他发布者')])
    assert not A.possible_repost(b, [dict(a, duration_sec=46)])
    assert not A.possible_repost(dict(b, title='林园：企业怎么选择#财经 #股票'), [a])


def test_sina_dry_page_borrows_one_search_and_resumes(archive, monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    monkeypatch.setattr(A, 'SINA_TOPICS', ('价值投资',))
    calls = []
    def search(url):
        params = parse_qs(urlsplit(url).query)
        calls.append((params['q'][0], int(params['page'][0])))
        return json.dumps(dict(code=0, data=dict(list=[dict(title='无关')] * 20)))
    for _ in range(4):
        report = A.grow_sina(archive, 10, search)
        assert not report['added_count'] and not report['exact_checks'] and 'error' not in report
    assert calls == [('林园', 1), ('林园 价值投资', 1), ('林园', 2), ('林园 价值投资', 2)]


def test_reworded_closing_phrase_requires_similar_full_caption():
    older = dict(title='股神林园：我赚钱不是靠运气，是靠这个方法', duration_sec=86)
    new = dict(title='林园：我炒股不是靠运气，是靠这个方法。#林园#', duration_sec=82)
    assert A.possible_repost(new, [older])
    assert not A.possible_repost(dict(new, duration_sec=71), [older])
    assert not A.possible_repost(dict(new, title='林园：估值变化如何判断？不是靠运气，是靠这个方法'), [older])
    assert not A.possible_repost(dict(new, title=new['title']+'上集'), [dict(older, title=older['title']+'下集')])


def test_channel_archive_uses_empty_slot_checks_watch_id_and_wraps(archive):
    path = archive/'public_video_seeds.json'
    last = len(A.PLAYLISTS) + len(A.SHORTS_CHANNELS) + len(A.SEARCH_CHANNELS) - 1
    path.write_text(json.dumps(dict(seeds=[A.watch(VID, page())], playlist_cursor=last)))
    calls = []
    good, bad = '12345678901', '12345678902'

    def fetch(url):
        calls.append(url)
        if '/watch?' in url:
            return page(vid=good, lengthSeconds='311')
        items = []
        if '/channel/' in url:
            items = [dict(videoRenderer=dict(videoId=v, title=dict(runs=[dict(text='林园谈估值') ])))
                     for v in (VID, bad, good, good)]
        return 'var ytInitialData = ' + json.dumps(dict(contents=dict(items=items)))

    result = A.grow(archive, 10, fetch)
    assert len(calls) == 5 and len(result['queries']) == 2
    assert calls[2].endswith('/' + A.SEARCH_CHANNELS[-1] + '/search?query=' + A.quote('林园'))
    assert result['exact_checks'] == 2 and result['added_count'] == 1
    state = json.loads(path.read_text())
    assert state['playlist_cursor'] == 0 and bad in state['deferred']
    assert state['seeds'][-1]['id'] == good and not state['seeds'][-1]['direct_dispatch']


def test_channel_topics_rotate_independently_without_extra_searches(archive):
    path = archive / 'public_video_seeds.json'
    offset = len(A.PLAYLISTS) + len(A.SHORTS_CHANNELS)
    state = dict(seeds=[A.watch(VID, page())], playlist_cursor=offset)
    calls = []

    def empty(url):
        calls.append(url)
        return 'var ytInitialData = ' + json.dumps(dict(contents={}))

    for idx, query in [(0, '林园'), (1, '林园'), (0, '林园 2025')]:
        state['playlist_cursor'] = offset + idx
        path.write_text(json.dumps(state))
        calls.clear()
        result = A.grow(archive, 10, empty)
        assert len(calls) == 3 and calls[-1].endswith('/search?query=' + A.quote(query))
        assert result['channel_query'] == query and result['added_count'] == 0
        state = json.loads(path.read_text())
    assert state['channel_topic_cursors'] == dict(zip(A.SEARCH_CHANNELS, [2, 1]))


def test_sina_impersonation_reports_are_not_interviews():
    assert not A.sina_candidate('A股大涨，“徐翔”归来？“王亚伟、林园、但斌”直播？真相竟是……')
    assert not A.sina_candidate('有人冒充林园开设投资直播间')
    assert A.sina_candidate('林园直播回应投资者：牛市初期怎样判断估值')


def test_comparison_alone_is_not_a_speaker_credit():
    for text in ('珍大户：找有垄断属性的公司，和林园说的一样',
                 '某投资人课程，跟林园老师的观点一致'):
        assert not A.watch(VID, page(title=text))
    assert A.watch(VID, page(title='林园谈选股：什么样的股票值得买？'))


def test_sina_failed_single_page_yields_to_new_lead_after_cooldown(archive, monkeypatch):
    path = archive / 'public_video_seeds.json'
    bad = 'https://k.sina.com.cn/article_123456_m1def45.html'
    good = 'https://k.sina.com.cn/article_123456_m1def46.html'
    title = '林园：投资者怎么控制风险'
    calls = []
    clock = [1000]
    monkeypatch.setattr(A.time, 'time', lambda: clock[0])

    def fetch(url):
        calls.append(url)
        if 'search.sina' in url:
            lead = bad if clock[0] == 1000 else good
            return json.dumps(dict(code=0, data=dict(list=[
                dict(url=lead, title=title, media_show='访谈中心')])))
        if url == bad:
            raise HTTPError(url, 503, 'offline', {}, None)
        if url == good:
            return title + ' video_id:123456789,'
        return json.dumps(dict(code=1, data=dict(video_id='123456789',
            title=title, length=45003, videos=[{'url':'SECRET'}])))

    assert A.grow_sina(archive, 1, fetch)['error'] == 'HTTPError'
    assert A.grow_sina(archive, 1, fetch)['paused_until'] == 4600
    assert len(calls) == 2
    clock[0] += 3601
    assert A.grow_sina(archive, 1, fetch)['added_count'] == 1
    state = json.loads(path.read_text())
    assert state['seeds'][0]['url'] == good
    assert state['sina_scan']['pending'] == [[bad, '访谈中心']]
    assert bad not in state['sina_scan']['seen'] and calls.count(bad) == 1
