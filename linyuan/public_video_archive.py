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
    f'林园 {y} {kind}' for kind in ('专访', '演讲') for y in range(2006, 2027)) + (
        '林园 茅台 终身', '林园 演讲 重仓', '林园 坚持 价值投资', '林园 股东 互动')
PLAYLISTS = ('PL1MtZBTJ2WVn4MA3flxYaHKwpLVqAqbc7',
             'PL1MtZBTJ2WVkruBL5aG3bxrZvYLyegAvA',
             'PL1MtZBTJ2WVk31toBC2fbBtDZ2yoya1Dt',
             'PL1MtZBTJ2WVlJtgyP70H_xV2NnT1e9-Ls',
             'PLA7M1_E_V2GMw3dbxrFlVzY2Y4jUNxcRa',
             'PL1MtZBTJ2WVl7WRqphkDQtZNIvWAjkS9r')
# Public Shorts tabs of publishers already represented in the catalogue.
SHORTS_CHANNELS = ('UCeXrUpb0cc0xbV7L67zTvPQ', 'UCNjsyr_a-sPEBXykmMshDcA')
# Search each publisher's public archive as well as its newest shorts.
SEARCH_CHANNELS = SHORTS_CHANNELS
CHANNEL_TOPICS = ('', '2025', '投资', '医药', '牛市', '估值', '老龄化', '满仓', '片仔癀', '茅台',
                  '2007', '市场', '持有', '选股', '2017', '公司', '股东', '赚钱')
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


def relevant(title, *, profile=None):
    from fc import index as fc
    from seed_pool_growth import held_programme_hint, WEIBO_AUDIO
    if profile:
        return (profile.speaker_title_hint(title) and not WEIBO_AUDIO.search(title)
                and not held_programme_hint(title) and not re.search(r'偷拍视频|偷录|内部流出|内部演讲|会议纪要|纯文字|AI配音',title))
    # A comparison with Lin Yuan is not evidence that he appears.
    attribution = re.sub(r'[和跟与]林园(?:老师|先生|总)?(?:说的|讲的|的观点|的看法|的思路)(?:是)?(?:一样|一致|相同|相似)', '', title)
    return ('林园' in attribution and fc.title_has_target_speaker(title) and not any(p.search(title) for p in
            (NO_MEDIA, fc.NOISE, fc.AI_NOISE, WEIBO_AUDIO))
            and not held_programme_hint(title)
            and not re.search('音频资料|纯音频|纯录音|为什么林园说|偷拍|内部流出|内部演讲|偷录|游轮演讲|邮轮演讲|把好资产[装放]进兜里|完整发家史|我心目中的|投资故事|解讀|第一人称|主持人吐槽|虎林园|林园区|高雄|林园间|深度研究|会议纪要|纯文字', title))


def discover(page, *, profile=None):
    def visit(item):
        if isinstance(item, list):
            for child in item:
                yield from visit(child)
        elif isinstance(item, dict):
            entry = item.get('videoRenderer') or item.get('playlistVideoRenderer')
            if isinstance(entry, dict):
                title = ''.join(t.get('text','') for t in entry.get('title',{}).get('runs',[]))
                vid = entry.get('videoId', '')
                if VIDEO.fullmatch(vid) and relevant(title, **(dict(profile=profile) if profile else {})):
                    yield vid
            short = item.get('shortsLockupViewModel')
            if isinstance(short, dict):
                def field(node, *keys):
                    for key in keys:
                        if not isinstance(node, dict):
                            return None
                        node = node.get(key)
                    return node
                vid = field(short, 'onTap', 'innertubeCommand', 'reelWatchEndpoint', 'videoId')
                title = field(short, 'overlayMetadata', 'primaryText', 'content')
                if isinstance(vid, str) and VIDEO.fullmatch(vid) and isinstance(title, str) and relevant(title, **(dict(profile=profile) if profile else {})):
                    yield vid
            card = item.get('lockupViewModel')
            if isinstance(card, dict) and card.get('contentType') == 'LOCKUP_CONTENT_TYPE_VIDEO':
                vid = card.get('contentId')
                meta = (card.get('metadata') or {}).get('lockupMetadataViewModel') or {}
                title = (meta.get('title') or {}).get('content')
                if isinstance(vid, str) and VIDEO.fullmatch(vid) and isinstance(title, str) and relevant(title, **(dict(profile=profile) if profile else {})):
                    yield vid
            for child in item.values():
                yield from visit(child)
    data = embedded(page, 'var ytInitialData = ')
    if not isinstance(data.get('contents'), dict):
        raise ValueError('search unavailable')
    return list(dict.fromkeys(visit(data['contents'])))


