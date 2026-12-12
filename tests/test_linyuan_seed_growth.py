import copy
import json
from pathlib import Path
import sqlite3
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import monitor_v2 as monitor
from seed_growth import admit_verified, existing_roots, catalog_leads, run


def evidence(bvid='BV1NpBFYkEKx', **overrides):
    return dict(bvid=bvid, status='verified_metadata', title='林园：不加杠杆，2020.04.12访谈',
        observed_author='实际上传者', owner_mid=123, no_reprint=0,
        pages=[dict(page=1,cid=100,duration=1800),dict(page=2,cid=200,duration=1200)],
        discovery='normal_public_search', media_verified=True, editorial_approved=True, **overrides)


def test_series_episodes_need_independent_exact_lookup_and_share_budget(tmp_path, monkeypatch):
    import seed_growth as growth
    import seed_campaign
    parent, sibling, held = 'BV1NpBFYkEKx', 'BV1LQVc6eEFu', 'BV1Nfji64E9e'
    (tmp_path/'bilibili_seeds.json').write_text('{"seeds":[]}')
    monkeypatch.setattr(growth, 'census', lambda base: dict(total=0))
    monkeypatch.setattr(growth, 'existing_roots', lambda base: set())
    monkeypatch.setattr(growth, 'catalog_leads', lambda db: [dict(
        bvid=parent, catalog_title='林园访谈', catalog_author='真实作者', catalog_duration=900)])
    monkeypatch.setattr(growth.time, 'sleep', lambda _: None)
    calls = []
    def fetch(url, **kwargs):
        bvid = url.split('bvid=')[1]
        calls.append(bvid)
        pages = [dict(page=1, cid=21, duration=900)]
        episodes = [dict(bvid=key, arc=dict(title='林园访谈', author=dict(name='合集作者')),
                         pages=pages) for key in (parent, held, sibling, sibling)]
        return json.dumps(dict(code=0, data=dict(bvid=bvid, title='林园访谈',
            owner=dict(name='独立核验作者', mid=55), pages=pages, rights=dict(no_reprint=1),
            ugc_season=dict(sections=[dict(episodes=episodes)]))))
    monkeypatch.setattr(seed_campaign, 'metadata_session', lambda: fetch)
    report = growth.run(tmp_path, target=10000, limit=2, search=False)
    assert calls == [parent, sibling]
    assert report['series_checks'] == 1 and report['series_pending'] == 1
    assert report['added_bvids'] == [parent, sibling]
    seeds = json.loads((tmp_path/'bilibili_seeds.json').read_text())['seeds']
    assert seeds[1]['observed_author'] == '独立核验作者' and not seeds[1]['direct_dispatch']


def test_parent_dedup_caps_count_and_never_carries_media_approvals():
    rows = [evidence(), evidence(), evidence('BV1LQVc6eEFu')]
    data = dict(seeds=[])
    added = admit_verified(data, rows, set(), 1)
    assert len(added) == 1 and len(added[0]['pages']) == 2
    assert not added[0]['media_verified'] and not added[0]['editorial_approved']
    assert added[0]['content_date_hint'] == '2020-04-12'
    assert added[0]['content_date_hint_provenance'] == 'uploader_title_unverified'
    assert admit_verified(data, rows, {r['bvid'] for r in data['seeds']}, 0) == []


@pytest.mark.parametrize('changes', [dict(status='not_verified'), dict(owner_mid=1700344493),
    dict(observed_author='园园滚雪球'),dict(title='红枫林园最新视频'),dict(title='林园群采访')])
def test_bad_or_reference_leads_never_enter_seeds(changes):
    row = evidence(); row.update(changes)
    assert admit_verified(dict(seeds=[]), [row], set(), 10) == []


def test_known_denial_and_weak_identity_are_not_dispatchable():
    denied = evidence(); denied['no_reprint'] = 1
    weak = evidence('BV1LQVc6eEFu'); weak['title'] = '林园经典-2018.05.05-奥马哈之行'
    added = admit_verified(dict(seeds=[]), [denied, weak], set(), 10)
    assert len(added) == 2 and all(r['direct_dispatch'] is False for r in added)


def test_possible_restricted_programme_copy_is_a_hold_not_an_origin_match():
    row=evidence();row.update(title='2026.10.15林园专访',published_at='2026-10-20T00:00:00+00:00')
    added=admit_verified(dict(seeds=[]),[row],set(),1)[0]
    assert added['direct_dispatch'] is False and added['source_role']=='catalog_only'
    assert added['reuse_hold_reason']=='restricted_20261015_programme_match_pending'
    assert added['no_reprint']==0 and added['media_verified'] is False
    old=evidence();old.update(title='10.15林园访谈',published_at='2024-10-15T00:00:00+00:00')
    assert admit_verified(dict(seeds=[]),[old],set(),1)[0]['direct_dispatch'] is True


def test_restriction_survives_another_route_or_page_without_changing_claims(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor, 'DB_PATH', tmp_path/'catalog.db'); monitor.init_db()
    bvid = 'BV1NpBFYkEKx'
    def row(suffix, extra):
        return dict(id='bilibili_search:'+bvid+suffix, source='bilibili_search', title='林园完整访谈',
            url='https://www.bilibili.com/video/'+bvid, publish_time='',author='实际作者',
            extra=json.dumps(dict(bvid=bvid, **extra)))
    original = row('', dict(no_reprint=1, content_date_hint='2020-04-12',
        content_date_hint_provenance='uploader_title_unverified'))
    monitor.upsert_items([original])
    updated = row(':p2', dict(source_role='mother_candidate', direct_dispatch=True, no_reprint=0))
    monitor.upsert_items([updated])
    with sqlite3.connect(monitor.DB_PATH) as conn:
        encoded, title = conn.execute('SELECT extra, title FROM items WHERE id=?',(updated['id'],)).fetchone()
    extra = json.loads(encoded)
    assert extra['no_reprint'] == 1 and extra['direct_dispatch'] is False
    assert extra['content_date_hint'] == '2020-04-12' and title == updated['title']
    assert updated['extra'] == row(':p2', dict(source_role='mother_candidate', direct_dispatch=True, no_reprint=0))['extra']


def test_missing_author_can_be_resolved_but_known_research_policy_stays_closed():
    old = json.dumps(dict(source_role='catalog_only', direct_dispatch=False, metadata_status='needs_author_verification'))
    fresh = json.dumps(dict(source_role='mother_candidate', direct_dispatch=True, metadata_status='known_duration'))
    assert json.loads(monitor.retain_source_restrictions(fresh, [old]))['direct_dispatch']
    old = json.dumps(dict(source_role='catalog_only', direct_dispatch=False, metadata_status='known_duration'))
    assert not json.loads(monitor.retain_source_restrictions(fresh, [old]))['direct_dispatch']


def test_seed_denial_updates_all_cached_parts_without_waiting_for_refresh(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor, 'DB_PATH', tmp_path/'catalog.db'); monitor.init_db()
    root = 'BV1NpBFYkEKx'
    for suffix in ('', ':p2'):
        monitor.upsert_items([dict(id='bilibili_search:'+root+suffix,source='bilibili_series',
            title='林园完整访谈',url='https://www.bilibili.com/video/'+root, publish_time='',author='实际作者',
            extra=json.dumps(dict(bvid=root,direct_dispatch=True)))])
    (tmp_path/'bilibili_seeds.json').write_text(json.dumps(dict(seeds=[dict(bvid=root,no_reprint=1)])))
    assert monitor.enforce_seed_restrictions(tmp_path) == 2
    assert monitor.enforce_seed_restrictions(tmp_path) == 0
    with sqlite3.connect(monitor.DB_PATH) as conn:
        assert all(json.loads(r[0])['direct_dispatch'] is False for r in conn.execute('SELECT extra FROM items'))


