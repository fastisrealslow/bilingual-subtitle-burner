"""Shared daily editing contract, used by rendering and the deployed uploader."""
import hashlib
import json
import math
import os
import re
from pathlib import Path
from urllib.parse import urlparse, parse_qs

VERSION = 2026090604
DURATION_POLICIES = {'legacy120': 120.0, 'reference_v1': 20.0}
CONTENT_POLICY = os.environ.get('LINYUAN_CONTENT_POLICY', 'reference_v1')
if CONTENT_POLICY not in DURATION_POLICIES:
    raise ValueError('Unknown LINYUAN_CONTENT_POLICY: ' + CONTENT_POLICY)
MIN_SECONDS = DURATION_POLICIES[CONTENT_POLICY]
TARGET_SECONDS = 180.0
# 2026-09-21: user explicitly replaced the universal 120s floor with the
# reference creator's complete short/medium/long formats. Legacy metadata
# retains its original contract; a short MP4 must declare the new policy.
DURATION_POLICY_VERSION = 2026092101


def content_format(seconds):
    return 'short_view' if seconds < 120 else 'complete_view' if seconds <= 330 else 'long_interview'


def duration_metadata(seconds):
    return dict(content_policy=CONTENT_POLICY, content_format=content_format(seconds),
                duration_policy_version=DURATION_POLICY_VERSION)
# 2026-09-09: user removed the mandatory model opinion-completeness review.
# This is a declared omission of that review, never a synthetic positive verdict.
MODEL_REVIEW_POLICY_VERSION = 2026090901


# Literal references only. Neither a subject mentioned in the source video
# nor a title alone constitutes evidence in the published excerpt.
_CLIP_TERMS = tuple("""
港股 美股 可转债 股息率 分红 估值 市盈率 现金流 毛利率 资产负债表
净利润 注册制 牛市 熊市 杠杆 满仓 仓位 垄断 护城河 核心资产
老龄化 老年人 医药 中药 中成药 医疗器械 眼科 牙科 老年病
白酒 茅台 五粮液 片仔癀 乳制品 券商 银行股 房地产 保险股
人工智能 机器人 互联网 手游 短剧 供大于求 消费不振 出生人口
市场竞争 竞争 现金 财务数据 净资产 产能过剩 龙头 股灾 利率 负债 房子
""".split())


def _clip_terms(text, title):
    terms = [term for term in _CLIP_TERMS if term in text
             and (term in title or (text.count(term) >= 2
                  and text.index(term) < len(text) * 0.8))]
    terms = [t for t in terms if not any(t in other and t != other for other in terms)]
    return sorted(terms, key=lambda t: (t not in title, -text.count(t), text.index(t)))


def clip_navigation(desc, title, part, directory):
    """Replace only an exact generated title echo with literal ASS bookmarks.

    Single continuous subtitle clock only. Never quote or paraphrase an ASR
    sentence, name a speaker, or infer a recording date from a timestamp.
    """
    names = part.get('subtitle_files')
    if (not title or not desc or desc.splitlines()[0] != title
            or not isinstance(names, list) or len(names) != 1
            or not isinstance(names[0], str) or not names[0].endswith('.ass')):
        return desc
    try:
        duration = float(part.get('duration_sec') or 0)
        if not math.isfinite(duration) or duration < 20:
            return desc
        base = Path(directory).resolve()
        path = (base / names[0]).resolve()
        if path.parent != base:
            return desc
        content = path.read_text(encoding='utf-8-sig')
        text = ass_dialogue_text(content)
        if not text or text_digest(text) != part.get('subtitle_text_sha256'):
            return desc
        terms = _clip_terms(text, title)
        marks = []
        previous = -1
        seen = set()
        for line in content.splitlines():
            if not line.startswith('Dialogue:'):
                continue
            fields = line.split(',', 9)
            if len(fields) != 10:
                return desc
            times = []
            for stamp in fields[1:3]:
                if not re.fullmatch(r'\d:[0-5]\d:[0-5]\d\.\d\d', stamp):
                    return desc
                h, m, s = stamp.split(':')
                times.append(3600 * int(h) + 60 * int(m) + float(s))
            start, end = times
            if start < previous or end <= start or end > duration + 0.5:
                return desc
            previous = start
            visible = ass_dialogue_text(line)
            hits = [t for t in terms if t not in seen and t in visible]
            if (hits and len(marks) < (2 if duration < 60 else 4) and start <= min(duration * 0.80, duration - 6)
                    and (not marks or int(start) - marks[-1][0] >= (8 if duration < 60 else 15))):
                chosen = min(hits, key=visible.index)
                marks.append((int(start), chosen))
                seen.add(chosen)
    except (ValueError, TypeError, OSError, OverflowError, RuntimeError):
        return desc
    if len(marks) < 2:
        return desc
    index = '\n'.join(f'{t//60:02}:{t%60:02}  {term}' for t, term in marks)
    result = index + desc[len(title):]
    return result if len(result.encode('utf-8')) <= 1800 else desc


