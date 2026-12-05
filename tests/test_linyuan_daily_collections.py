import sys
from pathlib import Path
from datetime import datetime

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
from platform_collections import plans, published_day


def receipt(bvid, title, day='15', **metadata):
    return dict(bvid=bvid, title=title,
                ts=datetime.fromisoformat(f'2026-10-{day}T08:00:00+08:00').timestamp(),
                **metadata)


def state(*batches):
    return {'published': {
        f'batch-{i}': {'source_url': f'https://example.com/{i}', 'parts': parts}
        for i, parts in enumerate(batches)
    }}


def test_themes_span_publication_days_and_keep_stable_keys():
    liquor = receipt('BVliquor', '林园谈白酒')
    medicine = receipt('BVmedicine', '林园谈医药', day='16')
    market = receipt('BVmarket', '林园谈牛市')
    data = state([liquor, market], [medicine])
    rows = plans(data)
    assert [(p['title'], p['bvids']) for p in rows] == [
        ('林园｜白酒、消费与医药', ['BVliquor', 'BVmedicine'])]
    more = plans(state([liquor, market], [medicine, receipt('BVmore', '林园谈五粮液', day='17')]))
    assert more[0]['key'] == rows[0]['key']


def test_field_story_uses_receipt_profile_instead_of_title():
    stories = [
        receipt('BVone', '谈可转债', editorial_profile='field-story-v1'),
        receipt('BVtwo', '谈茅台', editorial_profile='field-story-v1'),
    ]
    rows = plans(state(stories))
    assert [(p['title'], p['bvids']) for p in rows] == [
        ('林园｜现场故事', ['BVone', 'BVtwo'])]


def test_legacy_same_source_batches_keep_identity():
    data = state([receipt('BVone', '茅台', day='14', part_index=0),
                  receipt('BVtwo', '白酒', day='14', part_index=1)])
    assert plans(data)[0]['slug'] == 'batch-0'
    assert published_day({'ts': True}) is None
    assert published_day({'ts': float('nan')}) is None


def test_unpublished_unclassified_and_existing_daily_episodes_are_not_reassigned():
    data = state([receipt('BVone', '白酒'),
                  receipt('BVtwo', '茅台', status='skipped'),
                  receipt('BVthree', '医药'),
                  receipt('BVfour', '看看今天说了什么')])
    registry = {'collections': {
        'day1': {'season_id': 9, 'source_url': 'daily-published:2026-10-15', 'bvids': ['BVthree']},
        'day2': {'source_url': 'daily-published:2026-10-16', 'bvids': ['BVone']},
    }}
    assert plans(data, registry) == []
    assert plans(data)[0]['bvids'] == ['BVone', 'BVthree']
