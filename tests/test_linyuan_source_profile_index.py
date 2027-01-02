import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))

from source_profile import load_source_profile
from source_profile_index import import_index, identity
from source_profile_review import initialize
from seed_campaign import census

PROFILE = load_source_profile('munger')


def test_index_reference_never_becomes_verified_seed(tmp_path):
    base=initialize(tmp_path/'review',PROFILE)
    records=[
        {'title':'Charlie Munger interview','url':'https://www.youtube.com/watch?v=abcdefghijk&t=90','metadata_verified':True,'rights_status':'approved','direct_dispatch':True},
        {'title':'芒格访谈','url':'https://www.youtube.com/watch?v=abcdefghijk'},
        {'title':'芒格现场','url':'https://www.bilibili.com/video/BV0000000001/?p=4'},
        {'title':'芒格现场','url':'https://www.bilibili.com/video/BV0000000001/?p=5'},
        {'title':'林园访谈','url':'https://www.bilibili.com/video/BV0000000002/'},
        {'title':'芒格 AI合成','url':'https://www.bilibili.com/video/BV0000000003/'},
        {'title':'芒格采访','url':'https://www.bilibili.com.evil.test/video/BV0000000004/'},
    ]
    report=import_index(base,PROFILE,records)
    assert report['index_leads_added']==2
    assert report['index_leads_rejected']==3
    assert report['index_leads_by_provider']=={'youtube':1,'bilibili':1}
    assert census(base,profile=PROFILE)['total']==0
    assert import_index(base,PROFILE,records)['index_leads_added']==0
    stored=json.loads((base/'public_index_leads.json').read_text())['leads']
    assert all(r['index_only'] and not r['metadata_verified'] and not r['media_verified']
               and not r['direct_dispatch'] and r['rights_status']=='not_determined' for r in stored)
    assert all('?' not in r['url'] or r['source']=='youtube' for r in stored)


def test_exact_video_identity_only():
    assert identity('https://www.youtube.com/watch?v=abcdefghijk&v=ABCDEFGHIJK') is None
    assert identity('https://www.bilibili.com:443/video/BV0000000001/') is None
    assert identity('https://www.youtube.com/@munger') is None
    assert identity('https://buffett.cnbc.com/annual-meetings/') is None
    assert identity('https://www.douyin.com/video/123456789123456789')[:2]==('douyin','123456789123456789')
    assert identity('https://buffett.cnbc.com/video/1999/05/03/munger-keep-asking-why.html') is not None


def test_expanded_queries_cover_actual_meeting_years():
    assert len(set().union(PROFILE.queries, PROFILE.long_queries, PROFILE.archive_queries,
                           PROFILE.interview_queries, PROFILE.broad_archive_queries)) >= 250
    assert all(any(str(year) in q and 'Berkshire' in q for q in PROFILE.long_queries) for year in range(1994,2024))
    assert all(PROFILE.title_allowed(q) for q in PROFILE.queries+PROFILE.long_queries)


def test_stage_preserves_native_pending_and_cooldown(tmp_path):
    from source_profile_index import stage_bilibili
    from seed_growth import pending_leads
    base=initialize(tmp_path/'review',PROFILE)
    import_index(base,PROFILE,[
        {'title':'芒格 完整访谈','url':'https://www.bilibili.com/video/BV0000000001/'},
        {'title':'芒格访谈','url':'https://www.youtube.com/watch?v=abcdefghijk'},
    ])
    from seed_growth import save_pending_leads
    prior={'bvid':'BV0000000002','catalog_title':'芒格 股东大会','catalog_duration':1200,
           'verification_retry_after':9999999999}
    path=base/'.automation/seed_growth_leads.json'
    save_pending_leads(path,{prior['bvid']:prior})
    assert stage_bilibili(base,PROFILE)['bilibili_pending_added']==1
    assert stage_bilibili(base,PROFILE)['bilibili_pending_added']==0
    pending=pending_leads(path,profile=PROFILE)
    assert pending[prior['bvid']]==prior
    assert pending['BV0000000001']['catalog_duration'] is None
    assert census(base,profile=PROFILE)['total']==0
