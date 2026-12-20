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


# A verified official topic may be attached without claiming a bonus, signing
# up, agreeing to additional terms or changing the video's classification.
TRACKS = (
    ('投资|理财|股市|证券', '投资|理财|股市|股票|港股|可转债|持仓|估值|股息|牛市|熊市|市盈率|选股|满仓|基金'),
    ('商业|企业', '商业|企业|公司|盈利|经营|利润|商业模式|竞争优势|定价权|垄断|毛利'),
    ('消费', '消费|零售|消费品|白酒|服装|超市'),
    ('产业|行业', '产业|行业|供应链|制造业|生产效率'),
    ('宏观经济|经济观察', '宏观经济|通胀|通缩|经济周期|人口老龄化|利率'),
    ('财经|金融', '财经|金融|投资|股票|港股|基金|股市|估值|可转债|股息'),
)
AUTO = 'automatic-topic-v1'


def topic_card(row, data, now):
    """Require the official participation card, not the topic lock hint."""
    from datetime import datetime, timedelta, timezone
    item=data.get('top_details',{}).get('topic_item',{})
    card=(data.get('functional_card') or {}).get('traffic_card') or {}
    url=card.get('jump_url') or ''
    if (item.get('id')!=row['topic_id'] or item.get('name')!=row['name']
            or card.get('jump_title') not in ('立即参与','去投稿','立即投稿')
            or not re.fullmatch(r'https://www\.bilibili\.com/blackboard/(?:era/)?[A-Za-z0-9_-]+\.html',url)):
        return None
    try:
        close=int(datetime.strptime(card['card_desc'],'%Y-%m-%d %H:%M截止').replace(
            tzinfo=timezone(timedelta(hours=8))).timestamp())
    except (KeyError,ValueError,TypeError):
        return None
    if close<=now:
        return None
    return dict(rule_url=url,deadline=close,event=card.get('name') or '',
                description=item.get('description') or '')


# Confirmed reward on a prior submission. Only reuse the binding and
# duration floor, never the old file's authorship, statement or bonus status.
REWARDED = {
    (1327208,4074873,'商业财经哔门会'):
        ('https://www.bilibili.com/blackboard/era/s3qNYXQ3uIRM1foX.html',60),
}


def automatic_media_ok(part):
    return (not any(part.get(k) for k in ('synthetic_media','creation_statement','ai_generated',
                                         'ai_voice','synthetic_voice','synthetic_video'))
            and part.get('render_mode')!='audio_card'
            and not re.search(r'AI生成|AI配音|人工智能合成',part.get('title') or '',re.I))


def auto_option(row,now):
    card=row.get('card')
    if row['status']!='active' or not card or row.get('task_matches'):
        return None
    name=row['name']
    prior=REWARDED.get((row['topic_id'],row['mission_id'],name))
    if prior:
        if card['rule_url']!=prior[0] or card['deadline']<=now:
            return None
        return dict(topic_id=row['topic_id'],topic_name=name,mission_id=row['mission_id'],
                    entry='official_topic_only',rule_url=prior[0],opens_at=now,
                    closes_at=min(now+12*3600,card['deadline']),min_duration_sec=prior[1],
                    managed_by=AUTO,prior_reward=True)
    text=' '.join([name,card['description'],card['event'],row.get('summary') or ''])
    # Special formats, gated tasks and nonstandard requirements are never
    # inferred from an open topic. They still use the exact-rule route.
    if (not re.fullmatch(r'[\w·「」 ]{2,20}',name)
            or re.search(r'报名|申请|邀请|指定|限定|首发|授权|粉丝|独家|签约|协议|招募|付费|直播|播客|年度|年终|复盘|展望|挑战|新人|大赛|赛道|抽奖|有机会|时长|分钟|秒|播放量|打卡|连续投稿|必须|不得|不少于|至少|仅限|课程|校园|AI生成',text,re.I)
            or re.search('热点|故事|前沿|一口气|盘点|揭秘|青年|Vlog',name,re.I)):
        return None
    # Only broad, open editorial topics; unusual named contests need rules.
    if not re.fullmatch(r'(?:投资理财|股市|证券|商业人物|企业|商业|财经|金融|产业|行业|宏观经济|经济|消费)(?:观察局|观察|访谈录|知识|必看|分享|解析|投资|理财|解读|课堂|实录|笔记|观点|分析)*',name):
        return None
    if not any(re.search(subject,name) for subject,_ in TRACKS):
        return None
    return dict(topic_id=row['topic_id'],topic_name=name,mission_id=row['mission_id'],
                entry='official_topic_only',rule_url=card['rule_url'],opens_at=now,
                closes_at=min(now+12*3600,card['deadline']),min_duration_sec=0,managed_by=AUTO)


