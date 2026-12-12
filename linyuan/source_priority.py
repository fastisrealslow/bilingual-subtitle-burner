"""Bounded dispatch preference from observed source outcomes, never a new gate."""
from collections import defaultdict
import json
import re
from urllib.parse import urlsplit
from datetime import datetime, timezone

from editorial_policy import source_key
from production_diagnostics import failure_category

WINDOW_SECONDS = 30 * 86400
MIN_OBSERVATIONS = 3


def freshness_evidence(candidate, now):
    """An upload timestamp is not a filming date; old context earns no news bonus.

    A title-date hint is conservative ordering evidence only, not verified
    recording metadata. Missing/future clocks stay neutral, never highest rank.
    """
    extra = candidate.get('extra') or {}
    if isinstance(extra, str):
        try:extra = json.loads(extra)
        except (TypeError, ValueError):extra = {}
    if not isinstance(extra, dict):extra = {}
    hint = extra.get('content_date_hint')
    from audience_copy import speech_date_evidence
    hint = speech_date_evidence(candidate, now)['date'] or hint
    if hint:
        try:
            date = datetime.fromisoformat(hint).replace(tzinfo=timezone.utc)
            if date.timestamp() < now - 168 * 3600:
                return dict(score=0, basis='historical_context_hint_not_new_recording',
                            content_date_verified=False, content_date_hint=hint)
        except (ValueError, TypeError):pass
    try:
        timestamp = datetime.fromisoformat(candidate.get('publish_time', '').replace('Z', '+00:00'))
        if timestamp.tzinfo is None:timestamp = timestamp.replace(tzinfo=timezone.utc)
        age = now - timestamp.timestamp()
        score = (15 if age <= 86400 else 10 if age <= 3 * 86400 else 5 if age <= 7 * 86400 else 0) if age >= 0 else 0
        return dict(score=score, basis='upload_time_only_recording_date_unknown',
                    content_date_verified=False)
    except (ValueError, TypeError, AttributeError):
        return dict(score=0, basis='date_unavailable', content_date_verified=False)


def recording_recency_rank(candidate, now):
    """Recent *source date clues* before unknown/old; never claim verification."""
    from audience_copy import speech_date_evidence
    hint = speech_date_evidence(candidate, now)['date']
    if not hint: return 1
    age = now - datetime.fromisoformat(hint).replace(tzinfo=timezone.utc).timestamp()
    return 0 if 0 <= age <= 30 * 86400 else 2

# Exact pages with first-party interview bylines, not a platform-wide whitelist.
# This ranks provenance only: it neither proves a reference match nor grants reuse.
VERIFIED_PRIMARY_PAGES = frozenset({
    'https://v.ifeng.com/c/8WHpW9qUT1g',
    'https://www.yicai.com/video/103329354.html',
    'https://www.yicai.com/video/102581577.html',
    'https://www.p5w.net/v/ip/typyq/202511/t20251121_6424547.htm',
})


def publisher_priority(candidate):
    extra = candidate.get('extra') or {}
    if isinstance(extra, str):
        try:
            extra = json.loads(extra)
        except (ValueError, TypeError):
            extra = {}
    if not isinstance(extra, dict):
        extra = {}
    url = candidate.get('page_url') or candidate.get('source_url') or candidate.get('url') or ''
    if url in VERIFIED_PRIMARY_PAGES and extra.get('origin_role') == 'official_publisher':
        return 30
    return 10


def family(candidate):
    author = str(candidate.get('author') or '').strip()
    # These labels represent unrelated/unknown uploaders, not one source.
    if author in {'账号已注销', '帐号已注销', '已注销', '未知', '未知作者',
                  '网易视频', '好看视频', '哔哩哔哩', 'bilibili'}:
        return None
    url = candidate.get('page_url') or candidate.get('source_url') or ''
    host = (urlsplit(url).hostname or '').lower()
    for domain in ('bilibili.com', '163.com', 'douyin.com', 'weibo.com', 'weibo.cn', 'qq.com', 'yicai.com', 'xueqiu.com'):
        if host == domain or host.endswith('.'+domain):
            host = 'weibo.com' if domain == 'weibo.cn' else domain
            break
    return (host, author) if host and author else None


