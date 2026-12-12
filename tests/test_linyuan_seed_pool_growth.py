"""Actual metadata, provider independence and video-level deduplication."""
import json
from pathlib import Path
import sqlite3
import sys
from urllib.error import HTTPError

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import seed_pool_growth as G

MID = '5355011066565501'


@pytest.fixture
def base(tmp_path, monkeypatch):
    for kind, key in [('douyin','urls'), ('weibo','urls'), ('haokan','vids'), ('netease','vcodes'), ('yicai','ids')]:
        (tmp_path / (kind + '_seeds.json')).write_text(json.dumps({key: []}))
    (tmp_path / 'monitor_v2_config.json').write_text('[]')
    (tmp_path / 'up_videos.json').write_text('[]')
    (tmp_path / '.automation').mkdir()
    with sqlite3.connect(tmp_path / 'monitor_v2.db') as c:
        c.execute('CREATE TABLE items (id TEXT, source TEXT, title TEXT, author TEXT, extra TEXT)')
    monkeypatch.setattr(G.time, 'sleep', lambda _: None)
    return tmp_path


def lead(base, mid=MID, title='林园完整访谈：我的投资经历', **extra):
    with sqlite3.connect(base / 'monitor_v2.db') as c:
        c.execute('INSERT INTO items VALUES (?,?,?,?,?)', (mid, 'weibo_search', title, '实际发布者',
            json.dumps(dict(mid=mid, duration=1800, has_video=True, **extra))))


def status(mid=MID, **changes):
    return dict(mid=mid, text_raw='林园完整访谈：我的投资经历', user=dict(screen_name='实际发布者'),
        page_info=dict(object_id='1034:5355011066565501', media_info=dict(duration=1800,
            stream_url_hd='https://cdn.example.com/video123.mp4?Expires=SECRET')), **changes)


def session(rows):
    def request(url, headers):
        mid=url.rsplit('=', 1)[-1]
        value=rows[mid]
        if isinstance(value, Exception): raise value
        return json.dumps(value)
    return lambda: (request, 'not-persisted-token')


def test_provider_restriction_does_not_stop_an_independent_provider(base, monkeypatch):
    lead(base)
    monkeypatch.setattr(G.bilibili, 'run', lambda *a, **kw: dict(added_count=0,
        verification_paused=dict(reason='provider_restricted', http_status=412)))
    original=G.grow_weibo
    monkeypatch.setattr(G, 'grow_weibo', lambda *a, **kw: original(*a, **kw, session=session({MID:status()})))
    report=G.run(base)
    assert report['target']==10000 and report['after']['total']==1 and report['added_count']==1
    assert report['providers']['bilibili']['verification_paused']['http_status']==412
    assert report['accepted_mp4_count']==report['rights_approved_count']==0
    assert report['production_dispatch'] is False
    saved=(base/'weibo_seeds.json').read_text()
    assert 'SECRET' not in saved and 'not-persisted-token' not in saved
    row=json.loads(saved)['verified_sources'][0]
    assert row['source_parent_id']=='weibo:1034:5355011066565501'
    assert row['media_verified'] is row['editorial_approved'] is False


def test_reposted_video_and_expiring_url_changes_do_not_inflate_seed_count(base):
    second='5355011066565502'
    lead(base);lead(base,second)
    rows={MID:status(), second:{**status(), 'mid':second}}
    rows[second]['page_info']['media_info']['stream_url_hd']='https://cdn.example.com/video123.mp4?Expires=DIFFERENT'
    r=G.grow_weibo(base,session=session(rows))
    assert r['added_count']==1 and r['duplicate_video_count']==1


def test_existing_video_path_dedup_does_not_depend_on_saved_new_identity_records(base):
    old='5355011066565500'
    (base/'weibo_seeds.json').write_text(json.dumps(dict(urls=['https://m.weibo.cn/detail/'+old])))
    lead(base,old,video_url='https://cdn.example.com/video123.mp4?Expires=OLD')
    lead(base)
    assert G.grow_weibo(base,session=session({MID:status()}))['added_count']==0


@pytest.mark.parametrize('change',[
    dict(retweeted_status=dict(mid='5355011066565599')),
    dict(text_raw='其他人谈投资，像下一个林园'),
    dict(mid='5355011066565599'),
    dict(user={}),
    dict(page_info={}),
])
def test_unknown_identity_reposts_or_no_video_do_not_enter_catalogue(base,change):
    lead(base)
    row=status();row.update(change)
    r=G.grow_weibo(base,session=session({MID:row}))
    assert r['added_count']==0 and G.census(base)['total']==0


def test_pure_forwarding_mention_never_earns_an_exact_lookup(base):
    lead(base,title='转发微博//@别人：林园完整访谈')
    assert G.weibo_leads(base)==[]


def test_restricted_programme_does_not_gain_a_new_production_route(base):
    lead(base,title='10月15日林园：看好AI大时代，但我不会投个股')
    assert G.weibo_leads(base)==[]
    row=status();row['text_raw']='2026.10.15林园完整访谈'
    with pytest.raises(ValueError):G.verify_weibo(dict(mid=MID),session({MID:row})()[0],'')
    assert not G.held_programme_hint('2024.10.15林园完整访谈')


def test_provider_http_restriction_persists_cooldown_and_stops_requests(base):
    lead(base)
    error=HTTPError('https://weibo.com/', 429, 'restricted', {}, None)
    r=G.grow_weibo(base,session=session({MID:error}))
    assert r['added_count']==0 and r['errors'][0]['http_status']==429
    def forbidden():raise AssertionError('Provider cooldown must be honored')
    assert G.grow_weibo(base,session=forbidden)['paused_until']>G.time.time()


def test_no_discovery_requests_when_target_is_met_or_only_a_research_hold_exists(base):
    def forbidden():raise AssertionError('No network work')
    assert G.grow_weibo(base,target=0,session=forbidden)['added_count']==0
    lead(base,direct_dispatch=False)
    assert G.grow_weibo(base,session=forbidden)['discovery_leads']==0


