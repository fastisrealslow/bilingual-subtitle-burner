"""Only an exact verified public long video can qualify for the honorific check."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import weibo_long_admission as gate


@pytest.fixture
def case(tmp_path, monkeypatch):
    path = tmp_path / 'weibo_seeds.json'
    monkeypatch.setattr(gate, 'SEEDS', path)
    mid = '1234567890123456'
    page = 'https://m.weibo.cn/detail/' + mid
    media = 'https://f.video.weibocdn.com/a/b.mp4?media_id=1234567890123457'
    raw = '股神林园：谈年轻时的投资经历 #财经[超话]#'
    title = raw.replace('[超话]', '')
    extra = dict(mid=mid, has_video=True, raw_text=raw, duration=1200, video_url=media,
                 video_object_id='1034:1234567890123457')
    item = dict(source='weibo_search', id='weibo_search:' + mid, title=title, url=page,
                author='专访频道', video_url=media, extra=extra)
    seed = dict(mid=mid, url=page, author=item['author'], title=title,
                source_parent_id='weibo:' + extra['video_object_id'], duration_sec=1200,
                video_identity_sha256=sha256(b'/a/b.mp4').hexdigest(),
                checked_at='2026-12-28T12:00:00+00:00', media_verified=False,
                editorial_approved=False, rights_status='not_determined',
                metadata_provenance='weibo_public_exact_post_video_identity')
    data = dict(urls=[page], verified_sources=[seed], research_only_mids=[],
                research_only_videos=[], quarantined_non_target=[])
    path.write_text(json.dumps(data))
    return item, extra, seed, data


@pytest.mark.parametrize('source', ['weibo_search', 'weibo_video'])
def test_exact_match_is_read_only(case, source):
    item, extra, _, _ = case
    item['source'] = source
    original = deepcopy(item)
    assert gate.eligible(item, extra)
    assert item == original


@pytest.mark.parametrize('which,changes', [
    (0, dict(source='unknown')), (0, dict(author='园园滚雪球')), (0, dict(id='different')),
    (0, dict(url='https://m.weibo.cn/detail/0000000000000000')),
    (0, dict(title='股神林园2018年谈投资')), (0, dict(video_url='')),
    (1, dict(direct_dispatch=False)), (1, dict(source_role='catalog_only')),
    (1, dict(duration=1199)), (1, dict(duration=5401)), (1, dict(duration=1300)),
    (1, dict(duration=True)), (1, dict(has_video=False)), (1, dict(no_reprint=1)),
    (1, dict(video_object_id='1034:1234567890123458')), (1, dict(raw_text='转载')),
    (2, dict(author='其他频道')), (2, dict(source_parent_id='weibo:1034:1234567890123458')),
    (2, dict(video_identity_sha256='f'*64)), (2, dict(reuse_hold_reason='held')),
    (2, dict(metadata_provenance='search')), (2, dict(checked_at='bad')),
    (2, dict(media_verified=True)), (2, dict(editorial_approved=True)),
    (3, dict(urls=[])), (3, dict(research_only_mids=['1234567890123456'])),
    (3, dict(research_only_videos=[dict(source_parent_id='weibo:1034:1234567890123457')])),
    (3, dict(quarantined_non_target=[dict(video_identity_sha256=sha256(b'/a/b.mp4').hexdigest())])),
])
def test_mismatch_or_hold_closes_admission(case, which, changes):
    case[which].update(changes)
    gate.SEEDS.write_text(json.dumps(case[3]))
    assert not gate.eligible(*case[:2])


@pytest.mark.parametrize('text', ['别人的股神故事', '股神林园：请勿转载', '股神林园：内容 //@他人'])
def test_title_can_match_seed_but_still_be_ineligible(case, text):
    item, extra, seed, data = case
    item['title'] = extra['raw_text'] = seed['title'] = text
    gate.SEEDS.write_text(json.dumps(data))
    assert not gate.eligible(item, extra)


def test_rejects_video_alias_and_reloads_holds(case):
    item, extra, seed, data = case
    assert gate.eligible(item, extra)
    data['verified_sources'].append(dict(seed, mid='1234567890123458'))
    gate.SEEDS.write_text(json.dumps(data))
    assert not gate.eligible(item, extra)


@pytest.mark.parametrize('change', ['/a/c.mp4', '/a/b.mp4?media_id=1234567890123458'])
def test_wrong_file_or_video_object(case, change):
    item, extra, _, _ = case
    item['video_url'] = extra['video_url'] = 'https://f.video.weibocdn.com' + change
    assert not gate.eligible(item, extra)


def test_absent_or_partial_registry_stays_closed(case):
    gate.SEEDS.unlink()
    assert not gate.eligible(*case[:2])
    for bad in ('{', '{}', 'null'):
        gate.SEEDS.write_text(bad)
        assert not gate.eligible(*case[:2])


def test_dispatcher_keeps_clip_and_speaker_gates(case):
    from fc import index as fc
    item, extra, seed, data = case
    assert not fc.clip_title_rejected(item, extra)
    for title in ('股神林园：一分钟精选', '股神林园：精华章节', '股神林园：朋友谈林园'):
        item['title'] = extra['raw_text'] = seed['title'] = title
        gate.SEEDS.write_text(json.dumps(data))
        gate._catalogue.cache_clear()
        assert fc.clip_title_rejected(item, extra)