def observed_priorities(state, now):
    latest = {}
    delivered_sources = set()
    for entry in state.get('dispatched', []):
        url = entry.get('source_url') or entry.get('page_url')
        ts = float(entry.get('ts') or 0)
        if not url or not 0 <= now-ts <= WINDOW_SECONDS:
            continue
        key = source_key(url)
        publication = state.get('published', {}).get(entry.get('slug')) or {}
        if publication.get('bvid') or any(
                p.get('bvid') and p.get('status') != 'skipped' for p in publication.get('parts', [])):
            delivered_sources.add(key)
        if key not in latest or ts >= float(latest[key].get('ts') or 0):
            latest[key] = entry
    # Retries of one mother count once; service errors do not count as poor media.
    groups = defaultdict(lambda: dict(delivered_mothers=0, quality_rejected_mothers=0))
    for entry in latest.values():
        key = family(entry)
        if key is None:
            continue
        delivered = source_key(entry.get('source_url') or entry.get('page_url')) in delivered_sources
        if delivered:
            groups[key]['delivered_mothers'] += 1
        elif entry.get('failed') and failure_category(entry.get('last_error')) in {
                'identity', 'resolution', 'framing', 'selection', 'motion'}:
            groups[key]['quality_rejected_mothers'] += 1
    result = {}
    for key, counts in groups.items():
        good, bad = counts['delivered_mothers'], counts['quality_rejected_mothers']
        observed = good+bad
        # Three observations minimum, smoothing, and a small bounded adjustment.
        # Unknown sources stay neutral and remain eligible for exploration.
        adjustment = round(12*(good-bad)/(observed+2), 2) if observed >= MIN_OBSERVATIONS else 0
        result[key] = dict(**counts, observed_mothers=observed, adjustment=adjustment,
                           window_days=30, policy='observed_source_priority_v1')
    return result


TOPIC_TEST_POLICY = '2026-12-topic-mix'
TOPIC_TRIAL_LIMIT = 3
TOPIC_TRIALS = ('dental', 'liquor')


def editorial_topic(title):
    """Classify the published claim, using specific subjects ahead of broad markets."""
    for topic, pattern in (
        ('dental', r'牙科|牙医|口腔|牙齿|种植牙|正畸'),
        ('liquor', r'白酒|茅台|五粮液|泸州老窖|汾酒'),
        ('convertibles', r'可转债|可转换债'),
        ('hong_kong', r'港股|港交所|恒生指数|香港股市'),
        ('valuation', r'估值|市盈率|市净率|(?<![A-Za-z])P[EB](?![A-Za-z])|股息率|打折资产'),
    ):
        if re.search(pattern, title or '', re.I):
            return topic
    return None


def beijing_date(stamp):
    return datetime.fromtimestamp(stamp + 8 * 3600, timezone.utc).date()


# Soft ordering only. A topic label alone never authorizes upload.
_SUBJECTS = (
    ('moat', r'垄断|护城河|寡头'),
    ('health', r'三种病|三大病|高血压|糖尿病|中成药|中药|医药|药企|医疗器械|眼科|老龄化|老年人|慢性病'),
    ('risk', r'杠杆|满仓|解套|仓位|亏钱'),
    ('cash', r'毛利率|现金流|分红|派息|回本|股息|净利润'),
    ('industry', r'猪肉股|券商|银行股|消费股|金融板块|新能源'),
)


def reader_subject(title):
    return editorial_topic(title) or next((k for k,pattern in _SUBJECTS
                                           if re.search(pattern, title or '')), None)


def reader_features(part):
    title = str(part.get('title') or '').split('：',1)[-1]
    topic = reader_subject(title)
    keys = {'topic/'+(topic or 'other')}
    if title:
        keys.add('detail/'+('specific' if topic else 'general'))
        keys.add('voice/'+('personal' if re.search(r'我|咱们|当年|当时|不敢',title) else 'other'))
    seconds = part.get('duration_sec')
    if isinstance(seconds,(int,float)) and seconds>0:
        keys.add('length/'+('short' if seconds<=60 else 'medium' if seconds<=120 else 'long'))
    style = part.get('cover_style') or (part.get('cover_proof') or {}).get('style')
    if style in ('scene','editorial','dark','light','photo'):
        keys.add('cover/'+style)
    return keys


