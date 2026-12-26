"""One theme per publication across the upload, episode and comment paths."""
import hashlib
import json
import os
import re
import time

from audience_copy import publication_description

OWNER_MID = 275211725
BV = re.compile(r'BV[a-zA-Z0-9]{10}')
REGISTRY = 'linyuan/.automation/managed_collections.json'
THEME_SOURCE = 'editorial-theme:'
THEMES = (
    ('field-story', '现场故事', '收录林园的现场问答和完整讲述。', None),
    ('consumer-health', '白酒、消费与医药', '林园谈白酒、消费需求和医药行业。',
     re.compile(r'茅台|五粮液|白酒|消费|嘴巴经济|医药|制药|牙科|眼科|片仔癀|同仁堂|牛磺酸')),
    ('valuation-market', '市场、估值与可转债', '林园谈市场周期、估值和可转债。',
     re.compile(r'可转债|估值|市盈率|\bPE\b|港股|牛市|熊市|牛熊|低估|泡沫|核心资产', re.I)),
    ('business', '企业与商业模式', '林园谈好生意、行业龙头和企业竞争优势。',
     re.compile(r'商业模式|好生意|好公司|行业龙头|垄断|寡头|竞争优势|财务数据|盈利能力|供求|供需')),
    ('investing', '投资方法与风控', '林园谈选股、持有、仓位和风险管理。',
     re.compile(r'杠杆|选股|仓位|风控|承受力|风险|复利|持有|投资原则|投资方法|能力圈|归零|超额收益')),
)


def theme_for(part):
    if part.get('editorial_profile') == 'field-story-v1' or part.get('column') == 'field-dialogue-v1':
        return 'field-story'
    nav = part.get('navigation') or {}
    if nav.get('version') == 1 and nav.get('theme') in NAMES:
        return nav['theme']
    title = str(part.get('title') or '')
    return next((key for key, _, _, pattern in THEMES if pattern and pattern.search(title)), None)


NAMES = {key: '林园｜' + name for key, name, _, _ in THEMES}
# Additional signals apply only to new publications, never reclassify old receipts.
EXTRA = (
    ('valuation-market', r'行情|市场周期|股市|指数|股价|红利股|股息率|利率|大盘|A股|美股|黄金价格'),
    ('consumer-health', r'消费|食品|酒价|饮料|中药|牛黄|医院|医疗|养老|药品|胰岛素|调味品|人口老龄化'),
    ('business', r'行业|公司|企业|产品|产业|生意|经营|产能|成本|利润|竞争|芯片|需求|汽车|房地产企业|缺货'),
    ('investing', r'黄金|资产|财富|投资|持仓|房子|买入|卖出|赚钱|亏损|股票|回报|机会|基金|分红'),
)


def choose(part, marks):
    category = theme_for(part)
    if category:
        return category
    for text in (part['title'], ' '.join(m['content'] for m in marks),
                 ' '.join(part.get('tags') or [])):
        for key, pattern in EXTRA:
            if re.search(pattern, text):
                return key
        category = theme_for({'title': text})
        if category:
            return category
    return None


def binding_for(registry, theme):
    if (registry.get('owner_mid') != OWNER_MID or registry.get('version') != 1
            or theme not in NAMES):
        return None
    source = THEME_SOURCE + theme
    key = hashlib.sha256(source.encode()).hexdigest()[:20]
    binding = registry['collections'].get(key) or {}
    sid = binding.get('season_id')
    if (binding.get('source_url') == source and binding.get('slug') == 'theme-' + theme
            and binding.get('status') == 'verified' and type(sid) is int and sid > 0
            and isinstance(binding.get('bvids'), list) and binding['bvids']):
        return binding


def _terms(title):
    return {s[i:i+2] for s in re.findall(r'[\w]{2,}', title.replace('林园', ''))
            for i in range(len(s)-1)}


def label(title):
    short = re.sub(r'^林园[：:｜\s]+', '', title).strip()
    if (not short or len(short) > 80 or re.search(
            r'[\r\n#@<>]|https?[:：]|www\.|BV\w{10}|[a-z0-9]\.[a-z]{2,}', short, re.I)):
        return ''
    try:
        return short if publication_description(short) == short else ''
    except ValueError:
        return ''


def member(video, bvid, sid):
    return (video.get('bvid') == bvid and video.get('state') == 0
            and (video.get('owner') or {}).get('mid') == OWNER_MID
            and (video.get('ugc_season') or {}).get('id') == sid
            and len(video.get('pages') or []) == 1 and video.get('cid')
            and video['pages'][0].get('cid') == video['cid'])


