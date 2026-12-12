import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
from seed_campaign import census, verify_seed

BVID = 'BV1NpBFYkEKx'


def metadata(**updates):
    data = dict(bvid=BVID, title='林园完整访谈', owner=dict(name='真实上传者', mid=123),
                pubdate=1700000000, pages=[dict(page=1, cid=100, duration=600, part='完整访谈')])
    data.update(updates)
    return json.dumps(dict(code=0, data=data))


def test_live_metadata_must_match_id_author_and_real_page_duration():
    row = verify_seed(dict(bvid=BVID, title='搜索摘要不是实际标题'), lambda *a, **kw: metadata())
    assert row['status'] == 'verified_metadata'
    assert row['observed_author'] == '真实上传者'
    assert row['title'] == '林园完整访谈'
    assert row['pages'][0]['cid'] == 100
    assert not row['media_verified'] and not row['editorial_approved']
    assert row['rights_status'] == 'not_determined'


@pytest.mark.parametrize('updates', [dict(bvid='BV1wrong0000'), dict(title='动物园林园新闻'),
    dict(owner=dict(name='园园滚雪球')), dict(owner=dict(name='')),
    dict(title='河东太阳城皓林园精装两居室'), dict(title='股神林园重磅路演直播来袭！'),
    dict(title='林园最新路演十大观点总结！'),
    dict(title='阁林园小摄'), dict(title='张家界云中林园有多神奇'), dict(title='为什么偏偏在烈士林园'),
    dict(title='四天王天，七宝林园的疗癒视觉享受'), dict(title='女守林园不为金钱守护空山20年'),
    dict(title='林园贷款供他出国留学'), dict(title='百万爱情宝贝：马天宇追上林园'),
    dict(title='林园会议录音版'), dict(pages=[dict(page=1, cid=100, duration=19)]),
    dict(pages=[dict(page=1, cid=100, duration=5401)])])
def test_unverified_or_unusable_leads_do_not_become_seed_evidence(updates):
    assert verify_seed(dict(bvid=BVID), lambda *a, **kw: metadata(**updates))['status'] == 'not_verified'


def test_census_excludes_reference_directory_and_duplicate_collection_roots(tmp_path):
    for name, key, values in [('douyin', 'urls', ['a', 'a']), ('haokan', 'vids', ['b']),
        ('netease', 'vcodes', []), ('yicai', 'ids', ['123456']),
        ('weibo', 'urls', ['https://weibo.com/2/detail/5331066086756985',
                          'https://m.weibo.cn/detail/5331066086756985'])]:
        (tmp_path / (name + '_seeds.json')).write_text(json.dumps({key: values}))
    (tmp_path / 'up_videos.json').write_text(json.dumps({'reference': {}, 'reference2': {}}))
    (tmp_path / 'monitor_v2_config.json').write_text(json.dumps([dict(type='bilibili_collection',
        seeds=[dict(bvid=BVID)], seeds_file='bilibili_seeds.json')]))
    (tmp_path / 'bilibili_seeds.json').write_text(json.dumps(dict(seeds=[dict(bvid=BVID), dict(bvid='BV1diff00000')])))
    result = census(tmp_path)
    assert result['total'] == 6 and result['counts']['bilibili'] == 2
    assert result['reference_only'] == 2


def test_live_no_reprint_flag_remains_research_only_not_production_authorization():
    row=verify_seed(dict(bvid=BVID),lambda *a,**kw:metadata(rights={'no_reprint':1}))
    assert row['status']=='verified_metadata' and row['no_reprint']==1
    assert row['source_role']=='catalog_only' and row['direct_dispatch'] is False
    assert row['rights_status']=='not_determined'


@pytest.mark.parametrize('title', ['林园群讲风水', '红枫林园新视频', '林园长堵国道',
    '【大型纪录片·林园传奇】麦克阿瑟：如果我没有在大A心灰意冷',
    '林园·四角亭之完整版', '林园·林间步道之完整版', '林园·篮球场之完整版',
    '林园·南侧步道①之完整版', '林园好友谈林园', 'AI解读林园投资', '解说林园2007访谈'])
def test_other_people_fiction_or_narration_not_used_to_pad_seed_count(title):
    assert verify_seed(dict(bvid=BVID), lambda *a, **kw: metadata(title=title))['status'] == 'not_verified'


def test_reference_mid_cannot_enter_pool_after_account_rename():
    assert verify_seed(dict(bvid=BVID), lambda *a, **kw: metadata(
        owner=dict(name='新的昵称', mid=1700344493)))['status'] == 'not_verified'


def test_archive_title_without_speaker_evidence_remains_research_only():
    row = verify_seed(dict(bvid=BVID), lambda *a, **kw: metadata(title='林园经典-2018.05.05-奥马哈之行'))
    assert row['status'] == 'verified_metadata'
    assert row['direct_dispatch'] is False and not row['target_speaker_title_evidence']


def test_focus_on_guest_instead_of_protege_or_promoted_stock():
    from seed_campaign import NO_MEDIA
    assert NO_MEDIA.search('“股神”林园亲传大弟子，余军十大经典语录！')
    assert NO_MEDIA.search('定了！！机器人重组大牛！华/为参股！股神林园：全仓梭哈！！')
    assert not NO_MEDIA.search('股神林园专访：不应该全仓梭哈，谈谈风险管理')
