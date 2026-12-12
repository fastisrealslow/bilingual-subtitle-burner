"""Bounded public watch-page discovery. No media downloads or publishing."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import time
from urllib.parse import quote
from urllib.request import Request, urlopen

from batch_delivery import write_json
from seed_campaign import NO_MEDIA, census
from seed_manager import archive_seeds
from source_catalogue_duration import eligible_duration

TOPICS = ('投资 演讲', '股神 完整访谈', '直播 最新', '可转债', '私募 问答',
          '茅台 股东大会', '港股 估值', '片仔癀', '2007 采访', '雪球嘉年华',
          '红周刊 直播', '第一财经 访谈', '深发展', '投资者说', '医药 老龄化',
          '投资经历', '深圳 交流', '熊市 满仓', '第一桶金', '白酒 分红',
          '炒股秘籍', '腾讯财经', '凤凰财经', '牛市初期', '大学 演讲',
          '资产配置', '估值 现金流', '股东 提问', '调研 选股', '垄断 消费')
QUERIES = tuple('林园 ' + t for t in TOPICS) + tuple(
    f'林园 {y} {kind}' for kind in ('专访', '演讲') for y in range(2006, 2027))
VIDEO = re.compile(r'[A-Za-z0-9_-]{11}')


def public_page(url):
    request = Request(url, headers={'Accept-Language': 'zh-CN,zh;q=0.9'})
    with urlopen(request, timeout=9) as response:
        return response.read(5500000).decode('utf-8', 'replace')


def embedded(page, marker):
    _, found, tail = page.partition(marker)
    if not found:
        raise ValueError('missing public metadata')
    return json.JSONDecoder().raw_decode(tail.lstrip())[0]


def relevant(title):
    from fc import index as fc
    from seed_pool_growth import held_programme_hint, WEIBO_AUDIO
    return ('林园' in title and fc.title_has_target_speaker(title) and not any(p.search(title) for p in
            (NO_MEDIA, fc.NOISE, fc.AI_NOISE, WEIBO_AUDIO))
            and not held_programme_hint(title)
            and not re.search('音频资料|纯音频|纯录音|为什么林园说|偷拍|内部流出|内部演讲|偷录|游轮演讲|邮轮演讲|把好资产装进兜里|我心目中的|投资故事|解讀|第一人称|主持人吐槽|虎林园|林园区|高雄|林园间|深度研究|会议纪要|纯文字', title))


def discover(page):
    def visit(item):
        if isinstance(item, list):
            for child in item:
                yield from visit(child)
        elif isinstance(item, dict):
            entry = item.get('videoRenderer')
            if isinstance(entry, dict):
                title = ''.join(t.get('text','') for t in entry.get('title',{}).get('runs',[]))
                vid = entry.get('videoId', '')
                if VIDEO.fullmatch(vid) and relevant(title):
                    yield vid
            card = item.get('lockupViewModel')
            if isinstance(card, dict) and card.get('contentType') == 'LOCKUP_CONTENT_TYPE_VIDEO':
                vid = card.get('contentId')
                meta = (card.get('metadata') or {}).get('lockupMetadataViewModel') or {}
                title = (meta.get('title') or {}).get('content')
                if isinstance(vid, str) and VIDEO.fullmatch(vid) and isinstance(title, str) and relevant(title):
                    yield vid
            for child in item.values():
                yield from visit(child)
    data = embedded(page, 'var ytInitialData = ')
    if not isinstance(data.get('contents'), dict):
        raise ValueError('search unavailable')
    return list(dict.fromkeys(visit(data['contents'])))


def watch(vid, html):
    data = embedded(html, 'ytInitialPlayerResponse = ')
    details = data.get('videoDetails') or {}
    author = details.get('author')
    title = details.get('title', '')
    if (not VIDEO.fullmatch(vid) or details.get('videoId') != vid
            or data.get('playabilityStatus', {}).get('status') != 'OK'
            or not details.get('channelId') or not author or author in ('园园滚雪球','园来滚雪球')
            or details.get('isPrivate') or details.get('isLive') or not relevant(title)):
        return None
    length = str(details.get('lengthSeconds', ''))
    if not length.isdigit() or not eligible_duration(int(length)):
        return None
    return dict(id=vid, media_id=vid, source='youtube_video', title=title, author=author,
                url='https://www.youtube.com/watch?v=' + vid, duration_sec=int(length),
                published_at=data.get('microformat',{}).get('playerMicroformatRenderer',{}).get('publishDate',''),
                metadata_verified=True, evidence='youtube_public_watch_videoDetails_v1',
                checked_at=datetime.now(timezone.utc).isoformat(), source_role='catalog_only',
                direct_dispatch=False)


def grow(base, target, fetch=public_page, seconds=45):
    from seed_pool_growth import weibo_programme, similar_programme
    path = Path(base) / 'public_video_seeds.json'
    result = dict(added_count=0, exact_checks=0, production_dispatch=False)
    if not path.exists() or seconds < 12:
        return result
    state = json.loads(path.read_text())
    if state.get('cooldown_until',0) > time.time():
        return dict(result, paused_until=state['cooldown_until'])
    remaining = target - census(base)['total']
    if remaining <= 0:
        return result
    deadline = time.monotonic() + seconds
    known = {r['media_id'] for r in state['seeds']}
    old = catalogue_history(base)
    seen = {weibo_programme(r) for r in old + state['seeds']} - {None}
    pending = state.setdefault('pending', [])
    deferred = state.setdefault('deferred', {})
    deferred = state['deferred'] = {k:v for k,v in deferred.items() if v > time.time()}
    try:
        for attempt in range(3):
            if len(pending) >= 12 or time.monotonic() + 11 >= deadline:
                break
            if attempt:
                if pending or time.monotonic() + 13 >= deadline:
                    break
                time.sleep(1.5)
            index = state.get('cursor',0) % len(QUERIES)
            result['query'] = QUERIES[index]
            result.setdefault('queries', []).append(QUERIES[index])
            found = discover(fetch('https://www.youtube.com/results?search_query=' + quote(QUERIES[index])))
            pending.extend(vid for vid in found if vid not in known and vid not in deferred and vid not in pending)
            state['cursor'] = (index+1) % len(QUERIES)
        for _ in range(min(8,len(pending),remaining)):
            if time.monotonic() + 11 >= deadline:
                break
            vid = pending[0]
            if not VIDEO.fullmatch(vid) or vid in known or vid in deferred:
                pending.pop(0)
                continue
            time.sleep(1.5)
            result['exact_checks'] += 1
            row = watch(vid, fetch('https://www.youtube.com/watch?v=' + vid))
            pending.pop(0)
            if (not row or similar_programme(row,seen) or possible_repost(row, old + state['seeds'])
                    or not list(archive_seeds(dict(seeds=[row])))):
                deferred[vid] = int(time.time())+7*86400
                continue
            state['seeds'].append(row)
            known.add(vid)
            if weibo_programme(row):
                seen.add(weibo_programme(row))
            result['added_count'] += 1
            write_json(path, state)
    except Exception as exc:
        state['cooldown_until'] = int(time.time()) + 3600
        result['error'] = type(exc).__name__
    result['pending_count'] = len(pending)
    write_json(path, state)
    return result


def catalogue_history(base):
    """Match earlier uploads without treating a Bilibili chapter as a seed."""
    base = Path(base)
    rows = json.loads((base/'weibo_seeds.json').read_text()).get('verified_sources', [])
    path = base / 'bilibili_seeds.json'
    if path.exists():
        for item in json.loads(path.read_text())['seeds']:
            for part in item.get('pages', []):
                rows.append(dict(title=item.get('title'), duration_sec=part.get('duration')))
    return rows


def possible_repost(row, history):
    from difflib import SequenceMatcher
    def normal(title):
        title = re.sub(r'https?://\S+|#[^#\s]+#|[\W_]+', '', title or '')
        return re.sub('林园|股神|完整版|高清修复版|最新|投资大师', '', title)
    title = normal(row['title'])
    duration = row['duration_sec']
    close_titles = set()
    for other in history:
        seconds = other.get('duration_sec') or 0
        if abs(duration-seconds) > (5 if duration >= 600 else 2):
            continue
        text = normal(other.get('title'))
        if duration >= 1200 and abs(duration-seconds) <= 1 and text:
            close_titles.add(text)
            # A short, generic title gives no evidence for a distinct event.
            if len(close_titles) >= 3 and len(title) <= 12 and not re.search(r'20[0-9]{2}', title):
                return True
            if len(title) >= 4 and SequenceMatcher(None,title,text,autojunk=False).find_longest_match().size >= 4:
                return True
        if min(len(title),len(text)) < 5:
            continue
        match = SequenceMatcher(None,title,text,autojunk=False)
        if match.find_longest_match().size >= 6 or match.ratio() >= .55:
            return True
        # Longer clips with nearly identical lengths and two shared topic words.
        if duration >= 600 and len(set(title) & set(text)) >= 7:
            return True
    return False