def watch(vid, html, *, profile=None):
    data = embedded(html, 'ytInitialPlayerResponse = ')
    details = data.get('videoDetails') or {}
    author = details.get('author')
    title = details.get('title', '')
    if (not VIDEO.fullmatch(vid) or details.get('videoId') != vid
            or data.get('playabilityStatus', {}).get('status') != 'OK'
            or not details.get('channelId') or (not profile.author_allowed(author) if profile else not author or author in ('园园滚雪球','园来滚雪球'))
            or details.get('isPrivate') or details.get('isLive') or not relevant(title, **(dict(profile=profile) if profile else {}))):
        return None
    length = str(details.get('lengthSeconds', ''))
    if not length.isdigit() or not eligible_duration(int(length)):
        return None
    return dict(id=vid, media_id=vid, source='youtube_video', title=title, author=author,
                url='https://www.youtube.com/watch?v=' + vid, duration_sec=int(length),
                published_at=data.get('microformat',{}).get('playerMicroformatRenderer',{}).get('publishDate',''),
                metadata_verified=True, evidence='youtube_public_watch_videoDetails_v1',
                checked_at=datetime.now(timezone.utc).isoformat(), source_role='catalog_only',
                direct_dispatch=False,
                **(dict(profile=profile.id,rights_status="not_determined",media_verified=False,editorial_approved=False) if profile else {}))


def pending_long_titles(base, *, profile=None):
    """Bilibili leads may postpone a matching watch once, never count as evidence."""
    from seed_growth import pending_leads, discovery_exclusion
    options = dict(profile=profile) if profile else {}
    rows = pending_leads(Path(base)/'.automation/seed_growth_leads.json',**options)
    titles = set()
    for lead in rows.values():
        duration = lead.get('catalog_duration')
        if (type(duration) not in (float, int) or not 1200 <= duration <= 5400
                or lead.get('verification_retry_after', 0) > time.time() or discovery_exclusion(lead,**options)):
            continue
        title = re.sub(r'[\W_]+', '', lead.get('catalog_title') or '').casefold()
        if len(title) >= 16:
            titles.add((title, duration))
    return titles