def test_bounded_batch_checks_sixteen_independent_identities_not_source_jobs(base):
    rows={}
    for i in range(20):
        mid=str(int(MID)+i);lead(base,mid)
        row=status();row['mid']=mid
        row['page_info']['object_id']='1034:'+mid
        row['page_info']['media_info']['stream_url_hd']=f'https://cdn.example.com/{mid}.mp4'
        rows[mid]=row
    r=G.grow_weibo(base,limit=100,session=session(rows))
    assert r['added_count']==r['exact_checks']==16
    assert len(json.loads((base/'weibo_seeds.json').read_text())['urls'])==16


def test_rejected_metadata_is_deferred_but_a_changed_lead_can_be_rechecked(base):
    lead(base)
    row=status();row['page_info']={}
    assert G.grow_weibo(base,session=session({MID:row}))['exact_checks']==1
    def forbidden():raise AssertionError('Do not repeatedly request unchanged rejected metadata')
    report=G.grow_weibo(base,session=forbidden)
    assert report['deferred_checks']==1 and report['exact_checks']==0
    with sqlite3.connect(base/'monitor_v2.db') as c:
        c.execute('UPDATE items SET title=?',('林园完整访谈：新视频信息',))
    assert G.grow_weibo(base,session=session({MID:status()}))['added_count']==1


def test_duplicate_video_is_not_requested_again_in_the_next_batch(base):
    second=str(int(MID)+1);lead(base);lead(base,second)
    report=G.grow_weibo(base,session=session({MID:status(),second:{**status(),'mid':second}}))
    assert report['added_count']==1 and report['duplicate_video_count']==1
    def forbidden():raise AssertionError('The same video identity is already known')
    report=G.grow_weibo(base,session=forbidden)
    assert report['exact_checks']==0 and report['deferred_checks']==1


def test_target_and_monotonic_deadline_still_bound_the_larger_batch(base,monkeypatch):
    for i in range(3):lead(base,str(int(MID)+i))
    ticks=iter([0,91])
    monkeypatch.setattr(G.time,'monotonic',lambda:next(ticks))
    def forbidden(url,headers):raise AssertionError('No request after the 90 second budget')
    assert G.grow_weibo(base,session=lambda:(forbidden,''))['exact_checks']==0


def test_new_long_interviews_are_not_skipped_by_the_old_mixed_queue_cursor(base):
    rows=[dict(mid=str(i),duration=1800 if i<20 else 180) for i in range(40)]
    state=dict(weibo_parents=dict(cursor=24,seed_count=40))
    first=list(G.weibo_priority_batch(rows,base/'scan.json',16,state))
    assert len(first)==16 and sum(r['duration']>=900 for r in first)==12
    second=list(G.weibo_priority_batch(rows,base/'scan.json',16,state))
    assert second[0]['mid']=='12' and sum(r['duration']>=900 for r in second)==12
    assert state['weibo_parents']['cursor']==24


@pytest.mark.parametrize('long_count,short_count,limit,expected',[(20,0,16,16),(0,20,16,16),
    (1,20,16,16),(20,1,16,16),(2,3,16,5),(20,20,1,1),(20,20,100,16)])
def test_priority_queues_share_one_bounded_budget_and_donate_empty_slots(base,long_count,short_count,limit,expected):
    rows=[dict(mid='l'+str(i),duration=1800) for i in range(long_count)]
    rows += [dict(mid='s'+str(i),duration=180) for i in range(short_count)]
    batch=list(G.weibo_priority_batch(rows,base/'scan.json',limit,{}))
    assert len(batch)==expected and len({r['mid'] for r in batch})==expected


def test_cached_known_media_skips_network_but_never_adds_a_seed(base):
    old=str(int(MID)-1)
    (base/'weibo_seeds.json').write_text(json.dumps(dict(urls=['https://m.weibo.cn/detail/'+old],
        verified_sources=[dict(mid=old,source_parent_id='weibo:1034:'+old,
            video_identity_sha256=G.video_path_hash('https://cdn.example.com/known.mp4'))])))
    lead(base,video_url='https://cdn.example.com/known.mp4?Expires=CHANGED')
    def forbidden():raise AssertionError('Known duplicate must not consume an exact lookup')
    report=G.grow_weibo(base,session=forbidden)
    assert report['known_duplicate_leads']==1 and report['exact_checks']==report['added_count']==0
    assert G.census(base)['total']==1


def test_cached_object_identity_skips_an_alternate_stream_variant(base):
    old=str(int(MID)-1)
    (base/'weibo_seeds.json').write_text(json.dumps(dict(urls=['https://m.weibo.cn/detail/'+old],
        verified_sources=[dict(mid=old,source_parent_id='weibo:1034:'+old)])))
    lead(base,video_object_id='1034:'+old,video_url='https://cdn.example.com/another-encoding.mp4')
    def forbidden():raise AssertionError('A known video object is the same parent')
    assert G.grow_weibo(base,session=forbidden)['known_duplicate_leads']==1


