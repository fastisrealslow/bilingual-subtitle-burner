from hashlib import sha256
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import linked_pin as m

BV = 'BV1234567890'
URL = 'https://www.bilibili.com/video/BV0123456789/'
MESSAGE = '接着看 ' + URL
VIDEO = dict(bvid=BV, aid=42, cid=8, state=0, owner=dict(mid=m.OWNER_MID), ugc_season=dict(id=123))


def reply(mid=m.OWNER_MID, text=MESSAGE, rid=87):
    return dict(mid=mid, oid=42, rpid=rid, state=0,
                content=dict(message=text, jump_url={URL: dict(state=0)}))


class Session:
    def __init__(self):
        self.headers = {}

    def close(self):
        pass


class Client:
    def __init__(self):
        self.session = Session()
        self.session.headers['authenticated'] = True
        self.posts = []
        self.reservations = set()
        self.current = VIDEO.copy()
        self.page = dict(cursor=dict(is_end=True, all_count=None), replies=[], top={})

    def identity(self):
        return dict(logged_in=True, owner_mid=m.OWNER_MID)

    def video(self, bvid):
        assert bvid == BV
        return self.current

    def reserve(self, action, bvid, digest):
        assert bvid == BV and digest == sha256(MESSAGE.encode()).hexdigest()
        if action in self.reservations:
            return False
        self.reservations.add(action)
        return True

    def call(self, path, *, public, form=False, payload=None, params=None):
        assert public
        logged = self.session.headers.get('authenticated')
        if path == '/x/v2/reply/main':
            assert params['oid'] == 42 and params['type'] == 1 and payload is None
            if not logged:
                assert not self.session.trust_env
                if getattr(self, 'hidden', False):
                    return dict(cursor=dict(is_end=True, all_count=0))
            return self.page
        assert logged and form and payload['oid'] == 42 and payload['type'] == 1
        action = 'comment' if path.endswith('/add') else 'pin'
        assert action in self.reservations
        self.posts.append(action)
        if getattr(self, 'timeout', '') == action:
            raise m.CollectionError('timeout')
        if path == '/x/v2/reply/add':
            assert payload['message'] == MESSAGE
            self.page['replies'].append(reply())
            return dict(rpid=87)
        assert path == '/x/v2/reply/top'
        assert payload == dict(oid=42, type=1, rpid=87, action=1)
        if not getattr(self, 'delay', False):
            self.page['top']['upper'] = reply()

    def run(self, apply=True, reserve=None):
        return m.ensure(self, VIDEO, MESSAGE, apply=apply, reserve=reserve or self.reserve)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setitem(sys.modules, 'requests', SimpleNamespace(Session=Session))
    monkeypatch.setattr(m, 'ROOT', Path('/nonexistent'))
    return Client()


def test_empty_null_count_and_repeat(client):
    assert client.run(False) == dict(status='preview', action='comment')
    assert not client.posts and not client.reservations
    assert client.run() == dict(status='pinned', rpid='87', link_recognized=True)
    assert client.run()['status'] == 'pinned'
    assert client.posts == ['comment', 'pin']


def test_legacy_and_resume(client, monkeypatch):
    monkeypatch.setattr(Path, 'exists', lambda p: str(p).endswith('comment_receipts/' + BV + '.json'))
    assert client.run()['status'] == 'reserved'
    client.page['replies'] = [reply()]
    assert client.run(False)['action'] == 'pin'
    assert client.run()['status'] == 'pinned'
    assert client.posts == ['pin']


@pytest.mark.parametrize('page', [
    dict(top=dict(upper=reply(mid=12))), dict(top_replies=[reply(mid=15)]),
    dict(top=dict(admin=reply())), dict(replies=[reply(text='已有留言')]),
    dict(replies=[reply(), reply(rid=90)]), dict(cursor=dict(is_end=False, all_count=34)),
    dict(cursor=dict(is_end=True, all_count=1)), dict(replies=[dict(reply(), oid=51)]),
    dict(replies=[dict(reply(), state=1)]), dict(replies=[dict(reply(), content=dict(message=MESSAGE))]),
])
def test_blocked(client, page):
    client.page.update(page)
    assert client.run()['status'] in ('existing_or_incomplete', 'pending_verification')
    assert not client.posts and not client.reservations


def test_other_viewer_comment(client):
    client.page.update(replies=[reply(mid=22, rid=99)], cursor=dict(is_end=True, all_count=1))
    assert client.run()['status'] == 'pinned'


def test_changed_identity_and_video(client):
    client.current.update(cid=999)
    assert client.run()['status'] == 'changed'
    client.current = VIDEO
    client.identity = lambda: dict(logged_in=True, owner_mid=55)
    assert client.run()['status'] == 'changed'
    assert not client.posts


@pytest.mark.parametrize('action', ['comment', 'pin'])
def test_unknown_post_never_repeats(client, action):
    client.timeout = action
    assert client.run()['status'] == 'pending_verification'
    assert client.run()['status'] == 'reserved'
    assert client.posts.count(action) == 1


def test_public_confirmation_required(client):
    client.page['replies'] = [reply()]
    client.hidden = True
    assert client.run()['status'] == 'pending_verification'
    assert not client.posts
    client.hidden = False
    client.delay = True
    assert client.run()['status'] == 'pending_verification'
    assert client.run()['status'] == 'reserved'
    client.page['top']['upper'] = reply()
    assert client.run()['status'] == 'pinned'
    assert client.posts == ['pin']


def test_manual_pin_after_reserve(client):
    client.page['replies'] = [reply()]

    def reserve(*args):
        client.page['top']['upper'] = reply(mid=21, rid=123)
        return client.reserve(*args)

    assert client.run(reserve=reserve)['status'] == 'changed'
    assert not client.posts


def test_nested_viewer_discussion_counts_without_overriding_manual_pins(client):
    other = dict(reply(mid=22, text='观众留言'), rcount=1,
                 replies=[reply(mid=23, rid=91, text='答复')])
    client.page.update(replies=[other], cursor=dict(is_end=True, all_count=2))
    assert client.run(False) == dict(status='preview', action='comment')
    other['rcount'] = 2
    assert client.run()['status'] == 'existing_or_incomplete'
    assert not client.posts