def reader_order(part, recent, adjustment=0):
    """Prefer specific decisions and distinct, verified images within a topic tier."""
    title = str(part.get('title') or '').split('：', 1)[-1]
    topic = reader_subject(title)
    source = part.get('source_sha256')
    proof = part.get('cover_proof') or {}
    style = part.get('cover_style') or proof.get('style')
    source_frame = (part.get('cover_person_image_verified') is True
                    and part.get('cover_person_image_source') == 'verified_source_frame'
                    and style in {'scene', 'editorial', 'photo'})
    duration = part.get('duration_sec')
    score = 3 * bool(topic) + 7 * source_frame + adjustment
    if topic and re.search(r'我(?:们)?(?:只|不|也|还|当时|以前|就)|为什么|为何|怎么|不买|不卖|宁可|却|但|还是', title):
        score += 2
    if topic and isinstance(duration,(int,float)) and 60 < duration <= 120:
        score += 1
    if topic and isinstance(duration,(int,float)) and duration > 120 and re.search(r'垄断|护城河|满仓|我当年|我当时',title):
        score += 1
    if re.search(r'抓住机遇|改变命运|核心逻辑|投资理念|基本的判断|深度解读|必出大问题|不会错|稳赚|必创新高|满嘴胡说|只有.{1,12}能赚钱|保障盈利|爆发期',title):
        score -= 3 + max(0, adjustment)
    if len(title)>26 or re.search(r'[一二三四五六七八九十百千万亿]%',title):
        score -= 1
    if source and any(v.get('source_sha256') == source for v in recent):
        score -= 6
    if topic:
        for weight, prior in zip((5, 3, 2), recent):
            if reader_subject(prior.get('title')) == topic:
                score -= weight
    if style and len(recent)>=2 and all(v.get('cover_style') == style for v in recent[:2]):
        score -= 5
    # One integer step separates established trial, market and regular tiers.
    return -max(-12,min(12,score)) / 32


def requested_release_first(part, now):
    """Only the requested baseline checksum, expiring after the scheduled day."""
    return ((part.get('sha256') or (part.get('fingerprints') or {}).get('sha256'))
            == '4c6f32c59c5e3fdfe43857ed03a47a90fa2d1930c9b0a1007e8ad95e727b545c'
            and part.get('editorial_profile', 'baseline') == 'baseline'
            and beijing_date(now).isoformat() == '2026-12-13')


class TopicPublicationPriority:
    """Use published BV receipts to balance a small trial without reserving slots."""

    def __init__(self, state, now, feedback=None):
        data = feedback if isinstance(feedback,dict) else {}
        stamp = data.get('generated_at')
        self.weights = {}
        if (data.get('version') == 1 and type(stamp) is int and 0 <= now-stamp < 86400
                and isinstance(data.get('weights'),dict)):
            self.weights = {k:v for k,v in data['weights'].items()
                            if type(v) is int and -2<=v<=2}
        # One approved ordinary release. This only changes the order of
        # eligible parts, never slot eligibility, quotas or upload checks.
        self.now = now
        self.trials = dict.fromkeys(TOPIC_TRIALS, 0)
        self.trial_published_today = False
        seen = set()
        recent = {}
        for batch in (state.get('published') or {}).values():
            for part in batch.get('parts') or []:
                mark = part.get('publication_topic') or {}
                bvid = part.get('bvid')
                topic = mark.get('topic')
                stamp = part.get('ts')
                if (part.get('status') == 'published' and bvid and isinstance(stamp, (int, float))
                        and 0 <= now-stamp < 3*86400):
                    recent[bvid] = part
                if (part.get('status') != 'published' or not bvid or bvid in seen
                        or mark.get('policy') != TOPIC_TEST_POLICY or mark.get('trial') is not True
                        or topic not in self.trials or not isinstance(stamp, (float, int))
                        or not 0 < stamp <= now):
                    continue
                seen.add(bvid)
                self.trials[topic] += 1
                self.trial_published_today |= beijing_date(stamp) == beijing_date(now)

        self.recent = sorted(recent.values(), key=lambda v:v['ts'], reverse=True)[:3]

    def source_bonus(self, title):
        topic = editorial_topic(title)
        if topic in self.trials:
            return 8 if self.trials[topic] < TOPIC_TRIAL_LIMIT else 0
        label = reader_subject(title)
        signal = (self.weights.get('topic/'+(label or 'other'),0)
                  + self.weights.get('detail/'+('specific' if label else 'general'),0))
        return (8 if topic else 4 if label else 0) + max(-2,min(2,signal))

    def receipt(self, part):
        if (part.get('editorial_profile', 'baseline') != 'baseline'
                or part.get('content_type') == 'full_interview'):
            return None
        topic = editorial_topic(part.get('title'))
        if topic is None:
            return None
        trial = (topic in self.trials and self.trials[topic] < TOPIC_TRIAL_LIMIT
                 and not self.trial_published_today)
        return dict(policy=TOPIC_TEST_POLICY, topic=topic, trial=trial)

    def rank(self, part):
        if requested_release_first(part, self.now):
            return -1
        mark = self.receipt(part)
        if part.get('editorial_profile','baseline') != 'baseline' or part.get('content_type') == 'full_interview':
            return 4
        if mark and mark['trial']:
            return self.trials[mark['topic']]
        tier = 3 if mark and mark['topic'] not in self.trials else 4
        adjustment = sum(self.weights.get(key,0) for key in reader_features(part))
        return tier + reader_order(part, self.recent, max(-2,min(2,adjustment)))