def test_corrupt_restriction_metadata_fails_closed():
    with pytest.raises(ValueError):
        monitor.retain_source_restrictions('{}', ['invalid json'])


def test_campaign_stops_at_target_without_network_or_media_work(monkeypatch):
    import seed_growth
    monkeypatch.setattr(seed_growth, 'census', lambda _: dict(total=1000))
    monkeypatch.setattr(seed_growth, 'existing_roots', lambda _: set())
    def prohibited(*a, **kw): raise AssertionError('No discovery above target')
    monkeypatch.setattr(seed_growth, 'catalog_leads', prohibited)
    report = run(Path('/not-used'), target=1000, verify=prohibited)
    assert report['added_count'] == 0 and report['accepted_mp4_count'] == 0
    assert report['production_dispatch'] is False


def test_actual_campaign_persists_only_verified_parent_with_target_bound(tmp_path, monkeypatch):
    import seed_growth
    for name, key in [('douyin','urls'),('weibo','urls'),('haokan','vids'),('netease','vcodes'),('yicai','ids')]:
        (tmp_path/(name+'_seeds.json')).write_text(json.dumps({key: []}))
    (tmp_path/'up_videos.json').write_text('{}')
    existing = 'BV1NpBFYkEKx'
    (tmp_path/'bilibili_seeds.json').write_text(json.dumps(dict(seeds=[dict(bvid=existing)])))
    (tmp_path/'monitor_v2_config.json').write_text(json.dumps([dict(type='bilibili_collection',seeds_file='bilibili_seeds.json')]))
    monkeypatch.setattr(monitor, 'DB_PATH', tmp_path/'monitor_v2.db'); monitor.init_db()
    monkeypatch.setattr(seed_growth.time, 'sleep', lambda _: None)
    for bvid in ('BV1LQVc6eEFu', 'BV1Nfji64E9e'):
        monitor.upsert_items([dict(id='bilibili_search:'+bvid,source='bilibili_series',title='林园完整访谈',
            url='https://www.bilibili.com/video/'+bvid,publish_time='',author='真实作者',
            extra=json.dumps(dict(bvid=bvid,duration=1800)))])
    def fake_verify(lead):
        result = evidence(lead['bvid']);result.update(title='林园：投资不加杠杆')
        return result
    report = run(tmp_path, target=2, limit=2, search=False, verify=fake_verify)
    assert report['baseline']['total'] == 1 and report['after']['total'] == 2
    assert report['added_count'] == 1 and report['accepted_mp4_count'] == 0
    assert len(json.loads((tmp_path/'bilibili_seeds.json').read_text())['seeds']) == 2
    assert (tmp_path/'.automation/seed_growth_scan.json').exists()


def test_unverified_search_tail_survives_the_batch_and_is_not_seed_stock(tmp_path,monkeypatch):
    import seed_growth as G
    for name,key in [('douyin','urls'),('weibo','urls'),('haokan','vids'),('netease','vcodes'),('yicai','ids')]:
        (tmp_path/(name+'_seeds.json')).write_text(json.dumps({key:[]}))
    (tmp_path/'up_videos.json').write_text('{}')
    (tmp_path/'bilibili_seeds.json').write_text('{"seeds":[]}')
    (tmp_path/'monitor_v2_config.json').write_text(json.dumps([dict(
        type='bilibili_collection',seeds_file='bilibili_seeds.json')]))
    monkeypatch.setattr(G,'catalog_leads',lambda _:[])
    monkeypatch.setattr(G.time,'sleep',lambda _:None)
    ids=sorted(['BV1NpBFYkEKx','BV1LQVc6eEFu','BV1Nfji64E9e'])
    monkeypatch.setattr(monitor.BilibiliSearchSource,'_fetch_via_api',lambda *a:[dict(
        bvid=b,title='林园完整访谈',duration=1800,up='实际作者') for b in ids])
    requests=[]
    def verify(lead):
        requests.append(lead['bvid']);return evidence(lead['bvid'])
    first=G.run(tmp_path,target=2000,limit=1,search=True,verify=verify)
    queue=json.loads((tmp_path/'.automation/seed_growth_leads.json').read_text())
    assert first['after']['total']==1 and first['pending_lead_count']==2
    assert len(queue['leads'])==2 and first['accepted_mp4_count']==0
    # No new search, no database copy: only the durable unverified queue can
    # provide these next exact lookups. Census changes after verification only.
    second=G.run(tmp_path,target=2000,limit=2,search=False,verify=verify)
    assert second['after']['total']==3 and set(requests)==set(ids) and len(requests)==3
    assert json.loads((tmp_path/'.automation/seed_growth_leads.json').read_text())['leads']==[]
    assert second['production_dispatch'] is False


def test_failed_lookup_is_deferred_without_hiding_it_or_resetting_cursors(tmp_path,monkeypatch):
    import seed_growth as G
    monkeypatch.setattr(G,'census',lambda _:dict(total=0))
    monkeypatch.setattr(G,'existing_roots',lambda _:set())
    monkeypatch.setattr(G,'catalog_leads',lambda _:[dict(bvid='BV1NpBFYkEKx',catalog_duration=1800)])
    monkeypatch.setattr(G.time,'sleep',lambda _:None)
    clock=[1000];monkeypatch.setattr(G.time,'time',lambda:clock[0])
    (tmp_path/'bilibili_seeds.json').write_text('{"seeds":[]}')
    calls=[]
    def unavailable(lead):
        calls.append(lead['bvid']);return dict(lead,status='not_verified',error='ValueError',api_code=-404)
    first=G.run(tmp_path,target=2000,search=False,verify=unavailable)
    queue=json.loads((tmp_path/'.automation/seed_growth_leads.json').read_text())
    assert first['added_count']==0 and queue['leads'][0]['verification_retry_after']==87400
    scan=json.loads((tmp_path/'.automation/seed_growth_scan.json').read_text())
    G.run(tmp_path,target=2000,search=False,verify=unavailable)
    assert len(calls)==1 and json.loads((tmp_path/'.automation/seed_growth_scan.json').read_text())==scan
    clock[0]=87401;G.run(tmp_path,target=2000,search=False,verify=unavailable)
    assert len(calls)==2 and json.loads((tmp_path/'bilibili_seeds.json').read_text())['seeds']==[]


def test_archive_search_stops_at_ready_budget_and_resumes_at_next_topic(tmp_path, monkeypatch):
    import seed_growth as G
    monkeypatch.setenv('LINYUAN_SEED_ARCHIVE_SEARCH', '1')
    monkeypatch.setattr(G, 'census', lambda _: dict(total=0))
    monkeypatch.setattr(G, 'existing_roots', lambda _: set())
    monkeypatch.setattr(G, 'catalog_leads', lambda _: [])
    monkeypatch.setattr(G.time, 'sleep', lambda _: None)
    (tmp_path/'bilibili_seeds.json').write_text('{"seeds":[]}')
    calls = []
    def search(self, query):
        if query not in G.ARCHIVE_QUERIES:
            return []
        calls.append(query)
        return [dict(bvid='BV1NpBFYkEKx', title='林园完整访谈', duration=1800, up='实际作者')]
    monkeypatch.setattr(monitor.BilibiliSearchSource, '_fetch_via_api', search)
    for _ in range(2):
        report = G.run(tmp_path, limit=1, verify=lambda row: evidence(row['bvid']))
        assert report['exact_checks'] == 1
    assert calls == list(G.ARCHIVE_QUERIES[:2])