def publication_tags(transcript, speaker='林园', existing=None, content_type=None, title=''):
    """Use clip evidence for topic tags; do not borrow a whole mother's topics."""
    text = re.sub(r'\s+', '', str(transcript or ''))
    tags = [speaker, '价值投资', '投资理念']
    topics = (
        ('财务分析', ('财务', '财报', '资产负债', '利润表')),
        ('长期持有', ('长期持有', '长期投资', '不卖', '不去卖', '没有想着去卖', '一直持有')),
        ('企业经营', ('企业', '生意', '经营', '公司')),
        ('现金流', ('现金流',)), ('分红', ('分红', '股息')),
        ('投资风险', ('风险', '亏损', '亏钱', '套住')),
        ('股票投资', ('股票', '股市', '资本市场')),
        ('行业研究', ('行业', '竞争', '市场份额', '垄断')),
        ('消费行业', ('消费', '白酒', '食品', '饮料')),
        ('医药行业', ('医药', '制药', '药品')),
        ('投资经历', ('八千块', '八千元', '入市', '进军股市')),
    )
    if content_type == 'full_interview':
        tags.append('完整访谈')
    if title:
        # Broad nouns can orient viewers within a clip but make poor search tags.
        tags.extend([term for term in _clip_terms(text, title)
                     if term not in {'房子', '竞争', '现金', '龙头', '老年人', '负债'}][:2])
    for tag, phrases in topics:
        if any(phrase in text for phrase in phrases):
            tags.append(tag)
    # Preserve additional source-supported editorial tags, normalize and cap.
    if isinstance(existing, str):
        existing = re.split(r'[,，]', existing)
    for tag in existing or []:
        if isinstance(tag, str):
            tag = tag.strip().strip('#')
            if 2 <= len(tag) <= 20 and tag in text and ',' not in tag:
                tags.append(tag)
    return list(dict.fromkeys(tags))[:8]


def model_review_skipped(review):
    return bool(isinstance(review,dict)
        and review.get('version')==VERSION
        and review.get('status')=='skipped'
        and review.get('review_protocol')=='model-review-disabled-v1'
        and review.get('model_review_policy_version')==MODEL_REVIEW_POLICY_VERSION
        and review.get('reason')=='user_disabled_model_completeness_review'
        and re.fullmatch(r'[0-9a-f]{64}',str(review.get('transcript_sha256','')))
        and not any(key in review for key in ('standalone_opening','complete_argument',
            'reasoning_present','natural_ending','requires_audio_review')))

# Editing inputs verified against the original cue boundaries. This permits
# one specific chronological omission, never publication or subtitle approval.
REVIEWED_OMISSION_RANGES = {
    '9dc2b7c6f82570984a52ccdff5c4a41a7595c0a129b1919df81d7539a266a345':
        ((938.6,1037.16),(1044.44,1121.16)),
}