def grow(base, target, fetch=public_page, seconds=45, *, profile=None):
    from seed_pool_growth import weibo_programme, similar_programme
    options = dict(profile=profile) if profile else {}
    queries = profile.queries if profile else QUERIES
    if profile:
        from source_profile import require_review_workspace
        base=require_review_workspace(base,profile)
        if fetch is public_page:
            raise ValueError('explicit permitted review fetcher required')
    path = Path(base) / 'public_video_seeds.json'
    result = dict(added_count=0, exact_checks=0, production_dispatch=False)
    if not path.exists() or seconds < 12:
        return result
    state = json.loads(path.read_text())
    if state.get('cooldown_until',0) > time.time():
        return dict(result, paused_until=state['cooldown_until'])
    remaining = target - census(base,**options)['total']
    if remaining <= 0:
        return result
    deadline = time.monotonic() + seconds
    known = {r['media_id'] for r in state['seeds']}
    old = catalogue_history(base)
    seen = {weibo_programme(r) for r in old + state['seeds']} - {None}
    pending = state.setdefault('pending', [])
    titles = pending_long_titles(base,**options)
    # Give an exact-title, exact-runtime Bilibili candidate one day to
    # resolve. Then independently recheck the watch even if the lead stalled.
    waiting = state.setdefault('awaiting_bilibili', {})
    for vid, until in list(waiting.items()):
        if vid in known:
            waiting.pop(vid)
        elif until <= time.time() and vid not in pending:
            pending.append(vid)
    deferred = state.setdefault('deferred', {})
    deferred = state['deferred'] = {k:v for k,v in deferred.items() if v > time.time()}
    # Advance past an unavailable result page on the next scheduled
    # run. Never retry within the provider's cooldown.
    stage = 'search'
    try:
        for attempt in range(3):
            if len(pending) >= 12 or time.monotonic() + 11 >= deadline:
                break
            if attempt:
                if pending or time.monotonic() + 13 >= deadline:
                    break
                time.sleep(1.5)
            # Borrow only the last empty search slot. All leads require a watch check.
            if profile is None and attempt == 2 and state.get('seeds'):
                size = len(PLAYLISTS) + len(SHORTS_CHANNELS) + len(SEARCH_CHANNELS)
                index = state.get('playlist_cursor', 0) % size
                state['playlist_cursor'] = (index + 1) % size
                if index < len(PLAYLISTS):
                    stage = 'playlist'
                    result['playlist'] = PLAYLISTS[index]
                    url = 'https://www.youtube.com/playlist?list=' + PLAYLISTS[index]
                elif index < len(PLAYLISTS) + len(SHORTS_CHANNELS):
                    stage = 'shorts'
                    result['channel'] = SHORTS_CHANNELS[index - len(PLAYLISTS)]
                    url = 'https://www.youtube.com/channel/' + result['channel'] + '/shorts'
                else:
                    stage = 'channel_search'
                    channel = SEARCH_CHANNELS[index - len(PLAYLISTS) - len(SHORTS_CHANNELS)]
                    result['channel_search'] = channel
                    # Rotate within each publisher so that the same first page
                    # doesn't exhaust all future discovery attempts.
                    cursors = state.setdefault('channel_topic_cursors', {})
                    slot = cursors.get(channel, 0) % len(CHANNEL_TOPICS)
                    cursors[channel] = (slot + 1) % len(CHANNEL_TOPICS)
                    query = ('林园 ' + CHANNEL_TOPICS[slot]).strip()
                    result['channel_query'] = query
                    url = 'https://www.youtube.com/channel/' + channel + '/search?query=' + quote(query)
                found = discover(fetch(url))
            else:
                index = state.get('cursor',0) % len(queries)
                result['query'] = queries[index]
                result.setdefault('queries', []).append(queries[index])
                state['cursor'] = (index+1) % len(queries)
                found = discover(fetch('https://www.youtube.com/results?search_query=' + quote(queries[index])),**options)
            pending.extend(vid for vid in found if vid not in known and vid not in deferred and vid not in pending and vid not in waiting)
        for _ in range(min(8,len(pending),remaining)):
            if time.monotonic() + 11 >= deadline:
                break
            vid = pending[0]
            if not VIDEO.fullmatch(vid) or vid in known or vid in deferred:
                pending.pop(0)
                continue
            time.sleep(1.5)
            result['exact_checks'] += 1
            stage = 'watch'
            try:
                row = watch(vid, fetch('https://www.youtube.com/watch?v=' + vid),**options)
            except Exception:
                pending.append(pending.pop(0))
                raise
            pending.pop(0)
            already_waited = waiting.pop(vid, None) is not None
            if row and not already_waited and (re.sub(r'[\W_]+', '', row['title']).casefold(),
                                                row['duration_sec']) in titles:
                waiting[vid] = int(time.time()) + 86400
                result['pending_title_matches'] = result.get('pending_title_matches', 0) + 1
                continue
            if (not row or similar_programme(row,seen) or possible_repost(row, old + state['seeds'],**options)
                    or not list(archive_seeds(dict(seeds=[row]),**options))):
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
        result['error_stage'] = stage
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
            for part in item.get('pages') or [{}]:
                rows.append(dict(title=item.get('title'), duration_sec=part.get('duration'),
                                 single_video_author=item.get('observed_author')
                                 if len(item.get('pages') or []) == 1 else None))
    return rows