def public_video(bvid):
    import requests
    if not BV.fullmatch(bvid):
        return {}
    with requests.Session() as session:
        # Use the existing uploader session only for the fixed public view endpoint.
        cookie = os.environ.get('BILIBILI_COOKIES', '')
        if cookie:
            for row in json.loads(cookie.lstrip('\ufeff'))['cookie_info']['cookies']:
                session.cookies.set(row['name'], row['value'], domain='.bilibili.com')
        session.headers.update({'Referer': 'https://member.bilibili.com/',
                                'Origin': 'https://member.bilibili.com', 'User-Agent': 'Mozilla/5.0'})
        r = session.get('https://api.bilibili.com/x/web-interface/view',
                        params={'bvid': bvid}, timeout=3, allow_redirects=False)
        if r.status_code != 200:
            return {}
        data = r.json()
        return (data.get('data') or {}) if data.get('code') == 0 else {}


def targets(state, binding, title, marks, lookup, exclude=None, *, column=None):
    ids = set(binding['bvids'])
    terms = _terms(title + ' ' + ' '.join(m['content'] for m in marks))
    ranked = {}
    for release in state['published'].values():
        for p in release.get('parts') or []:
            b = p.get('bvid')
            name = p.get('title') or ''
            if (b in ids and BV.fullmatch(b) and b != exclude and p.get('status') == 'published'
                    and name and name != title and type(p.get('ts')) in (int, float)):
                same_column = column == 'field-dialogue-v1' and p.get('column') == column
                ranked[b] = (same_column, len(terms & _terms(name)), p['ts'])
    results = []
    deadline = time.monotonic()+7
    for b in sorted(ranked, key=ranked.get, reverse=True)[:5]:
        if time.monotonic() > deadline:
            break
        try:
            v = lookup(b)
            if not member(v, b, binding['season_id']) or v['title'] == title:
                continue
            name = label(v['title'])
            if name and all(r['title'] != name for r in results):
                results.append(dict(bvid=b, title=name))
                if len(results) == 2:
                    break
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    return results


def url(bvid):
    return 'https://www.bilibili.com/video/' + bvid + '/'


def prepare(desc, title, part, marks, state, read_registry, lookup=public_video):
    """Fail independently of the upload lease if readers or the platform are down."""
    nav = dict(version=1, marks=marks, targets=[], theme=None)
    if part.get('column') == 'field-dialogue-v1':
        nav['column'] = part['column']
        # Retain the initial contiguous time index, including official activity prefixes.
        if '现场对话' not in desc and len(desc.encode('utf8')) <= 1790:
            desc = desc.rstrip() + '\n\n现场对话 · 林园'
    try:
        nav['theme'] = theme = choose(dict(part, title=title), marks)
        if not theme:
            return desc, nav
        binding = binding_for(read_registry(), theme)
        if not binding:
            return desc, nav
        nav['season_id'] = binding['season_id']
        output = desc
        for row in targets(state, binding, title, marks, lookup, column=nav.get('column')):
            if row['bvid'] in desc:
                continue
            header = '' if nav['targets'] else '\n\n同系列推荐 · ' + NAMES[theme]
            candidate = output + header + '\n' + row['title'] + '\n' + url(row['bvid'])
            if len(candidate.encode('utf-8')) <= 1850 and publication_description(candidate) == candidate:
                output = candidate
                nav['targets'].append(row)
        return output, nav
    except Exception:
        nav.update(targets=[], lookup_failed=True)
        return desc, nav


def registry_reader(gh):
    return json.loads(gh('GET', '/contents/' + REGISTRY + '?ref=main', raw=True, timeout=3))


def uploaded_ids(output, desc):
    """The CLI can echo --desc. Its recommendations are never upload receipts."""
    return set(BV.findall(output)) - set(BV.findall(desc))


def for_upload(desc, title, part, directory, state, read_registry, lookup=public_video):
    import clip_index
    import editorial_policy as editorial
    # Preserve any existing index, otherwise prefer the full subtitle timeline.
    indexed, marks = clip_index.build(desc, title, part, directory)
    if not marks and not re.search(r'(?m)^\s*\d+[:：]\d', desc):
        fallback = editorial.clip_navigation(desc, title, part, directory)
        if fallback != desc:
            indexed, marks = clip_index.build(fallback, title, part, directory)
    return prepare(indexed, title, part, marks, state, read_registry, lookup)