def reviewed_omission_matches(source_sha, segments):
    expected=REVIEWED_OMISSION_RANGES.get(source_sha)
    actual=intervals(segments)
    return bool(expected and actual and len(actual)==len(expected)
                and all(abs(a-c)<.05 and abs(b-d)<.05
                        for (a,b),(c,d) in zip(actual,expected)))


def source_key(url):
    """A Bilibili collection page is a separate mother; tracking args are not."""
    parsed = urlparse(str(url or ''))
    if parsed.hostname in {'www.bilibili.com', 'bilibili.com', 'm.bilibili.com'}:
        match = re.search(r'/video/(BV[0-9A-Za-z]+)', parsed.path)
        if match:
            page = parse_qs(parsed.query).get('p', ['1'])[0]
            return match.group(1) + ':p' + str(int(page)) if page.isdigit() and int(page)>0 else str(url)
    return str(url or '').strip()


def intervals(segments):
    result=[]
    for row in segments or []:
        try:
            a,b=float(row['start']),float(row['end'])
        except (KeyError,TypeError,ValueError):
            return None
        if not math.isfinite(a+b) or a<0 or b<=a:
            return None
        result.append((a,b))
    return result or None


def source_version_error(meta, source_url, state):
    """Reject an unknown URL version before spending ASR/selection budget."""
    digest=meta.get('source_sha256')
    current=intervals(meta.get('segments'))
    if current is None and type(meta.get('duration_sec')) in (int,float) and meta['duration_sec']>0:
        current=[(0,float(meta['duration_sec']))]
    for info in state.get('published',{}).values():
        if not source_url or source_key(info.get('source_url'))!=source_key(source_url):continue
        for old in info.get('parts') or ([info] if info.get('bvid') else []):
            if old.get('status')=='skipped' or not old.get('bvid'):continue
            old_digest=old.get('source_sha256') or info.get('source_sha256')
            if digest and old_digest and digest!=old_digest:
                from source_timeline import related
                if not related(source_key(source_url),digest,old_digest,current,intervals(old.get('source_segments'))):
                    return '同一来源URL的母片内容哈希已改变，须核对旧段对应关系'
    return None


def verified_stock_ranges(inventory, digest, current_slug, now):
    """Get ranges already delivered from the same exact mother file."""
    if not digest:
        return []
    ranges=[]
    for artifact in inventory.get('artifacts',[]):
        if artifact.get('slug')==current_slug:
            continue
        if (artifact.get('expires_at') or '')<=now:
            continue
        for part in artifact.get('parts',[]):
            if part.get('status')=='verified' and part.get('source_sha256')==digest:
                previous=intervals(part.get('segments'))
                if previous:
                    ranges.append(sorted(previous))
    return ranges


def verified_stock_duplicate(candidate, previous_ranges):
    """Match the same excerpt even if ASR moves a boundary by a fraction of a second."""
    candidate=sorted(candidate)
    return bool(candidate) and any(
        len(candidate)==len(previous) and all(
            abs(a-c)<=.5 and abs(b-d)<=.5 for (a,b),(c,d) in zip(candidate,previous))
        for previous in previous_ranges)


def source_reuse_error(meta, source_url, state):
    """Permit different arguments from a mother only with usable old ranges.

    This is additional to audio/text/visual fingerprint deduplication. It never
    grants publication approval and refuses legacy receipts with unknown ranges.
    """
    current=intervals(meta.get('segments'))
    digest=meta.get('source_sha256')
    for info in state.get('published',{}).values():
        same_url=bool(source_url and source_key(info.get('source_url'))==source_key(source_url))
        parts=info.get('parts') or ([info] if info.get('bvid') else [])
        for old in parts:
            if old.get('status')=='skipped' or not old.get('bvid'):
                continue
            old_digest=old.get('source_sha256') or info.get('source_sha256')
            same_digest=bool(digest and old_digest==digest)
            if not same_url and not same_digest:
                continue
            previous=intervals(old.get('source_segments'))
            if not current or not previous:
                return '同源历史缺少可核对的起止段，不能确认是未用内容'
            if same_url and digest and old_digest and digest!=old_digest:
                from source_timeline import related
                if not related(source_key(source_url),digest,old_digest,current,previous):
                    return '同一来源URL的母片内容哈希已改变，须核对旧段对应关系'
            if any(min(b,d)-max(a,c)>.3 for a,b in current for c,d in previous):
                return '与已经发布的母片时间段重叠，保留其他完整观点'
    return None