def shared_caption_terms(title, *, profile=None):
    # Remove common speaker and market words before comparing retitled
    # uploads by the same publisher. Keep terms within word boundaries.
    text = re.sub(r'https?://\S+|#[^#\n]+#|#[^#\s]+', ' ', title or '')
    names = '|'.join(re.escape(a) for a in profile.aliases) if profile else '林园'
    text = re.sub(names+r'|投资|股神|中国|股市|股票|理念|企业|就是|什么|为什么|公司|我们|市场|怎么|一个|[^一-龥]', ' ', text,flags=re.I if profile else 0)
    return {a+b for a,b in zip(text,text[1:]) if ' ' not in a+b}


def possible_repost(row, history, *, profile=None):
    from difflib import SequenceMatcher
    options=dict(profile=profile) if profile else {}
    names='|'.join(re.escape(re.sub(r'[\W_]+','',name)) for name in sorted(profile.aliases,key=len,reverse=True)) if profile else '林园'
    def normal(title):
        # Remove topic delimiters before punctuation. Otherwise a preceding
        # exclamation mark consumes the '#' and turns tags into shared prose.
        title = re.sub(r'https?://\S+|[@＠][^\s@＠]+', '', title or '')
        title = re.sub(r'#([^#\n]+)#', lambda m: m[1] if (profile.title_allowed(m[1]) if profile else '林园' in m[1]) and len(m[1]) >= 9 else '', title)
        title = re.sub(r'[\W_]+', '', title)
        return re.sub(names+'|股神|完整版|高清修复版|最新|投资大师', '', title,flags=re.I if profile else 0).casefold()
    def headline(t):
        return re.sub(r'[\W_]+', '', re.sub(r'https?://\S+|#[^#]*#', '', t or ''))
    head = headline(row['title'])
    title = normal(row['title'])
    duration = row['duration_sec']
    publisher = row.get('author') if row.get('source') == 'youtube_video' else None
    terms = shared_caption_terms(row['title'],**options) if publisher else set()
    close_titles = set()
    for other in history:
        seconds = other.get('duration_sec') or 0
        # The watch archive stores author directly, whereas a single-page
        # Bilibili record exposes single_video_author. Never compare two
        # unrelated providers solely on display name and duration.
        same_uploader_hint = (other.get('source') == 'youtube_video'
                        and other.get('author') == publisher and seconds == duration)
        if (publisher and (other.get('single_video_author') == publisher or same_uploader_hint)
                and abs(duration-seconds) <= 1 and len(terms) >= 2
                and len(terms & shared_caption_terms(other.get('title'),**options)) >= 2):
            return True
        if not seconds and duration >= 600 and len(head) >= 16:
            # Public player captions can cut off in the middle of a word.
            # Only defer a substantial verbatim title, never a short topic.
            prior = headline(other.get('title'))
            if prior.startswith(head) and len(prior)-len(head) <= 12:
                return True
        # Some short syndications add a 6-10 second publisher bumper.
        # Require the entire substantive caption, not just a matching topic.
        if (max(duration, seconds) < 600 and 5 < abs(duration-seconds) <= 10
                and len(title) >= 24 and title == normal(other.get('title'))):
            return True
        if duration < 600 and 2 < abs(duration-seconds) <= 5:
            # Different end cards on syndication. Require a long shared
            # caption even after removing the guest's name and hyperlinks.
            other_title = normal(other.get('title'))
            if min(len(title), len(other_title)) >= 10:
                match = SequenceMatcher(None, title, other_title, autojunk=False)
                shared = match.find_longest_match().size
                # Short syndications can replace one verb while retaining
                # an entire closing phrase. Exclude numbered installments.
                if shared >= 12 or (shared >= 9 and match.ratio() >= .82
                        and not re.search(r'上集|下集|上篇|下篇|第[一二三四五六七八九十0-9]+[集期部]', title+other_title)):
                    return True
            continue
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


