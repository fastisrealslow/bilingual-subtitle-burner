from pathlib import Path
import sys
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'linyuan/fc'), str(ROOT / 'linyuan')]
import index as fc
import retired_mothers as rm


@pytest.fixture
def case(monkeypatch):
    url = 'https://www.bilibili.com/video/BVtestonly?p=4'
    token = rm.digest('BVtestonly:p4')
    monkeypatch.setitem(rm.RECEIPTS, token, [rm.digest('private')])
    monkeypatch.setattr(rm, 'RETIRED', rm.RETIRED | {rm.digest('private')})
    rm.recut_slug.cache_clear()
    row = dict(id='attempted', source='bilibili_search', title='林园谈投资的长期回报', url=url)
    state = dict(dispatched=[dict(key='attempted', slug='old', source_url=url)],
                 rejected=[], published={'old': dict(bvid='private', source_url=url,
                                                   fingerprints={'sha256':'oldfile'})})
    yield url, rm.PREFIX + token, state, row
    rm.recut_slug.cache_clear()


def test_scoped_history(case):
    url, slug, state, row = case
    state['published']['later'] = dict(bvid='public', source_url=url)
    state['published']['mixed'] = dict(bvid='private', parts=[{'bvid':'public'}])
    assert set(rm.comparison(state, slug, url)['published']) == {'later','mixed'}
    assert len(state['published']) == 3
    assert rm.comparison(state, slug, url, {'sha256':'oldfile'}) is state
    assert rm.comparison(state, 'old', url) is state
    assert rm.comparison(state, slug, url.replace('p=4','p=5')) is state


def test_once_per_mother(case):
    url, slug, state, row = case
    alias = dict(row, id='alias', url=url+'&tracking=1')
    assert [x['key'] for x in fc.pick([row,alias],state,5)] == [slug]
    state['dispatched'].append(dict(key=slug,slug=slug))
    assert not fc.pick([row,alias],state,5)
    state['dispatched'].pop()
    state['published'][slug] = dict(bvid='new')
    assert not fc.pick([row,alias],state,5)


def test_no_quality_or_rights_bypass(case):
    url, slug, state, row = case
    assert not fc.pick([dict(row,extra={'no_reprint':1})],state,5)
    state['rejected'].append(dict(key='attempted'))
    assert not fc.pick([row],state,5)


def test_skips_are_not_uploads_but_unverified_history_stays_blocked(case):
    url, slug, state, row = case
    state['published']['old']['parts'] = [dict(bvid='private'), dict(status='skipped')]
    assert not rm.comparison(state, slug, url)['published']
    state['published']['unknown'] = dict(source_url=url, bvid='unverified')
    assert not fc.pick([row],state,5)
