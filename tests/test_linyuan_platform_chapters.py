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