SINA_URL = re.compile(r'https://(?:k[.]sina[.]com[.]cn/article_[0-9]+_m[0-9a-z]+[.]html|'
                      r'video[.]sina[.]com[.]cn/p/finance/20[0-9-]+/detail-[a-z0-9]+[.]d[.]html)')


def sina_candidate(title, *, profile=None):
    if profile:
        return relevant(title,profile=profile) and not re.search(r'冒充|假冒|仿冒|弟子|语录|合集|内部|音频|录音|AI配音',title)
    return relevant(title) and not re.search(
        '冒充林园|假冒林园|假林园|林园.{0,16}直播.{0,8}真相|林园.{0,18}仿冒账号|'
        '华林园|玉林园|弟子|语录|合集|内部|音频|录音|谁更像|投資解讀|极速版|AI配音', title)


def sina_watch(url, author, fetch, *, expected_title=None, profile=None):
    from html import unescape
    if not SINA_URL.fullmatch(url) or (not profile.author_allowed(author) if profile else not author):
        return None
    page = fetch(url)
    # Finance results can point at another representation of the same
    # article. Verify its publisher and heading before using the player.
    if expected_title and (author not in page or expected_title[:10] not in unescape(page)):
        return None
    ids = set(re.findall(r"""["']?video_id["']?\s*:\s*["']?(\d{6,13})\b""", page))
    if len(ids) != 1 or not (any(a.casefold() in page.casefold() for a in profile.aliases) if profile else '林园' in page):
        return None
    key = ids.pop()
    api = ('https://api.ivideo.sina.com.cn/public/video/play?appver=1.1&appname=h5VideoLog'
           '&applt=mobile&tags=video&player=all&video_id=' + key + '&pageUrl=' + quote(url,safe=''))
    response = json.loads(fetch(api))
    d = response.get('data') or {}
    if response.get('code') != 1 or not isinstance(d,dict):
        raise ValueError('Sina player unavailable')
    title = unescape(d.get('title') or '')
    length = str(d.get('length',''))
    if (str(d.get('video_id')) != key or d.get('is_drm') or not d.get('videos')
            or not length.isdigit() or not 20000 <= int(length) <= 5400000 or not sina_candidate(title,**(dict(profile=profile) if profile else {}))):
        return None
    return dict(id=key, media_id=key, source='sina_video', title=title, author=author,
                url=url, duration_sec=int(length)/1000, metadata_verified=True,
                checked_at=datetime.now(timezone.utc).isoformat(), media_verified=False,
                rights_status='not_determined', source_role='catalog_only', direct_dispatch=False,
                evidence='sina_public_player_video_id_title_duration_v1',
                **(dict(profile=profile.id,editorial_approved=False) if profile else {}))


SINA_TOPICS = ('价值投资', '茅台', '股东大会', '大健康', '访谈', '演讲', '可转债', '牛市',
               '投资者', '牛市初期', '市场', '老龄化', '医药', '估值', '私募', '分红')


