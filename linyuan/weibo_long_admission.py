"""Recognize an honorific on an independently verified long Weibo post.

Called only when the sole clip-title marker is 股神. This is candidate
discovery. The public page is fetched again by the producer. Neither a
signed CDN URL nor this metadata constitutes media or publication approval.
"""
from collections import Counter
from datetime import datetime
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit


SEEDS = Path(__file__).with_name('weibo_seeds.json')
DISALLOWED = {'园园滚雪球', '园来滚雪球', '账号已注销', '已注销'}


@lru_cache(maxsize=1)
def _catalogue(path, mtime_ns, size):
    """Read one generation per process, including all research-only holds."""
    data = json.loads(path.read_text(encoding='utf-8'))
    names = ('verified_sources', 'urls', 'research_only_mids',
             'research_only_videos', 'quarantined_non_target')
    if not all(isinstance(data[key], list) for key in names):
        raise ValueError('Incomplete seed catalogue')
    rows = data['verified_sources']
    held = data['research_only_videos'] + data['quarantined_non_target']
    blocked = set(map(str, data['research_only_mids']))
    held += [row for row in rows if str(row.get('mid')) in blocked]
    keys = ('mid', 'source_parent_id', 'video_identity_sha256')
    denied = {key: {row.get(key) for row in held} for key in keys}
    counts = {key: Counter(row.get(key) for row in rows) for key in keys}
    urls = set(data['urls'])
    return {row['mid']: row for row in rows
            if row.get('url') in urls and all(row.get(k) and row[k] not in denied[k]
                                               and counts[k][row[k]] == 1 for k in keys)}


def eligible(item, extra):
    """Match the exact post, publisher, video object, path and duration."""
    try:
        if item.get('source') not in ('weibo_search', 'weibo_video') or extra.get('has_video') is not True:
            return False
        mid = extra['mid']
        video = extra['video_object_id']
        duration = extra['duration']
        if (not re.fullmatch(r'\d{10,25}', mid) or not re.fullmatch(r'1034:\d{10,25}', video)
                or item['id'] != 'weibo_search:' + mid
                or item['url'] != 'https://m.weibo.cn/detail/' + mid
                or type(duration) not in (int, float) or not 1200 <= duration <= 5400):
            return False
        title = item['title']
        raw = extra['raw_text']
        # Mirror only monitor_v2.weibo_discovery_title's platform tag removal.
        if (not re.search(r'股神林园(?:说)?[：:]', title) or title.count('股神') != 1
                or re.sub(r'(#[^#]{1,80})\[超话\](?=#)', r'\1', raw)[:300] != title
                or re.search(r'//@|(?:请勿|严禁|禁止|不要|不可|不得|谢绝|切勿|勿擅自)(?:擅自|随意|对外|二次)?(?:转发|转载|搬运|外传|传播|翻录|录屏|剪辑)|仅供内部', raw)
                or not item['author'].strip() or item['author'].strip() in DISALLOWED):
            return False
        url = urlsplit(item['video_url'])
        if (item['video_url'] != extra['video_url'] or url.scheme != 'https'
                or url.netloc != 'f.video.weibocdn.com' or not url.path.endswith('.mp4')
                or parse_qs(url.query).get('media_id') != [video.split(':')[1]]):
            return False
        stat = SEEDS.stat()
        row = _catalogue(SEEDS, stat.st_mtime_ns, stat.st_size)[mid]
        if any(r.get('no_reprint', 0) != 0 or r.get('direct_dispatch', True) is not True
               or r.get('source_role') in ('reference', 'catalog_only')
               or r.get('reuse_hold_reason') or r.get('diagnostic_only') for r in (item, extra, row)):
            return False
        return (row['metadata_provenance'] == 'weibo_public_exact_post_video_identity'
                and datetime.fromisoformat(row['checked_at'].replace('Z', '+00:00')).tzinfo is not None
                and row['media_verified'] is False and row['editorial_approved'] is False
                and row['rights_status'] == 'not_determined'
                and row['title'] == title and row['author'] == item['author']
                and row['url'] == item['url'] and row['duration_sec'] == duration
                and row['source_parent_id'] == 'weibo:' + video
                and row['video_identity_sha256'] == sha256(url.path.encode()).hexdigest())
    except (AttributeError, KeyError, TypeError, ValueError, OSError):
        return False


def marker_title(title):
    """Only for CLIP_TITLE_PAT. The seed, speaker and copy checks use the original."""
    return title.replace('#一分钟精选视频扶持计划#', ' ')


def quality_rank(candidate):
    """Defer exact archived low-resolution hints within the long-source queue.

    Leave other sources, missing info and HD hints in their original order.
    The signed URL is never downloaded here. Only production measures media.
    """
    if candidate.get('source') not in ('weibo_search', 'weibo_video'):
        return 0
    try:
        url = urlsplit(candidate['video_url'])
        templates = parse_qs(url.query).get('template', [])
        if len(templates) != 1:
            return 0
        match = re.fullmatch(r'([1-9]\d{1,3})x([1-9]\d{1,3})\.\d+\.\d+', templates[0])
        if not match or min(map(int, match.groups())) >= 720:
            return 0
        # pick() projects only 60 title characters. Recheck the full raw
        # metadata against the same exact catalogue before using the hint.
        extra = candidate['extra']
        stat = SEEDS.stat()
        row = _catalogue(SEEDS, stat.st_mtime_ns, stat.st_size)[extra['mid']]
        if candidate['title'] != row['title'][:60]:
            return 0
        item = dict(candidate, id=candidate['key'], url=candidate['page_url'], title=row['title'])
        return int(eligible(item, extra))
    except (AttributeError, KeyError, TypeError, ValueError, OSError):
        return 0
