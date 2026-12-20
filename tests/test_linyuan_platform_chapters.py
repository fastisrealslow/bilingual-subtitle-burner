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
        return dict(bvid=bvid, state=0, owner=dict(mid=C.OWNER_MID), aid=1, cid=2,
                    pages=[dict(cid=2)], duration=111, desc='00:25  白酒\n01:09  龙头')

    def call(self, path, **kwargs):
        if path.endswith('/rule'):
            return dict(chapters=dict(limit=self.limit))
        if path.endswith('/allcards'):
            return self.catalog
        if path.endswith('/v2'):
            return dict(view_points=self.points)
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