# These are source-bound, manually confirmed ASR corruptions from the
# 2026-09-07 production artifact.  They are rejection evidence, not guessed
# rewrites: the offline recognizer must not silently turn them into fluent text.
ASR_CONTAMINATION_FRAGMENTS = (
    # Actual Qwen pilot ASS, run 34076248043: changing recognizer is not QA.
    '资本是足力的',
    '生产效率大大不提高',
    '乐视网肯定是因为见不迟',
    '那就我就我们就当时就就挣起来了',
    '哎印的印一段时间我就对了',
    '买了一个骗公司不挣钱的',
    '你买片公司万丈深渊',
    # 2026-09-07 qg12 re-render, verified from the delivered ASS files.
    # These exact fragments also quarantine the already-rendered MP4s before
    # FC can upload them at the next publication window.
    '不在半山药也在办三药以上',
    '收索掉投对经头',
    '因瑞达老板',
    '受到多体但是我们看他的',
    # 2026-09-07 ly-0907-894bf4, verified from the delivered ASS.  This
    # render crossed an interviewer sign-off into another question and also
    # contained speaker-name / idiom corruptions, so it is not one argument.
    '非常谢谢谢谢林园先生',
    '呃刘源先生',
    '平安化起',
    # 2026-09-07 ly-0907-d04876, verified from its real ASS.  Keep the
    # recognizer evidence unchanged and quarantine this exact corrupt render.
    '大部分万象前朝的那个投资总监',
    '现在的这个还子高',
    '甚至还要倾家账',
    '我没有犯的标准就连干这个事呢',
    '白度趋势',
    '我能挣钱我不会拉着你的',
    # 2026-09-07 ly-0907-f95a57, verified from the delivered ASS files.
    # Several parts begin mid-thought or contain unresolved number/term errors;
    # retain the recognizer output as rejection evidence instead of rewriting it.
    '你跟着里边肯定能赚钱不见得',
    '它不见代不见得',
    '那他总是这样',
    '新智生产力',
    '投老人口老龄化',
    '还是要就是企业的目的是为什么',
    '时好时候',
    '今天是有是投资的好时候',
    '有创8%的股息',
    '炒小炒心',
    '大概在115年16年的时候',
    # 2026-09-07 ly-0907-851152, verified from its delivered ASS files.
    # All accepted parts were static audio cards and the recognizer output
    # contains unresolved numbers/names or an incomplete ending.
    '我说细生说的',
    '实际上我是十0年前我们都在说这个事啊',
    '过去1年中国的老龄化比10年前是严重了很多',
    '这就是我我举了个中药的例',
    '大概是667岁',
    '那可不得了那我肯定是花大财',
    # 2026-09-07 ly-0907-a7f0a1, verified from both delivered ASS files.
    # The two audio cards also overlap by about 42 seconds; these fragments
    # preserve the separate ASR/standalone-ending reasons for rejecting them.
    '不不单纯是看书的股',
    '你这个股司不起来哪有钱去消费',
    '7块多是倒着来到15块牛市启动',
    '今天来的不是笨难',
    '你提戚过这怎么涨了这么高了你还跑虑听这',
    '大概的时件不是高位',
    '那无非是这三个',
)


