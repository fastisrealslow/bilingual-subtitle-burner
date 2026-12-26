from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import new_episode as m

BV = 'BV1234567890'
OLD = 'BV0123456789'
VIDEO = dict(bvid=BV, aid=8, pages=[dict(cid=80)], state=0, title='林园谈估值')
BINDING = dict(status='verified', season_id=123, bvids=[OLD])


class Client:
    csrf = None

    def __init__(self):
        self.rows = [dict(season=dict(id=123), sections=dict(sections=[dict(id=17)]))]
        self.current = deepcopy(VIDEO)
        self.entries = [dict(aid=7, bvid=OLD)]
        self.calls = []
        self.reserved = False
        self.delay = False
        self.timeout = False
        self.logged = True

    def identity(self):
        return dict(owner_mid=m.OWNER_MID, logged_in=self.logged, season_enabled=True)

    def seasons(self):
        return self.rows

    def video(self, bvid):
        assert bvid == BV
        return self.current

    def episodes(self, section):
        assert section == 17
        return self.entries

    def reserve(self, action, bvid, digest):
        assert action == 'join' and bvid == BV and len(digest) == 64
        if self.reserved:
            return False
        self.reserved = True
        return True

    def call(self, path, *, params=None, payload=None, public=False):
        self.calls.append(path)
        if public:
            assert path == '/x/web-interface/view' and params == dict(aid=7)
            return dict(aid=7, bvid=OLD, owner=dict(mid=m.OWNER_MID))
        if path.endswith('/episode/verify'):
            assert params == {'aid': 8, 'from': 0}
            return
        assert path == m.BASE + 'episodes/add' and self.reserved
        assert payload == dict(sectionId=17, csrf=None, episodes=[
            dict(aid=8, cid=80, title=VIDEO['title'], charging_pay=0)])
        if self.timeout:
            raise m.CollectionError('timeout')
        self.entries.append(dict(aid=8, cid=80))
        if not self.delay:
            self.current.update(ugc_season=dict(id=123))

    def run(self, apply=True, reserve=None):
        return m.ensure(self, VIDEO, BINDING, apply=apply, reserve=reserve or self.reserve)['status']


def test_single_add_no_sort_or_registry_change():
    c = Client()
    assert c.run(False) == 'preview'
    assert not c.calls and not c.reserved
    assert c.run() == c.run() == 'verified'
    assert c.calls == [m.BASE + 'episode/verify', m.BASE + 'episodes/add']
    assert BINDING['bvids'] == [OLD]


def test_creator_only_then_public():
    c = Client()
    c.delay = True
    assert c.run() == c.run() == 'pending'
    c.current.update(_existing_season=123)
    assert c.run() == 'verified'
    assert len(c.calls) == 2


def test_public_only_never_readd():
    c = Client()
    c.current.update(ugc_season=dict(id=123))
    assert c.run() == 'pending'
    assert not c.calls and not c.reserved


@pytest.mark.parametrize('change', [
    lambda c: setattr(c, 'logged', False),
    lambda c: c.rows.clear(),
    lambda c: c.rows.extend(c.rows[:]),
    lambda c: c.rows[0]['sections']['sections'].append(dict(id=18)),
    lambda c: c.entries.append(dict(aid=9, bvid='unmanaged')),
    lambda c: c.entries.append(dict(aid=7, bvid=OLD)),
    lambda c: c.entries.append(dict(aid=8, bvid=BV, cid=999)),
    lambda c: c.current.update(_existing_season=999),
    lambda c: c.current.update(ugc_season=dict(id=999)),
    lambda c: c.current.update(title='changed'),
])
def test_unsafe(change):
    c = Client()
    change(c)
    assert c.run() == 'blocked'
    assert not c.calls and not c.reserved


def test_aid_only_lookup_is_cached():
    c = Client()
    c.entries = [dict(aid=7)]
    assert c.run() == 'verified'
    assert c.calls.count('/x/web-interface/view') == 1


def test_foreign_member_during_reservation():
    c = Client()

    def reserve(*args):
        c.entries.append(dict(aid=9, bvid='unmanaged'))
        return c.reserve(*args)

    assert c.run(reserve=reserve) == 'blocked'
    assert c.calls == [m.BASE + 'episode/verify']


def test_lost_response_never_readds():
    c = Client()
    c.timeout = True
    assert c.run() == c.run() == 'pending'
    assert c.calls.count(m.BASE + 'episodes/add') == 1
