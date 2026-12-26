from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import platform_chapters as C


def test_contiguous_chapters_without_credits():
    assert C.plan('00:25  白酒\n01:09  龙头\n\n来源：访谈', 111) == [
        {'from': 0, 'to': 25, 'content': '开场'},
        {'from': 25, 'to': 69, 'content': '白酒'},
        {'from': 69, 'to': 111, 'content': '龙头'}]
    assert len(C.plan('00:00 外资也跟着市场走\n00:28 基金做配置靠什么', 54)) == 2


@pytest.mark.parametrize('desc', ['原简介', '00:25  白酒', '00:25 白酒\n00:25 估值',
    '00:25 白酒\n00:20 估值', '00:00 白酒\n00:60 估值', '00:00 估值\n00:52 白酒',
    '00:02 白酒\n00:05 估值', '00:00 白酒\n00:19 白酒', '00:00 白酒\n00:19 估值!'])
def test_reject_invalid(desc):
    assert C.plan(desc, 54) == []


class Fake:
    def __init__(self):
        self.posts = []
        self.points = []
        self.limit = 10
        self.catalog = None

    def video(self, bvid):
        return dict(bvid=bvid, title='林园', pubdate=200000, state=0, owner=dict(mid=C.OWNER_MID), aid=1, cid=2,
                    pages=[dict(cid=2)], duration=111, desc='00:25  白酒\n01:09  龙头')

    def call(self, path, **kwargs):
        if path.endswith('/rule'):
            return dict(chapters=dict(limit=self.limit))
        if path.endswith('/allcards'):
            return self.catalog
        if path.endswith('/v2'):
            return dict(aid=1, cid=2, view_points=self.points)
        assert path == '/x/web/card/submit' and kwargs['form']
        self.posts.append(kwargs['payload'])
        self.points = C.json.loads(kwargs['payload']['cards'])


def test_verify_once_and_preserve_existing():
    client = Fake()
    assert C.sync(client, 'a')['status'] == 'ready'
    assert C.sync(client, 'a', True, 3)['status'] == 'video_changed'
    client.limit = 0
    assert C.sync(client, 'a', True)['status'] == 'ineligible'
    client.limit = 10
    client.catalog = {'catalog': [{'type': 1}]}
    assert C.sync(client, 'a', True)['status'] == 'existing_editor'
    assert not client.posts
    client.catalog = None
    for _ in range(2):
        assert C.sync(client, 'a', True)['status'] == 'verified'
    assert len(client.posts) == 1 and client.posts[0]['type'] == 2


def test_only_recent_matched_releases_and_no_duplicate_during_review():
    c = Fake()
    c.identity = lambda: True
    p = dict(bvid='BV1stmozTEux', ts=200000, title='林园', duration_sec=110.25, status='published')
    state = {'published': {'s': {'parts': [p, p, dict(p, bvid='BV1jbmUzeEEN', ts=1),
                                        dict(p, bvid='BV1GwUVzFELU', status='draft')]}}}
    assert C.run(c, state, 201000)[0]['status'] == 'ready'
    p['title'] = 'changed'
    assert C.run(c, state, 201000, True)[0]['status'] == 'receipt_changed'
    p['title'] = '林园'
    assert not c.posts
    assert len(C.run(c, state, 201000, True)) == 1
    c.catalog = {'catalog': [{'type': 2, 'cards': c.points}]}
    c.points = []
    assert C.run(c, state, 201000, True)[0]['status'] == 'pending_player'
    assert len(c.posts) == 1


def test_preexisting_highlights_and_failed_submit_are_not_replaced():
    c = Fake()
    c.points = [dict(row, type=1) for row in C.plan(c.video('a')['desc'], 111)]
    assert C.sync(c, 'a', True)['status'] == 'existing_player'
    assert not c.posts
    c.points = []
    request = c.call
    def uncertain(path, **kwargs):
        if path.endswith('submit'):
            c.posts.append(path)
            raise C.CollectionError('transport_or_decode_error')
        return request(path, **kwargs)
    c.call = uncertain
    assert C.sync(c, 'a', True)['status'] == 'unconfirmed'
    assert len(c.posts) == 1


def test_publication_delay_uses_only_reads():
    c = Fake()
    row = C.sync(c, 'a', True)
    row['status'] = 'accepted'
    c.catalog = {'catalog': [{'type': 2, 'cards': c.points}]}
    c.points = []
    waits = []
    def advance(seconds):
        waits.append(seconds)
        if len(waits) == 2:
            c.points = row['cards']
    C.verify_accepted(c, [row], advance)
    assert row['status'] == 'verified' and 'recheck' not in row
    assert waits == [100, 80] and len(c.posts) == 1
    C.verify_accepted(c, [row], advance)
    assert waits == [100, 80]


def _part(bvid='BV1stmozTEux', ts=200000):
    marks = [{'from': 0, 'content': '开场'}, {'from': 25, 'content': '白酒'},
             {'from': 69, 'content': '龙头'}]
    return dict(bvid=bvid, ts=ts, title='林园', duration_sec=111, status='published',
                navigation=dict(version=1, marks=marks))


def _state(*parts):
    return {'published': {'s': {'parts': list(parts)}}}


def test_topic_prefix_direct_or_with_intro():
    block = '00:00  白酒\n00:25  龙头\n\n发言时间：2025年1月1日。'
    for prefix in ['#活动#\n', '#活动#\r\n', '#活动#\n\n', '#活动#\n原简介\n\n']:
        assert C.plan(prefix + block, 111) == C.plan(block, 111)
    assert C.plan('#活动#\n00:25  白酒\n01:09  龙头', 111)[0]['content'] == '开场'
    assert not C.plan('#活动#\n00:90 非法\n\n' + block, 111)