def test_search_depth_rotates_without_more_requests_or_resetting_other_progress(tmp_path,monkeypatch):
    import seed_growth as G
    monkeypatch.setattr(G,'census',lambda _:dict(total=0))
    monkeypatch.setattr(G,'existing_roots',lambda _:set())
    monkeypatch.setattr(G,'catalog_leads',lambda _:[])
    monkeypatch.setattr(G,'QUERIES',('林园访谈','林园演讲','林园经历'))
    (tmp_path/'bilibili_seeds.json').write_text('{"seeds":[]}')
    path=tmp_path/'.automation/seed_growth_scan.json';path.parent.mkdir()
    path.write_text(json.dumps(dict(parents=dict(cursor=7,seed_count=13))))
    calls=[]
    def search(self,q):
        calls.append((q,self.config['pages'],self.config['start_page']));return []
    monkeypatch.setattr(monitor.BilibiliSearchSource,'_fetch_via_api',search)
    for _ in range(2):G.run(tmp_path,target=2000,limit=48)
    assert len(calls)==6 and {pages for _,pages,_ in calls}=={2}
    assert [start for _,_,start in calls]==[1,1,1,3,3,3]
    saved=json.loads(path.read_text())
    assert saved['parents']==dict(cursor=7,seed_count=13)
    assert set(saved['query_page_cursors'].values())=={5}


@pytest.mark.parametrize('code',[403,412,429,-412])
def test_search_provider_restriction_stops_before_more_queries_or_exact_lookups(tmp_path,monkeypatch,code):
    from urllib.error import HTTPError
    import seed_growth as G
    monkeypatch.setattr(G,'census',lambda _:dict(total=0))
    monkeypatch.setattr(G,'existing_roots',lambda _:set())
    monkeypatch.setattr(G,'catalog_leads',lambda _:[dict(bvid='BV1NpBFYkEKx',catalog_duration=1800)])
    monkeypatch.setattr(G.time,'time',lambda:1000)
    (tmp_path/'bilibili_seeds.json').write_text('{"seeds":[]}')
    calls=[]
    def blocked(self,q):
        calls.append(q)
        if code==-412:raise RuntimeError('B站 API page=1 code=-412')
        raise HTTPError('https://api.bilibili.com/',code,'restricted',{},None)
    monkeypatch.setattr(monitor.BilibiliSearchSource,'_fetch_via_api',blocked)
    def forbidden(*a):raise AssertionError('Do not change endpoint after provider restriction')
    report=G.run(tmp_path,target=2000,verify=forbidden)
    assert len(calls)==1 and report['verification_paused']['until']==4600
    assert report['pending_lead_count']==1 and report['added_count']==0
    assert json.loads((tmp_path/'bilibili_seeds.json').read_text())['seeds']==[]


@pytest.mark.parametrize('restriction', [dict(http_status=403),dict(http_status=412),dict(http_status=429),dict(api_code=-412)])
@pytest.mark.parametrize('initial_success',[False,True])
def test_provider_restriction_pauses_requests_and_preserves_the_unchecked_tail(tmp_path, monkeypatch, restriction, initial_success):
    import seed_growth as G
    monkeypatch.setattr(G,'census',lambda _:dict(total=1))
    monkeypatch.setattr(G,'existing_roots',lambda _:set())
    monkeypatch.setattr(G.time,'sleep',lambda _:None)
    clock=[1000]
    monkeypatch.setattr(G.time,'time',lambda:clock[0])
    ids=sorted(['BV1NpBFYkEKx','BV1LQVc6eEFu','BV1Nfji64E9e'])
    leads=[dict(bvid=b,catalog_duration=1800) for b in ids]
    monkeypatch.setattr(G,'catalog_leads',lambda _:leads)
    (tmp_path/'bilibili_seeds.json').write_text('{"seeds":[]}')
    requests=[]
    def blocked(lead):
        requests.append(lead['bvid'])
        if initial_success and len(requests)==1:return evidence(lead['bvid'])
        return dict(lead,status='not_verified',error='HTTPError',**restriction)
    result=G.run(tmp_path,target=1500,limit=48,search=False,verify=blocked)
    consumed=1+int(initial_success)
    assert requests==ids[:consumed] and result['added_count']==int(initial_success)
    assert result['verification_paused']['until']==4600
    path=tmp_path/'.automation/seed_growth_scan.json'
    scan=json.loads(path.read_text());assert scan['parents']['cursor']==consumed
    def forbidden(*a,**kw):raise AssertionError('No provider request during persisted cooldown')
    monkeypatch.setattr(G,'catalog_leads',forbidden)
    assert G.run(tmp_path,target=1500,search=True,verify=forbidden)['verification_paused']['until']==4600
    assert json.loads(path.read_text())==scan
    clock[0]=4601;monkeypatch.setattr(G,'catalog_leads',lambda _:leads)
    def unavailable(lead):
        requests.append(lead['bvid'])
        return dict(lead,status='not_verified',error='ValueError',api_code=62002)
    resumed=G.run(tmp_path,target=1500,limit=len(ids)-consumed,search=False,verify=unavailable)
    assert requests==ids and resumed['verification']=={'not_verified':len(ids)-consumed}
    assert 'verification_paused' not in resumed
    assert len(json.loads((tmp_path/'bilibili_seeds.json').read_text())['seeds'])==int(initial_success)

def test_t_shortage_keeps_long_priority_without_starving_other_discovery_themes(tmp_path,monkeypatch):
    import seed_growth as G
    monkeypatch.setattr(G,'census',lambda _:dict(total=0))
    monkeypatch.setattr(G,'existing_roots',lambda _:set())
    monkeypatch.setattr(G,'catalog_leads',lambda _:[])
    monkeypatch.setattr(G,'long_replenishment_budget',lambda _:4)
    monkeypatch.setattr(G,'LONG_QUERIES',('林园完整访谈','林园演讲全程','林园经历访谈'))
    monkeypatch.setattr(G,'QUERIES',G.LONG_QUERIES+('林园2024','林园2025'))
    (tmp_path/'bilibili_seeds.json').write_text('{"seeds":[]}')
    path=tmp_path/'.automation/seed_growth_scan.json';path.parent.mkdir()
    saved=dict(parents=dict(cursor=7,seed_count=13),queries=dict(cursor=1,seed_count=5),
               verification_cooldown=dict(until=0),known_long_refresh=dict(attempts=[],checks={}))
    path.write_text(json.dumps(saved))
    calls=[]
    def search(self,query):
        calls.append((query,self.config['pages'],self.config['start_page'],self.config['duration_filter']));return []
    monkeypatch.setattr(monitor.BilibiliSearchSource,'_fetch_via_api',search)
    first=G.run(tmp_path,target=10000,replenish_long=True)
    second=G.run(tmp_path,target=10000,replenish_long=True)
    assert [q for q,_,_,_ in calls]==['林园完整访谈','林园演讲全程','林园2024',
        '林园经历访谈','林园完整访谈','林园2025']
    assert len(calls)==6 and all(pages==2 for _,pages,_,_ in calls)
    assert [start for _,_,start,_ in calls]==[1,1,1,1,1,1]
    assert [duration for _,_,_,duration in calls]==[3,2,None,3,2,None]
    after=json.loads(path.read_text())
    for key in saved:assert after[key]==saved[key]
    assert first['search_query_policy']==second['search_query_policy']=='two_long_one_breadth'
    assert first['exact_checks']==second['exact_checks']==0
    assert first['added_count']==second['added_count']==0
    assert first['accepted_mp4_count']==second['accepted_mp4_count']==0