def text_digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def transcript_integrity_error(text):
    compact = re.sub(r'\s+', '', str(text or ''))
    hit = next((fragment for fragment in ASR_CONTAMINATION_FRAGMENTS
                if fragment in compact), None)
    if hit:
        return f'实际字幕含已确认的CPU ASR污染片段「{hit}」，须听辨或更换选段'
    # A repeated subject is simultaneously larger than and a fraction
    # of the same denominator. Do not choose which clause the speaker meant.
    if re.search(r'(?<![不没非])(?P<a>需求量?|供给量?|供应量?)(?:远远|远)?大于'
                 r'(?P<b>需求量?|供给量?|供应量?)[，,、。]?(?:甚至|而且|也就是说)'
                 r'(?P=a)(?:是|只是|仅是|正是|只有){1,2}(?P=b)的(?:一个|个)?零头',compact):
        return '供需原话存在相反的数量关系，须更换独立选段'
    return None


def ass_dialogue_text(content):
    """Return the exact visible dialogue text from an ASS file.

    The uploader uses this to inspect the rendered subtitle payload instead of
    trusting a boolean in meta.json.
    """
    rows = []
    for line in str(content or '').splitlines():
        if not line.startswith('Dialogue:'):
            continue
        fields = line.split(',', 9)
        if len(fields) != 10:
            continue
        visible = re.sub(r'\{[^}]*\}', '', fields[9])
        rows.append(visible.replace(r'\N', '').replace(r'\n', ''))
    return re.sub(r'\s+', '', ''.join(rows))


def subtitle_files_text(base_dir, names):
    base = Path(base_dir)
    texts = []
    for name in names or []:
        path = base / str(name)
        if not path.is_file() or path.resolve().parent != base.resolve():
            raise ValueError('实际字幕文件缺失或路径非法')
        texts.append(ass_dialogue_text(path.read_text(encoding='utf-8-sig')))
    return ''.join(texts)


def plan_identity(cues, target_seconds):
    return text_digest(json.dumps({'version': VERSION, 'target': target_seconds,
                                   'content_policy': CONTENT_POLICY, 'min_seconds': MIN_SECONDS,
                                   'cues': cues}, ensure_ascii=False, sort_keys=True))


def range_seconds(cues, pick):
    a, b = pick['start'], pick['end']
    if type(a) is not int or type(b) is not int or not 0 <= a <= b < len(cues):
        raise ValueError('选段必须使用有效的0起始字幕序号')
    duration = float(cues[b]['end']) - float(cues[a]['start'])
    if not math.isfinite(duration) or duration < MIN_SECONDS:
        raise ValueError(f'完整观点不足{MIN_SECONDS:g}秒，换段或补足同一观点上下文，禁止短摘句凑数')
    return duration


def review_error(review):
    if model_review_skipped(review):
        return None
    if not isinstance(review, dict) or review.get('version') != VERSION:
        return '缺少新版完整观点验收'
    for field in ('standalone_opening', 'complete_argument', 'reasoning_present', 'natural_ending'):
        if review.get(field) is not True:
            return '完整观点验收未通过：' + field
    if review.get('requires_audio_review') is not False:
        return '原话存在影响观点的识别歧义，须听辨或更换素材'
    if not review.get('transcript_sha256') or not review.get('summary'):
        return '缺少完整观点文本指纹和内容摘要'
    summary = re.sub(r'[^0-9A-Za-z\u4e00-\u9fff]+', '', str(review['summary']))
    if summary in {'主题理由和结论', '主题理由结论'}:
        return '完整观点摘要仍是字段占位文案，未实际核对内容'
    return None


def title_attribution_error(title):
    if re.search(r'^(?:股神)?林园[：:](?:也看到一些机构|和零售价)',str(title or '')):
        return '已核对的采访者引导语或缺少前文的价格片段，不能作为独立标题'
    if re.search(r'请问|请教您|您(?:觉得|认为|如何|有没有|能不能)|你也聊聊|然后大家现在觉得|(?:和|跟)我们分享一下',str(title or '')):
        return '标题引用了采访者提问，不能署为嘉宾本人观点'
    return None