def grow_sina(base, target, fetch=public_page, seconds=40, *, profile=None):
    options=dict(profile=profile) if profile else {}
    topics=profile.queries if profile else SINA_TOPICS
    speaker=profile.display_name if profile else '林园'
    if profile:
        from source_profile import require_review_workspace
        base=require_review_workspace(base,profile)
        if fetch is public_page:
            raise ValueError('explicit permitted review fetcher required')
    path = Path(base)/'public_video_seeds.json'
    report = dict(added_count=0, exact_checks=0, production_dispatch=False)
    if seconds < 21:
        return report
    deadline = time.monotonic()+seconds
    state = json.loads(path.read_text())
    scan = state.setdefault('sina_scan', {})
    if scan.get('cooldown_until',0) > time.time():
        return dict(report, paused_until=scan['cooldown_until'])
    remaining = target-census(base,**options)['total']
    if remaining <= 0:
        return report
    configs = json.loads((Path(base)/'monitor_v2_config.json').read_text())
    sources = state['seeds']+[r for c in configs if c['type']=='publisher_catalog' for r in c.get('seeds',[])]
    ids = {r['media_id'] for r in sources if r.get('source') == 'sina_video'}
    history = catalogue_history(base)+sources
    pending = scan.setdefault('pending', [])
    seen = scan['seen'] = {k:v for k,v in scan.get('seen',{}).items() if v>time.time()}
    skip = {r['url'] for r in sources} | set(seen) | {r[0] for r in pending}
    try:
        if len(pending)<6:
            # Borrow a single search after a dry page. Keep separate cursors
            # so a targeted search never skips a page of the general archive.
            topic = None
            if not pending and scan.pop('topic_next', False):
                index = scan.get('topic_index', 0) % len(topics)
                topic = topics[index]
                scan['topic_index'] = (index+1) % len(topics)
            query = (topic if profile else speaker + ' ' + topic) if topic else speaker
            page = scan.get('topic_pages', {}).get(topic, 1) if topic else scan.get('page', 1)
            report.update(page=page, query=query)
            response=json.loads(fetch('https://search.sina.com.cn/api/videos?q='+quote(query)+
                                      '&page='+str(page)+'&size=20'))
            results=(response.get('data') or {}).get('list')
            if response.get('code')!=0 or not isinstance(results,list):
                raise ValueError('Sina search unavailable')
            for item in results:
                url=(item.get('url') or '').split('?')[0]
                title=re.sub('<[^>]*>','',item.get('title') or '')
                author=item.get('media_show')
                finance = re.fullmatch(r'https://cj[.]sina[.]com[.]cn/articles/view/([0-9]+)/(m[0-9a-z]+)', url)
                if finance:
                    url = f'https://k.sina.com.cn/article_{finance[1]}_{finance[2]}.html'
                if url not in skip and SINA_URL.fullmatch(url) and author and sina_candidate(title,**options):
                    pending.append([url,author,title[:10]] if finance else [url,author])
                    skip.add(url)
            if topic:
                scan.setdefault('topic_pages', {})[topic] = page+1 if len(results)>=20 and page<15 else 1
            else:
                scan['page']=page+1 if results and page<15 else 1
        # Rotate only after discovery so even a lone failed page can
        # yield to new leads. Do not count the failed URL as checked.
        failed = scan.pop('retry_last', None)
        if failed and pending and pending[0][0] == failed:
            pending.append(pending.pop(0))
        for _ in range(min(6,len(pending),remaining)):
            if time.monotonic()+20>=deadline:
                break
            time.sleep(1.3)
            url,author,*heading=pending[0]
            report['exact_checks']+=1
            try:
                row=sina_watch(url,author,fetch,expected_title=heading[0] if heading else None,**options)
            except Exception:
                scan['retry_last'] = url
                raise
            pending.pop(0)
            seen[url]=int(time.time())+7*86400
            if (not row or row['id'] in ids or possible_repost(row,history,**options)
                    or not list(archive_seeds(dict(seeds=[row]),**options))):
                continue
            state['seeds'].append(row)
            ids.add(row['id'])
            history.append(row)
            report['added_count']+=1
            write_json(path,state)
        if not pending and not report['added_count'] and report.get('query') == speaker:
            scan['topic_next'] = True
    except Exception as exc:
        scan['cooldown_until']=int(time.time())+3600
        report['error']=type(exc).__name__
    write_json(path,state)
    return report


def paper_props(page):
    return embedded(page, '<script id="__NEXT_DATA__" type="application/json">')['props']['pageProps']