def test_real_short_video_rule_blocks_before_reserving():
    c = Fake()
    request = c.call
    rule = dict(limit=0, space=0, stay=0, msg='时长过短，无法使用视频章节', first_min_duration=0)
    c.call = lambda path, **kw: {'chapters': rule} if path.endswith('/rule') else request(path, **kw)
    row = C.sync(c, 'a', True, reserve=lambda *_: pytest.fail('ineligible'))
    assert row['status'] == 'ineligible' and row['reason'] == rule['msg']
    assert not c.posts
    rule.update(limit=10, stay=5, msg='', first_min_duration=1)
    assert C.sync(c, 'a')['status'] == 'ready'


@pytest.mark.parametrize('change', [
    {'marks': []}, {'version': True}, {'version': 2}, {'marks': None},
    {'marks': [{'from': False, 'content': '开场'}, *_part()['navigation']['marks'][1:]]},
    {'marks': [{'from': 0, 'content': '改过'}, *_part()['navigation']['marks'][1:]]},
    {'marks': [*_part()['navigation']['marks'][:2], {'from': 68, 'content': '龙头'}]},
])
def test_unmatched_or_missing_navigation_never_claimed(change):
    c = Fake()
    p = _part()
    p['navigation'].update(change)
    assert C.sync(c, p['bvid'], True, receipt=p, reserve=lambda *_: pytest.fail('mismatch'))[
        'status'] == 'navigation_mismatch'
    assert not c.posts


def test_navigation_only_filter_and_reserve_before_post():
    import hashlib
    c = Fake()
    c.identity = lambda: True
    legacy = _part('BV1jbmUzeEEN', 200001)
    legacy.pop('navigation')
    p = _part()
    state = _state(legacy, p)
    calls = []

    def claim(*args):
        assert not c.posts
        calls.append(args)
        return True

    assert len(C.recent(state, 201000)) == 2
    rows = C.run(c, state, 201000, True, reserve=claim, navigation_only=True)
    assert len(rows) == 1 and rows[0]['status'] == 'verified'
    digest = hashlib.sha256(c.posts[0]['cards'].encode('utf-8')).hexdigest()
    assert calls == [('chapters', p['bvid'], digest)]
    c.points = []
    row = C.run(c, state, 201000, True, reserve=lambda *_: False, navigation_only=True)[0]
    assert row['status'] == 'reserved' and len(c.posts) == 1
    C.verify_accepted(c, [row], lambda _: setattr(c, 'points', rows[0]['cards']))
    assert row['status'] == 'verified' and len(c.posts) == 1


def test_pending_checks_player_even_if_eligibility_changed():
    c = Fake()
    cards = C.plan(c.video('a')['desc'], 111)
    c.catalog = {'catalog': [{'type': 2, 'cards': cards}]}
    c.limit = 0
    row = C.sync(c, 'a', True, receipt=_part(), reserve=lambda *_: pytest.fail('pending'))
    assert row['status'] == 'pending_player'
    C.verify_accepted(c, [row], lambda _: setattr(c, 'points', cards))
    assert row['status'] == 'verified' and not c.posts


@pytest.mark.parametrize('error,continues', [
    ('api_-404', True), ('api_62002', True), ('video_not_single_page', True),
    ('api_-101', False), ('api_-412', False), ('http_429', False),
    ('login_or_owner_mismatch', False), ('transport_or_decode_error', False)])
def test_isolate_failed_video_but_stop_for_account_errors(error, continues):
    c = Fake()
    c.identity = lambda: True
    first = _part()
    second = _part('BV1jbmUzeEEN', 199999)
    lookup = c.video

    def get(bvid):
        if bvid == first['bvid']:
            raise C.CollectionError(error)
        return lookup(bvid)

    c.video = get
    rows = C.run(c, _state(first, second), 201000, True, reserve=lambda *_: True)
    assert rows[0]['status'] == 'read_failed'
    assert len(rows) == 1 + int(continues)
    assert len(c.posts) == int(continues)


def test_apply_cli_uses_ledger_and_only_v1(monkeypatch, capsys):
    import runpy
    import time
    from types import SimpleNamespace
    import platform_collections

    c = Fake()
    c.identity = lambda: True
    claims = []
    old = _part('BV1jbmUzeEEN')
    old.pop('navigation')
    new = _part()
    empty = _part('BV1GwUVzFELU')
    empty['navigation']['marks'] = []
    snapshot = C.json.dumps(_state(old, empty, new))

    def reserve(*args):
        claims.append(args)
        return True

    monkeypatch.setitem(sys.modules, 'navigation_receipts', SimpleNamespace(reserve=reserve))
    monkeypatch.setattr(platform_collections, 'Client', lambda _: c)
    monkeypatch.setenv('BILIBILI_COOKIES', 'fake')
    monkeypatch.setattr(time, 'time', lambda: 201000)
    monkeypatch.setattr(sys, 'argv', ['platform_chapters.py', '--apply'])
    monkeypatch.setattr(Path, 'read_text', lambda path: snapshot)
    runpy.run_path(C.__file__, run_name='__main__')
    results = C.json.loads(capsys.readouterr().out)
    assert [r['status'] for r in results] == ['navigation_mismatch', 'verified']
    assert len(c.posts) == len(claims) == 1 and claims[0][:2] == ('chapters', new['bvid'])