def test_long_search_sends_duration_filter_to_bilibili(monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    calls=[]
    def fetch(url, **kwargs):
        calls.append(parse_qs(urlsplit(url).query))
        return '{"code":0,"data":{"result":[]}}'
    for duration in (3,2,None):
        source=monitor.BilibiliSearchSource(dict(duration_filter=duration),{})
        monkeypatch.setattr(source,'http_get',fetch,raising=False)
        assert source._fetch_via_api('林园')==[]
    assert [query.get('duration') for query in calls]==[['3'],['2'],None]


def test_breadth_rotation_donates_slot_when_every_query_is_already_long(tmp_path,monkeypatch):
    import seed_growth as G
    monkeypatch.setattr(G,'LONG_QUERIES',('a','b','c'))
    monkeypatch.setattr(G,'QUERIES',('a','b','c'))
    assert list(G.discovery_queries(tmp_path/'scan.json',True,state={}))==['a','b','c']


def test_verification_reports_deferred_leads_without_resetting_retry_budget(tmp_path,monkeypatch):
    import seed_growth as G
    monkeypatch.setattr(G,'census',lambda _:dict(total=0))
    monkeypatch.setattr(G,'existing_roots',lambda _:set())
    monkeypatch.setattr(G,'catalog_leads',lambda _:[dict(bvid='BV1NpBFYkEKx',catalog_duration=1800,
        catalog_title='林园完整访谈',catalog_author='实际上传者',verification_retry_after=2000)])
    monkeypatch.setattr(G.time,'time',lambda:1000)
    (tmp_path/'bilibili_seeds.json').write_text('{"seeds":[]}')
    result=G.run(tmp_path,target=10000,search=False,verify=lambda _:pytest.fail('cooldown reset'))
    assert result['verification_ready_lead_count']==0
    assert result['verification_deferred_lead_count']==1 and result['exact_checks']==0
    assert result['added_count']==0 and result['accepted_mp4_count']==0


def test_short_backlog_still_finds_long_interviews_without_extra_exact_checks(tmp_path, monkeypatch):
    import seed_growth as G
    monkeypatch.setenv('LINYUAN_SEED_ARCHIVE_SEARCH','1')
    monkeypatch.setattr(G,'census',lambda _:dict(total=0))
    monkeypatch.setattr(G,'existing_roots',lambda _:set())
    monkeypatch.setattr(G,'long_replenishment_budget',lambda _:4)
    monkeypatch.setattr(G,'catalog_leads',lambda _:[
        dict(bvid=f'BV{i:010d}',catalog_duration=80,catalog_author='同一作者') for i in range(8)])
    monkeypatch.setattr(G.time,'sleep',lambda _:None)
    (tmp_path/'bilibili_seeds.json').write_text('{"seeds":[]}')
    calls=[]
    def search(self,q):
        calls.append(q)
        if q==G.INTERVIEW_QUERIES[0]:
            return [dict(bvid='BV1NpBFYkEKx',title='林园专访',duration=1800,up='新作者')]
        return []
    monkeypatch.setattr(monitor.BilibiliSearchSource,'_fetch_via_api',search)
    checked=[]
    def verify(r):
        checked.append(r['bvid'])
        return dict(evidence(r['bvid']),no_reprint=1)
    result=G.run(tmp_path,limit=4,replenish_long=True,verify=verify)
    assert len(calls)==6 and calls[3:]==list(G.INTERVIEW_QUERIES[:3])
    assert checked[0]=='BV1NpBFYkEKx' and len(checked)==result['exact_checks']==4
    assert result['roles']=={'catalog_only':4}
    assert result['production_dispatch'] is False


def test_author_history_balances_only_within_duration_and_lends_spare_checks(tmp_path):
    import seed_growth as G
    history=[dict(observed_author='A',no_reprint=int(i<18)) for i in range(20)]
    history += [dict(observed_author='B',no_reprint=1)]*19
    restricted=G.restricted_history(history)
    assert restricted=={'A'}
    leads=[dict(bvid=f'BV{i:010d}', catalog_duration=1500, catalog_author='A' if i<10 else 'B')
           for i in range(20)]
    def select(rows):
        return list(G.verification_batch(rows,tmp_path/'cursor.json',8,True,restricted))
    first=select(leads)
    assert len(first)==8 and sum(r['catalog_author']=='B' for r in first)==6
    second=select(leads[:11])
    assert len(second)==8 and sum(r['catalog_author']=='B' for r in second)==1
    assert len(select(leads[:10]))==8


@pytest.mark.parametrize('blocked',[False,True])
def test_spare_checks_rotate_old_series_without_counting_anchor(tmp_path,monkeypatch,blocked):
    import seed_growth as G
    import seed_campaign
    monkeypatch.setenv('LINYUAN_SEED_ARCHIVE_SEARCH','1')
    parent, other='BV1NpBFYkEKx','BV1LQVc6eEFu'
    original=dict(bvid=parent,title='林园专访',observed_author='公开作者',no_reprint=0,
                  pages=[dict(duration=1800)],direct_dispatch=True,source_role='mother_candidate',
                  metadata_provenance='bilibili_view_exact_id_author_pages')
    (tmp_path/'bilibili_seeds.json').write_text(json.dumps(dict(seeds=[original])))
    monkeypatch.setattr(G,'census',lambda _:dict(total=1))
    monkeypatch.setattr(G,'existing_roots',lambda _:{parent})
    monkeypatch.setattr(G,'catalog_leads',lambda _:[])
    monkeypatch.setattr(G.time,'sleep',lambda _:None)
    calls=[]
    def fetch(url,**kwargs):
        vid=url.split('bvid=')[1]
        calls.append(vid)
        if blocked:return json.dumps(dict(code=-412))
        pages=[dict(page=1,cid=20,duration=1800)]
        episodes=[dict(bvid=other,arc=dict(title='林园专访',author=dict(name='原作者')),pages=pages)]
        return json.dumps(dict(code=0,data=dict(bvid=vid,title='林园：投资者如何买股票',
            owner=dict(name='实际上传者',mid=88),rights=dict(no_reprint=1),pages=pages,
            ugc_season=dict(sections=[dict(episodes=episodes)]))))
    monkeypatch.setattr(seed_campaign,'metadata_session',lambda:fetch)
    report=G.run(tmp_path,target=10000,limit=2,search=False)
    seeds=json.loads((tmp_path/'bilibili_seeds.json').read_text())['seeds']
    assert seeds[0]==original
    if blocked:
        assert report['verification_paused'] and calls==[parent] and len(seeds)==1
    else:
        assert calls==[parent,other] and report['exact_checks']==2 and report['anchor_checks']==1
        assert report['added_bvids']==[other] and not seeds[1]['direct_dispatch']


def test_archive_productive_pages_use_existing_slots(tmp_path, monkeypatch):
    import seed_growth as G
    monkeypatch.setenv('LINYUAN_SEED_ARCHIVE_SEARCH','1')
    monkeypatch.setattr(G,'census',lambda _:dict(total=0))
    monkeypatch.setattr(G,'existing_roots',lambda _:set())
    monkeypatch.setattr(G,'catalog_leads',lambda _:[])
    monkeypatch.setattr(G.time,'sleep',lambda _:None)
    (tmp_path/'bilibili_seeds.json').write_text('{"seeds":[]}')
    topic=G.ARCHIVE_QUERIES[0]
    calls=[]
    def search(self,q):
        calls.append((q,self.config['start_page']))
        if q != topic:return []
        return [dict(bvid=f'BV{i:010d}',title='林园访谈',duration=300,up='作者')
                for i in [1,2,3,3]]+[dict(bvid='BV0000000004',title='林园访谈',duration=300,up='已注销')]
    monkeypatch.setattr(monitor.BilibiliSearchSource,'_fetch_via_api',search)
    def check(row):
        return dict(row,status='not_verified',api_code=-404)
    first=G.run(tmp_path,limit=48,verify=check)
    assert len(calls)==12 and first['search_new_leads'][topic]==3
    assert not first['added_count'] and first['exact_checks']==3
    calls.clear()
    second=G.run(tmp_path,limit=48,verify=check)
    assert len(calls)==len(set(calls))==12 and calls[5]==(topic,3)
    assert second['search_new_leads'][topic]==second['exact_checks']==0
    assert not json.loads((tmp_path/'.automation/seed_growth_scan.json').read_text())['archive_followups']


def test_archive_followups_do_not_displace_all_new_topics(tmp_path):
    import seed_growth as G
    state=dict(archive_followups=list(G.ARCHIVE_QUERIES[20:30]))
    planned=list(G.archive_batch(tmp_path/'scan.json',state,9))
    assert planned[2::3]==list(G.ARCHIVE_QUERIES[20:23])
    assert [q for q in planned if q in G.ARCHIVE_QUERIES[:6]]==list(G.ARCHIVE_QUERIES[:6])
    assert len(set(planned))==9


def test_short_collection_fallback_is_independent_and_bounded(tmp_path):
    import seed_growth as G
    seeds=[dict(bvid=f'BV{i:010d}',title='林园专访',observed_author=f'作者{i:02d}',no_reprint=0,
                pages=[dict(duration=1800 if i%2==0 else 95)],direct_dispatch=True,
                source_role='mother_candidate',metadata_provenance='bilibili_view_exact_id_author_pages')
           for i in range(24)]
    roots={row['bvid'] for row in seeds}
    path=tmp_path/'scan.json'
    path.write_text('{"series_anchor":{"cursor":2},"parents":{"cursor":5}}')
    anchors=G.rotating_anchors(seeds,roots,path,False)
    assert next(anchors)['bvid']==seeds[4]['bvid']
    assert 'series_anchor_short' not in json.loads(path.read_text())
    assert next(anchors)['bvid']==seeds[1]['bvid']
    rest=list(anchors)
    assert len(rest)==10
    scan=json.loads(path.read_text())
    assert scan['series_anchor']['cursor']==8 and scan['series_anchor_short']['cursor']==6
    assert scan['parents']['cursor']==5
    priority=list(G.rotating_anchors(seeds,roots,path,True))
    assert [r['catalog_duration'] for r in priority]==[1800]*6+[95]*6
    for i,change in enumerate([dict(no_reprint=1),dict(reuse_hold_reason='held'),
                               dict(direct_dispatch=False),dict(pages=[dict(duration=19)])]):
        seeds[2*i+1].update(change)
    filtered=G.series_anchors(seeds,roots,short=True)
    assert len(filtered)==8 and all(r['catalog_duration']==95 for r in filtered)


def test_general_batch_prefers_lower_restriction_history(tmp_path):
    import seed_growth as G
    rows=[dict(bvid=f'BV{i:010d}',catalog_duration=60,catalog_author='X' if i<12 else 'Y')
          for i in range(20)]
    batch=list(G.verification_batch(rows,tmp_path/'scan.json',8,False,{'X'}))
    assert len(batch)==8 and sum(r['catalog_author']=='Y' for r in batch)==6
    assert len(list(G.verification_batch(rows[:12],tmp_path/'scan.json',8,False,{'X'})))==8


def test_recent_search_and_uploader_history_share_existing_pages(tmp_path,monkeypatch):
    import seed_growth as G
    import seed_campaign
    from urllib.parse import urlsplit,parse_qs
    monkeypatch.setenv('LINYUAN_SEED_ARCHIVE_SEARCH','1')
    monkeypatch.setattr(G,'census',lambda _:dict(total=10))
    monkeypatch.setattr(G,'existing_roots',lambda _:set())
    monkeypatch.setattr(G,'catalog_leads',lambda _:[])
    monkeypatch.setattr(G.time,'sleep',lambda _:None)
    history=[dict(bvid=f'BV{i:010d}',observed_author=name,no_reprint=int(name=='受限'),
                  direct_dispatch=True,metadata_provenance='bilibili_view_exact_id_author_pages')
             for i,name in enumerate(['主持人甲']*6+['主持人乙']*5+['受限']*12+['园来滚雪球']*10)]
    (tmp_path/'bilibili_seeds.json').write_text(json.dumps(dict(seeds=history)))
    calls=[]
    def request(url,**kwargs):
        calls.append(parse_qs(urlsplit(url).query))
        return '{"code":0,"data":{"result":[]}}'
    monkeypatch.setattr(seed_campaign,'metadata_session',lambda:request)
    for n in range(2):
        calls.clear()
        report=G.run(tmp_path,target=10000,limit=48,verify=lambda r:pytest.fail('unverified search'))
        assert len(calls)==24 and report['added_count']==0
        assert report['uploader_search']==['林园 主持人甲','林园 主持人乙'][n]
        recent=[q for q in calls if q.get('order')==['pubdate']]
        assert [q['page'][0] for q in recent]==[str(1+2*n),str(2+2*n)]*2
        assert {q['keyword'][0] for q in recent}=={'林园','股神 林园'}


def test_series_coverage_skips_siblings_only_as_anchors(tmp_path, monkeypatch):
    import seed_growth as G
    import seed_campaign
    monkeypatch.setenv('LINYUAN_SEED_ARCHIVE_SEARCH','1')
    ids = [f'BV{i:010d}' for i in range(4)]
    seeds = [dict(bvid=i, title='林园专访', observed_author='公开作者', no_reprint=0,
             pages=[dict(duration=1800)], direct_dispatch=True, source_role='mother_candidate',
             metadata_provenance='bilibili_view_exact_id_author_pages') for i in ids[:3]]
    path = tmp_path/'bilibili_seeds.json'
    path.write_text(json.dumps(dict(seeds=seeds)))
    monkeypatch.setattr(G,'census',lambda _:dict(total=3))
    monkeypatch.setattr(G,'existing_roots',lambda _:{r['bvid'] for r in json.loads(path.read_text())['seeds']})
    monkeypatch.setattr(G,'catalog_leads',lambda _:[])
    monkeypatch.setattr(G.time,'sleep',lambda _:None)
    calls=[]
    def fetch(url, **kwargs):
        i=url.split('bvid=')[1]
        calls.append(i)
        pages=[dict(page=1,cid=11,duration=1800)]
        episodes=[dict(bvid=k,arc=dict(title='林园专访',author=dict(name='公开作者')),pages=pages)
                  for k in [ids[1],ids[3]]] if i==ids[0] else []
        return json.dumps(dict(code=0,data=dict(bvid=i,title='林园：投资者如何买股票',
            owner=dict(name='公开作者',mid=88),rights=dict(no_reprint=0),pages=pages,
            ugc_season=dict(sections=[dict(episodes=episodes)]))))
    monkeypatch.setattr(seed_campaign,'metadata_session',lambda:fetch)
    report=G.run(tmp_path,target=10000,limit=4,search=False)
    assert calls==[ids[0],ids[3],ids[2]]
    assert report['added_bvids']==[ids[3]] and report['covered_anchor_count']==4
    calls.clear()
    G.run(tmp_path,target=10000,limit=4,search=False)
    assert not calls
    later=G.time.time()+86401
    monkeypatch.setattr(G.time,'time',lambda:later)
    G.run(tmp_path,target=10000,limit=1,search=False)
    assert len(calls)==1


def test_web_lead_requires_exact_pages_and_retains_retry(tmp_path, monkeypatch):
    import seed_growth as G
    import seed_campaign
    for name,key in [('douyin','urls'),('weibo','urls'),('haokan','vids'),('netease','vcodes'),('yicai','ids')]:
        (tmp_path/(name+'_seeds.json')).write_text(json.dumps({key:[]}))
    (tmp_path/'up_videos.json').write_text('[]')
    (tmp_path/'bilibili_seeds.json').write_text('{"seeds":[]}')
    (tmp_path/'monitor_v2_config.json').write_text(json.dumps([
        dict(type='bilibili_collection',seeds_file='bilibili_seeds.json')]))
    monkeypatch.setattr(G,'catalog_leads',lambda _:[])
    monkeypatch.setattr(G.time,'sleep',lambda _:None)
    path=tmp_path/'.automation/seed_growth_leads.json'
    ids=['BV1LQVc6eEFu','BV1NpBFYkEKx','BV1Nfji64E9e','BV1RNrhByEEB']
    rows={i:dict(bvid=i,discovery='indexed_public_video',catalog_title='林园访谈',
                 catalog_duration=None) for i in ids}
    rows[ids[2]]['catalog_title']='林园纯音频'
    rows[ids[3]]['discovery']='normal_public_search'
    G.save_pending_leads(path,rows)
    assert set(G.pending_leads(path))==set(ids[:2]) and G.census(tmp_path)['total']==0
    calls=[]
    def fetch(url,**kwargs):
        vid=url.split('bvid=')[1]
        calls.append(vid)
        pages=[dict(page=1,cid=11,duration=840)] if vid==ids[0] else []
        return json.dumps(dict(code=0,data=dict(bvid=vid,title='林园：投资不加杠杆',
            owner=dict(name='真实作者',mid=77),rights=dict(no_reprint=1),pages=pages)))
    monkeypatch.setattr(seed_campaign,'metadata_session',lambda:fetch)
    report=G.run(tmp_path,target=10000,limit=2,search=False)
    assert report['indexed_checks']==2 and report['after']['total']==1
    entry=json.loads((tmp_path/'bilibili_seeds.json').read_text())['seeds'][0]
    assert entry['pages'][0]['duration']==840 and not entry['direct_dispatch']
    assert G.pending_leads(path)[ids[1]]['verification_retry_after']>G.time.time()
    monkeypatch.setattr(G,'catalog_leads',lambda _:[dict(bvid=ids[1],catalog_duration=910,
        discovery='historical_catalog_revalidated',catalog_title='林园专访',catalog_author='真实作者')])
    assert G.run(tmp_path,target=10000,search=False)['exact_checks']==0
    assert G.pending_leads(path)[ids[1]]['catalog_duration']==910 and len(calls)==2


@pytest.mark.parametrize('title',[
    '林园大弟子余军：长期持有', '【林园大弟子】余军：好公司',
    '“林园”大弟子余军：熊市', '林园弟子：长期投资',
    '《护林员之路：国家公园模拟器》维修大型林园', '林园完成度，典藏家具',
    '美团【价值事务所】【张坤 葛兰刘彦春 朱少醒 林园 但斌 股神巴菲特 】',
    '“股神”林园将在私募排排网，进行独家路演直播！', '林园：消费股｜前后多个场合观点文字整理',
    '通化往事之林园烧烤', '股神郑翔锐评股神林园', '贵州茅台，林园的最爱｜价值事务所',
    '海淀观林园电梯房', '侏罗纪公园：逃离挑战模式10重振林园',
    '大连又拿地了 美林园'])
def test_namesakes_and_disciple_only_speech_excluded_at_both_gates(title):
    from seed_growth import discovery_exclusion
    assert discovery_exclusion(dict(catalog_title=title))
    item=evidence()
    item['title']=title
    assert not admit_verified(dict(seeds=[]),[item],set(),1)


def test_speaker_title_preserves_roadshows_and_discussion_of_games():
    from seed_growth import discovery_exclusion
    for title in ('11.21林园路演：关于2026年机会展望', '来围观林园总的答案', '林园：我没买腾讯游戏'):
        assert not discovery_exclusion(dict(catalog_title=title))


def test_short_only_history_finds_other_interview_authors_within_budget(tmp_path,monkeypatch):
    import seed_growth as G
    monkeypatch.setenv('LINYUAN_SEED_ARCHIVE_SEARCH','1')
    monkeypatch.setattr(G,'census',lambda _:dict(total=900))
    monkeypatch.setattr(G,'existing_roots',lambda _:set())
    monkeypatch.setattr(G,'long_replenishment_budget',lambda _:0)
    monkeypatch.setattr(G,'catalog_leads',lambda _:[
        dict(bvid=f'BV{i:010d}',catalog_duration=90,catalog_author='短片作者') for i in range(12)])
    monkeypatch.setattr(G.time,'sleep',lambda _:None)
    history=[dict(bvid=f'BV{i+100:010d}',observed_author=name,no_reprint=int(name=='禁止转载'),
             pages=[dict(duration=90 if name=='短片作者' else 1800)],
             direct_dispatch=name!='禁止转载',metadata_provenance='bilibili_view_exact_id_author_pages')
             for i,name in enumerate(['访谈甲']*6+['访谈乙']*5+['禁止转载']*20+['短片作者']*64)]
    path=tmp_path/'bilibili_seeds.json'
    path.write_text(json.dumps(dict(seeds=history)))
    calls=[]
    def search(self,q):
        calls.append((q,self.config['duration_filter']))
        if q=='林园 访谈甲':
            return [dict(bvid='BV1NpBFYkEKx',title='林园完整访谈',duration=1840,up='访谈甲')]
        return []
    monkeypatch.setattr(monitor.BilibiliSearchSource,'_fetch_via_api',search)
    checked=[]
    def check(r):
        checked.append(r['bvid'])
        return dict(evidence(r['bvid']), no_reprint=1)
    r=G.run(tmp_path,limit=4,verify=check)
    assert r['search_query_policy']=='recover_long_interviews' and calls[0]==('林园 访谈甲',3)
    assert [d for _,d in calls]==[3,2,None,3,2,None]
    assert checked[0]=='BV1NpBFYkEKx' and r['exact_checks']==4 and r['roles']=={'catalog_only':4}
    assert G.run(tmp_path,limit=4,verify=check)['long_uploader_search']=='林园 访谈乙'
    path.write_text(json.dumps(dict(seeds=history+[history[0]])))
    assert G.run(tmp_path,limit=4,verify=check)['search_query_policy']=='three_general'
    assert G.discovery_exclusion(dict(catalog_title='北京海淀两居 #观林园 #观景园'))
    assert not G.discovery_exclusion(dict(catalog_title='围观林园最新演讲'))


def test_older_pages_preserve_recent_and_long_checks_and_wrap(tmp_path,monkeypatch):
    import seed_growth as G
    monkeypatch.setenv('LINYUAN_SEED_ARCHIVE_SEARCH','1')
    monkeypatch.setattr(G,'census',lambda _:dict(total=5200))
    monkeypatch.setattr(G,'existing_roots',lambda _:set())
    monkeypatch.setattr(G,'catalog_leads',lambda _:[])
    monkeypatch.setattr(G.time,'sleep',lambda _:None)
    history=[dict(bvid=f'BV{i:010d}',observed_author='公开访谈',no_reprint=0,direct_dispatch=True,
                  metadata_provenance='bilibili_view_exact_id_author_pages') for i in range(500)]
    (tmp_path/'bilibili_seeds.json').write_text(json.dumps(dict(seeds=history)))
    state=tmp_path/'.automation/seed_growth_scan.json'
    state.parent.mkdir()
    state.write_text(json.dumps(dict(older_page_cursors={'股神 林园':49})))
    calls=[]
    def search(self,q):
        calls.append((q,self.config['start_page'],self.config['pages'],self.config['latest_first']))
        if self.config['start_page']==49:
            return [dict(bvid='BV1NpBFYkEKx',title='林园访谈',duration=1500,up='实际作者')]
        return []
    monkeypatch.setattr(monitor.BilibiliSearchSource,'_fetch_via_api',search)
    for n,(q,start) in enumerate([('股神 林园',49),('林园',21),('股神 林园',21)]):
        calls.clear()
        r=G.run(tmp_path,limit=48,verify=lambda lead:evidence(lead['bvid']))
        assert sum(c[2] for c in calls)==24
        assert (q,start,2,True) in calls
        assert r['search_pages'][q+' [older]']==[start,start+1]
        assert r['search_pages'][q]==[1+2*n,2+2*n]
        assert r['search_new_leads'][q+' [older]']==(1 if n==0 else 0)
        assert r['exact_checks']==r['added_count']==(1 if n==0 else 0)


def test_same_runtime_priority_retains_hints_and_spreads_authors(tmp_path):
    import seed_growth as G
    durations=[3000]*5+[2900,2800,2700,2600,2500,2400,2300,2200,2100,2000,1900]
    rows=[dict(bvid=f'BV{i:010d}',catalog_author='甲' if i<13 else '乙',catalog_duration=d)
          for i,d in enumerate(durations)]
    previous={('甲',3000)}
    fresh, similar=G.distinct_footage_order(rows,previous)
    assert similar==rows[:5] and [r['catalog_author'] for r in fresh[:4]]==['甲','乙']*2
    groups=[list(G.verification_batch(rows,tmp_path/'cursor.json',8,previous=previous)) for _ in range(2)]
    for group in groups:
        assert len({r['bvid'] for r in group})==8
        assert sum(r in similar for r in group)==1
    assert groups[0][-1]!=groups[1][-1]
    assert len(list(G.verification_batch(rows,tmp_path/'cursor.json',20,previous=previous)))==16
    assert not G.distinct_footage_order([dict(row,catalog_duration=60) for row in rows],set())[1]


@pytest.mark.parametrize('dominant', [10, 7])
def test_dominant_uploader_full_queue_borrows_only_two_archive_slots(tmp_path,monkeypatch,dominant):
    import seed_growth as G
    monkeypatch.setenv('LINYUAN_SEED_ARCHIVE_SEARCH','1')
    monkeypatch.setattr(G,'census',lambda _:dict(total=100))
    monkeypatch.setattr(G,'existing_roots',lambda _:set())
    leads=[dict(bvid=f'BV{i:010d}',catalog_title='林园访谈',catalog_author='相同作者' if i<dominant else '其他作者',
                catalog_duration=2000,discovery='historical_catalog_revalidated') for i in range(10)]
    monkeypatch.setattr(G,'catalog_leads',lambda _:leads)
    monkeypatch.setattr(G.time,'sleep',lambda _:None)
    history=[dict(bvid=f'BV{i+100:010d}',observed_author='相同作者',no_reprint=0,direct_dispatch=True,
                  metadata_provenance='bilibili_view_exact_id_author_pages') for i in range(5)]
    (tmp_path/'bilibili_seeds.json').write_text(json.dumps(dict(seeds=history)))
    calls=[]
    def search(self,q):
        calls.append(q)
        return []
    monkeypatch.setattr(monitor.BilibiliSearchSource,'_fetch_via_api',search)
    r=G.run(tmp_path,limit=8,verify=lambda lead:evidence(lead['bvid']))
    assert len(calls)==5 and calls[-2:]==r['diversity_searches']
    assert r['exact_checks']==8 and r['same_runtime_hints']==10-len({r['catalog_author'] for r in leads})


def test_nearly_full_playlist_queue_and_sparse_author_metadata():
    from seed_growth import concentrated_queue
    rows = [dict(catalog_author='主发布者')]*37 + [dict(catalog_author=str(i)) for i in range(14)]
    assert concentrated_queue(rows, 64)
    assert not concentrated_queue(rows[:31], 64)
    assert not concentrated_queue([{}]*64, 64)
    assert not concentrated_queue(rows + [{}]*6, 64)


def test_archive_spare_budget_keeps_room_for_exact_siblings(tmp_path, monkeypatch):
    import seed_growth as G
    import seed_campaign
    monkeypatch.setenv('LINYUAN_SEED_ARCHIVE_SEARCH','1')
    ids = [f'BV{i:010d}' for i in range(22)]
    seeds = [dict(bvid=i, title='林园专访', observed_author='公开作者', no_reprint=0,
             pages=[dict(duration=1800)], direct_dispatch=True, source_role='mother_candidate',
             metadata_provenance='bilibili_view_exact_id_author_pages') for i in ids[:20]]
    path = tmp_path/'bilibili_seeds.json'
    path.write_text(json.dumps(dict(seeds=seeds)))
    monkeypatch.setattr(G,'census',lambda _:dict(total=20))
    monkeypatch.setattr(G,'existing_roots',lambda _:{r['bvid'] for r in json.loads(path.read_text())['seeds']})
    monkeypatch.setattr(G,'catalog_leads',lambda _:[])
    monkeypatch.setattr(G.time,'sleep',lambda _:None)
    calls=[]
    def fetch(url, **kwargs):
        i=url.split('bvid=')[1]
        calls.append(i)
        pages=[dict(page=1,cid=11,duration=1800)]
        episodes=[dict(bvid=k,arc=dict(title='林园专访',author=dict(name='公开作者')),pages=pages)
                  for k in [ids[13],ids[20]]] if i==ids[12] else []
        return json.dumps(dict(code=0,data=dict(bvid=i,title='林园：投资者如何买股票',
            owner=dict(name='公开作者',mid=88),rights=dict(no_reprint=0),pages=pages,
            ugc_season=dict(sections=[dict(episodes=episodes)]))))
    monkeypatch.setattr(seed_campaign,'metadata_session',lambda:fetch)
    report=G.run(tmp_path,target=10000,limit=15,search=False)
    assert calls==ids[:13]+[ids[20],ids[14]]
    assert report['added_bvids']==[ids[20]] and report['exact_checks']==15
    assert report['anchor_checks']==14 and report['series_checks']==1


def test_series_priority_is_bounded_and_uses_verified_distinct_owner_history(tmp_path):
    import seed_growth as G
    seeds=[dict(bvid=f'BV{i:010d}', title='林园专访', observed_author=f'作者{owner:02d}',
                owner_mid=owner, no_reprint=0, pages=[dict(duration=1820)], direct_dispatch=True,
                source_role='mother_candidate', metadata_provenance='bilibili_view_exact_id_author_pages',
                discovery='uploader_series')
           for i,owner in enumerate([1,2,3,4,5,6,7,8,8,9,9,10,10])]
    roots={row['bvid'] for row in seeds}
    seeds[8]['no_reprint']=1
    seeds[10]['reuse_hold_reason']='restricted'
    seeds.append(seeds[0].copy())
    path=tmp_path/'scan.json'
    covered=set()
    probes=G.rotating_anchors(seeds, roots, path, True, covered, budget=8)
    assert [next(probes)['bvid'] for _ in range(2)]==[seeds[0]['bvid'],seeds[1]['bvid']]
    assert 'series_anchor_proven' not in json.loads(path.read_text())
    covered.add(seeds[11]['bvid'])
    assert next(probes)['bvid']==seeds[12]['bvid']
    assert [r['bvid'] for r in probes]==[r['bvid'] for r in seeds[2:7]]
    remaining=list(G.rotating_anchors(seeds, roots, path, True, covered, budget=48))
    assert len(remaining)==len({r['bvid'] for r in remaining})==10


def test_excluded_videos_never_reenter_via_historical_catalog(tmp_path, monkeypatch):
    import seed_growth as G
    ids = ['BV1000000001','BV1000000002']
    data = dict(seeds=[], quarantined_non_target=[dict(bvid=ids[0])],
                quarantined_possible_reposts=[dict(bvid=ids[1])])
    (tmp_path/'bilibili_seeds.json').write_text(json.dumps(data))
    monkeypatch.setattr(G,'census',lambda _:dict(total=0))
    monkeypatch.setattr(G,'existing_roots',lambda _:set())
    monkeypatch.setattr(G,'catalog_leads',lambda _:[dict(bvid=i,catalog_title='林园演讲',catalog_duration=301) for i in ids])
    report=G.run(tmp_path, search=False, verify=lambda _:pytest.fail('excluded video was fetched'))
    assert report['exact_checks']==report['added_count']==report['after']['total']==0


def test_broad_archive_shares_slots_and_resumes_independently(tmp_path):
    import seed_growth as G
    path = tmp_path/'scan.json'
    follow = G.BROAD_ARCHIVE_QUERIES[12]
    state = dict(archive_followups=[follow, G.ARCHIVE_QUERIES[42]])
    first = list(G.archive_batch(path, state, 6, broaden=True))
    assert first[::3] == list(G.ARCHIVE_QUERIES[:2])
    assert first[1::3] == list(G.BROAD_ARCHIVE_QUERIES[:2])
    assert first[2::3] == [follow, G.ARCHIVE_QUERIES[42]]
    second = list(G.archive_batch(path, json.loads(path.read_text()), 2, broaden=True))
    assert second == [G.ARCHIVE_QUERIES[2], G.BROAD_ARCHIVE_QUERIES[2]]


def test_repeated_exact_publisher_rejection_backs_off_without_admission(tmp_path, monkeypatch):
    import seed_growth as G
    monkeypatch.setattr(G, 'census', lambda _: dict(total=0))
    monkeypatch.setattr(G, 'existing_roots', lambda _: set())
    monkeypatch.setattr(G, 'catalog_leads', lambda _: [])
    monkeypatch.setattr(G.time, 'sleep', lambda _: None)
    clock = [1000]
    monkeypatch.setattr(G.time, 'time', lambda: clock[0])
    (tmp_path/'bilibili_seeds.json').write_text('{"seeds":[]}')
    queue = tmp_path/'.automation/seed_growth_leads.json'
    key = 'BV1NpBFYkEKx'
    G.save_pending_leads(queue, {key: dict(bvid=key, discovery='indexed_public_video',
                                            catalog_title='林园谈股市')})
    calls = []

    def reject(row):
        calls.append(row['bvid'])
        return dict(row, status='not_verified', api_code=0, error='ValueError',
                    rejection_reason='ineligible_publisher')

    for days in [1, 7]:
        result = G.run(tmp_path, target=10000, search=False, verify=reject)
        assert result['added_count'] == 0
        until = G.pending_leads(queue)[key]['verification_retry_after']
        assert until == clock[0] + days * 86400
        clock[0] = until - 1
        G.run(tmp_path, target=10000, search=False, verify=reject)
        clock[0] += 1
    assert calls == [key, key]


def test_single_video_same_runtime_and_specific_title_go_to_review():
    data = dict(seeds=[])
    existing = set()
    one, two, three = [evidence(b) for b in ('BV1NpBFYkEKx','BV1LQVc6eEFu','BV1Nfji64E9e')]
    for r in (one, two, three):
        r['pages'] = r['pages'][:1]
    two['title'] = one['title'].replace('：', ' ')
    three['pages'][0]['duration'] += 10
    assert len(admit_verified(data, [one, two, three], existing, 3)) == 2
    assert len(existing) == 3
    held, = data['quarantined_possible_reposts']
    assert held['bvid'] == two['bvid'] and held['direct_dispatch'] is False
    assert held['source_role'] == 'catalog_only'
    assert not admit_verified(data, [two], existing, 3)
    assert len(data['quarantined_possible_reposts']) == 1


def test_review_only_batch_persisted_and_removed_from_pending(tmp_path, monkeypatch):
    import seed_growth as growth
    original = evidence()
    original['pages'] = original['pages'][:1]
    repeat = dict(original, bvid='BV1LQVc6eEFu')
    f = tmp_path / 'bilibili_seeds.json'
    f.write_text(json.dumps(dict(seeds=[original])))
    monkeypatch.setattr(growth, 'census', lambda base: dict(total=1))
    monkeypatch.setattr(growth, 'existing_roots', lambda base: {original['bvid']})
    monkeypatch.setattr(growth, 'catalog_leads', lambda path: [])
    monkeypatch.setattr(growth.time, 'sleep', lambda _: None)
    queue = tmp_path / '.automation' / 'seed_growth_leads.json'
    growth.save_pending_leads(queue, {repeat['bvid']:dict(
        bvid=repeat['bvid'], catalog_title=repeat['title'], catalog_duration=1800,
        catalog_author='其他作者', discovery='normal_public_search')})
    report = growth.run(tmp_path, target=10000, search=False, verify=lambda _: repeat)
    assert report['added_count'] == 0 and report['new_possible_reposts'] == 1
    assert json.loads(f.read_text())['quarantined_possible_reposts'][0]['bvid'] == repeat['bvid']
    assert not growth.pending_leads(queue)
