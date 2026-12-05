import copy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import reorganize_date_collections as migration


class Store:
    def __init__(self):
        self.saved = {'collections': {
            'old': dict(slug='daily-2026-10-23', season_id=10, bvids=['BVtest']),
            'new': dict(slug='theme-field-story', source_url='editorial-theme:field-story',
                        season_id=20, bvids=[]),
        }}

    def load(self):
        return copy.deepcopy(self.saved)

    def save(self, value):
        self.saved = copy.deepcopy(value)


class Client:
    csrf = 'test'

    def __init__(self, store):
        self.store = store
        self.old = {'id': 7, 'aid': 8, 'cid': 9, 'title': '原题'}
        self.new = None
        self.fail_add = False
        self.removes = 0

    def video(self, bvid):
        result = dict(aid=8, pages=[{'cid': 9}], title='稿件标题')
        if self.old:
            result['_existing_season'] = 10
        elif self.new:
            result['_existing_season'] = 20
        return result

    def seasons(self):
        return [
            {'season': {'id': sid, 'title': title}, 'sections': {'sections': [{'id': sid}]}}
            for sid, title in [(10, '日期'), (20, '林园｜现场故事')]
        ]

    def episodes(self, section):
        row = self.old if section == 10 else self.new
        return [row] if row else []

    def call(self, path, *, payload=None, params=None, form=False):
        if path == migration.REMOVE:
            assert self.store.saved['pending_date_move']['bvid'] == 'BVtest'
            assert form and payload == {'id': 7}
            self.old = None
            self.removes += 1
        if path == migration.ADD:
            assert payload['sectionId'] == 20
            if self.fail_add:
                raise migration.CollectionError('transport_or_decode_error')
            self.new = dict(payload['episodes'][0], id=21)


ITEM = {'bvid': 'BVtest', 'source': 10, 'theme': 'field-story'}


def test_move_updates_both_registrations_after_platform_verification():
    store = Store()
    client = Client(store)
    assert migration.migrate(client, store, store.load(), ITEM) == 'moved'
    assert client.new['title'] == '原题'
    assert store.saved['collections']['old']['bvids'] == []
    assert store.saved['collections']['new']['bvids'] == ['BVtest']
    assert migration.migrate(client, store, store.load(), ITEM) == 'already_verified'
    assert client.removes == 1


def test_retry_after_unknown_add_outcome_never_removes_twice():
    store = Store()
    client = Client(store)
    client.fail_add = True
    with pytest.raises(migration.CollectionError, match='transport_or_decode_error'):
        migration.migrate(client, store, store.load(), ITEM)
    assert 'pending_date_move' in store.saved
    client.fail_add = False
    assert migration.migrate(client, store, store.load(), ITEM) == 'moved'
    assert client.removes == 1


def test_blocks_other_sources_before_any_removal():
    store = Store()
    client = Client(store)
    with pytest.raises(migration.CollectionError, match='source_not_managed'):
        migration.migrate(client, store, store.load(), dict(ITEM, source=999))
    assert not client.removes


def test_standalone_preserves_a_public_video_and_clears_only_membership():
    store = Store()
    client = Client(store)
    item = dict(ITEM, theme=None, disposition='standalone')
    assert migration.leave_standalone(client, store, store.load(), item) == 'standalone'
    assert store.saved['collections']['old']['bvids'] == []
    assert store.saved['standalone_date_episodes'] == ['BVtest']
    assert client.video('BVtest')['aid'] == 8
    assert migration.leave_standalone(client, store, store.load(), item) == 'already_verified'
