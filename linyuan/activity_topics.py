"""Attach only verified, topic-only campaigns with a reviewed match for this file.

The scheduled activity review updates activity_topics.json on main. Each row
records the official rule, topic ID/name, open interval, minimum duration, and
explicitly approved SHA-256 hashes of reviewed videos. No title-only guesses.
"""
import json
import re
import time
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

CATALOG = 'linyuan/activity_topics.json'
RECHECK_INTERVAL = 30 * 60
RECHECK_WINDOW = 7 * 86400


def public_data(host, path, **params):
    url = f'https://{host}{path}?{urlencode(params)}'
    request = Request(url, headers={'User-Agent': 'Mozilla/5.0',
                                    'Referer': 'https://www.bilibili.com/'})
    with urlopen(request, timeout=5) as response:
        result = json.load(response)
    if result.get('code') != 0 or not isinstance(result.get('data'), dict):
        raise ValueError('Bilibili topic query unavailable')
    return result['data']


def resolve_topic(rows, sha256, duration_sec, now, *, reader=public_data):
    if not re.fullmatch(r'[0-9a-f]{64}', str(sha256 or '')):
        return None
    for row in rows:
        if not isinstance(row, dict) or row.get('entry') != 'official_topic_only':
            continue
        rule = urlsplit(str(row.get('rule_url') or ''))
        topic_id = row.get('topic_id')
        name = row.get('topic_name')
        approved = row.get('approved_video_sha256')
        reviews = row.get('original_reviews')
        review = reviews.get(sha256) if isinstance(reviews,dict) else None
        if not (isinstance(review,dict) and review.get('self_made') is True
                and review.get('synthetic_media') is False
                and isinstance(review.get('evidence'),str) and review['evidence'].strip()):
            continue
        times = (row.get('opens_at'), row.get('closes_at'), row.get('min_duration_sec'))
        if (rule.scheme != 'https' or rule.hostname != 'www.bilibili.com'
                or type(topic_id) is not int or topic_id <= 0 or not isinstance(name, str)
                or not isinstance(approved, list) or sha256 not in approved
                or not all(type(value) in (int, float) for value in times)
                or type(duration_sec) not in (int, float)):
            continue
        opens, closes, minimum = times
        if not (opens <= now < closes and 0 <= minimum <= duration_sec):
            continue
        topic = reader('app.bilibili.com', '/x/topic/web/details/top',
                       topic_id=topic_id, source='Web').get('top_details', {}).get('topic_item', {})
        if topic.get('id') == topic_id and topic.get('name') == name:
            return dict(original_sha256=sha256, copyright_requested=1, topic_id=topic_id, topic_name=name, rule_url=row['rule_url'],
                        opens_at=opens, closes_at=closes)
    return None


def select_topic(gh, sha256, duration_sec, now):
    catalog = json.loads(gh('GET', f'/contents/{CATALOG}?ref=main', raw=True, timeout=5))
    return resolve_topic(catalog['campaigns'], sha256, duration_sec, now)


def append_topic_argument(cmd, topic, now=None):
    if topic and (now if now is not None else time.time()) < topic['closes_at']:
        digest=topic.get('original_sha256')
        if topic.get('copyright_requested')==1 and re.fullmatch(r'[a-f0-9]{64}',str(digest)):
            cmd.extend(('--topic-id',str(topic['topic_id']),'--original-sha256',digest))


def check_topic(bvid, topic, *, reader=public_data):
    """Require the exact BVID in the official topic feed; absence can be indexing lag."""
    offset = ''
    for _ in range(3):
        data = reader('api.bilibili.com', '/x/polymer/web-dynamic/v1/feed/topic',
                      topic_id=topic['topic_id'], sort_by=3, offset=offset, page_size=20,
                      source='Web')
        feed = data['topic_card_list']
        for item in feed.get('items') or []:
            card = item.get('dynamic_card_item') or {}
            major = ((card.get('modules') or {}).get('module_dynamic') or {}).get('major') or {}
            if (major.get('archive') or {}).get('bvid') == bvid:
                return 'listed_on_official_topic'
        next_offset = feed.get('offset')
        if not feed.get('has_more') or not next_offset or next_offset == offset:
            break
        offset = next_offset
    return 'awaiting_topic_index'


def reconcile_topics(state, now, *, reader=public_data):
    pending = []
    for batch in state.get('published', {}).values():
        for part in batch.get('parts') or []:
            topic = part.get('activity_topic')
            if topic and part.get('status') == 'published' and part.get('bvid'):
                pending.append(part)
    pending.sort(key=lambda part: (part.get('activity_topic_check') or {}).get('checked_at', 0))
    changed = 0
    for part in pending:
        prior = part.get('activity_topic_check') or {}
        if prior.get('status') in ('listed_on_official_topic', 'index_not_confirmed'):
            continue
        if now - prior.get('checked_at', 0) < RECHECK_INTERVAL:
            continue
        if now - part['ts'] >= RECHECK_WINDOW:
            status = 'index_not_confirmed'
        else:
            try:
                status = check_topic(part['bvid'], part['activity_topic'], reader=reader)
            except (KeyError, OSError, TypeError, ValueError):
                status = 'topic_lookup_unavailable'
        part['activity_topic_check'] = dict(status=status, checked_at=now)
        changed += 1
        if changed >= 2:
            break
    return changed
