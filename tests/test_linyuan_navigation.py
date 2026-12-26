import base64
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import navigation_plan as n
import navigation_receipts as leases
import post_navigation as post
import platform_collections as collections
from platform_chapters import plan
from audience_copy import publication_description

A, B, C = ['BV' + c*10 for c in 'ABC']
TITLE = '林园：可转债怎么估值'
START = '00:00  可转债\n00:18  估值\n\n正常简介'
MARKS = [{'from': 0, 'content': '可转债'}, {'from': 18, 'content': '估值'}]


def setup():
    key = 'valuation-market'
    source = n.THEME_SOURCE + key
    digest = hashlib.sha256(source.encode()).hexdigest()[:20]
    binding = dict(source_url=source, bvids=[A, B], slug='theme-'+key,
                   status='verified', season_id=8)
    reg = dict(version=1, owner_mid=n.OWNER_MID, collections={digest: binding})
    pool = [dict(bvid=A, status='published', ts=500, title='林园：牛市'),
            dict(bvid=B, status='published', ts=400, title='林园：如何看可转债')]
    state = dict(published={'old': {'parts': pool}})
    videos = {p['bvid']:dict(p, state=0, owner=dict(mid=n.OWNER_MID),
                             ugc_season=dict(id=8), pages=[dict(cid=15)], cid=15) for p in pool}
    return state, reg, videos


def test_two_checked_same_season_links_in_both_upload_and_comment(monkeypatch):
    state, reg, vids = setup()
    desc, nav = n.prepare(START, TITLE, {}, MARKS, state, lambda: reg, vids.get)
    assert desc == publication_description(desc)
    assert [r['bvid'] for r in nav['targets']] == [B, A]
    assert collections.theme_for(dict(title='新标题', navigation=nav)) == 'valuation-market'
    assert desc.index(n.url(B)) < desc.index(n.url(A))
    assert len(plan('#官方话题#\n'+desc, 68)) == 2
    receipt = dict(bvid=C, status='published', ts=550, title=TITLE, duration_sec=68, navigation=nav)
    state['published']['new'] = dict(parts=[receipt])
    vids[C] = dict(vids[B], bvid=C, duration=68, pubdate=551, title=TITLE, desc=desc)
    client = SimpleNamespace(video=vids.get, identity=lambda: True)
    monkeypatch.setattr(post.new_episode, 'ensure', lambda *a, **kw: dict(status='verified'))
    calls = []
    def pin(c, video, message, **kwargs):
        calls.append(message)
        assert video['bvid'] == C and n.url(B) in message and n.url(A) not in message
        assert n.NAMES[nav['theme']] in message and '如何看可转债' in message
        return dict(status='pinned', link_recognized=True)
    monkeypatch.setattr(post.linked_pin, 'ensure', pin)
    saved = []
    def run():
        return post.run(client, state, reg, now=570, apply=True, persist=saved.append)
    rows = run()
    assert len(rows) == len(saved) == len(calls) == 1
    assert rows[0]['comment'] == 'pinned' and rows[0]['jump_verified']
    vids[C]['desc'] = '人工更改'
    assert run()[0]['comment'] == 'description_changed'
    vids[C]['desc'] = desc
    vids[A]['state'] = -50
    vids[B]['ugc_season'] = dict(id=99)
    assert run()[0]['comment'] == 'no_verified_destination'
    vids[C]['title'] = '另一个视频'
    assert run()[0]['collection'] == 'receipt_changed'
    assert len(saved) == len(calls) == 1


@pytest.mark.parametrize('change', [
    dict(ugc_season=None), dict(ugc_season=dict(id=7)), dict(state=-50),
    dict(owner=dict(mid=2)), dict(bvid=C), dict(title='林园：广告 https://other.example'),
    dict(title='林园：@其他人'), dict(title=TITLE), dict(pages=[]),
])
def test_unsafe_links_are_never_added(change):
    state, reg, videos = setup()
    for v in videos.values():
        v.update(change)
    desc, nav = n.prepare(START, TITLE, {}, MARKS, state, lambda: reg, videos.get)
    assert desc == START and nav['targets'] == []


def test_registry_failure_never_changes_delivery_and_keeps_marks():
    def unavailable():
        raise OSError
    desc, nav = n.prepare(START, TITLE, {}, MARKS, {}, unavailable)
    assert desc == START and nav['marks'] == MARKS and nav['lookup_failed']
    state, reg, videos = setup()
    reg['owner_mid'] = 0
    assert not n.prepare(START, TITLE, {}, MARKS, state, lambda: reg, videos.get)[1]['targets']


def test_old_receipts_no_writes_and_legacy_classification_unchanged():
    state, reg, _ = setup()
    assert post.run(None, state, reg, now=570, apply=True, persist=None) == []
    assert n.theme_for(dict(title='终端需求不足')) is None
    assert n.choose(dict(title='终端需求不足'), []) == 'business'
    assert n.choose(dict(title=TITLE, editorial_profile='field-story-v1'), []) == 'field-story'


def test_cli_echo_cannot_become_upload_receipt():
    desc = START + '\n' + n.url(A) + '\n' + n.url(B)
    assert n.uploaded_ids(desc, desc) == set()
    assert n.uploaded_ids(desc + '\n上传成功 ' + C, desc) == {C}


def test_create_only_remote_reservations(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for k, v in dict(GITHUB_ACTIONS='true', GITHUB_REPOSITORY=leases.REPO,
                     GITHUB_REF='refs/heads/main', GITHUB_RUN_ID='123',
                     GITHUB_EVENT_NAME='workflow_run').items():
        monkeypatch.setenv(k, v)
    seen = {}
    def request(store, args, **kwargs):
        path = str(store.path)
        res = SimpleNamespace(returncode=0, stdout=json.dumps({'path': path}))
        if 'PUT' in args:
            body = json.loads(kwargs['input'])
            assert 'sha' not in body and body['branch'] == 'main'
            if path in seen:
                return SimpleNamespace(returncode=1, stderr='(HTTP 422)')
            raw = base64.b64decode(body['content'])
            seen[path] = raw
            sha = hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()
            res.stdout = json.dumps({'content': {'sha': sha, 'path': path}})
        return res
    monkeypatch.setattr(leases.Store, 'request', request)
    for action in ['comment', 'pin', 'join', 'chapters']:
        assert leases.reserve(action, A, 'a'*64)
        assert not leases.reserve(action, A, 'b'*64)
    assert len(seen) == 4
    monkeypatch.setenv('GITHUB_EVENT_NAME', 'push')
    assert not leases.reserve('comment', B, 'a'*64)
    assert len(seen) == 4