def evidence(catalog,sha,part):
    # Only repo-controlled production evidence. A public interview, good
    # identity score or an absence of disclosure is never proof of authorship.
    review=catalog.get('original_reviews',{}).get(sha)
    if review is None:
        source=part.get('source_sha256')
        if not re.fullmatch('[a-f0-9]{64}',str(source or '')):
            return None
        review=catalog.get('original_sources',{}).get(source)
        if not isinstance(review,dict) or review.get('covers_non_synthetic_edits') is not True:
            return None
    if (not isinstance(review,dict) or review.get('self_made') is not True
            or review.get('synthetic_media') is not False or not isinstance(review.get('evidence'),str)
            or not review['evidence'].strip() or not automatic_media_ok(part)):
        return None
    return review


def content_score(name,part):
    if re.search('访谈|对谈|采访',name) and not (part.get('interview_context') or part.get('content_type')=='full_interview'):
        return 0
    if any(name==k[2] for k in REWARDED):
        return 20 if any(re.search(words,part.get('title') or '') for _,words in TRACKS) else 0
    return max([0]+[10-i for i,(subject,words) in enumerate(TRACKS)
                    if re.search(subject,name) and re.search(words,part.get('title') or '')])


def auto_matches(options,catalog,sha,part,now):
    review=evidence(catalog,sha,part)
    if not review or not re.fullmatch('[a-f0-9]{64}',str(sha or '')):
        return []
    title=part.get('title') or ''
    if not title or re.search('AI生成|AI配音|人工智能合成',title,re.I):
        return []
    ranked=[]
    for option in options:
        if not option['opens_at']<=now<option['closes_at']:
            continue
        if option.get('min_duration_sec',0) > (part.get('duration_sec') or 0):
            continue
        name=option['topic_name']
        if any(key in review and val not in review[key] for key,val in
               [('approved_rules',option['rule_url']),('approved_topic_ids',option['topic_id'])]):
            continue
        score=content_score(name,part)
        if score:
            ranked.append((score,option))
    return [dict(option,approved_video_sha256=[sha],original_reviews={sha:review})
            for _,option in sorted(ranked,key=lambda x:(-x[0],x[1]['topic_id']))]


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
        details=reader('app.bilibili.com', '/x/topic/web/details/top',topic_id=topic_id,source='Web')
        topic=details.get('top_details',{}).get('topic_item',{})
        if row.get('managed_by')==AUTO:
            live=topic_card(dict(topic_id=topic_id,name=name),details,now)
            status=dict(card=live,status='active',name=name,topic_id=topic_id,mission_id=row['mission_id'])
            expected=auto_option(status,now)
            if (not expected or live['rule_url']!=row['rule_url']
                    or duration_sec<expected['min_duration_sec']):
                continue
        if topic.get('id') == topic_id and topic.get('name') == name:
            return dict(mission_id=row.get("mission_id"),original_sha256=sha256, copyright_requested=1, topic_id=topic_id, topic_name=name, rule_url=row['rule_url'],
                        opens_at=opens, closes_at=closes)
    return None


def select_topic(gh, sha256, duration_sec, now, part=None):
    part=dict(part or {},duration_sec=duration_sec)
    if not automatic_media_ok(part):
        return None
    catalog = json.loads(gh('GET', f'/contents/{CATALOG}?ref=main', raw=True, timeout=5))
    options=auto_matches(catalog.get('auto_topics',[]),catalog,sha256,part or {},now)
    campaigns=[row for row in catalog['campaigns'] if row.get('mission_id')]
    return resolve_topic(campaigns+options, sha256, duration_sec, now)


def append_topic_argument(cmd, topic, now=None):
    if topic and (now if now is not None else time.time()) < topic['closes_at']:
        digest=topic.get('original_sha256')
        if topic.get('copyright_requested')==1 and re.fullmatch(r'[a-f0-9]{64}',str(digest)):
            cmd.extend(('--topic-id',str(topic['topic_id']),'--original-sha256',digest))
            if topic.get('mission_id'):
                cmd.extend(('--mission-id',str(topic['mission_id']),'--topic-name',topic['topic_name']))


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