def source_attribution_error(source_sha, speaker):
    if speaker != '林园':return None
    return {
        '87e4dcea6b1292f184edb15188c38c4075a4fa94fc1b272ac2fc385f862faff1':
            '已核对该源为王红谈林园，不能作为林园本人原声发布',
        '986f27e2b949037caa9f80b0661812c86ea3fb4ed6f6d3e2bedfe65c0fc08d06':
            '已核对 #902 原始转写：第三方引用旧访谈讲解股价与估值，不能将解说署为林园本人原声',
    }.get(source_sha)


def framing_hold(meta):
    if meta.get('source_sha256') == '67c0d5e27e2fcfaeb6d9c029baf39c16bf2e1b9dea1cf5bd4e2099b1d5df14d0':
        return '原片声音待核实，暂停同源自动发布'
    size = meta.get('resolution') or {}
    if meta.get('render_mode') in ('direct','crop','delogo','crop_delogo'):
        w,h = size.get('width'),size.get('height')
        if isinstance(w,(int,float)) and isinstance(h,(int,float)) and h>0 and w>2.1*h:
            return '横屏裁切过宽，须重新取景并核验头顶余量'


def metadata_error(meta, actual_seconds=None):
    hold = framing_hold(meta)
    if hold:
        return hold
    # Actual final pixels at ~120.8s retain the moving red source wordmark.
    # These two exact files were manually checked; other clips from the same
    # mother remain eligible. Re-rendering still needs every normal media gate.
    if (meta.get('fingerprints') or {}).get('sha256') in {
            '1bb0d11ecff2e072f19e2817d55daf4e0deede035167a1e16dc0737439d4ff05',
            'edf7eeeabc0ab08b8d1b38c2082fd5ad3ef9e713707324271f8ba4c820f13127'}:
        return '实际画面复核发现红色来源水印残留，须避开水印重新取景；旧通过记录不可复用'
    source_error=source_attribution_error(meta.get('source_sha256'),meta.get('speaker'))
    if source_error:return source_error
    attribution=title_attribution_error(meta.get('title'))
    if attribution:return attribution
    try:
        duration = float(meta.get('duration_sec', 0))
        policy = meta.get('content_policy', 'legacy120')
        if policy not in DURATION_POLICIES:
            return '未知成片时长策略，不能跳过时长验收'
        minimum = DURATION_POLICIES[policy]
        if not math.isfinite(duration) or duration < minimum:
            return f'成片不足{minimum:g}秒，不符合声明的完整内容策略'
        if policy == 'reference_v1' and (
                meta.get('duration_policy_version') != DURATION_POLICY_VERSION
                or meta.get('content_format') != content_format(duration)):
            return '短观点/完整观点/长访谈格式证明与实际时长不符'
        if actual_seconds is not None:
            actual = float(actual_seconds)
            if not math.isfinite(actual) or actual < minimum:
                return f'实际MP4不足{minimum:g}秒，拒绝用元数据冒充合格成片'
            if abs(actual - duration) > 1.0:
                return '实际MP4时长与验收记录不一致'
        segments = meta.get('segments') or []
        if len(segments) != 1:
            review=meta.get('editorial_review') or {}
            if (not reviewed_omission_matches(meta.get('source_sha256'),segments)
                    or review.get('review_protocol')!=3
                    or review.get('omission_preserves_meaning') is not True
                    or review.get('omitted_is_parenthetical') is not True
                    or not review.get('omitted_text_sha256')):
                return '日常观点片须来自一个完整论述；删去插语须有原片范围和独立语义复核'
        source_duration = sum(float(s['end'])-float(s['start']) for s in segments)
        if abs(source_duration - duration) > 1.0:
            return '源选段与成片时长不一致，禁止补空白、重复或变速凑时长'
    except (TypeError, ValueError, KeyError):
        return '成片或源选段时长无效'
    return review_error(meta.get('editorial_review'))
