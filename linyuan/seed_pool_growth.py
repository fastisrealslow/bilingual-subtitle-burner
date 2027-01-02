"""Grow the verified source catalogue across independent providers, not clip stock."""
import argparse
from itertools import chain
from datetime import datetime, timezone
import os
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
from urllib.parse import urlsplit

import monitor_v2 as monitor
import seed_growth as bilibili
from seed_campaign import BASE, NO_MEDIA, census
from seed_scan import rotating_batch
from source_catalogue_duration import eligible_duration
from inventory_targets import SEED_TARGET

TARGET = SEED_TARGET
# Net growth from the verified 2026-11-23 catalogue checkpoint.
PRIORITY_BASELINE = 5096
PRIORITY_ADDITIONS = 2000
WEIBO_LIMIT = 16
WEIBO_RECHECK_SECONDS = 86400
WEIBO_AUDIO = re.compile(r'内部录音|演讲录音|现场录音|访谈录音|采访录音|录音整理')


def lead_signature(lead):
    # Retain existing retry clocks when cached identity hints are added. An
    # expiring URL or newly stored hint must not reopen unchanged bad leads.
    identity={k:lead[k] for k in ('mid','title','duration','author') if k in lead}
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def weibo_priority_batch(leads, path, limit, state):
    """Reserve three quarters for long mothers, retaining short/new coverage.

    Each queue keeps its own durable cursor. A shrinking short-video queue
    cannot jump past all newly discovered long interviews on the next pass.
    Empty queues donate their slots; total checks still cannot exceed 16.
    """
    limit=min(WEIBO_LIMIT,max(1,limit))
    long=[r for r in leads if r['duration']>=900]
    short=[r for r in leads if r['duration']<900]
    short_count=min(len(short),limit//4)
    long_count=min(len(long),limit-short_count)
    short_count=min(len(short),limit-long_count)
    for name,rows,count in [('weibo_long_parents',long,long_count),('weibo_short_parents',short,short_count)]:
        if count:
            yield from rotating_batch(name,rows,path,count,key=lambda r:r['mid'],state=state)


class SeedMetadataRejected(ValueError):
    def __init__(self, checks):
        self.checks = checks
        super().__init__('Metadata checks failed')


def held_programme_hint(text):
    """Keep unresolved roadshows and known no-reprint interviews closed."""
    if re.search(r'(?:请勿|严禁|禁止|不要|不可|不得|谢绝|切勿|勿擅自)(?:擅自|随意|对外|二次)?(?:转发|转载|搬运|外传|传播|翻录|录屏|剪辑)|仅供内部', text):
        return True
    if re.search(r'合格投资者的?专场私享会|内部演讲|内部访谈|内部交流录音|偷录|(?:邮轮|游轮).{0,10}(?:演讲|内部)|(?:市场|投资)周期.{0,6}人生哲学', text):
        return True
    if re.search(r'20\d{2}[-./年]', text) and not re.search(r'2026[-./年]', text):
        return False
    return bool(re.search(r'(?:2026[-./年])?10[-./月]15(?:日)?(?!\d)', text))


def video_path_hash(url):
    path = urlsplit(str(url or '')).path
    return hashlib.sha256(path.encode()).hexdigest() if path and path != '/' else None


# Search first-party metadata only. Don't store search responses or media URLs.
WEIBO_TOPICS = (
    '牛市初期 复利 股东回报 现金流 分红 片仔癀 云南白药 招商银行 '
    '医药股 嘴巴 泡沫 消费股 估值 港股 可转债 口腔 牙科 白酒 垄断 老龄化 '
    '熊市 满仓 风险 资产配置 实地调研 股东大会 现场问答 圆桌 '
    '投资策略 私募峰会 直播回放 对话 专访 演讲 高清修复 投资经历 '
    '深发展 茅台 股息率 市盈率 高血压 糖尿病 中药 成瘾 长期持有 '
    '选股 现金分红 财务报表 组合 低估 牛市后期 炒股故事 第一桶金 亏损 '
    '价值投资 市值 赚钱 竞争格局 定价权 好公司 巴菲特 仓位 '
    '圣叹财经 昕礽果复利增长价值亿亿金 得中药龙头者得天下 炒股秘籍 '
    '红周刊 第一财经 深圳证券 大学演讲 喝酒 八千元 速效救心丸 心脑血管 '
    '股东交流会 现场提问 直播完整版 股民问答 '
    '追高 选股标准 关税 复合增长 媒体采访 资产价格 股市底部 组合投资 采访完整版 '
    '民间股神 十年十倍 养老产业 健康产业 食品饮料 高分红 退市 老龄化社会 #股票市场# #股市分析# #投资心得# 牛市思维 底部区域 #股市行情# #今日股市# '
    '牛市起点 加仓中国 经济复苏 震荡行情 #今日看盘# 增长空间 赚钱效应 '
    '#A股行情# #股票投资# #中长视频流量扶持计划# 凤凰网财经 华夏时报 '
    '风险管理 交易心态 #投资理财# #股民# 估值便宜 科技投资 不确定性 市场恐惧 人口趋势 头部企业 '
    '港股市场 茅台酒 #投资经验# #投资大师# 白酒行业 机器人 风险控制 '
    '深度访谈 股市访谈 经典访谈 独家访谈 访谈节目 网络访谈 现场采访 #A股市场# '
    '亏钱 买点 不卖股票 不做波段 股价波动 #股票知识# #投资技巧# 投资实践 大佬访谈 #股知道涨停# '
    '股市暴跌 #全球股市巨震# 复合收益 眼科 股市大跌 暴涨暴跌 股市回调 #中国首届财经视频大赛# 赚钱方法 中医药 医药行业 寿命'
).split()


# Alternate two publisher/topic archives with two ordinary queries. Keep a
# separate cursor so a deep page is reached without waiting 20 rounds.
WEIBO_ARCHIVES = ('#昕礽果复利增长价值亿亿金#', '#圣叹财经#', '#林园炒股秘籍#',
                  '#得中药龙头者得天下#', '#私募排排网#', '#财经知识分享官#',
                  '#专业视频创作季#', '#十分钟视频助燃计划#')
WEIBO_EXTRA_ARCHIVES = ('#股票分析#', '#股市#', '#价值投资者#', '#投资#',
                        '#股票#', '#复利#', '#投资组合#', '#炒股#',
                        '#投资思维#', '#资本市场#', '#价值投资理念#', '#投资策略#', '#股神林园#')


# On a dry search, borrow one ordinary query for dated interviews. The
# two deep-page archive slots and the exact-post budget stay unchanged.
WEIBO_INTERVIEWS = (
    '红周刊投资峰会', '走进资本市场', '解码财商', '中国经营者', '投资者教育课堂',
    '财富非常道', '林园说投资', '北大国发院', '天玉朋友圈', '资本人物',
    '华南农大演讲', '私募大咖说', '雪球嘉年华', '红周刊圆桌', '财商课堂',
) + tuple(f'{year}年 {kind}' for kind in ('采访','演讲','访谈') for year in range(2006,2027))


def publisher_video_tags(evidence, *, profile=None):
    """Find exact publisher hashtags repeated on distinct verified videos."""
    known = {tag.casefold() for tag in ((*profile.queries, *profile.archive_queries, '#'+profile.display_name+'#') if profile else (*WEIBO_TOPICS, *WEIBO_ARCHIVES, '#林园#'))}
    parents = {}
    for row in evidence:
        name = (row.get('author') or '').strip()
        duration = row.get('duration_sec')
        parent = row.get('source_parent_id') or ''
        if (not re.fullmatch(r'[A-Za-z0-9一-龥]{3,16}', name)
                or row.get('metadata_provenance') != 'weibo_public_exact_post_video_identity'
                or not re.fullmatch(r'weibo:1034:[0-9]{10,25}', parent)
                or type(duration) not in (int, float) or not 180 <= duration <= 5400):
            continue
        tag = '#' + name + '#'
        if tag.casefold() not in known and tag in (row.get('title') or ''):
            parents.setdefault(tag, set()).add(parent)
    return tuple(sorted((tag for tag, ids in parents.items() if len(ids) >= 3),
                        key=lambda tag: (-len(parents[tag]), tag))[:8])


def event_video_tags(evidence):
    """Find recurring video events even when only one publisher covers them."""
    durations = {}
    for row in evidence:
        parent = row.get('source_parent_id') or ''
        seconds = row.get('duration_sec')
        title = row.get('title') or ''
        if (row.get('metadata_provenance') != 'weibo_public_exact_post_video_identity'
                or not re.fullmatch(r'weibo:1034:[0-9]{10,25}', parent)
                or type(seconds) not in (int, float) or not 180 <= seconds <= 5400
                or WEIBO_AUDIO.search(title)):
            continue
        for tag in re.findall(r'#[a-zA-Z0-9一-龥]{4,20}#', title):
            if re.search(r'视频大赛|视频精选大赏|专业分享|中长视频|论坛|峰会', tag):
                durations.setdefault(tag, {})[parent] = seconds
    return tuple(sorted((tag for tag, items in durations.items()
                         if len(items) >= 3 and max(items.values()) >= 900),
                        key=lambda tag: (-len(durations[tag]), tag))[:6])


def shared_video_topics(evidence, *, profile=None):
    """Only learn search terms from multiple authors with distinct video IDs."""
    authors, parents, labels = {}, {}, {}
    reserved = (set(profile.queries) | set(profile.archive_queries) | {'#'+profile.display_name+'#'}) if profile else set(WEIBO_TOPICS) | set(WEIBO_ARCHIVES) | {'#林园#'}
    reserved = {tag.casefold() for tag in reserved}
    for row in evidence:
        author = (row.get('author') or '').strip()
        parent = row.get('source_parent_id')
        if not author or not parent or row.get('metadata_provenance') != 'weibo_public_exact_post_video_identity':
            continue
        for tag in re.findall(r'#[a-zA-Z0-9一-龥]{2,16}#', row.get('title') or ''):
            tag = labels.setdefault(tag.casefold(), tag)
            if tag.casefold() in reserved or not (profile.title_allowed(tag) or re.search(r'投资|财经|股|债|基金|复利|价值|财商',tag) if profile else re.search(r'林园|投资|财经|股|债|基金|茅台|医药|巴菲特|白酒|老龄化|雪球|复利|段永平|财商', tag)):
                continue
            authors.setdefault(tag, set()).add(author)
            parents.setdefault(tag, set()).add(parent)
    return sorted((tag for tag in authors if len(authors[tag]) >= 2 and len(parents[tag]) >= 2),
                  key=lambda tag: (-len(authors[tag]), -len(parents[tag]), tag))[:32]


def search_weibo_topics(request, xsrf, path, state, report, evidence=(), *, profile=None):
    from urllib.parse import quote
    source = monitor.WeiboSearchSource({}, {})
    topics = profile.queries if profile else WEIBO_TOPICS
    core_archives = profile.archive_queries if profile else WEIBO_ARCHIVES
    interviews = profile.interview_queries if profile else WEIBO_INTERVIEWS
    extras = profile.broad_archive_queries if profile else WEIBO_EXTRA_ARCHIVES
    options = dict(profile=profile) if profile else {}
    pages = state.setdefault('topic_pages', {})
    rows = []
    recover = state.get('topic_no_new') is True
    # Spend one slot on the next page of a productive query. Keep the
    # first rotating slot so that other topics cannot starve.
    follow = state.pop('topic_followup', None)
    if not recover and follow in topics and pages.get(follow, 1) > 1:
        rotation = rotating_batch('topic_rotation', topics, path, 2, state=state)
        first = next(rotation)
        ordinary = (first, follow if first != follow else next(rotation))
        report['followup_query'] = follow
    elif not recover and not state.get('shared_tag_skip') and (tags := shared_video_topics(evidence, **options)):
        # Keep both archive slots and the ordinary rotation. Never displace
        # dated interviews after dry rounds or a productive follow-up.
        tag = next(rotating_batch('shared_tag_rotation', tags, path, 1, state=state))
        report['shared_tag'] = tag
        state['shared_tag_skip'] = 3
        ordinary = chain(rotating_batch('topic_rotation', topics, path, 1, state=state), (tag,))
    else:
        if not recover and state.get('shared_tag_skip'):
            state['shared_tag_skip'] -= 1
        ordinary = rotating_batch('topic_rotation', topics, path, 1 if recover else 2, state=state)
    if recover:
        # Alternate a dated interview with a tag observed on distinct long
        # videos from multiple publishers. Only borrow the dry search slot.
        use_tag = state.get('dry_long_tag_next') is True
        state['dry_long_tag_next'] = not use_tag
        tags = shared_video_topics([
            row for row in evidence
            if type(row.get('duration_sec')) in (int, float)
            and 900 <= row['duration_sec'] <= 5400
            and not WEIBO_AUDIO.search(row.get('title') or '')
        ], **options) if use_tag else []
        if tags:
            tag = next(rotating_batch('long_tag_rotation', tags, path, 1, state=state))
            report['long_video_tag'] = tag
            ordinary = chain(ordinary, (tag,))
        else:
            ordinary = chain(ordinary, rotating_batch('interview_rotation', interviews,
                                                      path, 1, state=state))
    # Share the existing two archive slots. A publisher tag already
    # selected by another lane must not advance two pages in one pass.
    ordinary = tuple(ordinary)
    # Keep small catalogues on the short cycle through the core eight.
    extra_tags = extras if len(evidence) >= 500 else ()
    archive_tags = tuple(dict.fromkeys(
        tag for tag in (*core_archives, *extra_tags, *publisher_video_tags(evidence, **options), *event_video_tags(evidence))
        if tag not in ordinary))
    archives = rotating_batch('archive_rotation', archive_tags, path, 2, state=state)
    # One rotating archive slot always survives. A second slot can follow
    # a verified hit, provided that the tag still belongs to this rotation.
    repeat_tag = state.pop('archive_followup', None)
    if repeat_tag in archive_tags and pages.get(repeat_tag, 1) > 1:
        first = next(archives)
        archives = (first, repeat_tag if first != repeat_tag else next(archives))
        report['archive_followup_query'] = repeat_tag
    for word in chain(ordinary, archives):
        if word in interviews:
            report['interview_query'] = word
        page = pages.get(word, 1)
        query = quote((word if profile.title_allowed(word) else profile.display_name + ' ' + word) if profile else '林园 ' + word)
        url = f'https://weibo.com/ajax/statuses/search?q={query}&page={page}&hasvideo=1'
        headers = {'Accept':'application/json', 'X-XSRF-TOKEN':xsrf,
                   'X-Requested-With':'XMLHttpRequest','Referer':'https://s.weibo.com/weibo?q='+query}
        result = json.loads(request(url, headers))
        batch = result.get('statuses')
        if not isinstance(batch, list):
            raise ValueError('Search metadata unavailable')
        items = list(source._items(batch, **options))
        for item in items:
            item['_query_word'] = word
        rows.extend(items)
        report.setdefault('topic_counts', {})[word] = dict(results=len(batch), videos=len(items))
        pages[word] = page + 1 if batch and page < 20 else 1
        report.setdefault('topic_search', {})[word] = page
    return rows


def weibo_speaker(text):
    from fc import index as fc
    # A promotional footer can name guests unrelated to the actual video.
    text = '\n'.join(line for line in text.splitlines() if not re.search(
        r'(?:业绩查看|最新持仓名单|持仓明细|路演直播预约|直播预约|路演预约)\s*[:：]?\s*https?://', line))
    # A link to a full roadshow can advertise a different clip.
    text = re.sub(r'林园(?:完整)?路演直播回放\s*[:：]?\s*https?://\S+', '', text)
    if re.match(r'^\s*肖星\s*[：:]', text) and not re.search(r'(对话|访谈|同台).*林园', text):
        return False
    if re.search(r'我(?:来|给大家)?梳理了?一下.{0,10}(?:个内容|个要点|个观点|点总结)', text):
        return False
    if '一句话说投资' in text and '但斌' in text:
        return False
    if '马来西亚林园' in text or re.search(r'股市林园[：:]\s*K线一旦|聊聊林园总?.{0,8}演讲系列', text):
        return False
    # Strip only the unrelated attribution, preserving a separate interview credit.
    text = re.sub(r'(?:译者|翻译家)\s*王林园|比(?:股神)?林园更(?:牛|厉害)的(?:男人|人)', '', text)
    # A comparison or generic hashtag alone does not identify the speaker.
    cleaned = re.sub(r'林园间|林园景区|林园风光|林园小学|林园中学|#林园#|[和与跟]林园(?:的)?(?:思想|观点|理念)(?:不谋而合|相同|一致)', '', text)
    # A trending tag appended to unrelated market commentary is not
    # attribution. Keep headlines that open with a quoted news hashtag.
    body = re.sub(r'#[^#\n]+#|https?://\S+', '', cleaned).strip()
    if len(body) >= 16 and '林园' not in body and not re.match(r'^[【\s]*#[^#]*林园', cleaned):
        return False
    if re.search(r'林园[：:]这(?:两|几|三)家拿稳了|让林园说股票名称|多视频精彩剪辑版本|林园总公开路演频繁.{0,12}归纳起来', body):
        return False
    if (re.search(r'借用?林园(?:老师|先生|总)?的一句话|从林园(?:老师|先生|总)?身上(?:我|我们)?(?:悟到|学到|总结出)', body)
            and not re.search(r'林园(?:老师|先生|总)?(?:说|表示)?\s*[：:]', body)):
        return False
    if re.search('哪怕他是.{0,20}林园.{0,20}谁也不要信', body):
        return False
    return '林园' in cleaned and fc.title_has_target_speaker(text)


def weibo_leads(base, fresh=(), *, profile=None):
    """Cached search rows are discovery only; forwarding mentions are not identity."""
    from fc import index as fc
    data = json.loads((base / 'weibo_seeds.json').read_text())
    existing = {u.rstrip('/').rsplit('/', 1)[-1] for u in data['urls']}
    research = {str(v) for v in data.get('research_only_mids', [])}
    leads = {}
    with sqlite3.connect((base / 'monitor_v2.db').resolve().as_uri() + '?mode=ro', uri=True) as conn:
        conn.row_factory = sqlite3.Row
        cached = conn.execute("SELECT title,author,extra FROM items WHERE source IN ('weibo_search','weibo_video')")
        # Never bypass a hold on an existing row via a new search result.
        known = set()
        for row in chain(cached, fresh):
            extra = json.loads(row['extra'] or '{}')
            mid = str(extra.get('mid') or '')
            if isinstance(row, sqlite3.Row):
                known.add(mid)
            elif mid in known:
                continue
            title = row['title'] or ''
            # Don't turn a reference in a repost chain into a new source of
            # the guest's footage. The fresh exact lookup still checks again.
            own_text = title.split('//@', 1)[0]
            duration = monitor.duration_seconds(extra.get('duration'))
            if (not re.fullmatch(r'\d{10,25}', mid) or mid in existing | research
                    or not extra.get('has_video') or not eligible_duration(duration)
                    or not (profile.speaker_title_hint(own_text) if profile else weibo_speaker(own_text))
                    or (not profile.title_allowed(title) if profile else fc.NOISE.search(title) or fc.AI_NOISE.search(title) or NO_MEDIA.search(title))
                    or WEIBO_AUDIO.search(title) or held_programme_hint(title)
                    or extra.get('source_role') in {'reference', 'catalog_only'}
                    or extra.get('direct_dispatch') is False or extra.get('reuse_hold_reason')
                    or (not profile.author_allowed(row['author']) if profile else row['author'] in {'', '园园滚雪球', '园来滚雪球'})):
                continue
            leads[mid] = dict(mid=mid, title=title, duration=duration, author=row['author'],
                cached_video_identity_sha256=video_path_hash(extra.get('video_url')) or extra.get('path_hash'),
                cached_video_object_id=extra.get('video_object_id'))
    # Long interviews first, then shorter complete material; never claim these
    # metadata durations describe decoded/approved video.
    return sorted(leads.values(), key=lambda r: (not 1200 <= r['duration'] <= 5400, -r['duration'], r['mid']))


def verify_weibo(lead, request, xsrf, *, profile=None):
    from fc import index as fc
    from weibo_media import best_mp4
    mid = lead['mid']
    result = json.loads(request('https://weibo.com/ajax/statuses/show?id=' + mid,
        {'Accept': 'application/json', 'X-XSRF-TOKEN': xsrf, 'Referer': 'https://weibo.com/'}))
    row = result.get('data', result)
    if not isinstance(row, dict) or str(row.get('mid') or row.get('id')) != mid:
        raise ValueError('Exact public post identity unavailable')
    if row.get('retweeted_status'):
        raise ValueError('Repost is not a distinct video source')
    text = re.sub(r'<[^>]+>', '', row.get('text_raw') or row.get('text') or '')
    own_text = text.split('//@', 1)[0]
    author = (row.get('user') or {}).get('screen_name')
    page = row.get('page_info') or {}
    media = page.get('media_info') or {}
    duration = monitor.duration_seconds(media.get('duration'))
    media_id = str(page.get('object_id') or media.get('object_id') or '')
    checks = dict(known_author=profile.author_allowed(author) if profile else bool(author and author not in {'园园滚雪球','园来滚雪球'}),
        speaker_title=profile.speaker_title_hint(own_text) if profile else weibo_speaker(own_text),
        relevant_live_title=(profile.title_allowed(text) and not WEIBO_AUDIO.search(text)) if profile else not bool(fc.NOISE.search(text) or fc.AI_NOISE.search(text) or NO_MEDIA.search(text) or WEIBO_AUDIO.search(text)),
        programme_not_held=not held_programme_hint(text),eligible_duration=eligible_duration(duration),
        public_video_present=bool(best_mp4(media)),stable_video_identity=bool(re.fullmatch(r'\d{4}:\d{10,25}',media_id)))
    if not all(checks.values()):
        raise SeedMetadataRejected([key for key, passed in checks.items() if not passed])
    # Retain only stable identity, not expiring media URLs or visitor tokens.
    from source_admission_guard import restriction
    url = 'https://m.weibo.cn/detail/' + mid
    if restriction(url, [lead]):
        raise ValueError('Known source restriction remains closed')
    return dict(mid=mid, url=url, title=monitor.weibo_discovery_title(text)[:300],
        author=author, source_parent_id='weibo:' + media_id, duration_sec=duration,
        video_identity_sha256=video_path_hash(best_mp4(media)),
        metadata_provenance='weibo_public_exact_post_video_identity',
        checked_at=datetime.now(timezone.utc).isoformat(), media_verified=False,
        editorial_approved=False, rights_status='not_determined',
        **(dict(profile=profile.id,source_role='catalog_only',direct_dispatch=False) if profile else {}))


def missing_duration_headlines(base):
    path = base / 'bilibili_seeds.json'
    if not path.exists():
        return set()
    return {headline for item in json.loads(path.read_text())['seeds']
            if not any(page.get('duration') for page in item.get('pages') or [])
            if (headline := distinct_headline(item.get('title')))}


def distinct_headline(title):
    text = re.sub(r'[\W_]+', '', re.sub(r'https?://\S+|#[^#]*#', '', title or ''))
    return text if len(text) >= 20 else None


def weibo_programme(row):
    """Flag matching long descriptions and durations even across re-uploads."""
    title = re.sub(r'https?://\S+|#[^#\s]+#', '', row.get('title') or '')
    # Attribution handles and emoji often change between reposts.
    title = re.sub(r'@[^\s@]+|\[(?:心|赞|给力|鼓掌|微笑|威武)\]', '', title)
    title = re.sub(r'【高清修复版】|【高清版】|【完整版】', '', title)
    title = re.sub(r'林园总(?=20\d{2})', '林园', title)
    title = re.sub(r'(20\d{2})[年./-](1[0-2]|0?[1-9])[月./-](3[01]|[12]\d|0?[1-9])日?',
                   lambda m: m[1] + m[2].zfill(2) + m[3].zfill(2), title)
    title = re.sub(r'[\W_]+', '', title).replace('片仔H','片仔癀')
    duration = row.get('duration_sec')
    if duration and duration >= 1200:
        title = title.replace('股神林园', '林园')
    if duration and (len(title) >= 13 or (duration >= 1200 and len(title) >= 9
            and not re.search(r'完整访谈|访谈完整版|演讲完整版|精彩回顾', title))):
        return duration, title


def similar_programme(row, programmes):
    key = weibo_programme(row)
    if not key:
        return False
    duration, title = key
    if duration >= 1200:
        # A full date followed by an event word can be reposted as
        # "采访318". Only compare adjacent compact dates and matching
        # event types, without merging different explicit years.
        event = r'(采访|直播|演讲|访谈|专访)'
        stamp = r'(?<![0-9])((?:20)?[012][0-9])?(0?[1-9]|1[012])(0[1-9]|[12][0-9]|3[01])(?![0-9])'
        def event_dates(text):
            for word in re.finditer(event, text):
                for match in (re.match(stamp, text[word.end():]), re.search(stamp+'$', text[:word.start()])):
                    if match:
                        yield word[1], (match[1] or '')[-2:], int(match[2]), int(match[3])
        for kind, year, month, day in event_dates(title):
            for seconds, other in programmes:
                if abs(seconds-duration) > 2:
                    continue
                for event_kind, yy, mm, dd in event_dates(other):
                    if (kind,month,day)==(event_kind,mm,dd) and (year or yy) and (not year or not yy or year==yy):
                        return True
    # A syndicated live programme can drop the year and change its
    # headline. Require an explicit event date and near-identical runtime.
    if duration >= 1200 and not re.search(r'20[0-9]{6}', title):
        match = re.search(r'(?<![0-9])(1[0-2]|0?[1-9])[·月./-](3[01]|[12][0-9]|0?[1-9])日?(?:的)?(?:直播|演讲|访谈|专访)',
                          row.get('title') or '')
        if match:
            day = match[1].zfill(2) + match[2].zfill(2)
            if any(abs(seconds-duration) <= 2 and re.search(r'20[0-9]{2}' + day, other)
                   for seconds, other in programmes):
                return True
    # The same upload may lose a short logo or end card on repost.
    if any((duration + delta, title) in programmes for delta in range(-5, 6)):
        return True
    # Weibo truncates the same description at different offsets when tags
    # are added. Require a whole long prefix, not just the same topic.
    from difflib import SequenceMatcher
    dates = set(re.findall(r'20[0-9]{2}(?:0[1-9]|1[012])(?:0[1-9]|[12][0-9]|3[01])', title))
    for seconds, other in programmes:
        # Some hour-long reposts omit the original date and trim the
        # opening. Require a distinctive complete headline after prefixes.
        if min(duration, seconds) >= 1800 and 5 < abs(duration-seconds) <= 60 and not dates:
            strip_prefix = r'^(?:(?:20[0-9]{6})|股神|林园|专访|最新|采访|访谈|完整版)+'
            headline = re.sub(strip_prefix, '', title)
            if len(headline) >= 11 and headline == re.sub(strip_prefix, '', other):
                return True
        # Date-matched long interviews can lose an intro or closing credits.
        if min(seconds, duration) >= 1200 and any(day in other for day in dates):
            if abs(seconds-duration) <= 15:
                return True
            # An edited interview can be much shorter than the full broadcast.
            # Require a shared headline beyond the date, never just a guest name.
            if not re.search(r'上集|下集|上半场|下半场|上篇|下篇|第[一二三四五六七八九十0-9]+[集期部]', title+other):
                clean = lambda t: re.sub(r'20[0-9]{6}|股神|林园|完整[版场]|最新|高清修复', '', t)
                a, b = clean(title), clean(other)
                overlap = SequenceMatcher(None, a, b, autojunk=False).find_longest_match().size
                if abs(seconds-duration) <= 45 and min(len(a),len(b)) >= 16 and (
                        SequenceMatcher(None,a,b,autojunk=False).ratio() >= .80):
                    return True
                if overlap >= 12 and overlap >= .7 * min(len(a),len(b)):
                    return True
        if seconds == duration and seconds >= 1200:
            # Shorter re-upload descriptions can omit the host and date.
            if min(len(title), len(other)) >= 9 and (title in other or other in title):
                return True
            if any(day in other for day in re.findall(r'\d{1,2}月\d{1,2}日', title)):
                if any(place in title and place in other for place in ('复旦大学','华南农大','北京大学','重庆大学')):
                    return True
        if abs(seconds - duration) > 5:
            continue
        shorter = min(len(other), len(title))
        if shorter >= 48 and (title.startswith(other) or other.startswith(title)):
            return True
        if shorter >= 16:
            match = SequenceMatcher(None, title, other, autojunk=False)
            if shorter >= 36 and match.ratio() >= 0.90:
                return True
            # Small edits and a changed intro/outro, with a long shared passage.
            # Keep separate dated episodes when the descriptions name different days.
            if match.ratio() >= .86 and match.find_longest_match().size >= 12:
                other_days = set(re.findall(r'20[0-9]{2}(?:0[1-9]|1[012])(?:0[1-9]|[12][0-9]|3[01])', other))
                if not dates or not other_days or dates.intersection(other_days):
                    return True
        # Short descriptions need exact duration and a matching introduction.
        if seconds == duration and shorter >= 22 and title[:10] == other[:10]:
            matched = sum(m.size for m in SequenceMatcher(
                None, title[10:], other[10:], autojunk=False).get_matching_blocks())
            if matched >= 0.8 * (shorter - 10):
                return True
    return False


def distinct_video_leads(rows):
    """Schedule one post per video hint without discarding fallback posts."""
    seen = set()
    for row in rows:
        key = str(row.get('cached_video_object_id') or '')
        if re.fullmatch(r'1034:[0-9]{10,25}', key):
            if key in seen:
                continue
            seen.add(key)
        yield row


def grow_weibo(base=BASE, *, target=TARGET, limit=WEIBO_LIMIT, session=None, profile=None):
    from batch_delivery import write_json
    base = Path(base)
    if profile:
        from source_profile import require_review_workspace
        base = require_review_workspace(base,profile)
        if session is None:
            raise ValueError('explicit permitted review session required; no automatic visitor fallback')
    options = dict(profile=profile) if profile else {}
    topics = profile.queries if profile else WEIBO_TOPICS
    core_archives = profile.archive_queries if profile else WEIBO_ARCHIVES
    extras = profile.broad_archive_queries if profile else WEIBO_EXTRA_ARCHIVES
    before = census(base, **options)
    report = dict(provider='weibo', target=target, before=before['total'], added_count=0,
        accepted_mp4_count=0, rights_approved_count=0, production_dispatch=False, errors=[])
    if profile:
        report['profile']=profile.id
    if before['total'] >= target:
        return report
    path = base / '.automation/seed_pool_growth_scan.json'
    state = json.loads(path.read_text()) if path.exists() else {}
    now = time.time()
    if state.get('weibo_cooldown_until', 0) > now:
        report['paused_until'] = state['weibo_cooldown_until']
        return report
    data = json.loads((base / 'weibo_seeds.json').read_text())
    evidence = data.setdefault('verified_sources', [])
    from public_video_archive import catalogue_history, possible_repost
    from seed_manager import archive_seeds, publisher_counts
    tianyu_lengths = []
    history = [r for r in catalogue_history(base) if not r.get('mid')]
    configs = json.loads((base/'monitor_v2_config.json').read_text())
    for config in configs:
        if config['type'] == 'publisher_catalog':
            history.extend(archive_seeds(config, base, **options))
        elif config['type'] in ('p5w_video', 'tencent_live'):
            for original in config.get('seeds', []):
                if publisher_counts([dict(type=config['type'], seeds=[original])]):
                    history.append(original)
                    if config['type'] == 'p5w_video' and original['duration_sec'] >= 1200:
                        tianyu_lengths.append(original['duration_sec'])
    unknown_duration_titles = missing_duration_headlines(base)
    # Include previously accepted posts and this batch in caption matching.
    # A generic caption like "林园完整访谈：我的投资经历" can label
    # distinct video IDs. Only match substantive Weibo descriptions.
    programmes = {weibo_programme(row) for row in history + evidence} - {None}
    history.extend(row for row in evidence if weibo_programme(row))
    parent_ids = {row['source_parent_id'] for row in evidence if row.get('source_parent_id')}
    ids = {u.rstrip('/').rsplit('/', 1)[-1] for u in data['urls']}
    seen_media = {r['video_identity_sha256'] for r in evidence if r.get('video_identity_sha256')}
    # Another post may point at a research-only video. Apply the same hold
    # before and after fetching exact metadata, without counting it as stock.
    research = set(data.get('research_only_mids', []))
    for item in data.get('research_only_videos', []):
        if item.get('mid') in research:
            if item.get('source_parent_id'):
                parent_ids.add(item['source_parent_id'])
            if item.get('video_identity_sha256'):
                seen_media.add(item['video_identity_sha256'])
    with sqlite3.connect((base / 'monitor_v2.db').resolve().as_uri() + '?mode=ro', uri=True) as conn:
        for (encoded,) in conn.execute("SELECT extra FROM items WHERE source IN ('weibo_search','weibo_video')"):
            extra = json.loads(encoded or '{}')
            if str(extra.get('mid')) in ids and extra.get('video_url'):
                seen_media.add(video_path_hash(extra['video_url']))
    connection = None
    # Reapply the same restrictions to previously unexamined search results.
    # Save neither raw responses nor signed links in the checkpoint.
    pending = state.get('topic_pending', [])
    searched = []
    fresh = [dict(title=r['title'], author=r['author'], extra=json.dumps(dict(
        mid=r['mid'], duration=r['duration'], has_video=True,
        video_object_id=r.get('cached_video_object_id'),
        path_hash=r.get('cached_video_identity_sha256')))) for r in pending]
    if len(list(distinct_video_leads(pending))) < 48 and (profile or os.getenv('LINYUAN_SEED_ARCHIVE_SEARCH') == '1'):
        try:
            connection = (session or monitor.WeiboSearchSource({}, {})._visitor_session)()
            searched = search_weibo_topics(*connection, path, state, report, evidence, **options)
            fresh.extend(searched)
        except Exception as exc:
            report['errors'].append(dict(stage='topic_search',error=type(exc).__name__))
            state['weibo_cooldown_until'] = time.time() + 3600
            write_json(path, state)
            return report
        write_json(path, state)
    discovered = weibo_leads(base, fresh, **options)
    # These hints may only exclude a video already in the catalogue. Every
    # unseen identity still needs a fresh exact lookup before it can be added.
    duplicates=[lead for lead in discovered if (
        lead.get('cached_video_identity_sha256') and lead['cached_video_identity_sha256'] in seen_media
        or lead.get('cached_video_object_id') and 'weibo:'+str(lead['cached_video_object_id']) in parent_ids)]
    duplicate_mids={lead['mid'] for lead in duplicates}
    attempts = state.setdefault('weibo_attempts', {})
    unseen=[lead for lead in discovered if lead['mid'] not in duplicate_mids]
    leads = [lead for lead in unseen if not (
        attempts.get(lead['mid'], {}).get('signature') == lead_signature(lead)
        and attempts[lead['mid']].get('next_check_at', 0) > now)]
    report.update(discovery_leads=len(discovered), eligible_checks=len(leads),
                  deferred_checks=len(unseen)-len(leads), exact_checks=0,
                  known_duplicate_leads=len(duplicates))
    new_ids = {str(json.loads(r['extra'])['mid']) for r in fresh}
    # Keep unverified aliases for a subsequent round if an exact post
    # has disappeared. Only the fresh lookup can grant seed status.
    all_leads = leads
    leads = list(distinct_video_leads(all_leads))
    report['alternate_video_posts'] = len(all_leads)-len(leads)
    if report.get('topic_search'):
        # Pending work and historical database rows are not new discoveries.
        found_ids = {str(json.loads(r['extra'])['mid']) for r in searched}
        found_ids.difference_update(r['mid'] for r in pending)
        found_ids.intersection_update(r['mid'] for r in leads)
        report['new_topic_leads'] = len(found_ids)
        state['topic_no_new'] = not report['new_topic_leads']
        write_json(path, state)
    if fresh:
        first = [r for r in leads if r['mid'] in new_ids]
        scheduled = {r['mid'] for r in first}
        alternatives = [r for r in all_leads if r['mid'] in new_ids and r['mid'] not in scheduled]
        state['topic_pending'] = (first + alternatives)[:256]
        write_json(path, state)
    if not leads:
        return report
    try:
        request, xsrf = connection or (session or monitor.WeiboSearchSource({}, {})._visitor_session)()
    except Exception as exc:
        state['weibo_cooldown_until'] = now + 3600
        write_json(path, state)
        report['errors'].append(dict(stage='public_session', error=type(exc).__name__))
        return report
    deadline = time.monotonic() + 90
    # Give newly found videos first access to up to 12 of the 16 checks.
    priority = [r for r in leads if r['mid'] in new_ids][:min(12, max(1, limit))]
    reserved = {r['mid'] for r in priority}
    remaining = [r for r in leads if r['mid'] not in reserved]
    slots = min(WEIBO_LIMIT, max(1, limit)) - len(priority)
    tail = weibo_priority_batch(remaining,path,slots,state) if slots else ()
    duplicate_mids_checked = set()
    for lead in chain(priority, tail):
        if report['exact_checks']:
            time.sleep(1)
        if time.monotonic() >= deadline or census(base, **options)['total'] >= target:
            break
        report['exact_checks'] += 1
        report['long_checks'] = report.get('long_checks',0)+int(lead['duration']>=900)
        try:
            row = verify_weibo(lead, request, xsrf, **options)
            if (row['mid'] in ids or row['source_parent_id'] in parent_ids
                    or row['video_identity_sha256'] in seen_media or similar_programme(row, programmes)
                    or (row['duration_sec'] >= 900 and distinct_headline(row['title']) in unknown_duration_titles)
                    or (re.search('天玉|全景网', row['title']) and any(
                        abs(row['duration_sec'] - seconds) <= 1 for seconds in tianyu_lengths))
                    or possible_repost(row, history, **options)):
                duplicate_mids_checked.add(lead['mid'])
                report.setdefault('duplicate_video_count', 0)
                report['duplicate_video_count'] += 1
                attempts[lead['mid']] = dict(signature=lead_signature(lead),
                    next_check_at=time.time()+WEIBO_RECHECK_SECONDS, outcome='duplicate_video')
                write_json(path, state)
                continue
            data['urls'].append(row['url'])
            evidence.append(row)
            if weibo_programme(row):
                history.append(row)
                programmes.add(weibo_programme(row))
            ids.add(row['mid']); parent_ids.add(row['source_parent_id'])
            seen_media.add(row['video_identity_sha256'])
            data['updated_at'] = datetime.now(timezone.utc).date().isoformat()
            attempts.pop(lead['mid'], None)
            # Checkpoint actual verified identities before proceeding. A timeout
            # or failure in one provider cannot erase another provider's work.
            write_json(base / 'weibo_seeds.json', data)
            report['added_count'] += 1
            report.setdefault('added_mids', []).append(row['mid'])
        except Exception as exc:
            code = getattr(exc, 'code', None)
            report['errors'].append(dict(stage='exact_video', mid=lead['mid'], error=type(exc).__name__,
                                         **({'checks': exc.checks} if isinstance(exc, SeedMetadataRejected) else {}),
                                         **({'http_status': code} if type(code) is int else {})))
            if code in {401, 403, 412, 429} or not isinstance(exc, ValueError):
                state['weibo_cooldown_until'] = time.time() + 3600
                write_json(path, state)
                break
            attempts[lead['mid']] = dict(signature=lead_signature(lead),
                next_check_at=time.time()+WEIBO_RECHECK_SECONDS, outcome='metadata_not_verified')
            write_json(path, state)
    if report.get('new_topic_leads'):
        # Unchecked leads, missing metadata and rate limits are inconclusive.
        # Only change the next query when every fresh identity was a repeat.
        repeats = len(duplicate_mids_checked & found_ids)
        report['topic_duplicates'] = repeats
        if repeats == len(found_ids):
            state['topic_no_new'] = True
            report['topic_all_duplicates'] = True
    if searched and report['added_count']:
        # Credit each accepted video once, even when two searches found it.
        accepted = set(report['added_mids'])
        # A full-length discovery earns a follow-up even when there was
        # only one hit. Use the verified duration, never the search hint.
        long_ids = {r['mid'] for r in evidence if r['mid'] in accepted and r['duration_sec'] >= 1200}
        hits = {}
        long_queries = set()
        archive_hits = {}
        for item in searched:
            word = item.get('_query_word')
            mid = str(json.loads(item['extra'])['mid'])
            if word in (*core_archives, *extras) and mid in accepted:
                accepted.remove(mid)
                archive_hits[word] = archive_hits.get(word, 0) + 1
            elif word in topics and mid in accepted:
                accepted.remove(mid)
                hits[word] = hits.get(word, 0) + 1
                if mid in long_ids and re.search('访谈|专访|采访|实录|问答|演讲|回放|对话|视频大赛', word):
                    long_queries.add(word)
        productive = [tag for tag, n in archive_hits.items()
                      if n >= 2 and state['topic_pages'].get(tag, 1) > 1]
        if productive:
            state['archive_followup'] = max(productive, key=archive_hits.get)
        if long_queries or (hits and max(hits.values()) >= 2):
            best = max(hits, key=lambda word: (word in long_queries, hits[word]))
            if state['topic_pages'].get(best, 1) > 1:
                state['topic_followup'] = best
    if fresh:
        state['topic_pending'] = [r for r in state['topic_pending']
                                  if r['mid'] not in ids and attempts.get(r['mid'], {}).get('next_check_at', 0) <= now]
        report['topic_pending'] = len(state['topic_pending'])
        write_json(path, state)
    report['after'] = census(base, **options)['total']
    return report


def run(base=BASE, *, target=TARGET, limit=48, profile=None, review_weibo_session=None, review_archive_fetch=None):
    """Provider cooldowns stay independent; the six-worker producer is untouched."""
    base = Path(base)
    if profile:
        from source_profile import require_review_workspace
        base = require_review_workspace(base, profile)
        before = census(base,profile=profile)
        providers = {}
        from public_video_archive import grow, grow_sina
        fetchers=review_archive_fetch or {}
        if set(fetchers)-{"youtube","sina"}:
            raise ValueError("unsupported review archive provider")
        for name, call in (
            ('bilibili', lambda: bilibili.run(base,target=target,limit=limit,profile=profile)),
            ('weibo', lambda: grow_weibo(base,target=target,limit=limit,session=review_weibo_session,profile=profile)
             if review_weibo_session is not None else dict(added_count=0,status='review_access_not_configured')),
            ('public_archive', lambda: grow(base,target,fetch=fetchers['youtube'],profile=profile)
             if 'youtube' in fetchers else dict(added_count=0,status='review_access_not_configured')),
            ('sina_archive', lambda: grow_sina(base,target,fetch=fetchers['sina'],profile=profile)
             if 'sina' in fetchers else dict(added_count=0,status='review_access_not_configured')),
            ('paper_archive', lambda: dict(added_count=0,status='person_publisher_tag_not_configured')),
        ):
            try:
                providers[name] = call()
            except Exception as exc:
                providers[name] = dict(added_count=0,error=type(exc).__name__)
        after = census(base,profile=profile)
        return dict(profile=profile.id,target=target,baseline=before,after=after,
            added_count=after['total']-before['total'],providers=providers,
            accepted_mp4_count=0,rights_approved_count=0,production_dispatch=False,
            counting_policy='isolated_verified_metadata_only')

    before = census(base)
    providers = {}
    archive_deadline = time.monotonic() + 395
    # The global 5000-parent target does not refresh old, unused long seeds.
    # Their six-hour metadata expiry otherwise strands known interviews while
    # short new discoveries continue growing the count. Share the same writer,
    # cooldown and overall exact-metadata request budget with ordinary growth.
    from known_long_source_refresh import run as refresh_long
    try:
        providers['known_long_refresh']=refresh_long(base,limit=min(4,limit))
    except Exception as exc:
        providers['known_long_refresh']=dict(checked_count=min(4,limit),refreshed_count=0,
            error=type(exc).__name__,budget_reserved_after_unknown_failure=True)
    growth_limit=max(0,limit-int(providers['known_long_refresh'].get('checked_count',0)))
    for name, call in (
        ('bilibili', lambda: bilibili.run(base, target=target, limit=growth_limit, replenish_long=True)
            if growth_limit else dict(added_count=0,reason='exact_metadata_budget_used_by_known_long_refresh')),
        ('weibo', lambda: grow_weibo(base, target=target)),
    ):
        try:
            providers[name] = call()
        except Exception as exc:
            providers[name] = dict(added_count=0, error=type(exc).__name__)
        if name == 'bilibili':
            from batch_delivery import write_json
            write_json(base / '.automation/seed_growth_report.json', providers[name])
    if os.getenv('LINYUAN_SEED_ARCHIVE_SEARCH') == '1' and (base/'public_video_seeds.json').exists():
        from public_video_archive import grow, grow_sina, grow_paper
        for name, collect, seconds in [('sina_archive', grow_sina, 40), ('public_archive', grow, 45), ('paper_archive', grow_paper, 35)]:
            try:
                providers[name] = collect(base, target, seconds=min(seconds,archive_deadline-time.monotonic()))
            except Exception as exc:
                providers[name] = dict(added_count=0, error=type(exc).__name__)
    after = census(base)
    report = dict(target=target, baseline=before, after=after, added_count=after['total']-before['total'],
        providers=providers, accepted_mp4_count=0, rights_approved_count=0, production_dispatch=False,
        remaining_to_target=max(0, target-after['total']),
        counting_policy='unique_parent_video_ids_not_parts_queries_or_accepted_stock')
    if target == TARGET:
        milestone = PRIORITY_BASELINE + PRIORITY_ADDITIONS
        report['priority_milestone'] = dict(baseline=PRIORITY_BASELINE,
            target=milestone, net_added=after['total']-PRIORITY_BASELINE,
            remaining=max(0, milestone-after['total']))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', type=int, default=TARGET)
    parser.add_argument('--limit', type=int, default=48)
    args = parser.parse_args()
    if not 1 <= args.target <= TARGET or not 1 <= args.limit <= 64:
        parser.error('bounded target/limit required')
    from batch_delivery import write_json
    report = run(target=args.target, limit=args.limit)
    write_json(BASE / '.automation/seed_pool_growth_report.json', report)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