def test_new_cached_identity_does_not_bypass_exact_verification_or_old_backoff(base):
    lead(base,video_object_id='1034:'+MID,video_url='https://cdn.example.com/unseen.mp4')
    row=status();row['page_info']={}
    report=G.grow_weibo(base,session=session({MID:row}))
    assert report['exact_checks']==1 and report['added_count']==0
    from hashlib import sha256
    original=dict(mid=MID,title='林园完整访谈：我的投资经历',duration=1800,author='实际发布者')
    assert G.lead_signature({**original,'cached_video_object_id':'new_hint'})==sha256(
        json.dumps(original,ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def test_missing_cached_identity_does_not_match_an_unknown_saved_hash(base):
    old=str(int(MID)-1)
    (base/'weibo_seeds.json').write_text(json.dumps(dict(urls=['https://m.weibo.cn/detail/'+old])))
    lead(base,old,video_url='https://cdn.example.com/')
    lead(base)
    report=G.grow_weibo(base,session=session({MID:status()}))
    assert report['known_duplicate_leads']==0 and report['exact_checks']==report['added_count']==1


def test_topic_search_rotates_checks_exact_and_respects_cached_hold(base,monkeypatch):
    monkeypatch.setenv('LINYUAN_SEED_ARCHIVE_SEARCH','1')
    held = str(int(MID)+1)
    lead(base, held, direct_dispatch=False)
    calls = []
    def request(url, headers):
        calls.append(url)
        if '/search?' in url:
            return json.dumps({'statuses':[status(held),status()]})
        assert url.endswith('id='+MID)
        return json.dumps(status())
    first = G.grow_weibo(base, session=lambda:(request,'PRIVATE'), limit=1)
    assert first['added_mids']==[MID] and len(calls)==5
    second = G.grow_weibo(base, session=lambda:(request,'PRIVATE'))
    assert not set(first['topic_search']).intersection(second['topic_search'])
    assert second['exact_checks']==0 and len(calls)==9
    raw=(base/'.automation/seed_pool_growth_scan.json').read_text()
    assert 'SECRET' not in raw and 'PRIVATE' not in raw


def test_topic_restriction_stops_before_exact(base,monkeypatch):
    monkeypatch.setenv('LINYUAN_SEED_ARCHIVE_SEARCH','1')
    lead(base)
    calls=[]
    def request(url, headers):
        calls.append(url)
        raise HTTPError(url,429,'limited',None,None)
    assert G.grow_weibo(base,session=lambda:(request,''))['added_count']==0
    assert G.grow_weibo(base,session=lambda:(request,''))['paused_until']
    assert len(calls)==1


def test_same_long_description_and_duration_across_different_video_ids(base):
    second=str(int(MID)+1)
    rows={}
    for mid in [MID,second]:
        lead(base,mid)
        rows[mid]=status(mid)
        rows[mid]['text_raw']='林园谈自己的投资经历普通人怎样通过复利增长实现长期目标 http://t.cn/'+mid
        rows[mid]['page_info']['object_id']='1034:'+mid
        rows[mid]['page_info']['media_info']['stream_url_hd']='https://cdn.example.com/'+mid+'.mp4'
    result=G.grow_weibo(base,session=session(rows))
    assert result['added_count']==result['duplicate_video_count']==1


def test_pending_topic_survives_until_its_exact_lookup(base,monkeypatch):
    monkeypatch.setenv('LINYUAN_SEED_ARCHIVE_SEARCH','1')
    second=str(int(MID)+1)
    rows={MID:status(),second:status(second)}
    rows[second]['page_info']['object_id']='1034:'+second
    rows[second]['page_info']['media_info']['stream_url_hd']='https://cdn.example.com/new.mp4?Expires=SECRET'
    def request(url, headers):
        if '/search?' in url:
            return json.dumps({'statuses':list(rows.values())})
        return json.dumps(rows[url.split('=')[-1]])
    result=G.grow_weibo(base,session=lambda:(request,''),limit=1)
    assert result['topic_pending']==1 and result['exact_checks']==1
    assert 'SECRET' not in (base/'.automation/seed_pool_growth_scan.json').read_text()
    monkeypatch.delenv('LINYUAN_SEED_ARCHIVE_SEARCH')
    result=G.grow_weibo(base,session=session(rows),limit=1)
    assert result['topic_pending']==0 and result['added_count']==1


def test_internal_recording_is_not_a_video_seed_even_in_mp4(base):
    lead(base)
    row=status()
    row['text_raw']='林园游轮演讲内部录音'
    result=G.grow_weibo(base,session=session({MID:row}))
    assert result['added_count']==0
    assert 'relevant_live_title' in result['errors'][0]['checks']


def test_near_identical_trimmed_uploads_and_restricted_programme():
    original = dict(title='林园总采访精华版20260715 http://t.cn/abc',duration_sec=1313)
    known={G.weibo_programme(original)}
    assert G.similar_programme(dict(title='林园总采访精华版20260715http://t.cn/xyz #林园#',duration_sec=1308),known)
    assert not G.similar_programme(dict(original,duration_sec=700),known)
    assert G.held_programme_hint('对话林园：从市场周期到人生哲学！')
    assert G.held_programme_hint('林园接受天玉专访：从投资周期到人生哲学')
    assert not G.held_programme_hint('林园谈市场周期与估值')


def test_other_speakers_roadshow_with_only_target_hashtag(base):
    text='余军完整路演直播回放 #股票# #林园#'
    lead(base,title=text)
    assert not G.weibo_leads(base)
    row=status()
    row['text_raw']=text
    with pytest.raises(G.SeedMetadataRejected):
        G.verify_weibo(dict(mid=MID),session({MID:row})()[0],'')


def test_weibo_reupload_attribution_and_truncated_text():
    text='林园：我们每天想的就是怎么控制风险，每一个账户的组合都是不同的，不是生搬硬套，都是灵活操作的，我们研究动态的东西！'
    known={G.weibo_programme(dict(title=text+'@原作者 @另一位作者',duration_sec=501))}
    assert G.similar_programme(dict(title=text+'[心][心]',duration_sec=500),known)
    assert G.similar_programme(dict(title='#投资# '+text+'时刻保持警惕控制风险',duration_sec=501),known)
    assert not G.similar_programme(dict(title=text[:25]+'关于别的话题',duration_sec=501),known)
    assert not G.similar_programme(dict(title=text,duration_sec=520),known)


def test_same_duration_rephrased_description_requires_substantial_overlap():
    original=dict(title='股神林园：牛市初期迹象 大牛股涨8~10倍 绩优小票走稳创新高。',duration_sec=142)
    known={G.weibo_programme(original)}
    assert G.similar_programme(dict(title='【高清修复版】股神林园：牛市初期迹象，个别大市值的公司能涨8~10倍，绩优小票走稳创新高。',duration_sec=142),known)
    assert not G.similar_programme(dict(title='股神林园：牛市初期迹象，市场为何一度持续调整，医药股估值如何？',duration_sec=142),known)


def test_weibo_programme_event_date_and_duration():
    original = dict(title='红周刊完整版 林园最新访谈2023年6月10日', duration_sec=3727)
    known={G.weibo_programme(original)}
    assert not G.similar_programme(dict(title='20240610林园直播视频《字幕完整版》',duration_sec=3727),known)
    assert not G.similar_programme(dict(title='20230610林园直播视频《字幕完整版》',duration_sec=240),known)
    assert G.similar_programme(dict(title='20230610林园直播视频《字幕完整版》',duration_sec=3727),known)
    assert G.similar_programme(dict(title='20230610林园直播视频《字幕完整版》',duration_sec=3712),known)
    assert not G.similar_programme(dict(title='20230610林园另一场专访完整版',duration_sec=3000),known)


def test_weibo_comparison_alone_is_not_speaker_evidence():
    assert not G.weibo_speaker('和林园的思想不谋而合，是有常识的人。肖星可以的，完整访谈 #林园#')
    assert G.weibo_speaker('林园：谈谈我的投资经历')


def test_garden_and_same_talk_repair():
    assert not G.weibo_speaker('温州园博园，海派精致对话温州非遗，皇家气派洋溢林园间')
    assert G.weibo_speaker('林园：你怎么看待投资风险？')
    known={G.weibo_programme(dict(title='股神林园：投资的核心是能赚钱！',duration_sec=2121))}
    assert G.similar_programme(dict(title='【高清修复版】林园：投资的核心是能赚钱！',duration_sec=2121),known)
    known={G.weibo_programme(dict(title='林园5月23日复旦大学演讲：价值投资的过去、现在和未来',duration_sec=2062))}
    assert G.similar_programme(dict(title='林园最新演讲 5月23日 上海复旦大学演讲，品牌中药',duration_sec=2062),known)


def test_archive_topics_reach_deep_pages_within_four_searches(tmp_path):
    from urllib.parse import urlsplit, parse_qs
    calls=[]
    def request(url,headers):
        params=parse_qs(urlsplit(url).query)
        calls.append((params['q'][0],int(params['page'][0])))
        return json.dumps({'statuses':[status()]})
    state={}
    path=tmp_path/'scan.json'
    for n in range(5):
        report={}
        G.search_weibo_topics(request,'',path,state,report)
        assert len(report['topic_counts'])==4 and len(calls)==4*(n+1)
        assert sum(k in G.WEIBO_ARCHIVES for k in report['topic_search'])==2
    assert calls[2]==('林园 '+G.WEIBO_ARCHIVES[0],1)
    assert calls[18]==(calls[2][0],2)
    assert calls[16]==('林园 '+G.WEIBO_TOPICS[8],1)


def test_weibo_promo_link_does_not_establish_guest_identity():
    assert not G.weibo_speaker('中国百亿私募最多的五大城市！\n王文、但斌、林园等最新业绩查看http://t.cn/abc')
    assert not G.weibo_speaker('私募基金经理，热门TOP10揭晓！\n林园最新路演直播预约http://t.cn/abc')
    assert not G.weibo_speaker('大佬访谈合集！\n但斌、林园等旗下私募基金业绩查看http://t.cn/abc')
    assert G.weibo_speaker('林园：谈谈我的投资经历\n基金经理最新业绩查看 http://t.cn/abc')


def test_weibo_held_ship_speech_and_public_interview():
    assert G.held_programme_hint('2025.8.31股神林园亚洲邮轮内部演讲完整版')
    assert G.held_programme_hint('林园游轮演讲交流')
    assert not G.held_programme_hint('林园：你怎么看待邮轮公司的估值？')


def test_weibo_exact_repost_of_bilibili_interview_is_deferred(base):
    lead(base)
    (base/'bilibili_seeds.json').write_text(json.dumps(dict(seeds=[
        dict(bvid='BV1NpBFYkEKx',title='林园完整访谈：我的投资经历',pages=[dict(duration=1801)])])))
    report=G.grow_weibo(base,session=session({MID:status()}))
    assert report['exact_checks']==report['duplicate_video_count']==1
    assert report['added_count']==0
    assert G.grow_weibo(base,session=session({}))['exact_checks']==0


def test_replay_link_is_not_evidence_for_the_guest_in_the_clip():
    import seed_pool_growth as G
    link='林园完整路演直播回放http://t.cn/abc'
    assert not G.weibo_speaker('来看私募大佬路演，备战节后（第二期）\n'+link+'\n#林园#')
    assert G.weibo_speaker('林园：谈谈我的投资经历\n'+link)


def test_empty_topic_search_borrows_one_slot_and_resumes(base,monkeypatch):
    from urllib.parse import urlsplit,parse_qs
    monkeypatch.setenv('LINYUAN_SEED_ARCHIVE_SEARCH','1')
    calls=[]
    def request(url, headers):
        if '/search?' in url:
            q=parse_qs(urlsplit(url).query)['q'][0]
            calls.append(q)
            return json.dumps({'statuses':[status()] if q=='林园 '+G.WEIBO_INTERVIEWS[0] else []})
        assert url.endswith('id='+MID)
        return json.dumps(status())
    results=[G.grow_weibo(base,session=lambda:(request,'')) for _ in range(3)]
    assert len(calls)==12 and [x['new_topic_leads'] for x in results]==[0,1,0]
    assert [x['exact_checks'] for x in results]==[0,1,0] and results[1]['added_count']==1
    assert calls[4:8]==['林园 '+x for x in (G.WEIBO_TOPICS[2],G.WEIBO_INTERVIEWS[0],*G.WEIBO_ARCHIVES[2:4])]
    assert calls[8:10]==['林园 '+x for x in G.WEIBO_TOPICS[3:5]]
    assert not G.weibo_speaker('马来西亚林园：从白领晋升到千万富翁')


def test_match_trimmed_interview_with_one_changed_phrase():
    known=G.weibo_programme(dict(title='林园投资董事长在接受第一财经专访时表示现在是牛市的起点',duration_sec=99))
    row=dict(title='林园投资董事长在接受专访时表示现在是牛市的起点',duration_sec=104)
    assert G.similar_programme(row,{known})
    assert not G.similar_programme(dict(row,duration_sec=200),{known})
    assert not G.similar_programme(dict(row,title='林园投资董事长在接受专访时表示品牌中药需求将持续上升'),{known})
    dated=G.weibo_programme(dict(title='2024年5月2日林园谈如何从长期持有中赚钱',duration_sec=99))
    assert not G.similar_programme(dict(row,title='2024年5月3日林园谈如何从长期持有中赚钱'),{dated})


def test_dated_shorter_cut_needs_substantial_headline_overlap():
    known = G.weibo_programme(dict(title='2025.4.24林园：手握天量现金，巴菲特会选择买入什么？',duration_sec=5377))
    shorter = dict(title='2025年04月24日股神林园谈股神：手握天量现金 巴菲特会选择买入什么？',duration_sec=3760)
    assert G.similar_programme(shorter,{known})
    for title in ('2025年04月25日林园：手握天量现金，巴菲特会选择买入什么？',
                  '2025年04月24日林园：手握天量现金，巴菲特会选择买入什么？下集',
                  '20250424林园谈股票：如何保持仓位与现金的平衡'):
        assert not G.similar_programme(dict(shorter,title=title),{known})


def test_productive_query_follows_only_verified_results_and_preserves_rotation(base, monkeypatch):
    from urllib.parse import urlsplit, parse_qs
    monkeypatch.setenv('LINYUAN_SEED_ARCHIVE_SEARCH','1')
    second = str(int(MID)+1)
    rows = {MID:status(), second:status(second)}
    rows[second]['text_raw']='林园谈养老产业和医药行业'
    rows[second]['page_info']=dict(object_id='1034:'+second, media_info=dict(
        duration=137, stream_url_hd='https://cdn.example.com/b.mp4'))
    calls=[]
    def request(url, headers):
        if '/search?' not in url:
            return json.dumps(rows[url.rsplit('=',1)[1]])
        p=parse_qs(urlsplit(url).query)
        calls.append((p['q'][0], int(p['page'][0])))
        return json.dumps({'statuses':list(rows.values()) if len(calls)==1 else []})
    results=[G.grow_weibo(base,session=lambda:(request,'')) for _ in range(3)]
    assert [r['added_count'] for r in results]==[2,0,0]
    assert len(calls)==12 and calls[4:6]==[('林园 '+G.WEIBO_TOPICS[2],1),(calls[0][0],2)]
    assert calls[8][0]=='林园 '+G.WEIBO_TOPICS[3]
    assert 'followup_query' not in results[2]


def test_dated_forum_repost_and_commentary():
    known = G.weibo_programme(dict(title='2023年12月6日林园在中国基金业年会上的分享：加仓中国 布局大健康',duration_sec=1410))
    other = dict(title='20231206 林园在中国基金业年会的演讲：加仓中国，布局大健康',duration_sec=1438)
    assert G.similar_programme(other, {known})
    assert not G.similar_programme(dict(other,title=other['title'].replace('20231206','20241206')), {known})
    assert not G.weibo_speaker('股市林园：K线一旦出现这种形态，99.9%大涨')
    assert not G.weibo_speaker('聊聊林园总8月北大演讲系列一')
    assert G.weibo_speaker('林园：看不懂K线，所以不看')


def test_long_identical_headline_without_historical_duration(base):
    title = '私募大佬林园：大实话，当下 是我人生中遇到的最好机会，不能错过。'
    (base/'bilibili_seeds.json').write_text(json.dumps(dict(seeds=[dict(bvid='BV12K4y1q799',title=title)])))
    lead(base,title=title)
    row=status()
    row['text_raw']=title.replace(' ','')+'#股市# http://t.cn/abc'
    result=G.grow_weibo(base,session=session({MID:row}))
    assert result['added_count']==0 and result['duplicate_video_count']==1
    assert G.distinct_headline('林园最新访谈') is None


def test_trending_hashtag_does_not_identify_unrelated_clip():
    assert not G.weibo_speaker('#股票#为什么有些票昨天是涨停，今天直接低开，这个视频告诉你原因#A股##林园回应8000元炒股赚到数百亿#')
    assert not G.weibo_speaker('律师建议警惕非法荐股！哪怕他是巴菲特、林园、段永平，谁也不要信！')
    assert G.weibo_speaker('【#林园批马云品质有问题#：当年退市股民都亏了，现在有钱了怎么不补偿他们】林园曾在一次演讲中谈到阿里巴巴和马云')


def test_request_not_to_share_keeps_interview_out_of_discovery():
    for text in ('9.16 林园采访（有点敏感，尽量不要转发，悄悄看）',
                 '2024年林园演讲，未经许可不得擅自转载','林园现场交流，仅供内部学习'):
        assert G.held_programme_hint(text)
    assert not G.held_programme_hint('林园：不要追高，谈谈我的投资经历')


def test_reposted_long_live_programme_with_month_day_only():
    known=G.weibo_programme(dict(title='林园炒股秘籍《雪球投资者大会》2020.5.11',duration_sec=3158))
    new=dict(title='【#基金# 】林园5·11直播：股票真正赚钱要靠泡沫！//@鸭大朱师兄',duration_sec=3158)
    assert G.similar_programme(new,{known})
    assert not G.similar_programme(dict(new,duration_sec=1680),{known})
    for date in ('5月12日','2021年5月11日','15·11'):
        assert not G.similar_programme(dict(new,title=new['title'].replace('5·11',date)),{known})


def test_quote_compilation_is_not_guest_evidence():
    assert not G.weibo_speaker('一句话说投资：林园：投资就是投垄断。但斌：投资就是做时间的朋友。')
    assert G.weibo_speaker('林园：投资就是投垄断。')


def test_trimmed_undated_full_interview_needs_matching_headline():
    old=G.weibo_programme(dict(title='20241008股神林园：突然大跳水，牛市还存在吗？',duration_sec=3383))
    new=dict(title='林园专访：突然大跳水，牛市还存在吗？#金价波动#',duration_sec=3327)
    assert G.similar_programme(new,{old})
    assert not G.similar_programme(dict(new,duration_sec=1800),{old})
    assert not G.similar_programme(dict(new,title='20251008'+new['title']),{old})
    assert not G.similar_programme(dict(new,title=new['title']+'下集'),{old})


@pytest.mark.parametrize('verified,offset,expected',[(True,0,0),(False,0,1),(True,100,1)])
def test_weibo_checks_verified_publisher_programme_lengths(base,verified,offset,expected):
    seed=dict(title='林园：当下A股还要积极布局吗？',duration_sec=2481.84,
        media_id='a'*32+'.m3u8',url='https://www.p5w.net/v/ip/typyq/202411/t20241120_6224761.htm',
        metadata_verified=verified,evidence='p5w_page_videoUrl_finite_public_hls_v1')
    (base/'monitor_v2_config.json').write_text(json.dumps([dict(type='p5w_video',seeds=[seed])]))
    title='林园谈投资之道（2024年10月15日，孙天玉-全景网首席节目官）'
    lead(base,title=title)
    row=status()
    row['text_raw']=title
    row['page_info']['media_info']['duration']=2481+offset
    result=G.grow_weibo(base,session=session({MID:row}))
    assert result['added_count']==expected
    assert result.get('duplicate_video_count',0)==1-expected


def test_same_video_search_aliases_preserve_budget_and_fallback(base,monkeypatch):
    monkeypatch.setenv('LINYUAN_SEED_ARCHIVE_SEARCH','1')
    mids=[str(int(MID)+i) for i in range(17)]
    rows={mid:status(mid) for mid in mids}
    other=rows[mids[-1]]
    other['text_raw']='林园谈养老产业和医药行业'
    other['page_info']=dict(object_id='1034:'+mids[-1],media_info=dict(
        duration=180,stream_url_hd='https://cdn.example.com/second.mp4?Expires=SECRET'))
    calls=[]
    def request(url,headers):
        if '/search?' in url:
            return json.dumps({'statuses':list(rows.values())})
        mid=url.split('=')[-1]
        calls.append(mid)
        if mid==MID:
            return '{}'
        return json.dumps(rows[mid])
    result=G.grow_weibo(base,session=lambda:(request,''))
    assert calls==[MID,mids[-1]] and result['alternate_video_posts']==15
    assert result['topic_pending']==15 and result['added_mids']==[mids[-1]]
    monkeypatch.delenv('LINYUAN_SEED_ARCHIVE_SEARCH')
    follow=G.grow_weibo(base,session=lambda:(request,''))
    assert follow['added_mids']==[mids[1]] and follow['exact_checks']==1
    assert not G.grow_weibo(base,session=lambda:(request,''))['exact_checks']


def test_shared_topics_require_multiple_authors_and_keep_search_budget(tmp_path):
    def post(author, video, title, exact=True):
        return dict(author=author, source_parent_id=video, title=title,
                    metadata_provenance='weibo_public_exact_post_video_identity' if exact else 'search')
    evidence=[post('甲','v1','#A股##债券投资##林园##医药##股票##投资理财##其他内容#'),
              post('甲','v2','#医药#'),post('乙','v1','#股票#'),
              post('丙','v3','#a股##债券投资##林园##投资理财##其他内容#'),
              post('丁','v4','#医药#',False)]
    assert G.shared_video_topics(evidence)==['#A股#','#债券投资#']
    path=tmp_path/'scan.json'
    state={}
    def request(url, headers):
        return json.dumps(dict(statuses=[status()]))
    for expected in ('#A股#',None,None,None,'#债券投资#'):
        report={}
        G.search_weibo_topics(request,'',path,state,report,evidence)
        assert report.get('shared_tag')==expected
        assert len(report['topic_search'])==4
        assert len(set(report['topic_search']).intersection(G.WEIBO_ARCHIVES))==2
        state=json.loads(path.read_text())
    state.update(topic_no_new=True)
    report={}
    G.search_weibo_topics(request,'',path,state,report,evidence)
    assert 'interview_query' in report and 'shared_tag' not in report


def test_compact_interview_date_requires_same_event_and_runtime():
    old=G.weibo_programme(dict(title='林园最新采访318，对现在目前市场做投资看法',duration_sec=2961))
    new=dict(title='金句频出:林园250318采访视频。',duration_sec=2960)
    assert G.similar_programme(new,{old})
    assert not G.similar_programme(dict(new,duration_sec=2955),{old})
    assert not G.similar_programme(dict(new,title='金句频出:林园250318演讲视频'),{old})
    prior=G.weibo_programme(dict(title='林园20240318采访视频，谈市场机会',duration_sec=2960))
    assert not G.similar_programme(new,{prior})


@pytest.mark.parametrize('incomplete', [False, True])
def test_only_exhausted_duplicate_topic_redirects_search(base, monkeypatch, incomplete):
    first=status()
    first['text_raw']='林园：趋势是研究不了的，看K线炒股都是瞎猜，普通人要耐心等待'
    first['page_info']['media_info']['duration']=131
    lead(base,title=first['text_raw'])
    with sqlite3.connect(base/'monitor_v2.db') as c:
        c.execute('UPDATE items SET extra=?',(json.dumps(dict(mid=MID,duration=131,has_video=True)),))
    initial=G.grow_weibo(base,session=session({MID:first}))
    assert initial['added_count']==1, str(initial)
    second=str(int(MID)+1)
    copy=status(second)
    copy['text_raw']='中国股神林园：趋势是研究不了的，看k线炒股都是瞎猜'
    copy['page_info']=dict(object_id='1034:'+second,media_info=dict(
        duration=135,stream_url_hd='https://cdn.example.com/copy.mp4'))
    rows=[copy]
    if incomplete:
        third=str(int(MID)+2)
        other=status(third)
        other['page_info']=dict(object_id='1034:'+third,media_info=dict(
            duration=125,stream_url_hd='https://cdn.example.com/unseen.mp4'))
        rows.append(other)
    monkeypatch.setenv('LINYUAN_SEED_ARCHIVE_SEARCH','1')
    def request(url,headers):
        if '/search?' in url:
            return json.dumps({'statuses':rows})
        assert url.endswith('id='+second)
        return json.dumps(copy)
    result=G.grow_weibo(base,limit=1,session=lambda:(request,''))
    assert result['exact_checks']==result['topic_duplicates']==1
    assert result['added_count']==0
    state=json.loads((base/'.automation/seed_pool_growth_scan.json').read_text())
    assert state['topic_no_new'] is (not incomplete)
    assert len(state['topic_pending'])==int(incomplete)
    report={}
    G.search_weibo_topics(request,'',None,state,report)
    assert ('interview_query' in report) is (not incomplete)


@pytest.mark.parametrize('exact_seconds', [1199,1200])
def test_one_long_interview_follows_exact_duration(base,monkeypatch,exact_seconds):
    monkeypatch.setattr(G,'WEIBO_TOPICS',['深度访谈','股东回报'])
    monkeypatch.setenv('LINYUAN_SEED_ARCHIVE_SEARCH','1')
    row=status()
    row['page_info']['media_info']['duration']=exact_seconds
    def request(url,headers):
        if '/search?' in url:
            return json.dumps({'statuses':[status()]})
        return json.dumps(row)
    report=G.grow_weibo(base,session=lambda:(request,''))
    assert report['added_count']==1
    state=json.loads((base/'.automation/seed_pool_growth_scan.json').read_text())
    assert state.get('topic_followup')==(G.WEIBO_TOPICS[0] if exact_seconds>=1200 else None)


def test_commentary_and_stock_promotions_do_not_identify_interviews():
    assert not G.weibo_speaker('固态电池正式投产，林园：这两家拿稳了，比宁德强20倍')
    assert not G.weibo_speaker('有股民还要直接让林园说股票名称，怎么可能')
    assert not G.weibo_speaker('林园总公开路演频繁，其所讲观点，归纳起来主要有2点')
    assert G.weibo_speaker('经典回顾 | 林园投资7月6日网络访谈')

    assert not G.weibo_speaker('【多视频精彩剪辑版本】股神林园分享赚钱秘籍')
    assert G.held_programme_hint('【股神林园】2022年09月内部访谈')


def test_investment_lessons_require_speaker_attribution():
    assert not G.weibo_speaker('从林园身上悟到一个成功投资者所必须具备的3个关键理念：林园强调长期持有')
    assert not G.weibo_speaker('从林园老师身上我学到的投资技巧 #股票知识#')
    assert G.weibo_speaker('林园：为什么牛市也会亏钱？')
    assert G.weibo_speaker('从林园身上学到了什么？林园：不做波段')


def test_secondary_quote_does_not_identify_the_presenter():
    assert not G.weibo_speaker('肖星：企业估值看长期利润留存\n林园：好公司什么样，财务书上写得很清楚')
    assert G.weibo_speaker('林园：我如何看企业的估值')


def test_audio_interview_does_not_spend_a_video_check(base):
    lead(base, title='20180503-06林园采访录音：老师可以教方法')
    assert not G.weibo_leads(base)
    assert not G.WEIBO_AUDIO.search('林园接受电视采访：如何选股')


def test_dry_search_alternates_interviews_and_verified_long_tags(tmp_path):
    evidence = [dict(author=author, source_parent_id='weibo:1034:'+mid,
                     title='林园访谈 #长期投资理念#', duration_sec=duration,
                     metadata_provenance='weibo_public_exact_post_video_identity')
                for author,mid,duration in [('甲',MID,900),('乙',str(int(MID)+1),1100)]]
    path = tmp_path/'state.json'
    state = dict(topic_no_new=True)
    def request(url, headers):
        return json.dumps(dict(statuses=[]))
    for i in range(4):
        if i==3:
            evidence[0]['duration_sec']=899
        report={}
        G.search_weibo_topics(request,'',path,state,report,evidence)
        assert len(report['topic_search'])==4
        assert len(set(G.WEIBO_ARCHIVES).intersection(report['topic_search']))==2
        if i==1:
            assert report['long_video_tag']=='#长期投资理念#'
            assert 'interview_query' not in report
        else:
            assert 'interview_query' in report
        state = json.loads(path.read_text())


@pytest.mark.parametrize('cached', [True, False])
def test_research_video_cannot_return_under_new_mid(base, cached):
    other=str(int(MID)-1)
    item=dict(mid=other,source_parent_id='weibo:1034:5355011066565501')
    (base/'weibo_seeds.json').write_text(json.dumps(dict(urls=[],research_only_mids=[other],
        research_only_videos=[item])))
    lead(base, **({'video_object_id':'1034:5355011066565501'} if cached else {}))
    report=G.grow_weibo(base, session=session({MID: status()}))
    assert report['exact_checks']==int(not cached)
    assert report['added_count']==G.census(base)['total']==0


def test_publisher_tag_requires_three_verified_distinct_videos_and_no_extra_pages(tmp_path):
    posts = [dict(author='旺财学堂', title='#旺财学堂# 林园投资访谈',
                  source_parent_id='weibo:1034:'+str(int(MID)+i), duration_sec=180,
                  metadata_provenance='weibo_public_exact_post_video_identity') for i in range(3)]
    assert G.publisher_video_tags(posts)==('#旺财学堂#',)
    for bad in (dict(duration_sec=179),dict(author='其他作者'),dict(metadata_provenance='search'),
                dict(source_parent_id=posts[0]['source_parent_id'])):
        assert not G.publisher_video_tags(posts[:2]+[dict(posts[2],**bad)])
    state=dict(archive_rotation=dict(cursor=len(G.WEIBO_ARCHIVES)))
    report={}
    G.search_weibo_topics(lambda *_:'{"statuses":[]}', '', tmp_path/'state.json', state, report, posts)
    assert len(report['topic_search'])==4 and report['topic_search']['#旺财学堂#']==1


def test_school_name_is_not_a_financial_speaker():
    assert not G.weibo_speaker('街道在林园小学开展禁毒知识讲座')
    assert G.weibo_speaker('林园：我怎样看待上市公司的长期投资价值')


def test_weibo_borrowed_quote_needs_speaker_evidence():
    assert not G.weibo_speaker('借林园总的一句话送给这些还在坚守的散户们。')
    assert not G.weibo_speaker('借用林园老师的一句话谈投资。')
    assert G.weibo_speaker('借林园的一句话开场。林园：坚持长期投资')


def test_weibo_interview_summary_is_not_evidence_of_speaker():
    assert not G.weibo_speaker('中新经纬2月15日采访林园，我梳理了一下就三个内容：牛市初期。')
    assert G.weibo_speaker('林园10.4专访：牛市一定是疯狂的，当人们想到一块儿时就暴涨暴跌！')


def test_video_events_need_independent_verified_videos_and_one_long(tmp_path, monkeypatch):
    tag = '#中国首届财经视频大赛#'
    evidence = [dict(author='发布者', source_parent_id='weibo:1034:'+str(int(MID)+i),
                     title='林园直播 '+tag, duration_sec=duration,
                     metadata_provenance='weibo_public_exact_post_video_identity')
                for i, duration in enumerate([180,285,2981])]
    assert G.event_video_tags(evidence)==(tag,)
    for bad in [dict(duration_sec=899), dict(metadata_provenance='search'),
                dict(source_parent_id=evidence[0]['source_parent_id']), dict(title='林园访谈录音 '+tag)]:
        assert not G.event_video_tags(evidence[:2]+[dict(evidence[2], **bad)])
    monkeypatch.setattr(G,'WEIBO_TOPICS',['复合增长',tag,'估值'])
    path = tmp_path/'scan.json'
    for follow in [False,True]:
        calls=[]
        def request(url, headers):
            calls.append(url)
            return json.dumps(dict(statuses=[status()]))
        state=dict(archive_rotation=dict(cursor=len(G.WEIBO_ARCHIVES)), topic_pages={tag:2},
                   topic_rotation=dict(cursor=0 if follow else 2), shared_tag_skip=1)
        if follow:
            state['topic_followup']=tag
        report={}
        G.search_weibo_topics(request,'',path,state,report,evidence)
        assert len(calls)==len(set(calls))==4
        assert report['topic_search'][tag]==2 and state['topic_pages'][tag]==3


def test_verified_archive_hits_earn_one_page_and_keep_other_rotation(base, monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    monkeypatch.setenv('LINYUAN_SEED_ARCHIVE_SEARCH', '1')
    other = str(int(MID) + 1)
    rows = {MID: status(), other: status(other)}
    rows[other]['text_raw'] = '林园谈养老产业和医药行业'
    rows[other]['page_info'] = dict(object_id='1034:' + other, media_info=dict(
        duration=137, stream_url_hd='https://cdn.example.com/b.mp4'))
    calls = []

    def request(url, headers):
        if '/search?' not in url:
            return json.dumps(rows[url.rsplit('=', 1)[1]])
        params = parse_qs(urlsplit(url).query)
        calls.append((params['q'][0], int(params['page'][0])))
        return json.dumps({'statuses': list(rows.values()) if len(calls) == 3 else []})

    results = [G.grow_weibo(base, session=lambda: (request, '')) for _ in range(3)]
    assert [r['added_count'] for r in results] == [2, 0, 0]
    assert len(calls) == 12
    assert calls[6:8] == [('林园 ' + G.WEIBO_ARCHIVES[2], 1), (calls[2][0], 2)]
    assert calls[10][0] == '林园 ' + G.WEIBO_ARCHIVES[3]
    assert 'archive_followup_query' not in results[2]


@pytest.mark.parametrize('tag', ['#投资思维#', '#价值投资理念#', '#投资策略#', '#股神林园#'])
def test_large_archive_continues_investment_topic_once_in_four_slots(base, tag):
    state = dict(archive_followup=tag, topic_pages={tag: 8})
    calls = []
    report = {}

    def request(url, headers):
        calls.append(url)
        return json.dumps(dict(statuses=[]))

    G.search_weibo_topics(request, '', base/'scan.json', state, report, [{} for _ in range(500)])
    assert report['topic_search'][tag] == 8 and len(calls) == 4
    assert report['archive_followup_query'] == tag and 'archive_followup' not in state


def test_unrelated_translator_and_comparison_are_not_speaker_credits():
    assert not G.weibo_speaker('活动现场音频，和《一切愁云消散》的译者王林园老师一起交流')
    assert not G.weibo_speaker('【比股神林园更牛的男人段永平】中国版巴菲特')
    assert G.weibo_speaker('林园：我怎么看消费行业？主持人是译者王林园')
    assert G.weibo_speaker('股王林园：投资要有耐心')