def paper_video(article, page):
    props = paper_props(page)
    d = (props.get('detailData') or {}).get('contentDetail') or {}
    title = d.get('name') or ''
    author = d.get('author') or (d.get('authorInfo') or {}).get('sname')
    # First-party interviews can use a narrative headline without a colon.
    testimony = (title.startswith('林园回忆') and '澎湃新闻记者' in (author or '')
                 and re.search('林园(?:称|说|表示|回忆)', d.get('summary') or '')
                 and not NO_MEDIA.search(title))
    if (str(props.get('contId')) != article or str(d.get('contId')) != article
            or not re.fullmatch(r'[0-9]{6,12}', article) or not author or d.get('hideVideoFlag')
            or not (testimony or relevant(title) and '林园' in title[:12])):
        return None
    video = d.get('videos') or {}
    ids = {(str(x['videoId']),x.get('duration')) for x in video.get('playInfos') or []
           if x.get('videoId') and x.get('url')}
    if len(ids) != 1:
        return None
    vid, duration = ids.pop()
    if (not re.fullmatch(r'[0-9]{5,15}',vid) or type(duration) is not int
            or not eligible_duration(duration) or video.get('durationNum') != duration):
        return None
    return dict(id=article, media_id=vid, source='thepaper_video', title=title,
                author=author, duration_sec=duration, published_at=d.get('pubTime',''),
                url='https://www.thepaper.cn/newsDetail_forward_'+article,
                source_role='catalog_only',direct_dispatch=False,metadata_verified=True,
                media_verified=False,rights_status='not_determined',
                checked_at=datetime.now(timezone.utc).isoformat(),
                evidence='thepaper_contentDetail_video_playInfos_exact_id_duration_v1')


def grow_paper(base, target, fetch=public_page, seconds=35):
    path=Path(base)/'public_video_seeds.json'
    state=json.loads(path.read_text())
    scan=state.setdefault('paper_scan',{})
    report=dict(added_count=0, exact_checks=0, production_dispatch=False)
    if seconds<22 or scan.get('next_check_at',0)>time.time():
        return report
    remaining=target-census(base)['total']
    if remaining<=0:
        return report
    deadline=time.monotonic()+seconds
    config=json.loads((Path(base)/'monitor_v2_config.json').read_text())
    all_rows=state['seeds']+[r for c in config if c['type']=='publisher_catalog' for r in c.get('seeds',[])]
    articles={r['id'] for r in all_rows if r.get('source')=='thepaper_video'}
    videos={r['media_id'] for r in all_rows if r.get('source')=='thepaper_video'}
    history=catalogue_history(base)+all_rows
    recent=scan.setdefault('checked',[])
    try:
        tag=paper_props(fetch('https://www.thepaper.cn/tag/3036155'))['data']['data']
        if str(tag['tagInfo']['tagId'])!='3036155' or tag['tagInfo']['tag']!='林园':
            raise ValueError('wrong tag')
        for item in tag['list']:
            if report['added_count']>=remaining or report['exact_checks']>=5 or time.monotonic()+11>=deadline:
                break
            i=str(item.get('contId'))
            if i in articles or i in recent or not re.fullmatch(r'[0-9]{6,12}',i) or '林园' not in (item.get('name') or ''):
                continue
            time.sleep(1.5)
            report['exact_checks']+=1
            row=paper_video(i,fetch('https://www.thepaper.cn/newsDetail_forward_'+i))
            recent.append(i)
            if (not row or row['media_id'] in videos or possible_repost(row,history)
                    or not list(archive_seeds(dict(seeds=[row])))):
                continue
            videos.add(row['media_id'])
            history.append(row)
            state['seeds'].append(row)
            report['added_count']+=1
            write_json(path,state)
        scan['next_check_at']=int(time.time())+6*3600
    except Exception as exc:
        scan['next_check_at']=int(time.time())+3600
        report['error']=type(exc).__name__
    scan['checked']=recent[-100:]
    write_json(path,state)
    return report
