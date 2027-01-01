# -*- coding: utf-8 -*-
"""林园流水线，共用库存、调度和发布逻辑。

默认由 GitHub Actions 运行，阿里云 FC 已停用。历史函数入口及协议仅用于兼容。
日常补库按未来十四天的待发档位进行，发布时仍独立核验时段、内容和回执。
"""
import difflib
import io
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

# Repo scripts load index from linyuan/fc; deployed ZIP modules sit together.
if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import editorial_policy as editorial
import retired_mothers as retired
import publishing_experiment as experiment
import dialogue_policy as dialogue
import experiment_observation_dispatch as observation_clock
import upload_recovery
import fc_cost_policy
import upload_transport
import publish_clock
import inventory_targets
import week_reserve

log = logging.getLogger()
log.setLevel(logging.INFO)

REPO = "fastisrealslow/bilingual-subtitle-burner"
API = f"https://api.github.com/repos/{REPO}"
WF_PRODUCE = "linyuan-produce-cn.yml"
DATA_JSON = "linyuan/dashboard/data.json"
RELEASE_TAG = "staging"
DELIVERY_RELEASE_TAG = "deliver"

MIN_DUR, MAX_DUR = int(editorial.MIN_SECONDS), 5400
# 竞品号：监控但不抄（视频在 data.json 供分析，选片/出片时跳过，2026-08-29）
COMPETITOR_AUTHORS = {"园园滚雪球"}
MAX_PER_DAY = 10                         # Historical name: per-pass target, NOT an aggregate daily spend cap.
MAX_PUBLISH_PER_DAY = 4                  # 三个原时段 + 每天14点一条横屏
REQUIRED_TREATMENT_SINCE = '2026-11-15'  # Ordinary fallback cannot consume either required daily T slot.
TARGET_READY_RESERVE = 12
TARGET_LANDSCAPE_RESERVE = 2
TARGET_PORTRAIT_RESERVE = TARGET_READY_RESERVE - TARGET_LANDSCAPE_RESERVE
QUALITY_REPROCESS_REVISION = 2026091304
MAX_ACTIVE_SOURCES = 6
MAX_EXPERIMENT_DURATION_PROBES_PER_DAY = 2
SOURCE_INVENTORY_KEY = 'linyuan/.automation/source_inventory.json'
DISPATCH_LEASE_KEY = 'linyuan/.automation/pipeline_lease.json'
# User's 2026-09-06 request excludes the old batch from today's new six.
# Historical totals remain intact. Only these named, individually reviewed
# outputs may use the separate, expiring six-slot allowance.
FRESH_SIX_DATE = "2026-09-06"
LONG_SIX_SLUGS = {f"ly-long-six-0906-{n:02d}" for n in range(1, 10)}
FRESH_SIX_SLUGS = {f"ly-fresh-six-0906-{n:02d}" for n in range(1, 10)} | LONG_SIX_SLUGS
HIDDEN_SHORT_SIX_BVIDS = {"BV1ZGbs6GEdZ","BV16Gbs6GEgv","BV1Zjbs6zEB2",
                        "BV1Zjbs6zELR","BV1Bjbs6zEAm","BV1ojbs6zE5K"}
# Six reviewed long outputs; immutable run IDs and actual-file hashes below.
FRESH_SIX_APPROVED = {
    "ba60c79cfbd8b20d940cf647d8ead19c0715d22658a2553091b7290a8e4a51ae": {
        "slug": "ly-long-six-0906-07",
        "source_url": "https://www.bilibili.com/video/BV1ADetzQEuE",
        "review": "Actual complete MP4 decode, source-conserving subtitle groups, rendered frames and covers reviewed. Continuous 120+ second argument; live target, full-face, QR and black-region gates passed. Narrow source-supported ASR corrections retain original raw evidence.",
        "part_index": 0,
        "artifact_name": "long-six-0906-reviewed-p1",
        "final": "final_1.mp4",
        "cover": "cover_1.jpg",
        "title": "林园：这个时候我更要强调不卖",
        "render_mode": "live_video_card",
        "duration_sec": 135.621333,
        "run_id": 34038895681
    },
    "17a8bb2b1e480ce5da154c9e0283707f4c075333fb3657448950d6896fb91ced": {
        "slug": "ly-long-six-0906-09",
        "source_url": "https://www.bilibili.com/video/BV1ADetzQEuE",
        "review": "Actual complete MP4 decode, source-conserving subtitle groups, rendered frames and covers reviewed. Continuous 120+ second argument; live target, full-face, QR and black-region gates passed. Narrow source-supported ASR corrections retain original raw evidence.",
        "part_index": 0,
        "artifact_name": "long-six-0906-reviewed-p2",
        "final": "final_2.mp4",
        "cover": "cover_2.jpg",
        "title": "林园：我们认为有价值的公司是可以入场的",
        "render_mode": "live_video_card",
        "duration_sec": 165.541333,
        "run_id": 34039301459
    },
    "6b983beffc2e3d93ca3706a4918ad0e7e030fa3713ff4a604372f9db076e3178": {
        "slug": "ly-long-six-0906-06",
        "source_url": "https://www.bilibili.com/video/BV1ADetzQEuE",
        "review": "Actual complete MP4 decode, source-conserving subtitle groups, rendered frames and covers reviewed. Continuous 120+ second argument; live target, full-face, QR and black-region gates passed. Narrow source-supported ASR corrections retain original raw evidence.",
        "part_index": 0,
        "artifact_name": "long-six-0906-reviewed-p3",
        "final": "final_3.mp4",
        "cover": "cover_3.jpg",
        "title": "林园：中成药实际上也在创新，市场会非常大",
        "render_mode": "live_video_card",
        "duration_sec": 124.421333,
        "run_id": 34039434560
    },
    "99c471a77855c33859444d96891734092862d4ba4d22448698c72715c3b8686f": {
        "slug": "ly-long-six-0906-09",
        "source_url": "https://www.bilibili.com/video/BV1ADetzQEuE",
        "review": "Actual complete MP4 decode, source-conserving subtitle groups, rendered frames and covers reviewed. Continuous 120+ second argument; live target, full-face, QR and black-region gates passed. Narrow source-supported ASR corrections retain original raw evidence.",
        "part_index": 1,
        "artifact_name": "long-six-0906-reviewed-p4",
        "final": "final_4.mp4",
        "cover": "cover_4.jpg",
        "title": "林园：现在的公司成为龙头的概率并不大",
        "render_mode": "live_video_card",
        "duration_sec": 155.941333,
        "run_id": 34039301459
    },
    "f98dd9b43afa9768f445eac518cf551decb9e7ee6e6043400abf30767090e9b0": {
        "slug": "ly-long-six-0906-08",
        "source_url": "https://www.bilibili.com/video/BV1ADetzQEuE",
        "review": "Actual complete MP4 decode, source-conserving subtitle groups, rendered frames and covers reviewed. Continuous 120+ second argument; live target, full-face, QR and black-region gates passed. Narrow source-supported ASR corrections retain original raw evidence.",
        "part_index": 0,
        "artifact_name": "long-six-0906-reviewed-p5",
        "final": "final_5.mp4",
        "cover": "cover_5.jpg",
        "title": "林园：人口的下降会对白酒有影响",
        "render_mode": "live_video_card",
        "duration_sec": 131.454362,
        "run_id": 34037860686
    },
    "0f9fc57ac3398d11f3ef3b7068631c147460c78e3a8e9efdefb9f979b91829ff": {
        "slug": "ly-long-six-0906-07",
        "source_url": "https://www.bilibili.com/video/BV1ADetzQEuE",
        "review": "Actual complete MP4 decode, source-conserving subtitle groups, rendered frames and covers reviewed. Continuous 120+ second argument; live target, full-face, QR and black-region gates passed. Narrow source-supported ASR corrections retain original raw evidence.",
        "part_index": 1,
        "artifact_name": "long-six-0906-reviewed-p6",
        "final": "final_6.mp4",
        "cover": "cover_6.jpg",
        "title": "林园：炒作和投资的本质区别",
        "render_mode": "live_video_card",
        "duration_sec": 167.221333,
        "run_id": 34038895681
    }
}


def fresh_six_counter(slug):
    return 'replacement_six' if slug in LONG_SIX_SLUGS else 'fresh_six'


def fresh_six_budget(daily, slug, today):
    if today != FRESH_SIX_DATE or slug not in FRESH_SIX_SLUGS:
        return None
    return daily.setdefault(fresh_six_counter(slug), {"date": FRESH_SIX_DATE, "count": 0,
        "live_video_count": 0, "audio_card_count": 0,
        "reason": ("用户已隐藏短六条，明确要求重做并发布六条2～3分钟完整观点；历史保留"
                   if slug in LONG_SIX_SLUGS else "用户要求旧批次不计入今天新六条；历史实际总数保留")})


def replacement_comparison_state(st, meta, slug):
    """Only reviewed replacement hashes may supersede the six user-hidden shorts."""
    approved=FRESH_SIX_APPROVED.get((meta.get('fingerprints') or {}).get('sha256')) or {}
    if slug not in LONG_SIX_SLUGS or approved.get('slug') != slug:
        return st
    published={}
    for old_slug,info in (st.get('published') or {}).items():
        parts=info.get('parts') or []
        if parts:
            retained=[p for p in parts if p.get('bvid') not in HIDDEN_SHORT_SIX_BVIDS]
            if retained:
                published[old_slug]={**info,'parts':retained}
        elif info.get('bvid') not in HIDDEN_SHORT_SIX_BVIDS:
            published[old_slug]=info
    return {**st,'published':published}


def final_live_identity_error(meta):
    if meta.get('render_mode') != 'live_video_card':
        return None
    proof=meta.get('final_live_identity') or {}
    same={n for n in proof.get('same_person_frames',[]) if type(n) is int and 1<=n<=6}
    try:
        confidence=float(proof.get('confidence') or 0)
    except (ValueError,TypeError):
        confidence=0
    if (proof.get('speaker')!='林园' or proof.get('sample_count')!=6
            or len(same)<5 or confidence<.75 or proof.get('watermark_texts')):
        return '实际动态窗口缺少林园本人及台标复检'
    context=meta.get('interview_context')
    if context or proof.get('sampling_scope')=='verified_guest_turns':
        try:
            frames=context['frames'];roles=context['roles'];cursor=0
            counts={'guest':0,'participant':0,'source_illustration':0,'editorial_card':0}
            for row in roles:
                if row['start_frame']!=cursor or row['end_frame']<=cursor:raise ValueError()
                counts[row['role']]+=row['end_frame']-cursor;cursor=row['end_frame']
            times=context['target_sample_times']
            fps=frames/context['encoded_duration']
            version=context['mode']
            if version=='verified_interview_context_v2':
                illustrated=context.get('reformatted_illustration_frames',0)
                if not 0<=context.get('replaced_source_illustration_frames',0)<=counts['editorial_card']:
                    raise ValueError()
                if (context['source_timeline_preserved'] is not True
                        or context['source_frames_preserved'] is not (counts['editorial_card']+illustrated==0)
                        or context['editorial_card_frames']!=counts['editorial_card']
                        or context['graphics_profile_source_sha256']!=meta.get('source_sha256')):raise ValueError()
                cards=context['editorial_cards']
                spans=[(r['start_frame'],r['end_frame']) for r in roles if r['role']=='editorial_card']
                if [(r['start_frame'],r['end_frame']) for r in cards]!=spans:raise ValueError()
                if illustrated:
                    spans=[(r['start_frame'],r['end_frame']) for r in roles if r['role']=='source_illustration']
                    shown=[(r['start_frame'],r['end_frame']) for r in context['illustration_cards']]
                    if (len(set(shown))!=len(shown) or any(span not in spans for span in shown)
                            or sum(b-a for a,b in shown)!=illustrated):raise ValueError()
            elif version!='verified_interview_context_v1' or context['source_frames_preserved'] is not True or counts['editorial_card']:
                raise ValueError()
            if (context['passed'] is not True
                    or cursor!=frames or context['decoded_frames']!=frames or context['encoded_frames']!=frames
                    or counts['guest']!=context['matched_frames'] or counts['participant']!=context['other_face_frames']
                    or counts['source_illustration']!=context['context_picture_frames']
                    or context['context_picture_frames']+context.get('replaced_source_illustration_frames',0)!=context['no_face_frames']+context['unmatched_detection_frames']
                    or (counts['guest']+counts['participant'])/frames<.7
                    or context['source_sha256']!=meta.get('source_sha256')
                    or proof.get('sampling_scope')!='verified_guest_turns'
                    or proof.get('sample_times')!=times or len(times)!=6
                    or abs(context['encoded_duration']-float(meta['duration_sec']))>.15):raise ValueError()
            for t in times:
                if not any(r['role']=='guest' and r['start_frame']<=int(t*fps)<r['end_frame'] for r in roles):
                    raise ValueError()
        except (TypeError,KeyError,ValueError,ZeroDivisionError):
            return '访谈逐帧人物/资料画面记录不完整，不能用挑选的人脸帧替代整段核验'
    return None


def fresh_six_review_error(meta, video, slug, source_url):
    import hashlib
    sha = (meta.get("fingerprints") or {}).get("sha256")
    approved = FRESH_SIX_APPROVED.get(sha) or {}
    if approved.get("slug") != slug or approved.get("source_url") != source_url:
        return "本次新六条尚无逐条实际MP4验收记录"
    error=final_live_identity_error(meta)
    if error:
        return error
    digest = hashlib.sha256()
    with Path(video).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != sha:
        return "实际MP4与已验收文件哈希不一致"
    return None

PENDING_LIMIT = 24                        # 2026-09-05：允许 8-10 条安全库存；发布仍保持每日 3 条上限
                                          # 2026-09-02 由 10 提到 15：MAX_PER_DAY=7 时一次调度就可能触顶，
                                          # 导致次日调度被永久卡住
MAX_ATTEMPTS = 24                        # 2026-09-05：扩大候选尝试池；质量门禁失败不消耗有效产能
DELAY_LADDER = [5, 8, 11]                # B站定时发布阶梯（必须 >4h）
SAME_VIDEO_COOLDOWN = 48 * 3600          # 同源冷却：同一场会切片不能连发
TOPIC_COOLDOWN = 14 * 24 * 3600          # 相同观点两周内不再发，防标题农场观感
MIN_SHORT_EDGE = 480
PRODUCTION_RULES_VERSION = 2026090604   # final-window target identity + bounded isolated parts
QUALITY_GATE_VERSION = 12                # v12 读取真实ASS并校验文本哈希/已确认ASR污染
VISUAL_STANDARD_VERSION = 3
COVER_STANDARD_VERSION = 4
TITLE_ASR_BLACKLIST = ("手财", "一定折")
# 用户已明确要求：下列两批在新版真实样片验收前不得继续投稿。
# 这是发布端的精确熔断，不改历史回执，也不影响其他正常素材。
REVIEW_PAUSED_SLUGS = {
    "ly-1101-97d659",  # Run 49022695847: the title changes purchase duration into holding time.
    "ly-1031-13b1da",  # Run 49021489505: unresolved caption at source 278.04s.
    "ly-1103-e5209c",  # Run 49016171606: disputed spoken term at source 161s.
    "ly-1031-a3d074",  # Run 49015193003: subtitle conflicts with the original at 4.16s.
    "ly-1114-0b3b2c",  # Run 49016405479: title mixes quotes and final speech is cut off.
    "ly-1123-d4e5e1",  # Run 49019002295: title conflicts with adjacent supply and demand statements.
    "ly-1107-8fda18",  # Run 49014642124: drifting account text on both final videos.
    "ly-0912-5dc339-stable-crop-portrait",  # Actual 807 sheets retain source text at the live-window bottom.
    "ly-0911-171705",  # Confirmed blue-background portrait crop; remaining parts quarantined.
    "ly-0907-aba5c6",  # Actual ASS has truncated clauses and corrupt names/numbers in both live parts.
    "ly-0907-f95a57",  # Actual ASS: wrong financial terms and incomplete standalone openings.
    "ly-0904-f47739", "ly-parity-v3-14-0905", "ly-fresh-six-0906-05",
                       # run34074613911 final_3: actual ASS contains many
                       # unintelligible words despite a positive LLM review.
                       "ly-0907-d04876"}
REJECT_REFILL_LIMIT = 10                 # 2026-09-05：质量淘汰立即换候选，直到找到合格库存或达到安全上限
TID, COPYRIGHT = 207, 3                  # 财经商业 / 未选择声明；不代表自制或取得授权

# 搜索噪音：标题命中即排除
# - 「虎林园」「东北虎林园」是老虎公园，不是林园本人
# - 「林园群」是人名「林园群」，不是投资人林园
# - 「横道河子」是东北虎产地
# - 「二埋汰」是东北虎网红名
NOISE = re.compile(r"虎林园|东北虎|横道河子|二埋汰|林园群|周瑜|雕像|泼漆|通报")
# AI 问答噪音：不是林园本人视频，是「网友问 AI 得到的回答」（2026-08-31 元宝问答混入）
AI_NOISE = re.compile(r"问了下|问一下|元宝|豆包|DeepSeek|deepseek|文心一言|通义千问|ChatGPT|Kimi|kimi|AI回答|AI问答|AI解读|"
    r"(?i:AI|人工智能)\s*(?:模拟|拟声|合成|克隆|生成)(?:的|[:：])?\s*林园|"
    r"[\[【（(]\s*(?i:AI|人工智能)\s*(?:模拟|拟声|合成|克隆|生成)\s*[\]】）)]")

# B站源「机构白名单」（与 monitor_v2.py/stage_and_dispatch.py 保持一致）：
# 只保留明确的一手机构/官方号，其余二创个人号全排除。
# 「完整原片」识别（2026-08-27 重构）：不认作者、认内容形态。
# 真相：微博 764 条里官方媒体仅 12 条、B站 141 条里机构仅 8 条，纯一手撑不起每天 5 条。
# 改为按内容判断——「完整原片」（完整访谈/发言/直播/实录，哪怕自媒体转发）收，
# 「剪辑二创」（金句/观点/碎片/标题党）拒。
FULL_TITLE_PAT = re.compile(
    r"完整|全纪录|全记录|访谈|实录|直播|演讲|全程|发言|现场|对话|采访|股东会|路演|专访|"
    r"投资者交流|交流视频(?:\s*全网首发)?\s*$|圆桌会议|讲座|全集")
CLIP_TITLE_PAT = re.compile(
    r"金句|十大观点|秘诀|股神|曝光|惊人|精华|速看|语录|震撼|必看|揭秘|真相|名场面|划重点|一分钟|三分钟|解读|盘点|总结|五大|几条|个方法|条铁律")

# “标题里出现林园”不等于“视频里的人是林园”。2026-09-03 的坏样本
# 「林园也这样看！」实际全片是另一位戴眼镜的男性，却被默认 speaker=林园，
# 最终连标题和封面都被错误归因。调度层先要求标题能证明这是本人发言；下载后
# produce_cn.py 还会用参考照做多帧人物复核，形成第二道闸门。
THIRD_PARTY_TITLE_PAT = re.compile(
    r"林园(?:好友|朋友|客户|粉丝|学生).{0,12}(?:谈|说|评价|讲)|(?:好友|朋友|客户|粉丝|学生)(?:谈|评价|讲述)林园|"
    r"与林园(?:并肩|齐名|同框)|林园(?:也这样|遭(?:点名|处罚|调查)|"
    r"被(?:点名|处罚|调查)|基金|私募)|#远离#.*#林园#|"
    r"(?:怎么看|如何看)林园|林园(?:和|与)(?:但斌|段永平)")
DIRECT_SPEECH_PAT = re.compile(
    r"林园(?:总|老师|先生)?\s*[：:]|"
    r"林园(?:总|老师|先生)?\s*(?:说|表示|认为|指出|直言|强调|回应|分享|谈|称|聊|讲述)|"
    r"(?:采访|专访|对话|演讲|股东会|路演|直播|实录|发言).*林园")


def title_has_target_speaker(title):
    """标题是否有足够证据表明素材是林园本人发言，而非仅仅提到他。"""
    title = (title or "").strip()
    if "林园" not in title or THIRD_PARTY_TITLE_PAT.search(title):
        return False
    return bool(DIRECT_SPEECH_PAT.search(title) or FULL_TITLE_PAT.search(title))


def clip_title_rejected(item,extra,now=None):
    """An honorific is not clip evidence for an exact, freshly verified long page."""
    title=item.get('title') or ''
    if not CLIP_TITLE_PAT.search(title) or FULL_TITLE_PAT.search(title):return False
    if item.get('source') in ('weibo_search','weibo_video'):
        from weibo_long_admission import eligible, marker_title
        return not (set(CLIP_TITLE_PAT.findall(marker_title(title)))=={'股神'}
                    and eligible(item,extra) and item_has_target_speaker(item,extra))
    if set(CLIP_TITLE_PAT.findall(title))!={'股神'}:return True
    if (not experiment.long_candidate(dict(extra=extra))
            or extra.get('metadata_provenance')!='cached_bilibili_view_exact_id_author_pages'
            or extra.get('metadata_status')!='known_duration'
            or extra.get('source_role')!='mother_candidate' or extra.get('direct_dispatch') is not True
            or type(extra.get('no_reprint')) is not int or extra['no_reprint']!=0
            or not item.get('author') or item.get('author') in COMPETITOR_AUTHORS
            or type(extra.get('cid')) is not int or extra['cid']<=0):return True
    bvid,page=extra.get('bvid'),extra.get('page')
    if (not isinstance(bvid,str) or not re.fullmatch(r'BV[A-Za-z0-9]{10}',bvid)
            or type(page) is not int or page<1
            or item.get('id')!='bilibili_search:'+bvid+(f':p{page}' if page>1 else '')):return True
    from source_admission_guard import official_page_key
    url=item.get('url') or ''
    if official_page_key(url)!=('bilibili',bvid) or editorial.source_key(url)!=bvid+':p'+str(page):return True
    try:
        from datetime import datetime
        stamp=datetime.fromisoformat(extra['metadata_checked_at'].replace('Z','+00:00'))
        if stamp.tzinfo is None:return True
        age=(time.time() if now is None else now)-stamp.timestamp()
        if not -60<=age<=6*3600:return True
    except (KeyError,ValueError,TypeError,AttributeError):return True
    return not item_has_target_speaker(item,extra)


def item_has_target_speaker(item,extra):
    if title_has_target_speaker(item.get('title')):return True
    # Archive episode titles often contain only the TV programme/date. Their
    # API-backed parent identifies the subject; pixel/audio gates still apply.
    parent=extra.get('collection_title') or ''
    collection=item.get('source')=='bilibili_collection'
    imported=False
    if item.get('source') in {'bilibili_search','bilibili_series','reference_origin_search'}:
        from source_admission_guard import official_page_key
        bvid=extra.get('bvid');page=extra.get('page')
        imported=(isinstance(bvid,str) and bool(re.fullmatch(r'BV[0-9A-Za-z]{10}',bvid))
            and type(page) is int and page>0
            and type(extra.get('cid')) is int and extra['cid']>0
            and item.get('id')=='bilibili_search:'+bvid+(f':p{page}' if page>1 else '')
            and official_page_key(item.get('url') or '')==('bilibili',bvid)
            and editorial.source_key(item.get('url') or '')==bvid+':p'+str(page)
            and bool(re.match(r'^林园 P'+str(page)+r'\s',item.get('title') or '')))
    parent_evidence=(title_has_target_speaker(parent) or bool(re.match(
        r'^[【\[]?林园[】\]]?(?:[（(]\d{4}.*\d{4}[）)]|.*(?:合集|访谈|演讲|直播|实录|课程|讲座))',parent)))
    return ((collection or imported)
            and extra.get('direct_dispatch') is True
            and extra.get('source_role')=='mother_candidate'
            and extra.get('metadata_status')=='known_duration'
            and bool(extra.get('cid')) and bool(item.get('author'))
            and parent_evidence and not THIRD_PARTY_TITLE_PAT.search(parent)
            and not AI_NOISE.search(parent) and not NOISE.search(parent)
            and not re.search(r'(?:AI|人工智能)(?:访谈|模拟|拟声|合成)',parent,re.I)
            and not THIRD_PARTY_TITLE_PAT.search(item.get('title') or ''))

# 普通投稿好时段（北京时间）。FC 的兼容触发器仍可每小时唤醒，但只有这些
# 小时真正检查并投稿；批量任务带 batch_slug，明确绕过本限制。
PUBLISH_HOURS = {10, 14, 16, 21}
LANDSCAPE_HOUR = 14
WEEKLY_FULL_SLOT = (6, 21)               # 周日21点（北京时间，周一=0）
UPLOAD_LEASE_SECONDS = 45 * 60


def is_regular_publish_hour(now=None):
    """普通队列只在四个北京时间窗口运行。"""
    stamp = time.time() if now is None else float(now)
    return time.gmtime(stamp + 8 * 3600).tm_hour in PUBLISH_HOURS


def slot_published(st, now=None):
    local = time.gmtime((time.time() if now is None else now) + 8 * 3600)
    daily = st.get('daily_publish') or {}
    if daily.get('date') == time.strftime('%Y-%m-%d', local):
        if local.tm_hour in daily.get('published_hours', []):
            return True
    # Existing receipts predate published_hours; preserve their occupied slot.
    slot = time.strftime('%Y-%m-%d %H', local)
    for info in st.get('published', {}).values():
        for part in info.get('parts') or [info]:
            if part.get('bvid') and part.get('status') != 'skipped':
                if part.get('scheduled_slot'):
                    if part['scheduled_slot']==slot:return True
                    continue
                if part.get('makeup_slot'):
                    if part['makeup_slot'] == slot:
                        return True
                    continue  # A make-up does not occupy its actual upload hour.
                old = time.gmtime(float(part.get('ts') or 0) + 8 * 3600)
                if time.strftime('%Y-%m-%d %H', old) == slot:
                    return True
    return False


def publication_slot_time(slot):
    """Parse a scheduled Beijing slot without using the runner's local timezone."""
    import calendar
    try:
        parsed = time.strptime(str(slot), '%Y-%m-%d %H')
        if time.strftime('%Y-%m-%d %H', parsed) != slot or parsed.tm_hour not in PUBLISH_HOURS:
            return None
        return calendar.timegm(parsed) - 8 * 3600
    except (TypeError, ValueError, OverflowError):
        return None


def due_publication_slots(st, now=None):
    """Today's unfilled slots stay due after their original hour has ended."""
    now = time.time() if now is None else now
    today = time.strftime('%Y-%m-%d', time.gmtime(now + 8 * 3600))
    return [slot for hour in sorted(PUBLISH_HOURS)
            for slot in [f'{today} {hour:02d}']
            if publication_slot_time(slot) <= now
            and not slot_published(st, publication_slot_time(slot))]


def makeup_request_error(event, st, now=None):
    """Bind an exact inspected file to a due slot inside the normal publish lock."""
    slot = event.get('makeup_slot')
    if not slot:
        return None
    slot_time = publication_slot_time(slot)
    now = time.time() if now is None else now
    today = time.strftime('%Y-%m-%d', time.gmtime(now + 8 * 3600))
    if (slot_time is None or (slot[:10] != today and slot != '2026-09-13 10')
            or not event.get('batch_slug') or not event.get('artifact_id')
            or event.get('batch_remaining') != 1):
        return 'invalid_makeup_request'
    if not re.fullmatch(r'[a-f0-9]{64}', str(event.get('expected_sha256') or '')):
        return 'invalid_makeup_checksum'
    if now < slot_time:
        return 'makeup_not_due'
    if (st.get('makeup_receipts') or {}).get(slot) or slot_published(st, slot_time):
        return 'makeup_already_completed'
    if any(e.get('uploading') for e in _latest_dispatches(st)):
        return 'makeup_upload_unresolved'
    return None


def record_publication_slot(st, part_receipt, now, makeup_slot=None, planned_slot=None):
    """Charge the actual day; the original slot owns an authorized make-up."""
    local = time.gmtime(now + 8 * 3600)
    today = time.strftime('%Y-%m-%d', local)
    daily = st.setdefault('daily_publish', {})
    if daily.get('date') != today:
        daily.clear()
        daily.update(date=today, count=0)
    daily['count'] = int(daily.get('count') or 0) + 1
    if makeup_slot:
        part_receipt['makeup_slot'] = makeup_slot
        st.setdefault('makeup_receipts', {})[makeup_slot] = dict(part_receipt)
    if planned_slot:part_receipt['scheduled_slot']=planned_slot
    charged_slot=makeup_slot or planned_slot
    if not charged_slot or charged_slot[:10] == today:
        hour = int(charged_slot[-2:]) if charged_slot else local.tm_hour
        daily.setdefault('published_hours', []).append(hour)


def is_landscape(meta):
    resolution = meta.get('resolution') or {}
    try:
        return (int(resolution.get('width', 0)) > int(resolution.get('height', 0)) > 0
                and meta.get('render_mode') != 'audio_card')
    except (TypeError, ValueError):
        return False


def content_fits_slot(meta, entry=None, now=None, weekly_fallback=False):
    if meta.get('render_mode') == 'audio_card':
        return False
    plan=experiment.production_assignment(time.time() if now is None else now)
    is_exchange = bool(plan and plan.get('planned_column') == dialogue.COLUMN and dialogue.eligible(meta))
    if required_treatment_slot(plan) and not is_exchange and experiment.actual_profile(meta)!=experiment.TREATMENT:
        return False
    local = time.gmtime((time.time() if now is None else now) + 8 * 3600)
    # Keep the weekly full interview in a control slot during this experiment;
    # otherwise Sunday's 21:00 full interview permanently occupies treatment #4.
    full_hour=16 if experiment.production_assignment(time.time() if now is None else now) else WEEKLY_FULL_SLOT[1]
    full_slot = (local.tm_wday, local.tm_hour) == (WEEKLY_FULL_SLOT[0],full_hour)
    full = meta.get('content_type') == 'full_interview'
    if ((entry or {}).get('weekly_full_week') and not full
            and experiment.actual_profile(meta)!=experiment.TREATMENT):
        return False  # Keep this mother's full interview unused for Sunday.
    if full_slot and weekly_fallback and not full:
        return not is_landscape(meta) and meta.get('render_mode') != 'audio_card'
    if full_slot or full:
        return full == full_slot
    if is_exchange:
        return True  # Only after the weekly full-interview and media exclusions.
    # A verified native story can fill the evening treatment slot without
    # recropping it or passing a baseline off as the experiment. Portrait
    # treatment remains preferred by the publisher's layout ranking below.
    if (plan and plan['slot_number'] == 4
            and experiment.actual_profile(meta) == experiment.TREATMENT
            and meta.get('render_mode') != 'audio_card'):
        return True
    if (plan and plan['slot_number'] in (1,3) and inventory_targets.active(time.time() if now is None else now)
            and experiment.actual_profile(meta)==experiment.BASELINE):
        # Ordinary native-wide deliveries can serve ordinary slots, never a
        # required T slot. Retain weekly-full, media and actual-profile gates.
        return True
    # Other landscape clips remain reserved for the added daily slot.
    return is_landscape(meta) == (local.tm_hour == LANDSCAPE_HOUR)


def slot_layout_rank(meta, now=None):
    """Respect a requested release before layout preferences, never slot gates."""
    from source_priority import requested_release_first
    stamp = time.time() if now is None else now
    if requested_release_first(meta, stamp):
        return -1
    local = time.gmtime(stamp + 8 * 3600)
    return int(is_landscape(meta) != (local.tm_hour == LANDSCAPE_HOUR))


def weekly_full_request(candidate, st, now=None):
    local = time.gmtime((time.time() if now is None else now) + 8 * 3600)
    week = time.strftime('%G-W%V', local)
    if any(e.get('weekly_full_week') == week and not e.get('failed')
           for e in _latest_dispatches(st)):
        return ''
    extra = candidate.get('extra') or {}
    try:
        duration = float(extra.get('duration') or 0)
    except (AttributeError, TypeError, ValueError):
        return ''
    if duration >= 1200 and re.search(r'完整|全程|全纪录|全记录', candidate.get('title', '')):
        return week
    return ''


def has_active_upload_lease(candidate, now=None):
    """另一个调用刚声明上传时先让路，避免定时器与批处理撞车。"""
    if not candidate.get("uploading") or not candidate.get("uploading_ts"):
        return False
    stamp = time.time() if now is None else float(now)
    return stamp - float(candidate["uploading_ts"]) < UPLOAD_LEASE_SECONDS


def platform_of(source):
    """把监控源名归一化成平台名（供日志页显示）。"""
    s = (source or "").lower()
    if s.startswith("bilibili"):
        return "bilibili"
    if s.startswith("weibo"):
        return "weibo"
    if s.startswith("tencent"):
        return "tencent"
    if s.startswith("xueqiu"):
        return "xueqiu"
    if s.startswith("douyin"):
        return "douyin"
    if s.startswith("haokan"):
        return "haokan"
    if s.startswith("netease"):
        return "netease"
    return s or "unknown"


def clean_publish_desc(value):
    """投稿前最后一道简介清洗，兼容修复前生成的缓存和旧 Artifact。"""
    from audience_copy import description
    text = re.sub(r"https?://\S+|www\.\S+|t\.cn/\S+", "", value or "",
                  flags=re.I)
    return description(re.sub(r"[ \t]+\n", "\n", text).strip())


def publication_source_label(item):
    """转载来源字段只给文字归因，绝不把原站 URL 暴露到稿件信息区。"""
    platform = (item.get("source_platform")
                or platform_of(item.get("source", "")))
    labels = {
        "bilibili": "公开访谈资料（哔哩哔哩）",
        "weibo": "公开访谈资料（微博）",
        "tencent": "公开访谈资料（腾讯视频）",
        "xueqiu": "公开访谈资料（雪球）",
        "douyin": "公开访谈资料（抖音）",
        "haokan": "公开访谈资料（好看视频）",
        "netease": "公开访谈资料（网易）",
    }
    return labels.get(platform, "公开访谈资料")


TOKEN = os.environ.get("GITHUB_TOKEN", "")
COOKIES_JSON = os.environ.get("BILIBILI_COOKIES", "")

# FC 实例可复用（热启动），状态文件放 /tmp 能在短时间内防重；
# 冷启动会丢，所以 dispatched 名单同时维护在 GitHub 侧（见 state 函数）
STATE_KEY = "linyuan/.automation/fc_state.json"
# 日志页（GitHub Pages）镜像副本：Pages 不服务 .automation 点目录，
# 所以另存一份到非点路径 site/ 供 log.html 同域读取。
SITE_STATE_KEY = "site/fc_state.json"
# 运行日志：FC 每次运行的关键事件追加到这，log.html 展示，便于追踪
LOGS_KEY = "linyuan/.automation/fc_logs.json"
MAX_LOG_ENTRIES = 200


# ---------- GitHub 基础 ----------

def gh(method, path, payload=None, raw=False, timeout=120):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={
        "Authorization": f"Bearer {TOKEN}",
        "Accept": "application/vnd.github.raw" if raw else "application/vnd.github+json",
        "Content-Type": "application/json", "Accept-Encoding": "gzip"})
    import gzip
    from http.client import HTTPException
    for attempt in range(3 if method=='GET' else 1):
        try:
            with urllib.request.urlopen(req,timeout=min(timeout,45) if method=='GET' else timeout) as r:
                body=r.read()
                if r.headers.get('Content-Encoding')=='gzip':body=gzip.decompress(body)
                return body if raw else json.loads(body.decode() or '{}')
        except Exception as exc:
            transient=isinstance(exc,(OSError,TimeoutError,HTTPException,EOFError,json.JSONDecodeError))
            if isinstance(exc,urllib.error.HTTPError):
                transient=exc.code in (408,429,500,502,503,504)
            if method!='GET' or not transient or attempt==2:raise
            # FC inventory task 429 lost the last 26KB of a 3.3MB catalogue.
            # Only repeat safe reads; never replay a dispatch or upload POST.
            log.warning('GitHub只读请求未完成（%s），第%d次重试',type(exc).__name__,attempt+1)
            time.sleep(2*(attempt+1))


def _download_release_asset_parallel(asset, dest, max_time=1620):
    """为指定 V4 批次并行拉取 Release 分段，解决境内单连接吞吐过低。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    url = asset.get("browser_download_url") or asset.get("url")
    size = int(asset.get("size") or 0)
    if not url or size <= 0:
        return False
    # 与已验证的单条投稿链路一致：只经过 GitHub 一次，后续所有 Range
    # 直接读取同一个签名 Blob；不向 Blob 转发 GitHub 凭据。
    try:
        import requests
        redirect = requests.get(
            str(url), headers={"Authorization": f"Bearer {TOKEN}"},
            allow_redirects=False, timeout=60)
        location = redirect.headers.get("Location", "")
        if redirect.status_code in (301, 302, 303, 307, 308) \
                and location.startswith("https://"):
            url = location
    except Exception as exc:
        log.warning(f"解析 Release 签名地址失败，回退原 URL: {exc}")
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    # 2MB 以下不并行；大文件最多 16 路，最终文件按原始字节数复核。
    workers = min(16, max(2, (size + 2 * 1024 * 1024 - 1)
                           // (2 * 1024 * 1024)))
    chunk_size = (size + workers - 1) // workers
    parts = []
    for index in range(workers):
        start = index * chunk_size
        end = min(size - 1, start + chunk_size - 1)
        if start > end:
            break
        parts.append((index, start, end, dest.parent / f".{dest.name}.part{index:02d}"))

    log_event("download", f"并行下载 {dest.name}",
              f"bytes={size} segments={len(parts)}")
    flush_logs()

    def fetch_part(item):
        index, start, end, part_path = item
        result = subprocess.run([
            "curl", "-sS", "-fL", "--retry", "2",
            "--connect-timeout", "20", "--max-time", str(max_time),
            "--range", f"{start}-{end}",
            "-o", str(part_path), str(url),
        ], capture_output=True)
        expected = end - start + 1
        actual = part_path.stat().st_size if part_path.is_file() else 0
        return index, result.returncode, expected, actual, result.stderr

    results = []
    with ThreadPoolExecutor(max_workers=len(parts)) as pool:
        futures = [pool.submit(fetch_part, item) for item in parts]
        for future in as_completed(futures):
            results.append(future.result())

    failures = [x for x in results if x[1] != 0 or x[2] != x[3]]
    if failures:
        detail = "; ".join(
            f"part={x[0]} rc={x[1]} expected={x[2]} actual={x[3]} "
            f"err={x[4].decode(errors='replace')[:60]}"
            for x in failures[:3])
        log_event("download_fail", f"并行下载失败 {dest.name}", detail)
        flush_logs()
        for _, _, _, part_path in parts:
            part_path.unlink(missing_ok=True)
        return False

    with dest.open("wb") as output:
        for _, _, _, part_path in parts:
            with part_path.open("rb") as source:
                shutil.copyfileobj(source, output, length=1024 * 1024)
            part_path.unlink(missing_ok=True)
    ok = dest.stat().st_size == size
    log_event("download_ok" if ok else "download_fail",
              f"并行下载完成 {dest.name}",
              f"bytes={dest.stat().st_size} expected={size}")
    flush_logs()
    return ok


def download_release_asset(asset, dest, max_time=1620):
    """流式下载单个 Release 资产；目标 V4 视频使用境内并行分段。"""
    from private_delivery import transfer
    try:
        return transfer(REPO,TOKEN,asset,dest,max_time)
    except (ValueError,OSError,TimeoutError) as exc:
        log.warning('Private Release transfer unavailable: %s',type(exc).__name__)
        return False


_delivery_release_assets = None
_batch_delivery_release_assets = {}


def delivery_release_asset(name):
    """优先返回带原始尺寸的 Release 元数据，供分段下载与完整性校验。"""
    global _delivery_release_assets
    # One release per production batch avoids GitHub's 1000-asset shared limit.
    # Keep the old shared release readable for previously generated batches.
    slug=str(name).split('.',1)[0]
    if re.fullmatch(r'[A-Za-z0-9_-]+',slug):
        tag='deliver-'+slug
        assets=_batch_delivery_release_assets.get(tag)
        if assets is None:
            try:
                release=gh('GET',f'/releases/tags/{tag}')
                assets={str(a.get('name') or ''):a for a in release.get('assets',[])}
                if assets:_batch_delivery_release_assets[tag]=assets
            except Exception:
                assets={}
        if name in assets:return assets[name]
    if _delivery_release_assets is None:
        try:
            release = gh("GET", f"/releases/tags/{DELIVERY_RELEASE_TAG}")
            _delivery_release_assets = {
                str(asset.get("name") or ""): asset
                for asset in release.get("assets", [])
            }
        except Exception as exc:
            log.warning(f"读取 Release 元数据失败，回退可预测 URL: {exc}")
            _delivery_release_assets = {}
    asset = _delivery_release_assets.get(name)
    if asset:
        return asset
    return {"browser_download_url": (
        f"https://github.com/{REPO}/releases/download/"
        f"{DELIVERY_RELEASE_TAG}/{name}")}


def diagnose_release_download(event=None, context=None):
    """只读探测境内 FC 到逐条 Release 的链路；不进入投稿器。"""
    event = event if isinstance(event, dict) else {}
    slug = str(event.get("batch_slug") or "").strip()
    if slug != "ly-parity-v3-14-0905":
        log_event("probe_fail", "Release 探针拒绝非目标批次", slug)
        flush_logs()
        return {"ok": False, "reason": "unsupported_slug"}

    results = []
    probe_dir = Path(tempfile.mkdtemp(prefix="release-probe-"))
    try:
        for suffix in ("meta.json", "cover_1.jpg", "final_1.mp4"):
            name = f"{slug}.{suffix}"
            url = delivery_release_asset(name)["browser_download_url"]
            dest = probe_dir / suffix
            started = time.time()
            log_event("probe", f"开始探测 {suffix}", "range=0-1048575")
            flush_logs()
            result = subprocess.run([
                "curl", "-sS", "-fL", "--retry", "1",
                "--connect-timeout", "15", "--max-time", "50",
                "--range", "0-1048575",
                "-H", f"Authorization: Bearer {TOKEN}",
                "-o", str(dest), url,
            ], capture_output=True)
            elapsed = round(time.time() - started, 2)
            size = dest.stat().st_size if dest.is_file() else 0
            detail = (f"rc={result.returncode} bytes={size} seconds={elapsed} "
                      f"stderr={result.stderr.decode(errors='replace')[:100]}")
            kind = "probe_ok" if result.returncode == 0 and size > 0 else "probe_fail"
            log_event(kind, f"探测 {suffix}", detail)
            flush_logs()
            results.append({"name": suffix, "rc": result.returncode,
                            "bytes": size, "seconds": elapsed})
            if result.returncode != 0 or size <= 0:
                break
        return {"ok": all(x["rc"] == 0 and x["bytes"] > 0 for x in results),
                "results": results}
    finally:
        shutil.rmtree(probe_dir, ignore_errors=True)


def download_reviewed_zip(artifact_id, archive_path, attempts=3, timeout_sec=120, max_bytes=1024*1024*1024,
                          preserve_partial=False):
    """Resume the same immutable artifact within bounded attempts; verify the ZIP."""
    import requests
    archive_path=Path(archive_path)
    if int(artifact_id)>=4_000_000_000_000_000:
        from private_bundle import download
        return download(int(artifact_id),archive_path,max_bytes,timeout_sec*attempts)
    # Only a sidecar bound to this immutable artifact permits cross-call resume.
    identity_path=archive_path.with_suffix('.artifact-id')
    try:
        same=identity_path.read_text()==str(artifact_id)
    except OSError:
        same=False
    if not preserve_partial or not same:
        archive_path.unlink(missing_ok=True)
    if preserve_partial:
        identity_path.write_text(str(artifact_id))
    for attempt in range(attempts):
        can_resume=True
        try:
            redirect=requests.get(API+f'/actions/artifacts/{artifact_id}/zip',
                params={'_':str(time.time_ns())},
                headers={'Authorization':f'Bearer {TOKEN}'},
                allow_redirects=False,timeout=(10,20))
            location=redirect.headers.get('Location','')
            if redirect.status_code!=302 or not location.startswith('https://'):
                raise RuntimeError(f'Signed artifact redirect unavailable: HTTP {redirect.status_code}')
            resume=['--continue-at','-'] if archive_path.is_file() and archive_path.stat().st_size else []
            result=subprocess.run(['curl','-fsSL',*resume,'--connect-timeout','15',
                '--max-time',str(timeout_sec),'--speed-time','20','--speed-limit','32768',
                '--max-filesize',str(max_bytes),'-o',str(archive_path),location],
                capture_output=True,timeout=timeout_sec+10)
            if result.returncode!=0 or not archive_path.is_file():
                can_resume=result.returncode in {18,22,28,52,55,56}
                raise RuntimeError(f'Bounded artifact transfer failed: curl exit {result.returncode}, limit {max_bytes} bytes')
            # A complete response with invalid ZIP/CRC must start afresh.
            can_resume=False
            size=archive_path.stat().st_size
            if not 0<size<=max_bytes:
                raise RuntimeError('Reviewed artifact size invalid')
            with zipfile.ZipFile(archive_path) as archive:
                if archive.testzip() is not None:
                    raise RuntimeError('Reviewed artifact CRC invalid')
            return size
        except Exception as exc:
            retained=archive_path.stat().st_size if archive_path.is_file() else 0
            if not can_resume or not 0<retained<=max_bytes:
                archive_path.unlink(missing_ok=True)
                retained=0
            log_event('download_retry',f'成片取件重试 {attempt+1}/{attempts}',f'artifact={artifact_id} retained={retained} '+(str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__))
            flush_logs()
    if not preserve_partial:
        archive_path.unlink(missing_ok=True)
    raise RuntimeError(f'Reviewed artifact exhausted {attempts} bounded attempts')


def download_v4_fast_part(slug, part_index, dest_dir):
    """Download an exact reviewed part through its signed artifact blob."""
    reviewed = next((row for row in FRESH_SIX_APPROVED.values()
                     if row.get("slug") == slug
                     and row.get("part_index") == int(part_index)), None)
    if reviewed:
        name = reviewed["artifact_name"]
        wanted = {"meta.json", reviewed["final"], reviewed["cover"]}
    elif slug == "ly-parity-v3-14-0905" and 0 <= int(part_index) < 14:
        name = f"linyuan-v4-fast-part-{int(part_index) + 1}"
        wanted = {"meta.json", f"final_{int(part_index)+1}.mp4",
                  f"cover_{int(part_index)+1}.jpg"}
    else:
        return False
    import requests
    try:
        listing = gh("GET", f"/actions/artifacts?name={name}&per_page=20")
        artifacts = [a for a in listing.get("artifacts", [])
                     if a.get("name") == name and not a.get("expired")]
        if not artifacts:
            return False
        artifact = max(artifacts, key=lambda a: int(a.get("id") or 0))
        artifact_id = int(artifact["id"])
        log_event("download", f"快通道下载 part {int(part_index)+1}",
                  f"artifact={artifact_id} bytes={artifact.get('size_in_bytes', 0)}")
        flush_logs()
        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        archive_path = dest_dir / "part.zip"
        size = download_reviewed_zip(artifact_id,archive_path)
        found = set()
        with zipfile.ZipFile(archive_path) as archive:
            for member in archive.infolist():
                base = Path(member.filename).name
                if base not in wanted or member.is_dir():
                    continue
                with archive.open(member) as source, (dest_dir / base).open("wb") as target:
                    shutil.copyfileobj(source, target, length=1024 * 1024)
                found.add(base)
        archive_path.unlink(missing_ok=True)
        ok = found == wanted
        log_event("download_ok" if ok else "download_fail",
                  f"快通道取件 part {int(part_index)+1}",
                  f"archive_bytes={size} files={','.join(sorted(found))}")
        flush_logs()
        return ok
    except Exception as exc:
        log_event("download_fail", f"快通道异常 part {int(part_index)+1}",
                  repr(exc)[:180])
        flush_logs()
        return False


def download_release_part(slug, part_index, dest_dir):
    """只取当前 part 的元数据、视频和封面；缺任一必需文件即回退旧 Artifact。"""
    dest_dir = Path(dest_dir)
    meta_dest = dest_dir / "meta.json"
    if not download_release_asset(
            delivery_release_asset(f"{slug}.meta.json"), meta_dest,
            max_time=120):
        return False
    try:
        payload = json.loads(meta_dest.read_text(encoding="utf-8"))
        parts = payload if isinstance(payload, list) else [payload]
        part = parts[part_index] if part_index < len(parts) else {}
        from artifact_range import delivery_files
        # Legacy Release metadata may omit a cover; preserve transfer fallback
        # semantics. Actual modern cover proof is still mandatory at publish.
        selected_files=delivery_files(part,optional_cover=True)
        final_name = str(part.get("final") or "final.mp4")
        cover_name = str(part.get("cover") or "")
        # 封面体积小，先确认它存在；旧批次缺封面时不要先下载几百 MB 视频。
        if cover_name and not download_release_asset(
                delivery_release_asset(f"{slug}.{cover_name}"),
                dest_dir / cover_name, max_time=120):
            return False
        # v12 checks the actual ASS payload. Fetch it on the normal Release
        # path as well; otherwise every otherwise valid new MP4 is rejected.
        companion_files=[n for n in selected_files if n not in {final_name,cover_name}]
        for subtitle_name in companion_files:
            if not isinstance(subtitle_name, str) or Path(subtitle_name).name != subtitle_name:
                return False
            if not download_release_asset(
                    delivery_release_asset(f"{slug}.{subtitle_name}"),
                    dest_dir / subtitle_name, max_time=120):
                return False
        if not download_release_asset(
                delivery_release_asset(f"{slug}.{final_name}"),
                dest_dir / final_name):
            return False
        return True
    except (ValueError, OSError, IndexError):
        return False


def download_inventory_range_part(artifact_id, part_index, dest_dir):
    """Fetch only the selected immutable ZIP members; retain normal gates."""
    import requests
    from artifact_range import extract_part
    try:
        redirect=requests.get(API+f'/actions/artifacts/{int(artifact_id)}/zip',
            params={'_':str(time.time_ns())},headers={'Authorization':f'Bearer {TOKEN}'},
            allow_redirects=False,timeout=(10,20))
        location=redirect.headers.get('Location','')
        if redirect.status_code!=302 or not location.startswith('https://'):
            return False
        result=extract_part(location,part_index,dest_dir,timeout_sec=480)
        log_event('download_part_ok','按实际所需文件取件',json.dumps(dict(artifact_id=artifact_id,**result)))
        flush_logs()
        return True
    except Exception as exc:
        # Signed URLs and auth-bearing request exceptions must not enter logs.
        log.warning('Selected artifact ranges unavailable: %s',type(exc).__name__)
        return False


def download_inventory_part(artifact_id, part_index, dest_dir):
    """Use the inspected artifact's own metadata and actual ASS, with a deadline."""
    dest_dir=Path(dest_dir)
    started=time.monotonic()
    if int(artifact_id)<4_000_000_000_000_000 and download_inventory_range_part(artifact_id,part_index,dest_dir):
        return True
    fallback_attempts=max(1,6-int((time.monotonic()-started)//120))
    # Invocation temp directories are deleted after a transient failure. Keep
    # only the exact artifact checkpoint outside them, and bound disk retention.
    cache=Path(tempfile.gettempdir())/'linyuan-artifact-cache'
    cache.mkdir(parents=True,exist_ok=True)
    archive_path=cache/f'{int(artifact_id)}.zip'
    others=sorted((p for p in cache.glob('*.zip') if p!=archive_path),
                  key=lambda p:p.stat().st_mtime,reverse=True)
    for i,path in enumerate(others):
        if i>=2 or time.time()-path.stat().st_mtime>24*3600:
            path.unlink(missing_ok=True)
            path.with_suffix('.artifact-id').unlink(missing_ok=True)
    completed=False
    try:
        # Share the existing transfer budget with the selected-member attempt;
        # an unsupported range falls back quickly, a slow range leaves fewer
        # whole-bundle slices. Keep its immutable checkpoint for later retries.
        download_reviewed_zip(artifact_id,archive_path,attempts=fallback_attempts,preserve_partial=True)
        completed=True
        with zipfile.ZipFile(archive_path) as archive:
            payload=json.loads(archive.read('meta.json'))
            parts=payload if isinstance(payload,list) else [payload]
            part=parts[part_index]
            from artifact_range import delivery_files
            names=delivery_files(part)
            for name in names:
                (dest_dir/name).write_bytes(archive.read(name))
            (dest_dir/'meta.json').write_text(json.dumps(parts,ensure_ascii=False))
        return True
    except Exception as exc:
        log.warning('Bounded inventory download unavailable: %s',type(exc).__name__)
        return False
    finally:
        if completed:
            archive_path.unlink(missing_ok=True)
            archive_path.with_suffix('.artifact-id').unlink(missing_ok=True)


class StateSnapshot(dict):
    """Track this invocation's edits independently of concurrent state writers."""
    def __init__(self, value):
        import copy
        super().__init__(value)
        self.baseline = copy.deepcopy(value)


def merge_state_changes(base, local, remote, path=()):
    """Apply only local changes to the latest CAS version, retaining other edits."""
    import copy
    if local == base:
        return copy.deepcopy(remote)
    if isinstance(local, dict) and isinstance(remote, dict):
        base = base if isinstance(base, dict) else {}
        result = copy.deepcopy(remote)
        for key, value in local.items():
            if key in remote:
                result[key] = merge_state_changes(base.get(key), value, remote[key], path+(key,))
            elif key not in base or value != base[key]:
                result[key] = copy.deepcopy(value)
        for key in base.keys()-local.keys():
            if key in result and result[key] == base[key]:
                result.pop(key)
        if 'dispatched' in path and any(k in local or k in remote for k in ('published_parts','processed_part_indices')):
            done = processed_part_indices(local) | processed_part_indices(remote)
            prefix = 0
            while prefix in done:prefix += 1
            result['published_parts'] = prefix
            result['processed_part_indices'] = sorted(i for i in done if i >= prefix)
        # Stock admission belongs to the audited upgrade worker. A publisher
        # loaded before a hold/promotion cannot undo those newer control fields.
        if remote.get('stock_upgrade_status') != base.get('stock_upgrade_status'):
            for key in set(base)|set(local)|set(remote):
                if key.startswith('stock_') or key in ('failed','failure_stage','parts_total'):
                    if key in remote:result[key] = copy.deepcopy(remote[key])
                    else:result.pop(key,None)
        return result
    if isinstance(local, list) and isinstance(remote, list):
        base = base if isinstance(base, list) else []
        all_rows = base+local+remote
        keyed = bool(path and path[-1] in ('dispatched','parts')
                     and all(isinstance(row,dict) for row in all_rows))
        if keyed:
            def identity(row):
                if path[-1]=='dispatched':return (row.get('slug'),row.get('ts'))
                if type(row.get('part_index')) is int:return ('part',row['part_index'])
                return ('legacy',row.get('bvid'),row.get('final'),row.get('status'))
            # Malformed/ambiguous legacy lists use conservative append merging.
            keyed = all(len({identity(row) for row in rows})==len(rows) for rows in (base,local,remote))
        if keyed:
            b={identity(row):row for row in base}
            l={identity(row):row for row in local}
            r={identity(row):row for row in remote}
            order=list(r)+[key for key in l if key not in r]
            result=[]
            for key in order:
                if key in l and key in r:
                    result.append(merge_state_changes(b.get(key,{}),l[key],r[key],path+('entry',)))
                elif key in l:
                    if key not in b or l[key]!=b[key]:result.append(copy.deepcopy(l[key]))
                elif key not in b or r[key]!=b[key]:
                    result.append(copy.deepcopy(r[key]))
            return result
        if remote == base:return copy.deepcopy(local)
        return copy.deepcopy(remote)+[copy.deepcopy(row) for row in local if row not in base and row not in remote]
    return copy.deepcopy(local)


def load_state():
    # A transient GitHub failure is not an empty publishing history. Continuing
    # from zero could lose today's quota and deduplication decisions before CAS.
    try:
        raw=gh('GET',f'/contents/{STATE_KEY}?ref=main',raw=True,timeout=45)
        state=json.loads(raw.decode())
        if (not isinstance(state,dict) or not isinstance(state.get('dispatched'),list)
                or not isinstance(state.get('published'),dict)):
            raise ValueError('发布状态缺少有效的队列或历史回执')
        return StateSnapshot(state)
    except Exception as exc:
        raise RuntimeError('发布状态读取未完成，保留现有队列和配额，禁止按空历史继续') from exc


# ---------- 运行日志（log.html 展示，便于追踪）----------

_log_buffer = []


def log_event(kind, msg, detail=""):
    """记录一条运行事件到本地缓冲，运行结束时统一追加到 GitHub。
    kind: dispatch|publish|skip|fail|publish_ok|dispatch_ok|retry|dedup
    """
    _log_buffer.append({"ts": int(time.time()), "kind": kind, "msg": msg[:120],
                        "detail": (detail or "")[:200]})
    log.info(f"[{kind}] {msg}")


def flush_logs():
    """把本次运行的事件追加到 fc_logs.json（保留最近 MAX_LOG_ENTRIES 条）。
    best-effort：失败只告警，绝不影响主流程。"""
    if not _log_buffer:
        return
    import base64
    try:
        try:
            cur = gh("GET", f"/contents/{LOGS_KEY}?ref=main&_={time.time()}")
            entries = json.loads(base64.b64decode(cur["content"]).decode())
            sha = cur.get("sha")
        except Exception:
            entries, sha = [], None
        entries.extend(_log_buffer)
        entries = entries[-MAX_LOG_ENTRIES:]
        content = base64.b64encode(json.dumps(entries, ensure_ascii=False).encode()).decode()
        payload = {"message": "chore(fc): 追加运行日志", "content": content}
        if sha:
            payload["sha"] = sha
        gh("PUT", f"/contents/{LOGS_KEY}", payload)
        # 同步镜像到 site/ 供日志页同域读取
        try:
            site_payload = {"message": "chore(fc): 同步日志页运行日志", "content": content}
            try:
                scur = gh("GET", f"/contents/site/fc_logs.json?ref=main&_={time.time()}")
                if isinstance(scur, dict) and scur.get("sha"):
                    site_payload["sha"] = scur["sha"]
            except Exception:
                pass
            gh("PUT", "/contents/site/fc_logs.json", site_payload)
        except Exception:
            pass
        _log_buffer.clear()
    except Exception as e:
        log.warning(f"运行日志追加失败（不影响主流程）: {e}")


def save_state(st, retries=3):
    """Merge this invocation's delta into fresh state on every CAS attempt."""
    import base64
    import copy
    base = copy.deepcopy(getattr(st, 'baseline', {}))
    local = copy.deepcopy(dict(st))
    content = None
    for attempt in range(retries):
        try:
            cur = gh("GET", f"/contents/{STATE_KEY}?ref=main&_={time.time()}")
            if not isinstance(cur,dict) or not cur.get('sha'):
                raise ValueError('Latest state unavailable; refusing a blind overwrite')
            # GitHub omits inline content above 1 MiB. Read the immutable blob
            # matching the CAS SHA; an empty content field is not an empty state.
            document = cur
            if not cur.get('content'):
                document = gh('GET', f"/git/blobs/{cur['sha']}")
                if (not isinstance(document, dict) or document.get('sha') != cur['sha']
                        or document.get('encoding') != 'base64' or not document.get('content')):
                    raise ValueError('State blob unavailable or mismatched; refusing overwrite')
            remote = json.loads(base64.b64decode(document['content']))
            merged = merge_state_changes(base, local, remote)
            content = base64.b64encode(json.dumps(merged,ensure_ascii=False,indent=1).encode()).decode()
            payload = {"message": "chore(fc): 更新流水线状态", "content": content, "sha":cur['sha']}
            gh("PUT", f"/contents/{STATE_KEY}", payload)
            if isinstance(st, StateSnapshot):
                # Keep callers' existing entry references valid after a save.
                st.baseline = copy.deepcopy(local)
            break
        except Exception as e:
            log.warning(f"save_state 第 {attempt+1} 次失败：{e}")
            time.sleep(2 * (attempt + 1))
    else:
        log.error("save_state 多次失败，本轮状态未保存（下轮会基于仓库里的旧状态重试）")
        _log_buffer.append({"ts": int(time.time()), "kind": "state_lost",
                            "msg": "⚠️ 状态保存失败！本轮状态未落盘（可能造成重复投稿/日志页不准）",
                            "detail": ""})
        return False
    # 镜像到 site/ 供 GitHub Pages 日志页读取（best-effort，失败不影响主流程）
    try:
        payload = {"message": "chore(fc): 同步日志页状态", "content": content}
        try:
            cur = gh("GET", f"/contents/{SITE_STATE_KEY}?ref=main&_={time.time()}")
            if isinstance(cur, dict) and cur.get("sha"):
                payload["sha"] = cur["sha"]
        except Exception:
            pass
        gh("PUT", f"/contents/{SITE_STATE_KEY}", payload)
    except Exception as e:
        log.warning(f"site 镜像同步失败（不影响主流程）：{e}")
    return True


# ---------- 选片 ----------

def video_id_of(page_url, video_url):
    m = re.search(r"(BV\w+)", page_url or "")
    if m:
        from urllib.parse import parse_qs, urlparse
        page = parse_qs(urlparse(page_url).query).get('p', ['1'])[0]
        return m.group(1) + (f':p{int(page)}' if page.isdigit() and int(page) > 1 else '')
    return (video_url or "").split("?")[0] or page_url


def mp4_duration(path):
    """Read the actual moov/mvhd boxes without ffmpeg or scanning media bytes.

    Long files can have a trailing moov larger than 500 KB. Searching just the
    file's ends misses its header; searching raw bytes can match compressed
    media instead. Seek over bounded boxes, including extended-size boxes.
    Invalid or unknown duration stays zero and never satisfies admission.
    """
    with Path(path).open('rb') as f:
        f.seek(0, 2)
        size = f.tell()
        def boxes(start, end):
            for _ in range(10000):
                if start + 8 > end:
                    return
                f.seek(start)
                header = f.read(8)
                length = int.from_bytes(header[:4], 'big')
                kind = header[4:8]
                header_size = 8
                if length == 1:
                    if start + 16 > end:
                        return
                    length = int.from_bytes(f.read(8), 'big')
                    header_size = 16
                elif length == 0:
                    length = end - start
                if length < header_size or start + length > end:
                    return
                yield kind, start + header_size, start + length
                start += length
        for kind, start, end in boxes(0, size):
            if kind != b'moov':
                continue
            for child, payload, child_end in boxes(start, end):
                if child != b'mvhd':
                    continue
                f.seek(payload)
                data = f.read(min(32, child_end - payload))
                if not data or data[0] not in (0, 1):
                    return 0
                offset, width = (20, 8) if data[0] == 1 else (12, 4)
                if len(data) < offset + 4 + width:
                    return 0
                scale = int.from_bytes(data[offset:offset+4], 'big')
                duration = int.from_bytes(data[offset+4:offset+4+width], 'big')
                if not scale or duration == (1 << (8 * width)) - 1:
                    return 0
                return duration / scale
    return 0


def title_similarity(a, b):
    """简单标题相似度：共同字符占比。"""
    if not a or not b:
        return 0
    # 取前 20 字符比较
    a, b = a[:20], b[:20]
    common = sum(1 for c in a if c in b)
    return common / max(len(a), len(b))


def candidate_duration(candidate):
    """Unknown or malformed metadata remains subject to actual-file checks."""
    import math
    extra = candidate.get('extra') or {}
    if isinstance(extra, str):
        try:
            extra = json.loads(extra)
        except ValueError:
            extra = {}
    try:
        duration = float(extra.get('duration') or 0)
    except (AttributeError, TypeError, ValueError):
        return 0
    return duration if math.isfinite(duration) and duration > 0 else 0


def dedup_by_title(cands, threshold=0.6):
    """Deduplicate an exact page or the same native Weibo video object.

    Titles are discovery hints, not content fingerprints. The old character
    overlap/prefix rules erased different interviews, including all 30 eligible
    sources on 2026-09-16. Cross-URL reuploads are checked against actual media
    and publication receipts later. Weibo repost pages can expose the exact
    same platform object; collapse those before one admission fills all workers
    with that same mother. Originals remain in the catalogue, without rejection.
    """
    result = {}
    for index, candidate in enumerate(cands):
        source = editorial.source_key(candidate.get('page_url') or candidate.get('video_url'))
        from urllib.parse import urlsplit
        page = urlsplit(candidate.get('page_url') or '')
        extra = candidate.get('extra') or {}
        if isinstance(extra, str):
            try:extra = json.loads(extra)
            except ValueError:extra = {}
        object_id = extra.get('video_object_id') if isinstance(extra, dict) else None
        # Only the exact platform-native identity counts. A matching title,
        # author, generic ID, or claimed object on another host is not proof.
        same_object = (page.scheme in {'http','https'} and not page.username
            and not page.password and page.hostname in {'weibo.com','www.weibo.com','m.weibo.cn'}
            and isinstance(object_id,str) and re.fullmatch(r'1034:[0-9]{8,24}',object_id))
        key = ('weibo_video', object_id) if same_object else source or candidate.get('key') or ('unknown', index)
        previous = result.get(key)
        def score(row):
            duration = candidate_duration(row)
            return (MIN_DUR <= duration <= MAX_DUR, bool(row.get('video_url')), duration)
        if previous is None or score(candidate) > score(previous):
            result[key] = candidate
    return list(result.values())


_TOPIC_BOILERPLATE = re.compile(
    r"林园|股神|最新|完整版|完整|现场|发言|分享|揭秘|解析|观点|投资逻辑|"
    r"投资|为什么|为何|如何|表示|认为|指出|直言|强调|回应|[年月日]")


def normalize_topic(title):
    """保留真正区分观点的字词，去掉每条标题都有的包装词。"""
    text = _TOPIC_BOILERPLATE.sub("", (title or "").lower())
    return re.sub(r"[^0-9a-z%\u4e00-\u9fff]+", "", text)


def topic_similarity(a, b):
    """标题主题相似度：字符序列 + 中文二元词交集，取更保守的高值。"""
    a, b = normalize_topic(a), normalize_topic(b)
    if min(len(a), len(b)) < 5:
        return 0.0
    seq = difflib.SequenceMatcher(None, a, b).ratio()
    aa = {a[i:i + 2] for i in range(len(a) - 1)}
    bb = {b[i:i + 2] for i in range(len(b) - 1)}
    jac = len(aa & bb) / max(1, len(aa | bb))
    return max(seq, jac)


def iter_published_parts(st):
    """兼容新旧 state，逐条返回真正发布过的 part。"""
    from publication_fingerprints import iter_published_parts as records
    yield from records(st)


def find_recent_topic(title, st, now=None, threshold=0.55, exclude_slug=None):
    """查找 14 天内已发布的同主题内容。"""
    now = time.time() if now is None else now
    for slug, old in iter_published_parts(st):
        if exclude_slug and slug == exclude_slug:
            continue
        if now - old["ts"] > TOPIC_COOLDOWN:
            continue
        score = topic_similarity(title, old["title"])
        if score >= threshold:
            return {"slug": slug, "bvid": old["bvid"],
                    "title": old["title"], "score": round(score, 3)}
    return None


def _hamming_hex(a, b):
    try:
        return (int(a, 16) ^ int(b, 16)).bit_count()
    except (TypeError, ValueError):
        return 10 ** 9


def _fingerprint_match_ratio(current, previous, max_distance):
    from fingerprint_match import match_ratio
    return match_ratio(current,previous,max_distance)


def fingerprint_duplicate(current, previous):
    """判断两条成片是否同内容，返回命中依据；三种模糊指纹避免单路误杀。"""
    if not current or not previous:
        return None
    if current.get("sha256") and current.get("sha256") == previous.get("sha256"):
        return "文件 SHA256 完全相同"

    from publication_fingerprints import transcript_duplicate
    text_reason=transcript_duplicate(current,previous)
    if text_reason:return text_reason

    video_ratio = _fingerprint_match_ratio(
        current.get("video_dhash") or [], previous.get("video_dhash") or [], 8)
    # This branch requires BOTH video and audio agreement. A failed video
    # predicate cannot be repaired by audio; avoid its quadratic comparison.
    if video_ratio < 0.50:return None
    cur_audio = current.get("audio_chromaprint") or current.get("audio_spectral") or []
    old_audio = previous.get("audio_chromaprint") or previous.get("audio_spectral") or []
    audio_ratio = _fingerprint_match_ratio(cur_audio, old_audio, 3)
    if audio_ratio >= 0.625 and video_ratio >= 0.50:
        return f"音频 {audio_ratio:.0%} + 画面 {video_ratio:.0%} 重合"
    return None


def find_content_duplicate(fingerprints, st):
    """跨 URL、跨平台查找相同成片。历史记录没指纹时自动跳过。"""
    for slug, old in iter_published_parts(st):
        reason = fingerprint_duplicate(fingerprints, old["fingerprints"])
        if reason:
            return {"slug": slug, "bvid": old["bvid"], "reason": reason}
    return None


def diversify_source_candidates(candidates, limit, per_family=2):
    """Try several source families before spending all six slots on one archive."""
    families={}
    for candidate in candidates:
        extra=candidate.get('extra') or {}
        if extra.get('collection_title') and extra.get('bvid'):
            family=('collection',extra['bvid'])
        else:
            family=('author',candidate.get('author') or candidate.get('source') or 'unknown')
        families.setdefault(family,[]).append(candidate)
    selected=[]
    while len(selected)<limit and any(families.values()):
        for queue in families.values():
            count=min(per_family,len(queue),limit-len(selected))
            selected.extend(queue[:count])
            del queue[:count]
    return selected


class SourceDurationRejected(RuntimeError):
    """A positive, measured duration is outside the source admission policy."""

    def __init__(self, duration):
        self.duration = duration
        super().__init__(f"时长 {duration:.0f}s 不在 [{MIN_DUR},{MAX_DUR}]")


def validate_source_duration(duration):
    # Unknown/invalid media may be a partial download; keep its normal retry.
    if not math.isfinite(duration) or duration <= 0:
        raise RuntimeError("源片时长无法确认，保留下载重试")
    if not MIN_DUR <= duration <= MAX_DUR:
        raise SourceDurationRejected(duration)


def pick(items, st, n, audit=None):
    now = time.time()
    from collections import Counter
    excluded = Counter()
    video_records = 0
    done = {e.get("key") for e in st["dispatched"] if e.get("key")} | {e.get("key") for e in st["rejected"] if e.get("key")}
    # 已发布过的 key/source_url：绝不能因 pending_retry 残留被重新派发
    # （2026-08-25 事故：同一视频 BV1yM8x6ZEZy 连续 4 天被重复投稿）
    published_slugs = set(st.get("published", {}).keys())
    published_keys = {e.get("key") for e in st["dispatched"] if e.get("key") and e.get("slug") in published_slugs}
    published_srcs = {info.get("source_url", "") for info in st.get("published", {}).values() if info.get("source_url")}
    # 重试项：3 次失败后会进 rejected，这里从 retry_list 重新加回候选
    retry_ready = []
    rejected_keys = {x.get('key') for x in st['rejected'] if x.get('key')}
    rejected_vids = {x.get('video_id') for x in st['rejected'] if x.get('video_id')}
    retry_waiting = []
    paused_sources = {retired.recut_slug(e.get('source_url')) for e in st['dispatched']
                      if e.get('slug') in REVIEW_PAUSED_SLUGS}
    attempted_sources = {retired.recut_slug(e.get('source_url')) for e in st['dispatched']}
    attempted_sources.update(retired.recut_slug(url) for url in published_srcs)
    # A historical upload outside the verified archive with no ranges would
    # fail the source guard at render time. Avoid spending a job on it.
    for info in st.get('published', {}).values():
        if (not info.get('parts') and info.get('bvid') and not info.get('source_segments')
                and not retired.retired_video(info['bvid'])):
            paused_sources.add(retired.recut_slug(info.get('source_url')))
    for x in st.get("pending_retry", []):
        if x.get('key') in rejected_keys or x.get('video_id') in rejected_vids:
            continue
        if x.get("key") in published_keys:
            continue  # 已发布过，不再重试
        if (x.get("page_url") or "").strip() in published_srcs:
            continue
        if now - x.get("ts", 0) > 30 * 60 and x.get("retries", 0) < 3:
            retry_ready.append(x)
        else:
            retry_waiting.append(x)
    done -= {x["key"] for x in retry_ready}
    done |= {x['key'] for x in retry_waiting if x.get('key')}
    cooling = {e.get("video_id") for e in st["dispatched"]
               if e.get("video_id") and now - e.get("ts", 0) < SAME_VIDEO_COOLDOWN}
    cooling |= {e.get("video_id") for e in st["rejected"] if e.get("video_id")}
    cooling -= {x["video_id"] for x in retry_ready}
    cooling |= {x['video_id'] for x in retry_waiting if x.get('video_id')}
    # 排除已发布的视频（防止重复采集自己发的）
    published_bvs = {info.get("bvid", "") for info in st.get("published", {}).values()}
    # 微博噪音：不是林园本人视频的常见噪音关键词
    NOISE_EXTRA = re.compile(
        r"超话|小说|灯花笑|张子墨|好事多墨|木槿|"
        r"白居易|绿含滋|水风清|四韵|诗词|古诗|"
        r"陈育哲|张甜甜|胡以信|案例黑料|跟风后悔|姐妹|"
        r"两园共|打榜|应援|周边|同人|"
        r"假价值|假投机|假风险|假茅|卖书|会员|"
        r"远离林园|大势已去|时运已去|"
        r"墓园|公墓|墓地|陵园|骨灰|"
        r"灯花笑|宏成|版税|打赏|签约|出版"
    )
    cands = []
    for it in items:
        url, page = it.get("video_url") or "", it.get("url") or ""
        # 兼容旧 data.json：video_url 可能在 extra 的 video_url / mp4_url 字段
        # （2026-08-29 修复：抖音/网易/好看的直链在 extra.mp4_url，之前只查顶层 video_url 导致被当「无视频」过滤）
        extra = it.get("extra") or {}
        if isinstance(extra, str):
            try:
                extra = json.loads(extra)
            except Exception:
                extra = {}
        if not isinstance(extra, dict):
            extra = {}
        if not url:
            url = extra.get("video_url", "") or extra.get("mp4_url", "")
        # 必须有视频：有直链、或B站链接、或腾讯页面（dispatch 会解析）、或 extra 标记 has_video
        has_video = (bool(url) or "bilibili.com/video/" in page
                     or "news.qq.com" in page or extra.get("has_video", False))
        if not has_video:
            excluded['no_video'] += 1
            continue
        video_records += 1
        # 有直链或B站链接 → 可用；有页面链接 → 也可用
        if not url and "bilibili.com/video/" not in page and not page:
            excluded['no_source_url'] += 1
            continue
        key = it.get("id") or page or url
        vid = video_id_of(page, url)
        recut = retired.recut_slug(page or url)
        if recut and (key in done or recut in done or recut in attempted_sources or recut in published_slugs):
            # A spent import ID alone cannot establish that a previous run
            # used this retired mother. Require matching source history.
            if (key in rejected_keys or recut in published_slugs or recut in paused_sources
                    or (key in done and recut not in attempted_sources)):
                excluded['recut_blocked'] += 1
                continue
            key = recut
        if not key or key in done or vid in cooling:
            excluded['already_attempted_or_cooling'] += 1
            continue
        # 排除已发布的视频（BV 号匹配）
        if vid in published_bvs or retired.retired_video(vid):
            excluded['published_video'] += 1
            continue
        title = it.get("title") or ""
        # 剪辑二创（碎片/标题党）→ 拒；完整原片 → 收
        event_candidate=id(it) in st.get('_event_candidates',())
        if not event_candidate and clip_title_rejected(it,extra,now):
            excluded['clip_title'] += 1
            continue
        if NOISE.search(title):
            excluded['unrelated'] += 1
            continue                                     # 老虎公园不是林园
        if NOISE_EXTRA.search(title):
            excluded['noise'] += 1
            continue                                     # 微博噪音
        if AI_NOISE.search(title):
            excluded['ai_content'] += 1
            continue                                     # AI 问答噪音（元宝/豆包等，非林园本人视频）
        # 标题必须能证明是林园本人发言；只“提到林园”的二手解说不再放行。
        if not event_candidate and not item_has_target_speaker(it,extra):
            excluded['speaker_unconfirmed'] += 1
            continue
        # 已发主题两周内不再调度。最终成片标题和三重内容指纹还会在投稿前复检，
        # 这里先挡住明显重复，避免浪费下载、ASR 和编码算力。
        topic_dup = find_recent_topic(title, st, now=now)
        if topic_dup:
            excluded['published_topic_cooldown'] += 1
            if audit is None:
                log_event("dedup", f"候选主题冷却中，跳过 {key}",
                          f"与 {topic_dup['bvid'] or topic_dup['slug']} 相似 {topic_dup['score']:.0%}")
            continue
        # 竞品目录全部进入素材库作溯源线索，但永不直接调度。除了作者名，
        # 再检查 source_role，避免后续改作者字段时意外把参考条目当成片源。
        if (it.get("author", "") in COMPETITOR_AUTHORS
                or extra.get("source_role") in {"reference", "catalog_only"}
                or extra.get("no_reprint") == 1
                or extra.get("direct_dispatch") is False):
            excluded['reference_only'] += 1
            continue
        from source_admission_guard import restriction as source_restriction
        if source_restriction(page,[]):
            excluded['reference_only'] += 1
            continue
        cands.append({"key": key, "video_id": vid,
                      "title": title[:60],
                      "video_url": url, "page_url": page,
                      "source": it.get("source", ""),
                      "author": it.get("author", ""),
                      "publish_time": it.get("publish_time") or "",
                      "extra": extra})
    initial_candidates = len(cands)
    eligible = []
    for c in cands:
        duration = candidate_duration(c)
        # Apply hard eligibility before selecting among copies. An unusable
        # nine-hour compilation must never suppress a usable interview.
        if duration and not MIN_DUR <= duration <= MAX_DUR:
            excluded['too_short' if duration < MIN_DUR else 'over_limit'] += 1
            continue
        eligible.append(c)
    seen_recuts = set()
    cands = []
    for candidate in dedup_by_title(eligible):
        recut = retired.recut_slug(candidate['page_url'] or candidate['video_url'])
        if recut and recut in seen_recuts:
            continue
        seen_recuts.add(recut)
        cands.append(candidate)
    excluded['duplicate_source'] += len(eligible) - len(cands)
    if audit is not None:
        audit.update(version=1, updated_at=int(now), records=len(items),
                     video_records=video_records, initial_candidates=initial_candidates,
                     duration_eligible_records=len(eligible), candidate_count=len(cands),
                     known_duration_candidates=sum(candidate_duration(c) > 0 for c in cands),
                     unknown_duration_candidates=sum(candidate_duration(c) == 0 for c in cands),
                     excluded=dict(excluded))

    def source_score(c):
        """平台/API不是原发者证明；仅已核验的来源登记享有一手优先。"""
        from source_priority import publisher_priority
        return publisher_priority(c)

    def title_score(t):
        t = t.lower()
        score = 0
        # 高质量关键词：完整访谈/路演/直播回放/最新采访
        high = ["完整版", "完整", "访谈", "路演", "直播回放", "最新采访", "最新发声", "全集", "最新", "股东大会"]
        for k in high:
            if k in t:
                score += 10
                break
        # 有具体数字/观点
        if __import__('re').search(r"\d+", t):
            score += 8
        # 核心投资主题
        for k in ["投资", "医药", "消费", "茅台", "垄断", "AI", "风险", "回报"]:
            if k in t:
                score += 4
        # "林园"开头（本人视频）
        if t.startswith("林园"):
            score += 5
        # 二创/剪辑类减分
        low = ["精华版", "剪辑", "混剪", "恶搞", "鬼畜", "吐槽", "Reaction", " reaction"]
        for k in low:
            if k in t:
                score -= 15
        return score

    def freshness_score(c):
        from source_priority import freshness_evidence
        c['freshness_evidence'] = freshness_evidence(c, now)
        return c['freshness_evidence']['score']

    def duration_score(c):
        """已知时长且合适的加分。"""
        dur = candidate_duration(c)
        # 2026-09-01 修正：原规则给 120~600s 最高分，而那正是「短二创切片」的时长，
        # 直接导致一直抓二创。素材应该是「完整原片」，短片由我们自己拆条产出。
        # 依据：同期 B站林园内容实测，10~30 分钟完整版播放中位 1055（最高段），
        # 1~3 分钟切片中位 514（最低段）；而竞品高播放长视频都是 20~60 分钟完整采访。
        if dur >= 1800:            # 30 分钟以上：完整采访/直播回放，最优
            return 16
        if 900 <= dur < 1800:      # 15~30 分钟：较完整
            return 14
        if 600 <= dur < 900:       # 10~15 分钟
            return 11
        if 300 <= dur < 600:       # 5~10 分钟
            return 6
        if 120 <= dur < 300:       # 2~5 分钟：多半是二创切片
            return 2
        if 60 <= dur < 120:
            return 0
        return 0  # 未知或太短

    # 画面重包装的搬运号：素材上有大面积自制贴片，裁不掉（2026-09-01 逐帧看图确认）
    HEAVY_PACKAGING = {
        "投资就是滚雪球": "左上角常驻黄色大字标题 + 红字日期，左侧无裁切空间",
        "昕礽果复利增长": "左中部水印，位置在画面核心区，无法裁切",
        "股海淘沙": "竖版拼贴 + 上下黑边大字",
    }

    def packaging_score(c):
        a = (c.get("author") or "").strip()
        return -12 if a in HEAVY_PACKAGING else 0

    from source_priority import TopicPublicationPriority, family as source_family, observed_priorities
    topic_priority = TopicPublicationPriority(st, now, st.get("_reader_feedback"))
    source_history = observed_priorities(st, now)
    for candidate in cands:
        evidence = source_history.get(source_family(candidate))
        if evidence:
            candidate['source_priority_evidence'] = evidence

    def quality_score(c):
        return (source_score(c) + title_score(c["title"]) +
                freshness_score(c) + duration_score(c) + packaging_score(c) +
                topic_priority.source_bonus(c['title']) +
                (c.get('source_priority_evidence') or {}).get('adjustment', 0))

    # 按综合质量分降序
    from source_priority import recording_recency_rank
    cands.sort(key=lambda c: (recording_recency_rank(c, now), -quality_score(c)))
    return diversify_source_candidates(cands,n)


def complete_short_candidate(candidate):
    return 60<=candidate_duration(candidate)<=110


def pick_for_shortfall(items, state, limit, audit, treatment_needed=False, ordinary_needed=False, *,
                       field_nominations=None):
    """Apply the required source class BEFORE the bounded attempt window.

    All original admission/dedup/ranking gates still run once. Scanning the
    whole admitted catalogue is not a download, worker or quality approval.
    Ordinary-only admission keeps its exact existing ordering and limit.
    """
    if not treatment_needed and not ordinary_needed:
        return pick(items,state,limit,audit=audit)
    if (field_nominations is not None and treatment_needed and state.get('published')
            and state.get('_field_discovery') is True):
        try:
            proposals=field_nominations(items,state,sys.modules[__name__])
            state=dict(state,_event_candidates=proposals)
            audit['event_nominations']=len(proposals)
        except (OSError,ImportError,KeyError,TypeError,ValueError,AttributeError) as exc:
            log.warning('补充现场候选不可用，继续正常选片 %s',type(exc).__name__)
    pool=pick(items,state,max(limit,len(items)),audit=audit)
    long=[c for c in pool if experiment.long_candidate(c)] if treatment_needed else []
    if long:
        from weibo_long_admission import quality_rank
        long.sort(key=quality_rank)
    remaining=[c for c in pool if not treatment_needed or not experiment.long_candidate(c)]
    shorts=[c for c in remaining if complete_short_candidate(c)][:2] if ordinary_needed else []
    mothers=[c for c in remaining if 900<=candidate_duration(c)<=MAX_DUR][:2] if ordinary_needed else []
    # Missing duration is not evidence of a short source. Give one eligible
    # probe a place before truncation, while the actual dispatcher still checks
    # active probes, the two-per-CST-day budget and the shared six-worker cap.
    probes=([c for c in remaining if experiment_duration_probe_allowed(c,state,[],
        dict(portrait=1),known_long_available=False)][:1]
        if treatment_needed and not long and inventory_targets.active() else [])
    # An ~80-second delivery need not come from an ~80-second mother.
    # Keep complete longer mothers producing alongside short opportunities.
    ordered=long+probes+mothers+shorts+[c for c in remaining
        if c not in shorts and c not in probes and c not in mothers]
    selected=ordered[:limit]
    audit['dispatch_window']=dict(version=1,reason='required_treatment_shortfall' if treatment_needed else 'ordinary_backlog_shortfall',
        admitted_candidates=len(pool),known_long_candidates=sum(experiment.long_candidate(c) for c in pool),
        attempt_limit=limit,selected_candidates=len(selected),
        selected_known_long=sum(experiment.long_candidate(c) for c in selected),
        short_complete_candidates=sum(complete_short_candidate(c) for c in pool),
        selected_short_complete=sum(complete_short_candidate(c) for c in selected),
        selected_unknown_duration_probes=sum(c in probes for c in selected),
        selected_ordinary_mothers=sum(c in mothers for c in selected),
        priority_short_opportunities=len(shorts),priority_ordinary_mothers=len(mothers),
        priority_applied_before_limit=True,quality_gates_relaxed=False)
    return selected


def source_admission_audit(items, state):
    """Read-only ledger of the exact dispatch gate, not a second approximation."""
    audit = {}
    candidates = pick(items, state, len(items), audit=audit)
    audit['candidates'] = [dict(key=c['key'], title=c['title'], source=c['source'],
        author=c['author'], url=c['page_url'], duration_sec=candidate_duration(c)) for c in candidates]
    return audit


# ---------- 下载 ----------

_BILI_OPENER = None


def bili_opener():
    """带 buvid 指纹的会话。B站 CDN 对 curl/裸 UA 直接 403（FC 实测），
    必须走 fetch_bilibili.py 那套：首页 → finger/spi 拿 buvid3/4 → 同会话下载。"""
    global _BILI_OPENER
    if _BILI_OPENER is not None:
        return _BILI_OPENER
    import http.cookiejar
    jar = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    op.addheaders = [("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/126.0.0.0 Safari/537.36"),
                     ("Accept-Language", "zh-CN,zh;q=0.9"),
                     ("Referer", "https://www.bilibili.com/")]
    try:
        op.open("https://www.bilibili.com/", timeout=20).read()
        spi = json.loads(op.open(
            "https://api.bilibili.com/x/frontend/finger/spi", timeout=20).read().decode())
        for n, val in (("buvid3", spi["data"]["b_3"]), ("buvid4", spi["data"]["b_4"])):
            jar.set_cookie(http.cookiejar.Cookie(
                0, n, val, None, False, ".bilibili.com", True, False,
                "/", True, False, None, False, None, None, {}))
    except Exception as e:
        log.warning(f"buvid cookie 获取失败（可能触发 403/412）: {e}")
    _BILI_OPENER = op
    return op


def download(cand, dest, _retried=False):
    try:
        return _download_inner(cand, dest)
    except urllib.error.HTTPError as e:
        if e.code in (412, 403) and not _retried and not cand["video_url"]:
            # B站 WAF 是按会话/IP 时间窗挑战的，换新会话重来一次常能过
            global _BILI_OPENER
            _BILI_OPENER = None
            log.info(f"    {e.code}，换新会话重试一次")
            time.sleep(3)
            return download(cand, dest, _retried=True)
        raise


def weibo_refresh_url(page_url):
    """从微博页面 URL 重新获取视频直链（直链会过期）。"""
    import http.cookiejar, urllib.parse, re as _re
    mid = page_url.rstrip("/").split("/")[-1]
    log.info(f"    微博刷新直链: mid={mid}")
    jar = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    op.addheaders = [("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")]
    # 访客票据
    fp = json.dumps({"os": "1", "browser": "Chrome120,0,0,0", "fonts": "undefined",
                     "screenInfo": "1920*1080*24", "plugins": ""})
    body = urllib.parse.urlencode({"cb": "gen_callback", "fp": fp}).encode()
    txt = op.open(urllib.request.Request(
        "https://passport.weibo.com/visitor/genvisitor",
        data=body, headers={"Content-Type": "application/x-www-form-urlencoded",
                           "Referer": "https://passport.weibo.com/visitor/visitor"}),
        timeout=25).read().decode("utf-8", "ignore")
    m = _re.search(r"\((\{.*\})\)", txt, _re.S)
    if not m:
        raise RuntimeError("微博 genvisitor 失败")
    tid = json.loads(m.group(1))["data"]["tid"]
    op.open(urllib.request.Request(
        f"https://passport.weibo.com/visitor/visitor?a=incarnate&t={urllib.parse.quote(tid)}"
        "&w=2&c=095&gc=&cb=cross_domain&from=weibo&_rand=0"), timeout=25).read()
    try:
        op.open("https://weibo.com/", timeout=20).read()
    except Exception:
        pass
    xsrf = next((c.value for c in jar if c.name == "XSRF-TOKEN"), "")
    # 搜索 API 找到这条微博
    data = json.loads(op.open(urllib.request.Request(
        f"https://weibo.com/ajax/statuses/show?id={mid}",
        headers={"Accept": "application/json", "X-XSRF-TOKEN": xsrf,
                 "Referer": f"https://weibo.com/"}), timeout=25).read().decode())
    media = (data.get("page_info") or {}).get("media_info") or {}
    from weibo_media import best_mp4
    vurl = best_mp4(media)
    if not vurl:
        raise RuntimeError("微博无视频或直链提取失败")
    log.info(f"    ✓ 新直链: {vurl[:60]}")
    return vurl


def yicai_refresh_url(page_url):
    """第一财经文章页重新换取带签名的 MP4 直链。"""
    import html
    req = urllib.request.Request(page_url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 Chrome/120.0 Safari/537.36",
        "Referer": "https://www.yicai.com/",
    })
    page = urllib.request.urlopen(req, timeout=45).read().decode("utf-8", "ignore")
    match = re.search(r'https?://[^\s"\'<>]+?\.mp4[^\s"\'<>]*', page, re.I)
    if not match:
        raise RuntimeError("第一财经原文页未找到 MP4 直链")
    return html.unescape(match.group(0).replace("\\/", "/"))


def tencent_resolve_url(page_url):
    """腾讯新闻页面 URL → (视频真直链, 时长秒)。两段解析：
    getWebVideo 拿 vid → getinfo 换真直链。
    playurl 字段是假直链（跳转页），必须走 getinfo。
    时长用于下载前预检，短视频直接跳过。"""
    m = re.search(r"(\d{8}[A-Z]\w+)", page_url or "")
    if not m:
        raise RuntimeError(f"无法提取腾讯文章 ID: {page_url}")
    art_id = m.group(1)
    log.info(f"    腾讯解析: article={art_id}")
    req = urllib.request.Request(
        f"https://i.news.qq.com/getWebVideo?id={art_id}&appver=29_android_7.6.10",
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0"})
    data = json.loads(urllib.request.urlopen(req, timeout=25).read().decode("utf-8", "ignore"))
    if data.get("ret") != 0:
        raise RuntimeError(f"getWebVideo 失败 ret={data.get('ret')}")
    video = ((data.get("video_channel") or {}).get("video") or {})
    vid = video.get("vid") or ""
    if not vid:
        raise RuntimeError("腾讯文章无视频")
    # 时长格式 "MM:SS" → 秒，用于下载前预检
    dur = 0
    dm = re.match(r"(\d+):(\d+)(?::(\d+))?", str(video.get("duration") or ""))
    if dm:
        parts = [int(x) for x in dm.groups() if x is not None]
        dur = (parts[0] * 60 + parts[1]) if len(parts) == 2 else (parts[0] * 3600 + parts[1] * 60 + parts[2])
    info_req = urllib.request.Request(
        f"https://vv.video.qq.com/getinfo?vids={vid}"
        "&platform=101001&charge=0&otype=json&defn=shd",
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0",
                 "Referer": "https://v.qq.com/"})
    raw = urllib.request.urlopen(info_req, timeout=25).read().decode("utf-8", "ignore")
    if raw.startswith("<?xml"):
        em = re.search(r"<em>(\w+)</em>", raw)
        raise RuntimeError(f"getinfo 拒绝 vid={vid} code={em.group(1) if em else '?'}（视频可能已被限制播放）")
    info = json.loads(re.sub(r"^QZOutputJson=|;$", "", raw.strip()))
    videos = ((info.get("vl") or {}).get("vi")
              or (info.get("vl") or {}).get("vl") or [{}])
    item = videos[0]
    host = ((item.get("ul") or {}).get("ui") or [{}])[0].get("url", "")
    fn, vkey = item.get("fn", ""), item.get("fvkey", "")
    if not (host and fn and vkey):
        raise RuntimeError("getinfo 字段缺失")
    url = f"{host.rstrip('/')}/{fn}?vkey={vkey}"
    log.info(f"    ✓ 腾讯直链: {url[:70]}")
    return url, dur


def _curl_download(url, dest, referer, user_agent=None):
    """可续传的长视频下载；失败时保留 .part，下一次重试从断点继续。"""
    dest = Path(dest)
    part = dest.with_suffix(dest.suffix + ".part")
    cmd = [
        # FC's system curl predates --retry-all-errors. Keep the compatible
        # transient retry and resume options; unknown flags abort before I/O.
        "curl", "-fL", "--retry", "5",
        "--retry-delay", "2", "--connect-timeout", "30",
        "--max-time", "900", "--continue-at", "-",
        "-H", f"Referer: {referer}",
    ]
    if user_agent:
        cmd += ["-H", f"User-Agent: {user_agent}"]
    cmd += ["-o", str(part), url]
    subprocess.run(cmd, check=True, timeout=960)
    if not part.exists() or part.stat().st_size < 10240:
        raise RuntimeError("下载结果为空或异常小")
    part.replace(dest)


def _hls_download(url, dest, referer, user_agent):
    """让 ffmpeg 从 HLS 主播放表选择最高码率，并在瞬断后重连。"""
    dest = Path(dest)
    part = dest.with_suffix(dest.suffix + ".part.mp4")
    part.unlink(missing_ok=True)
    headers = f"User-Agent: {user_agent}\r\nReferer: {referer}\r\n"
    try:
        subprocess.run([
            "ffmpeg", "-y", "-loglevel", "error",
            "-rw_timeout", "30000000", "-reconnect", "1",
            "-reconnect_streamed", "1", "-reconnect_delay_max", "10",
            "-headers", headers, "-i", url, "-map", "0:v:0", "-map", "0:a?",
            "-c", "copy", "-movflags", "+faststart", str(part),
        ], check=True, timeout=960)
        if not part.exists() or part.stat().st_size < 10240:
            raise RuntimeError("HLS 下载结果为空或异常小")
        part.replace(dest)
    except Exception:
        part.unlink(missing_ok=True)
        raise


def _download_inner(cand, dest):
    if cand["video_url"] and "weibocdn" in cand["video_url"]:
        # 微博直链 → 带 Referer 下载
        log.info("    微博直链，带 Referer 下载")
        try:
            _curl_download(cand["video_url"], dest, "https://weibo.com/")
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, RuntimeError):
            # 直链过期/403 → 刷新直链重试
            log.info("    直链下载失败，刷新微博直链")
            new_url = weibo_refresh_url(cand["page_url"])
            cand["video_url"] = new_url
            dest.with_suffix(dest.suffix + ".part").unlink(missing_ok=True)
            _curl_download(new_url, dest, "https://weibo.com/")
        if not dest.exists() or dest.stat().st_size < 10240:
            # 文件太小 → 可能是错误页面，刷新直链重试
            if cand["video_url"] and "weibocdn" in cand.get("video_url", ""):
                log.info("    文件异常，刷新微博直链")
                new_url = weibo_refresh_url(cand["page_url"])
                cand["video_url"] = new_url
                dest.with_suffix(dest.suffix + ".part").unlink(missing_ok=True)
                _curl_download(new_url, dest, "https://weibo.com/")
            if not dest.exists() or dest.stat().st_size < 10240:
                raise RuntimeError("微博直链下载失败")
    elif cand["video_url"]:
        # 其他直链 → 直接下载（带浏览器 UA + 防盗链 Referer）
        # （2026-08-29 修复：网易/好看/抖音 CDN 有防盗链，裸 curl 无 UA/Referer 会被 403）
        _ua = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
        _ref = "https://www.baidu.com/"
        _v = cand["video_url"]
        if "163.com" in _v or "netease" in str(cand.get("source", "")):
            _ref = "https://www.163.com/"
        elif "bdstatic" in _v or "haokan" in str(cand.get("source", "")):
            _ref = "https://haokan.baidu.com/"
        elif "snssdk" in _v or "douyin" in str(cand.get("source", "")):
            _ref = "https://www.douyin.com/"
        elif "yicai" in _v or "yicai" in str(cand.get("source", "")):
            _ref = "https://www.yicai.com/"
        # 网易记录同时保留 m3u8 和推导出来的 SD mobile MP4。优先让 ffmpeg
        # 从 HLS 主播放表选择最高码率；HLS 失效时再回退可续传的 MP4。
        _extra = cand.get("extra") or {}
        _hls = _extra.get("m3u8_url", "") if isinstance(_extra, dict) else ""
        if "netease" in str(cand.get("source", "")) and _hls:
            try:
                log.info("    网易 HLS 最高码率下载")
                _hls_download(_hls, dest, _ref, _ua)
            except Exception as exc:
                log.warning(f"    网易 HLS 失败，回退 MP4 续传：{exc}")
                _curl_download(cand["video_url"], dest, _ref, _ua)
        else:
            try:
                _curl_download(cand["video_url"], dest, _ref, _ua)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired, RuntimeError):
                if "yicai" not in str(cand.get("source", "")):
                    raise
                log.info("    第一财经签名直链失效，从原文页刷新")
                cand["video_url"] = yicai_refresh_url(cand["page_url"])
                dest.with_suffix(dest.suffix + ".part").unlink(missing_ok=True)
                _curl_download(cand["video_url"], dest, _ref, _ua)
    else:                                                # B站：带指纹的会话走全程
        op = bili_opener()
        bvid = cand["video_id"]
        log.info(f"    view {bvid}")
        v = json.loads(op.open(
            f"https://api.bilibili.com/x/web-interface/view?bvid={bvid}",
            timeout=30).read())
        cid = v["data"]["cid"]
        log.info("    playurl")
        p = json.loads(op.open(
            f"https://api.bilibili.com/x/player/playurl?bvid={bvid}&cid={cid}"
            "&qn=80&fnval=1&high_quality=1", timeout=30).read())
        durl = (p.get("data") or {}).get("durl") or []
        if not durl:
            raise RuntimeError("无可用流")
        log.info("    下载流")
        req = urllib.request.Request(
            durl[0]["url"],
            headers={"Referer": cand["page_url"] or "https://www.bilibili.com/"})
        with op.open(req, timeout=240) as r, open(dest, "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
    dur = mp4_duration(dest)
    log.info(f"    文件大小: {dest.stat().st_size/1024:.0f} KB, 时长: {dur:.0f}s")
    validate_source_duration(dur)
    return dur


# ---------- staging release 中转 ----------

def staging_release_id():
    try:
        return gh("GET", f"/releases/tags/{RELEASE_TAG}")["id"]
    except Exception:
        return gh("POST", "/releases", {
            "tag_name": RELEASE_TAG, "target_commitish": "main",
            "name": "Staging 素材中转", "prerelease": True})["id"]


def upload_asset(rel_id, path):
    name = Path(path).name
    assets = gh("GET", f"/releases/{rel_id}/assets?per_page=100")
    for a in (assets if isinstance(assets, list) else []):
        if a["name"] == name:
            gh("DELETE", f"/releases/assets/{a['id']}")
    up = f"https://uploads.github.com/repos/{REPO}/releases/{rel_id}/assets?name={name}"
    req = urllib.request.Request(up, data=Path(path).read_bytes(), method="POST",
                                 headers={"Authorization": f"Bearer {TOKEN}",
                                          "Content-Type": "video/mp4"})
    with urllib.request.urlopen(req, timeout=600) as r:
        assert json.loads(r.read())["state"] == "uploaded"
    return f"https://github.com/{REPO}/releases/download/{RELEASE_TAG}/{name}"


# ---------- FC 路由（一个函数挂两个定时触发器）----------

def production_config():
    """Read local deployed code/config without fetching multi-MB remote ledgers."""
    import hashlib
    import audience_copy
    import title_rewrite
    import source_admission_guard
    import caption_readability
    from experiment_runtime import health as experiment_runtime_health
    return {"ok": True, "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "inventory_backlog_targets": dict(version=inventory_targets.VERSION,
                effective_from=inventory_targets.EFFECTIVE_FROM,ordinary=inventory_targets.ORDINARY_TARGET,
                treatment=inventory_targets.TREATMENT_TARGET,seeds=inventory_targets.SEED_TARGET),
            "caption_readability_version": caption_readability.VERSION,
            "caption_readability_sha256": hashlib.sha256(Path(caption_readability.__file__).read_bytes()).hexdigest(),
            "title_policy_sha256": hashlib.sha256(Path(title_rewrite.__file__).read_bytes()).hexdigest(),
            "source_admission_guard_sha256": hashlib.sha256(Path(source_admission_guard.__file__).read_bytes()).hexdigest(),
            "source_restrictions_sha256": hashlib.sha256((source_admission_guard.BASE/'source_restrictions.json').read_bytes()).hexdigest(),
            "audience_copy_version": audience_copy.VERSION,
            "audience_copy_sha256": hashlib.sha256(Path(audience_copy.__file__).read_bytes()).hexdigest(),
            "publishing_experiment_version": experiment.VERSION,
            "publishing_experiment_sha256": hashlib.sha256(Path(experiment.__file__).read_bytes()).hexdigest(),
            "experiment_runtime": experiment_runtime_health(),
            "publishing_experiment": dict(id=experiment.EXPERIMENT_ID,start=experiment.START,
                end_exclusive=experiment.END_EXCLUSIVE,control_slots=[1,3],treatment_slots=[2,4],
                weekly_full_control_hour_beijing=16),
            "required_treatment_slots": dict(effective_from=REQUIRED_TREATMENT_SINCE,
                hours_beijing=[14,21],ordinary_fallback=False),
            "daily_limit": MAX_PUBLISH_PER_DAY, "live_min_per_day": 4,
            "copyright_requested": COPYRIGHT, "copyright_mode": "unselected",
            "landscape_hour_beijing": LANDSCAPE_HOUR, "audio_max_per_day": 0,
            "weekly_full_slot_beijing": {"weekday": 6, "hour": 21},
            "cover_styles": ["scene", "editorial", "photo", "light", "dark"],
            "presentation_versions": [1, 2], "quality_gate_version": QUALITY_GATE_VERSION,
            "production_rules_version": PRODUCTION_RULES_VERSION,
            "editorial_policy_version": editorial.VERSION, "minimum_final_seconds": editorial.MIN_SECONDS,
            "content_policy": editorial.CONTENT_POLICY,
            "duration_policy_version": editorial.DURATION_POLICY_VERSION,
            "editorial_code_sha256": hashlib.sha256(Path(editorial.__file__).read_bytes()).hexdigest(),
            "fc_cost_policy": dict(version=fc_cost_policy.VERSION,target_ratio=fc_cost_policy.TARGET_RATIO,
                runner_publish_enabled=fc_cost_policy.RUNNER_PUBLISH_ENABLED,upload_protocol=upload_transport.VERSION,
                upload_backend=fc_cost_policy.UPLOAD_BACKEND,publish_timer=fc_cost_policy.publish_timer(),
                upload_transport_sha256=hashlib.sha256(Path(upload_transport.__file__).read_bytes()).hexdigest(),
                policy_sha256=hashlib.sha256(Path(fc_cost_policy.__file__).read_bytes()).hexdigest(),
                clock_sha256=hashlib.sha256(Path(publish_clock.__file__).read_bytes()).hexdigest()),
            "experiment_observation_clock": observation_clock.policy(),
            "experiment_observation_clock_sha256": hashlib.sha256(Path(observation_clock.__file__).read_bytes()).hexdigest(),
            "dispatch_workflow_ref": "main", "publish_hours_beijing": sorted(PUBLISH_HOURS)}


def handler(event, context):
    """FC 统一入口：按触发器名字路由。

    触发器名含 dispatch → 每日调度；其余 → 投稿。
    （定时触发器的 event 是 JSON：{"triggerName": "...", "triggerTime": "..."}）
    """
    import sys
    try:
        evt = json.loads(event or "{}")
    except Exception:
        evt = {}
    name = publish_clock.event_route(evt,fc_cost_policy)
    if name == 'diagnose-config':
        # Deployment 148 completed its upload but the full inventory diagnostic
        # hit a synchronous 503. Code/timer validation must not wait for source
        # discovery or write progress logs before responding.
        return production_config()
    if name == upload_transport.TRIGGER:
        return upload_transport.worker(sys.modules[__name__],evt)
    if name == fc_cost_policy.RECOVERY_TRIGGER:
        return publish_clock.recover(sys.modules[__name__])
    if name == 'publish' and fc_cost_policy.RUNNER_PUBLISH_ENABLED:
        return publish_clock.request(gh)
    if name == observation_clock.TRIGGER:
        # Analytics must never fall through to the default publisher, acquire
        # production leases, or write the shared publication/source ledgers.
        return observation_clock.request(gh)
    log.info(f"触发器: {name or '（手动测试）'}")
    log_event("run", f"触发器 {name or '手动'} 开始运行")
    # 入口事件立即落盘，长下载/上传即使超时也能证明请求实际进入函数。
    flush_logs()
    try:
        if name == "diagnose-production":
            st = load_state()
            payload = json.loads(gh("GET", f"/contents/{DATA_JSON}?ref=main", raw=True).decode())
            items = payload if isinstance(payload, list) else payload.get("items", [])
            admission = source_admission_audit(items, st)
            return {**production_config(),
                    "in_flight_placeholders": _pending_final_count(st),
                    "source_inventory": source_inventory(st),
                    "candidate_count": admission['candidate_count'],
                    "source_admission": admission,
                    "daily_publish": st.get("daily_publish", {})}
        if name == "diagnose-ping":
            log_event("probe_ok", "FC 同步入口 ping 成功", "")
            return {"ok": True, "ts": int(time.time())}
        if name == "diagnose-fresh-six-publication":
            return fresh_six_publication_status()
        if name == 'repair-reviewed-media-0907':
            import media_repair
            import sys
            return run_with_lease('publish',lambda:media_repair.repair_known_media(evt,sys.modules[__name__]))
        if name == 'repair-reported-tracking-20261015':
            import tracking_revision
            import sys
            return run_with_lease('publish',lambda:tracking_revision.apply(sys.modules[__name__]))
        if name == 'apply-stage-revision-0912':
            import stage_revision
            import sys
            return run_with_lease('publish', lambda: stage_revision.apply(sys.modules[__name__]))
        if name == 'apply-reviewed-updates-0910':
            import reviewed_updates
            import sys
            return run_with_lease('publish', lambda: reviewed_updates.apply(sys.modules[__name__]))
        if name == 'apply-reviewed-third-video-0910':
            import reviewed_third_video
            import sys
            return run_with_lease('publish', lambda: reviewed_third_video.apply(sys.modules[__name__]))
        if name == 'apply-title-revision-0913':
            import title_revision
            import sys
            return run_with_lease('publish', lambda: title_revision.apply(sys.modules[__name__]))
        if name == "publish-tv-wine-review-once":
            return publish_tv_wine_review_once(evt)
        if name == "diagnose-release":
            return diagnose_release_download(evt, context)
        if "dispatch" in name:
            return dispatch_handler(evt, context)
        return run_with_lease('publish',lambda: publish_catchup(evt,context)
                              if name=='publish-catchup' else publish_handler(evt,context))
    finally:
        flush_logs()


# ---------- Handler 1：每日调度 ----------

def dispatch_handler(event=None, context=None, *, field_nominations=None):
    """Serialize admission; optional discovery is supplied only by the local runner."""
    return run_with_lease('dispatch',lambda:_dispatch_admitted(event,context,
                          field_nominations=field_nominations))


def ci_public_source_page(candidate):
    """Only exact public NetEase pages handled by the verified CI adapter."""
    from urllib.parse import urlsplit
    page=candidate.get('page_url') or ''
    try:
        parsed=urlsplit(page)
        valid=(parsed.scheme=='https' and parsed.hostname in {'www.163.com','m.163.com'}
            and not parsed.username and not parsed.password and not parsed.port
            and not parsed.query and not parsed.fragment
            and re.fullmatch(r'/v/video/V[A-Z0-9]+\.html',parsed.path))
    except (ValueError,TypeError):return None
    return page if valid else None


def dispatch_requires_mainland(candidate):
    """Keep the existing domestic transfer routes when admission runs on CI."""
    page = candidate.get('page_url') or ''
    video = candidate.get('video_url') or ''
    if ci_public_source_page(candidate):return False
    if not video and 'bilibili.com/video/' in page:
        return False
    if 'news.qq.com' in page:
        return True
    if 'weibo.c' in page:
        return False
    return bool(video)


def release_pipeline_lease(owner, kind, attempts=3):
    """Retry ref conflicts, but never release a lease that changed owners."""
    import base64
    for attempt in range(attempts):
        try:
            current=gh('GET',f'/contents/{DISPATCH_LEASE_KEY}?ref=main',timeout=15)
            lease=json.loads(base64.b64decode(current['content']))
            if lease.get('owner')!=owner:return False
            if not lease.get('expires_at'):return True
            gh('PUT',f'/contents/{DISPATCH_LEASE_KEY}',dict(
                message=f'chore(supply): release {kind} lease',sha=current['sha'],
                content=base64.b64encode(json.dumps(dict(owner=owner,expires_at=0)).encode()).decode()),timeout=15)
            return True
        except Exception as exc:
            log.warning('%s lease release attempt %s: %s',kind,attempt+1,type(exc).__name__)
            if attempt+1<attempts:time.sleep(attempt+1)
    log_event('lease_release_failed','调度锁释放失败，等待保守租约过期',kind)
    return False


def run_with_lease(kind, action, wait_seconds=120):
    import base64
    import uuid
    from urllib.error import HTTPError
    owner = uuid.uuid4().hex
    # Dispatch and publishing share the state file. Serialize both writers so
    # an older dispatch snapshot cannot erase a just-written upload receipt.
    key=DISPATCH_LEASE_KEY
    busy={'dispatched':0,'admission_busy':1} if kind=='dispatch' else {'published':0,'publisher_busy':1}
    # A short dispatch can win the CAS just before a scheduled upload. Wait
    # without entering the uploader; never expire/steal another writer's lease.
    deadline=time.monotonic()+(max(0,wait_seconds) if kind=='publish' else 0)
    waiting=False
    while True:
        now=int(time.time())
        current=None
        occupied=False
        try:
            current=gh('GET',f'/contents/{key}?ref=main',timeout=20)
            occupied=int(json.loads(base64.b64decode(current['content'])).get('expires_at') or 0)>now
        except HTTPError as exc:
            if exc.code!=404:raise
        if not occupied:
            payload=dict(message=f'chore(supply): claim {kind} lease',
                content=base64.b64encode(json.dumps(dict(owner=owner,kind=kind,expires_at=now+7200)).encode()).decode())
            if current:payload['sha']=current['sha']
            try:
                gh('PUT',f'/contents/{key}',payload,timeout=30)
                break
            except HTTPError as exc:
                if exc.code not in (409,422):raise
        remaining=deadline-time.monotonic()
        if remaining<=0:
            if kind=='publish':
                log_event('publish_noop','投稿未执行：共享写入锁仍被占用','publisher_busy=1; published=0')
            return busy
        if not waiting:
            log_event('publish_wait','投稿等待现有调度释放写入锁','尚未进入上传器')
            waiting=True
        time.sleep(min(5,remaining))
    try:
        result=action()
        if kind=='publish' and isinstance(result,dict) and result.get('published')==0:
            log_event('publish_noop','本次投稿调用未产生新稿件',json.dumps(result,ensure_ascii=False))
        return result
    finally:
        release_pipeline_lease(owner,kind)


def catchup_deficit(st, now=None):
    now=time.time() if now is None else now
    local=time.gmtime(now+8*3600)
    today=time.strftime('%Y-%m-%d',local)
    daily=st.get('daily_publish') or {}
    count=int(daily.get('count') or 0) if daily.get('date')==today else 0
    if daily.get('date')==today and 'published_hours' not in daily:
        # Legacy snapshots without slot receipts cannot safely infer a gap.
        due=sum(hour<=local.tm_hour for hour in PUBLISH_HOURS)
        return min(1,max(0,min(MAX_PUBLISH_PER_DAY,due)-count),len(due_publication_slots(st,now)))
    # Off-hour receipts (including last night's late uploads) cannot fill the
    # 14:00 slot. #0914 had [1, 1, 10]; due-count hid its failed landscape upload.
    return min(1, max(0, MAX_PUBLISH_PER_DAY-count), len(due_publication_slots(st, now)))


def cover_source_rank(meta):
    """Prefer a verified no-text scene, then other verified source frames."""
    proof=meta.get('cover_proof') or {}
    style=meta.get('cover_style') or proof.get('style')
    verified=(meta.get('cover_person_image_source')=='verified_source_frame'
              and meta.get('cover_person_image_verified') is True)
    if verified and style=='scene' and proof.get('no_added_text') is True and proof.get('face_fully_visible') is True:
        return -1
    return int(not (verified and style in {'scene','editorial','photo'}))


STOCK_COVER_POLICY = 2026121301


def verified_editorial_replay(proof, segments):
    """Require the same original pixels and retained interval at render and scheduling."""
    from presentation import editorial_detail_ok
    identity = proof.get('source_identity') or {}
    box = identity.get('face_box') or []
    second = identity.get('source_second')
    try:
        return (proof.get('style') == 'editorial' and proof.get('cover_layout_version') == 3
                and proof.get('source_kind') == 'verified_source_frame'
                and proof.get('face_fully_visible') is True
                and proof.get('text_face_overlap') is False
                and identity.get('engine') == 'opencv_yunet_sface_cpu'
                and identity.get('cosine_score',0) >= max(.363,identity.get('threshold',1))
                and len(box) == 4 and min(box[2:]) >= 96
                and editorial_detail_ok(identity)
                and any(s['start'] <= second < s['end'] for s in segments)
                and not cover_quality_error(proof))
    except (KeyError,TypeError,ValueError,AttributeError):
        return False


# 2026-12-16 Beijing. Keep historical replay dates reproducible.
REAL_CLIP_SINCE = 1797350400


def retained_person_cover(meta):
    """Only an identified face from the published source intervals, never a library card."""
    try:
        proof = meta.get('cover_proof') or {}
        face = proof.get('source_identity') or {}
        crop = face.get('source_frame_crop') or {}
        second = face.get('source_second', crop.get('source_second'))
        style = proof.get('style')
        alt = proof.get('public_rendition')
        return (meta.get('cover_person_image_source') == 'verified_source_frame'
                and meta.get('cover_person_image_verified') is True
                and proof.get('source_kind') == 'verified_source_frame'
                and style in ('scene','editorial') and meta.get('cover_style',style)==style
                and proof.get('face_fully_visible') is True and proof.get('feed_safe_face') is True
                and face.get('engine')=='opencv_yunet_sface_cpu'
                and face.get('cosine_score',0)>=max(.45,face.get('threshold',1))
                and type(second) in (int,float) and not crop.get('adjacent_to_retained_interval')
                and crop.get('source_second',second)==second
                and (not alt or (alt['mother_sha256']==meta['source_sha256'] and alt['source_second']==second))
                and any(a['start']<=second<a['end'] for a in meta['segments'])
                and (style!='editorial' or verified_editorial_replay(proof,meta['segments'])))
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def _reverse_closeup_evidence(context, proof, fps):
    """Validate multi-shot evidence at packaging, scheduling and publication."""
    if proof.get('engine')!='independent_shots_yunet_sface_cpu':return False
    shots=[r for r in context['roles'] if r['role']!='source_illustration']
    guests=[r for r in shots if r['role']=='guest']
    hosts=[r for r in shots if r['role']=='participant']
    if (not 5<=len(shots)<=13 or len(guests)<3 or len(hosts)<2
            or sum(r['peak']>=.50 for r in guests)<2
            or any(x['role']==y['role'] for x,y in zip(shots,shots[1:]))):return False
    def independent(r,n):
        return (r['supporting_shots']==len(r['per_shot_support'])==n
                and .45<=r['minimum_support']<=1.00001
                and min(r['per_shot_support'])>=r['minimum_support']
                and -1.00001<=r['max_opposite']<.45 and .1<=r['minimum_margin']<=2.00001)
    for row in shots:
        total=row['end_frame']-row['start_frame']
        if not .65*fps<=total or not independent(row,len(guests if row['role']=='guest' else hosts)-1):
            return False
        if row['role']=='guest':
            hits=row['direct_matches']
            if (not .25<=row['minimum_direct']<=row['peak']<=1.00001 or row['peak']<.45
                    or not max(.15*total,6)<=hits<=total or len(row['direct_by_third'])!=3
                    or min(row['direct_by_third'])<1 or sum(row['direct_by_third'])!=hits):return False
        elif row['role']!='participant' or not -1.00001<=row['peak']<.25:return False
    checks=context['jpeg_checks']
    return (len(checks)==6 and len({r['jpeg_sha256'] for r in checks})==6
            and all(re.fullmatch('[0-9a-f]{64}',r['jpeg_sha256'])
                    and abs(r['frame']+.5-t*fps)<1e-6 and independent(r,len(guests)-1)
                    for r,t in zip(checks,context['target_sample_times'])))


def _cropped_interview_samples(meta, proof, sha):
    """Require the same whole-file audit for a native crop as for a card.

    Never accept arbitrary timestamps from an otherwise valid face match.
    The common validator below also checks role continuity, time ranges,
    duration, speaker, frame counts and the source binding.
    """
    context=meta.get('interview_context') or {}
    layout=meta.get('layout_proof') or {}
    if not isinstance(context,dict) or not isinstance(layout,dict):return False
    reverse=context.get('engine')=='independent_shots_yunet_sface_cpu'
    if (meta.get('render_mode')!='crop'
            or meta.get('editorial_profile')!=(experiment.BASELINE if reverse else experiment.TREATMENT)
            or layout.get('mode')!='landscape' or layout.get('subtitle_position')!='dedicated_footer'
            or proof.get('sampling_scope')!='verified_guest_turns'
            or proof.get('same_person_frames')!=[1,2,3,4,5,6]
            or proof.get('different_person_frames') or proof.get('uncertain_frames')
            or (not reverse and context.get('engine')!='alternating_closeups_yunet_sface_per_frame_cpu')
            or context.get('mode')!='verified_interview_context_v1'
            or context.get('media_sha256')!=sha
            or not all(re.fullmatch('[0-9a-f]{64}',str(h)) for h in
                       (sha,meta.get('source_sha256'),context.get('reference_sha256')))):
        return False
    try:
        n=context['frames']
        duration=context['encoded_duration']
        count=context['matched_frames']
        if not (20<=duration<=90 and 12*duration<=n<=60*duration
                and .6*n<=count<=n and context['threshold']==.45
                and .45<=context['minimum_guest_score']<=1.00001
                and -1.00001<=context['participant_max_score']<.25
                and context['unmatched_detection_frames']==0):
            return False
        turns=context['question_times']
        others=[r for r in context['roles'] if r['role']=='participant']
        if not 2<=len(others)==len(turns)<=6 or turns[0][0]!=0:return False
        fps=n/duration
        if reverse and not _reverse_closeup_evidence(context,proof,fps):return False
        last=0
        for r,(a,b) in zip(others,turns):
            lo,hi=r['start_frame']/fps,r['end_frame']/fps
            if reverse:
                # A camera can show a listener. Each verified host shot must
                # still overlap a separate word-aligned question substantially.
                if not (last<=a<b<=duration+.1 and min(hi-lo,b-a)>=.65
                        and min(b,hi)-max(a,lo)>=max(.65,.65*min(hi-lo,b-a))):
                    return False
                last=b
                continue
            if not (0<=a<b<=duration+.1 and min(hi-lo,b-a)>=.65
                    and max(abs(a-lo),abs(b-hi))<=.8 and min(b,hi)-max(a,lo)>=.64*(b-a)):
                return False
        guest=[]
        for r in context['roles']:
            a,b=r['start_frame'],r['end_frame']
            if not 0<=a<b<=n:return False
            if r['role']=='guest':
                guest.extend(range(a,b))
                if len(guest)>n:return False
            elif r['role']=='source_illustration' and (r.get('kind')!='terminal_fade'
                    or min(b-1,n-1-a)>=.15*fps):
                return False
        times=context['target_sample_times']
        return (len(guest)==count and guest[-1]>=n-1-.15*fps and len(times)==6
                and all(abs(t*fps-(guest[int(count*(k+.5)/6)]+.5))<1e-6
                        for k,t in enumerate(times)))
    except (TypeError,ValueError,KeyError,IndexError,OverflowError,ZeroDivisionError):
        return False


def final_person_verified(meta, *, delivery=False):
    """Check the selected MP4 independently of both source and cover identity."""
    try:
        live = meta.get('render_mode')=='live_video_card'
        proof=meta.get('final_live_identity') or {}
        if not proof and not delivery:
            # Older inventory projections only persisted motion after the full
            # 5/6 live-window validation. Recheck the actual proof before upload.
            return (live and meta.get('status')=='verified'
                    and (meta.get('motion') or {}).get('passed') is True)
        sha=(meta.get('fingerprints') or {}).get('sha256')
        if not live or 'media_sha256' in proof:
            if (proof.get('primary_face') is not True or not sha or proof.get('media_sha256')!=sha
                    or meta.get('sha256',sha)!=sha):
                return False
        if (not live and proof.get('sampling_scope')!='whole_timeline'
                and not _cropped_interview_samples(meta,proof,sha)):
            return False
        engine_ok=(proof.get('engine')=='opencv_yunet_sface_cpu'
                   or (not live and proof.get('sampling_scope')=='verified_guest_turns'
                       and proof.get('engine')=='independent_shots_yunet_sface_cpu'
                       and (meta.get('interview_context') or {}).get('engine')==proof.get('engine')))
        return (engine_ok
                and (proof.get('motion') or {}).get('passed') is True
                and not final_live_identity_error(dict(meta,render_mode='live_video_card')))
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def fixed_panel_size_valid(framing, crop):
    """The blurred margin is not part of the rescaled source picture."""
    pane=framing.get('fixed_panel') or {}
    try:
        w,h=pane['active_size']
        return (pane['crop']==crop and pane['output_size']==[680,752]
                and pane['verified_frames']==pane['source_frames']>0
                and crop[2]>=256 and crop[3]>=376 and 350<=w<=min(680,2*crop[2])
                and 620<=h<=min(640,2*crop[3]) and abs(w/h-crop[2]/crop[3])<.01)
    except (TypeError,ValueError,KeyError,IndexError):
        return False


def _large_picture_landscape_ready(meta):
    """Verify the wide rendition of the current large portrait window.

    A verified inventory projection retains both motion measurements, but
    only the complete delivery carries the input plate and corner review.
    Require those again when the actual package is opened for publication.
    """
    import presentation
    source=presentation.PORTRAIT_LARGE_LIVE_REGION
    w=4*round(source['width']*720/source['height']/4)
    area=dict(x=(1280-w)//2,y=0,width=w,height=720)
    captions=dict(x=area['x']+16,y=584,width=w-32,height=136)
    layout=meta.get('layout_proof') or {}
    proof=meta.get('final_live_identity') or {}
    sha=(meta.get('fingerprints') or {}).get('sha256')
    if (meta.get('interview_context') or meta.get('layout_review_only')
            or layout.get('template')!='landscape-live-in-picture-v1'
            or layout.get('mode')!='landscape' or layout.get('subtitle_position')!='in_picture'
            or layout.get('canvas')!=dict(width=1280,height=720)
            or layout.get('live_region')!=area or layout.get('subtitle_region')!=captions
            or layout.get('subtitle_max_lines') not in (1,2)
            or proof.get('identity_region')!=area or proof.get('primary_face') is not True
            or proof.get('sampling_scope')!='whole_timeline'
            or not re.fullmatch('[0-9a-f]{64}',str(sha)) or proof.get('media_sha256')!=sha
            or not final_person_verified(meta,delivery=True)):
        return False
    for key,window in [('full_window_motion',area),('motion',dict(area,height=captions['y']))]:
        measured=proof.get(key) or {}
        if (measured.get('passed') is not True or measured.get('version')!=2026091201
                or measured.get('window')!=window):return False
    if 'landscape_reframe' not in meta and 'presentation_version' not in meta:
        return (meta.get('status')=='verified' and meta.get('sha256')==sha
                and meta.get('motion')==proof['motion'])
    frame=meta.get('landscape_reframe') or {}
    audit=meta.get('corner_review') or {}
    fingerprints=[frame.get('input_sha256'),frame.get('source_plate_sha256'),
                  audit.get('caption_free_plate_sha256'),sha]
    return (frame.get('version')==6 and frame.get('style')=='quiet'
            and frame.get('source_window')==source and frame.get('output_window')==area
            and frame.get('subtitle_timing_preserved') is True
            and audit.get('media_sha256')==sha and audit.get('passed') is True
            and audit.get('ocr_scope')=='whole_picture_before_generated_captions'
            and all(isinstance(h,str) and re.fullmatch('[0-9a-f]{64}',h) for h in fingerprints)
            and len(set(fingerprints))==4)


def portrait_release_ready(meta):
    """Use the encoded canvas, never the requested layout or the cover version."""
    try:
        size = meta.get('resolution') or {}
        live = meta.get('render_mode') == 'live_video_card'
        if live and (size.get('width'),size.get('height'))==(1280,720):
            return _large_picture_landscape_ready(meta)
        if not live and size.get('width',0) >= size.get('height',0):
            return True
        if not live or (size.get('width'),size.get('height')) != (720,1280):
            return False
        import presentation
        expected = presentation.portrait_review_layout('contrast', presentation.PORTRAIT_LARGE_LIVE_REGION)
        layout = meta.get('layout_proof') or {}
        proof = meta.get('final_live_identity') or {}
        motion = proof.get('motion') or {}
        window = dict(expected['live_region'], height=expected['subtitle_region']['y']-expected['live_region']['y'])
        sha = (meta.get('fingerprints') or {}).get('sha256')
        return (all(layout.get(k)==expected[k] for k in ('canvas','template','live_region',
                    'subtitle_position','subtitle_region','subtitle_max_lines'))
                and not meta.get('interview_context')
                and proof.get('primary_face') is True and proof.get('sampling_scope')=='whole_timeline'
                and proof.get('identity_region')==expected['live_region']
                and bool(sha) and proof.get('media_sha256')==sha
                and motion.get('passed') is True and motion.get('window')==window)
    except (TypeError,AttributeError,KeyError):
        return False


def eligible_person_cover(meta):
    from portrait_library import KIND, valid
    proof=meta.get('cover_proof') or {}
    if meta.get('cover_person_image_source')==KIND or proof.get('source_kind')==KIND:
        return (valid(meta) and not cover_quality_error(proof)
                and final_person_verified(meta,delivery=True))
    return retained_person_cover(meta)


def automatic_cover_policy_current(meta, now):
    """Require the new selection policy for automatic slots after the cutover."""
    if editorial.framing_hold(meta):return False
    if now >= REAL_CLIP_SINCE and not (portrait_release_ready(meta) and eligible_person_cover(meta) and final_person_verified(meta)):
        return False
    if now < 1797042600:  # 2026-12-12 10:30:00 Asia/Shanghai
        return True
    proof=meta.get('cover_proof') or {}
    if proof.get('automatic_cover_policy') == 2026121201:
        return True
    replay=proof.get('stock_cover_replay') or {}
    video_sha=meta.get('sha256') or (meta.get('fingerprints') or {}).get('sha256')
    source_sha=meta.get('source_sha256')
    outcomes = {'verified_scene','retained_verified_fallback'}
    if (replay.get('policy') == STOCK_COVER_POLICY and replay.get('outcome')=='verified_editorial'
            and cover_source_rank(meta) == 0 and verified_editorial_replay(proof,meta.get('segments'))):
        outcomes.add('verified_editorial')
    return (replay.get('policy') in (2026121201, STOCK_COVER_POLICY)
            and replay.get('outcome') in outcomes
            and bool(re.fullmatch('[a-f0-9]{64}',str(video_sha or '')))
            and bool(re.fullmatch('[a-f0-9]{64}',str(source_sha or '')))
            and replay.get('video_sha256')==video_sha
            and replay.get('source_sha256')==source_sha)


def required_treatment_slot(plan):
    return bool(plan and plan.get('planned')==experiment.TREATMENT
                and plan.get('slot','')[:10]>=REQUIRED_TREATMENT_SINCE)


def treatment_slot_deadline(plan):
    if not plan or plan.get('slot_number') not in (2,4):return None
    start=publication_slot_time(plan['slot'])
    if required_treatment_slot(plan):
        return start+(24-int(plan['slot'][-2:]))*3600
    return start+(100 if plan['slot_number']==2 else 40)*60


def treatment_wait_until(stock,plan,now=None):
    """Reserve both required T slots for same-day recovery; return without sleep.

    Earlier comparison fallback windows remain unchanged historically. Since
    the hard daily requirement, ordinary stock cannot exhaust the four slots
    before a late qualified story arrives. Controls remain eligible at 10/16.
    """
    if (not plan or plan.get('planned')!=experiment.TREATMENT
            or stock.get('inventory_fresh') is not True or 'experiment_ready' not in stock):return None
    ready=stock.get('experiment_ready') or {}
    wide=int(ready.get('landscape') or 0);portrait=int(ready.get('portrait') or 0)
    number=plan.get('slot_number')
    if (plan.get('planned_column') == dialogue.COLUMN and stock.get('dialogue_ready', 0) > 0):
        return None
    if (number==2 and wide>0) or (number==4 and wide+portrait>0):return None
    if number not in (2,4):return None
    start=publication_slot_time(plan['slot'])
    deadline=treatment_slot_deadline(plan)
    stamp=time.time() if now is None else now
    return deadline if start<=stamp<deadline else None


def bound_slot_records(records, digest):
    """Preserve the planned SHA and original index through the per-batch sort."""
    return [dict(r, parts=[p for p in r.get('parts', [])
                          if p.get('status') == 'verified' and p.get('sha256') == digest])
            for r in records]


def delivery_candidates(st, payload, now, *, defer_legacy=False):
    # Apply the inventory's canonical choice when two cuts cover the same
    # footage. Otherwise a redundant story can consume the evening Q&A at 14.
    today = time.strftime('%Y-%m-%d', time.gmtime(now + 8*3600))
    if today < experiment.DIALOGUE_SINCE:
        return source_inventory(st, payload), None if defer_legacy else payload.get('artifacts', [])
    records = payload.get('artifacts', [])
    ready = set()
    stock = source_inventory(st, payload, ready_parts=ready)
    # Keep batch identities (even if fully used) so they are never mistaken
    # for missing deliveries. Cover repair candidates still need the cover gate.
    return stock, [dict(r,parts=[p for p in r.get('parts',[])
                     if (r.get('artifact_id'),p.get('index'),p.get('sha256')) in ready])
                   for r in records]


def inventory_catchup_request(st, payload, now=None, *, only_slot=None):
    """Select the oldest due slot, ranking actual remaining parts globally."""
    now = time.time() if now is None else now
    if not catchup_deficit(st, now):return None
    stock, records=delivery_candidates(st,payload,now,defer_legacy=True)
    if not stock['inventory_fresh']:
        return None
    from source_priority import TopicPublicationPriority
    topic_priority = None
    latest = {e['slug']: e for e in _latest_dispatches(st)}
    for slot in due_publication_slots(st, now):
        if only_slot and slot != only_slot:continue
        if treatment_wait_until(stock,experiment.production_assignment(now,slot),now):continue
        if records is None:records=payload.get('artifacts',[])
        if topic_priority is None:
            topic_priority = TopicPublicationPriority(st, now, payload.get("reader_feedback"))
        for fallback in (False, True):
            plan=experiment.production_assignment(now,slot)
            candidates=[]
            for record in records:
                if not inventory_record_current(record,now):continue
                entry=latest.get(record.get('slug'))
                if (not entry or entry.get('failed') or entry.get('uploading')
                        or entry.get('publication_quarantined') or not _has_unpublished_part(entry,st)
                        or record['slug'] in REVIEW_PAUSED_SLUGS):continue
                done=processed_part_indices(entry)
                for part in record.get('parts',[]):
                    if (part.get('status')=='verified' and int(part.get('index',-1)) not in done
                            and automatic_cover_policy_current(part,now)
                            and content_fits_slot(part,entry,publication_slot_time(slot),fallback)):
                        candidates.append((record,entry,part))
            # Rank PARTS, not batches: a consumed or ineligible story in one
            # batch must never promote its baseline sibling above a real T.
            candidates.sort(key=lambda row: (dialogue.rank(row[2], plan),
                topic_priority.rank(row[2]), cover_source_rank(row[2])))
            for record,entry,part in candidates:
                if (inventory_publication_error(part,entry,st)
                        or daily_mix_error(part,st.get('daily_publish') or {})):continue
                request=dict(batch_slug=record['slug'],artifact_id=record.get('artifact_id'),
                    batch_remaining=1,makeup_slot=slot,expected_sha256=part.get('sha256'),
                    title=part.get('title'),source_url=entry.get('source_url'))
                if fallback:request['weekly_full_fallback']=True
                if not makeup_request_error(request,st,now):return request
    return None


def reconcile_upload_intents(st):
    from types import SimpleNamespace
    runtime=SimpleNamespace(_latest_dispatches=_latest_dispatches,OWNER_MID=OWNER_MID,
        COOKIES_JSON=COOKIES_JSON,save_state=save_state,mark_part_processed=mark_part_processed,
        record_publication_slot=record_publication_slot)
    result = upload_recovery.reconcile(runtime,st)
    from activity_topics import reconcile_topics
    if not result.get('persist_failed') and reconcile_topics(st, int(time.time())):
        save_state(st)
    return result


def publish_catchup(event, context=None):
    st=load_state()
    recovery=reconcile_upload_intents(st)
    if recovery.get('persist_failed'):
        return {'published':0,'upload_reconciliation_not_saved':1}
    if recovery['pending']:
        return {'published':0,'upload_reconciliation_pending':recovery['pending']}
    if not catchup_deficit(st):
        return {'published':0,'schedule_caught_up':1}
    reserve=json.loads(gh('GET',f'/contents/{SOURCE_INVENTORY_KEY}?ref=main',raw=True,timeout=20))
    stock=source_inventory(st,reserve)
    if not stock['inventory_fresh'] or stock.get('publishable_now',stock['daily_mix_usable'])<=0:
        return {'published':0,'verified_stock_empty':1}
    request=inventory_catchup_request(st,reserve)
    if not request:
        return {'published':0,'no_verified_content_for_due_slots':1}
    log_event('catchup', '补发未完成时段 '+request['makeup_slot'], request['batch_slug'])
    return publish_handler({**event,**request,'force_publish':True,'_auto_slot':_AUTO_SLOT},context)


def proven_recall_source_error(part,entry):
    repair=entry.get('experiment_proven_recall')
    if not repair:return None
    expected=repair.get('source_sha256')
    if (not re.fullmatch('[a-f0-9]{64}',str(expected or ''))
            or entry.get('experiment_mother_sha256')!=expected
            or part.get('source_sha256')!=expected):
        return '已验证源修复的实际母片哈希不一致，禁止使用试产证据批准其他素材'
    return None


# Recovery trials may share a slug with an automatic retry. Hold only
# reviewed outputs, never the mother or a corrected re-render of the clip.
REVIEWED_OUTPUT_ERRORS = {
    'ddb75759ed0be87a1148b0bd6cbf55297892af09f821c058cd42b9c0e5ae0603':
        '开头“这是产生大牛股的一种基因”缺少前一句的讨论对象，须重新选段',
    '083f2df6588390c8b6a0c760e45ca876ef5e58b25c931cd6f6c219e824d491d8':
        '人口占比在原声中有疑问，标题不能作为确定事实引用',
    '3357f789795d51bf1be6d785fc9276a658c3aa7025a388045d1604fe3c86f56d':
        '四千点片段开头转写存疑，且今年缺少历史时间背景',
    'c543f575f38a064a5cf2684943b8aade20a4a33d549118a757994ef0d16d80d4':
        '回顾收益被标题写为买入时的预期，需重新审核标题',
}


def reviewed_output_error(part):
    for digest in (part.get('sha256'), (part.get('fingerprints') or {}).get('sha256')):
        if isinstance(digest,str) and digest in REVIEWED_OUTPUT_ERRORS:
            return REVIEWED_OUTPUT_ERRORS[digest]
    return None


def inventory_publication_error(part,entry,state):
    issue=reviewed_output_error(part)
    if issue:return issue
    error=upload_recovery.quarantine_error(part,entry,state)
    if error:return error
    error=proven_recall_source_error(part,entry)
    if error:return error
    from source_admission_guard import restriction
    rights_error=restriction(entry.get('source_url') or part.get('source_origin_url') or '',[])
    if rights_error:return rights_error
    state=retired.comparison(state,entry.get('slug'),entry.get('source_url') or '',part)
    state=experiment.comparison_state(part,state)
    error=editorial.source_reuse_error(part,entry.get('source_url'),state)
    if error:return error
    fingerprints=part.get('fingerprints') or {'sha256':part.get('sha256')}
    if find_content_duplicate(fingerprints,state):return '库存与已发布内容重复'
    if find_recent_topic(part.get('title'),state,exclude_slug=entry.get('slug')):
        return '库存主题仍在已发布主题冷却期'
    return None


def inventory_record_current(record, now=None):
    """A fresh inventory snapshot cannot renew an expired artifact."""
    if record.get('expired'):
        return False
    expires = record.get('expires_at')
    if not expires:
        return True  # Legacy records are replaced by the next live artifact audit.
    from datetime import datetime
    try:
        expiry = datetime.fromisoformat(str(expires).replace('Z', '+00:00')).timestamp()
    except (ValueError, TypeError):
        return False
    return expiry > (time.time() if now is None else now)


def reserve_deficits(inventory):
    """Count each daily layout separately; Sunday reservations are not daily stock."""
    wide = int(inventory.get('verified_landscape') or 0)
    portrait = int(inventory.get('verified_portrait',
                                max(0, int(inventory.get('daily_mix_usable') or 0) - wide)))
    return dict(portrait=max(0, TARGET_PORTRAIT_RESERVE - portrait),
                landscape=max(0, TARGET_LANDSCAPE_RESERVE - wide))


def replenishment_deficits(inventory):
    if inventory.get('week_reserve'):
        return dict(inventory['week_reserve']['ordinary_deficits'])
    # The 12-file operating floor is not the user's 900-file backlog goal.
    # Old external snapshots lacking classified counts keep their old floor;
    # real current snapshots always expose disjoint ordinary_ready counts.
    if not inventory_targets.active() or 'ordinary_ready' not in inventory:return reserve_deficits(inventory)
    return inventory_targets.ordinary_deficits(inventory) or dict(portrait=0,landscape=0)


def weekly_opportunities(inventory, state, active_runs):
    # A named in-flight mother consumes one admission opportunity only.
    # It never changes the verified count or makes a week complete.
    plan=inventory['week_reserve']
    ordinary=dict(plan['ordinary_deficits'])
    treatment=dict(plan['treatment_deficits'])
    latest={e['slug']:e for e in _latest_dispatches(state)}
    running={str(r.get('display_title') or '').split(' · ')[-1].strip()
             for r in active_runs if r.get('status') in ('queued','in_progress')}
    for slug in running:
        entry=latest.get(slug)
        if not entry:continue
        if entry.get('editorial_profile')==experiment.TREATMENT:
            experiment.consume_production_need(treatment,entry.get('output_layout'))
        else:
            ordinary['portrait']=max(0,ordinary['portrait']-1)
    return ordinary,treatment


def weekly_retry_fits(entry, ordinary, treatment):
    if entry.get('editorial_profile')!=experiment.TREATMENT:
        return bool(ordinary['portrait'])
    return bool(treatment['portrait'] or
                (entry.get('output_layout')=='landscape' and treatment['landscape']))


def treatment_replenishment_deficits(inventory,state,active_runs,now=None):
    if inventory.get('week_reserve'):
        return weekly_opportunities(inventory,state,active_runs)[1]
    if not inventory_targets.active(now) or 'ordinary_ready' not in inventory:
        return experiment.production_deficits(inventory,state,active_runs,now)
    return experiment.production_deficits(inventory,state,active_runs,now,
        reserve_target=inventory_targets.TREATMENT_TARGET,
        minimum_landscape=inventory_targets.TREATMENT_MIN_LANDSCAPE)


def inventory_part_order(part):
    # Rejected legacy rows may have no usable index. Sorting must not make
    # those rows crash a pool that the existing status gate safely skips.
    try:
        return int(part.get('index',-1))
    except (TypeError,ValueError):
        return -1


def source_inventory(st, payload=None, *, ready_parts=None):
    """Count actual inspected MP4s separately from running workflow jobs."""
    if payload is None:
        try:
            payload=json.loads(gh('GET',f'/contents/{SOURCE_INVENTORY_KEY}?ref=main',raw=True,timeout=20))
        except Exception:
            payload={}
    valid=(payload.get('quality_gate_version')==QUALITY_GATE_VERSION
           and payload.get('editorial_policy_version')==editorial.VERSION
           and time.time()-float(payload.get('updated_at') or 0)<3*3600)
    latest={e['slug']:e for e in _latest_dispatches(st)}
    due_times=[publication_slot_time(slot) for slot in due_publication_slots(st)]
    dialogue_ready=dialogue_only_ready=0
    live=audio=landscape=portrait=weekly=0
    experiment_ready=dict(portrait=0,landscape=0)
    ordinary_ready=dict(portrait=0,landscape=0)
    slot_choices=[]
    week_rows=[]
    seen_files=set();seen_sources={};seen_fingerprints=[]
    if valid:
        # Greedy overlap/fingerprint dedup is order-sensitive. GitHub artifact
        # pagination and full rechecks may reorder an unchanged pool, changing
        # counts/layouts without adding or consuming any real file. Keep the
        # existing T preference, then choose newest exact artifact IDs stably.
        prefer_treatment=experiment.production_preparing()
        records=sorted(payload.get('artifacts',[]),key=lambda r:(
            not (prefer_treatment and any(experiment.actual_profile(p)==experiment.TREATMENT
                for p in r.get('parts',[]) if p.get('status')=='verified')),
            -(r.get('artifact_id') if type(r.get('artifact_id')) is int else 0),
            str(r.get('slug') or '')))
        for record in records:
            slug=record.get('slug'); e=latest.get(slug)
            if not e or e.get('failed') or e.get('uploading') or slug in REVIEW_PAUSED_SLUGS:continue
            if not inventory_record_current(record) or not _has_unpublished_part(e,st):continue
            done=processed_part_indices(e)
            for part in sorted(record.get('parts',[]),key=inventory_part_order):
                if part.get('status')!='verified' or int(part.get('index',-1)) in done:continue
                if (e.get('weekly_full_week') and part.get('content_type') != 'full_interview'
                        and experiment.actual_profile(part)!=experiment.TREATMENT):continue
                if inventory_publication_error(part,e,st):continue
                if time.time()>=REAL_CLIP_SINCE and not automatic_cover_policy_current(part,time.time()):
                    # Keep repair candidates separate from the release reserve.
                    if ready_parts is not None:
                        ready_parts.add((record['artifact_id'],part['index'],part.get('sha256')))
                    continue
                digest=part.get('sha256')
                source=part.get('source_sha256') or editorial.source_key(e.get('source_url'))
                spans=editorial.intervals(part.get('segments')) or []
                if digest and digest in seen_files:continue
                previous=seen_sources.get(source,[]) if source else []
                if any(not experiment.full_clip_pair(part,old)
                       and any(min(b,d)-max(a,c)>.3 for a,b in spans for c,d in old_spans)
                       for old_spans,old in previous):continue
                fingerprints=part.get('fingerprints') or {'sha256':digest}
                if any(not experiment.full_clip_pair(part,old_meta) and fingerprint_duplicate(fingerprints,old)
                       for old,old_meta in seen_fingerprints):continue
                if digest:seen_files.add(digest)
                if source:seen_sources.setdefault(source,[]).append((spans,part))
                seen_fingerprints.append((fingerprints,part))
                if part.get('render_mode')=='audio_card':audio+=1
                else:
                    live+=1
                    if ready_parts is not None:
                        ready_parts.add((record['artifact_id'],part['index'],digest))
                    if part.get('content_type')=='full_interview':weekly+=1
                    elif is_landscape(part):landscape+=1
                    else:portrait+=1
                    if part.get('content_type')!='full_interview':
                        classified=(experiment_ready if experiment.actual_profile(part)==experiment.TREATMENT
                                    else ordinary_ready)
                        classified['landscape' if is_landscape(part) else 'portrait']+=1
                        if dialogue.eligible(part):
                            dialogue_ready += 1
                            dialogue_only_ready += int(classified is ordinary_ready)
                if part.get('render_mode')!='audio_card':
                    week_rows.append(dict(sha256=digest,expires_at=record.get('expires_at'),
                        landscape=bool(is_landscape(part)),full=part.get('content_type')=='full_interview',
                        treatment=experiment.actual_profile(part)==experiment.TREATMENT,
                        dialogue=bool(dialogue.eligible(part))))
                    slot_choices.append([i for i,stamp in enumerate(due_times)
                                         if content_fits_slot(part,e,stamp,weekly_fallback=True)])
    today=time.strftime('%Y-%m-%d',time.gmtime(time.time()+8*3600))
    daily=st.get('daily_publish') or {}
    if daily.get('date')!=today:daily={}
    # One missing 14:00 slot can consume one landscape, not all landscapes in
    # stock. Match files to distinct due slots before reporting today's capacity.
    assigned={}
    def assign(part_index, visited):
        for slot in slot_choices[part_index]:
            if slot in visited:continue
            visited.add(slot)
            if slot not in assigned or assign(assigned[slot],visited):
                assigned[slot]=part_index
                return True
        return False
    for i in range(len(slot_choices)):
        assign(i,set())
    publishable=max(0,min(len(assigned),MAX_PUBLISH_PER_DAY-int(daily.get('count') or 0)))
    week={}
    if valid and inventory_targets.active():
        week['week_reserve']=week_reserve.plan(week_rows,time.time(),lambda ts:slot_published(st,ts),
            today_remaining=max(0,MAX_PUBLISH_PER_DAY-int(daily.get('count') or 0)))
    return dict(**week,**({'reader_feedback':payload['reader_feedback']} if valid and payload.get('reader_feedback') else {}),
                dialogue_ready=dialogue_ready,dialogue_only_ready=dialogue_only_ready,
                verified_live=live,verified_audio_card=audio,verified_landscape=landscape,
                verified_portrait=portrait,verified_weekly_full=weekly,
                portrait_target=TARGET_PORTRAIT_RESERVE,
                landscape_target=TARGET_LANDSCAPE_RESERVE,publishable_now=publishable,
                daily_mix_usable=portrait+landscape,target_reserve=TARGET_READY_RESERVE,
                inventory_fresh=valid,experiment_ready=experiment_ready,ordinary_ready=ordinary_ready)


def landscape_admission_deficit(inventory, state, active_runs):
    """Plan source jobs without counting unfinished jobs as usable stock.

    The Sep 13 queue accumulated four landscape jobs because every refill saw
    zero finished landscapes and ignored the ones already being produced.
    One real active mother reserves one production opportunity, not a final.
    """
    if inventory_targets.active() and inventory_targets.layout_counts(inventory.get('ordinary_ready')) is not None:
        return 0  # Flexible ordinary stock must not force a source into wide.
    latest={e['slug']:e for e in _latest_dispatches(state)}
    planned=set()
    for run in active_runs:
        if run.get('status') not in ('queued','in_progress'):continue
        slug=str(run.get('display_title') or run.get('name') or '').split(' · ')[-1]
        entry=latest.get(slug) or {}
        if (entry.get('output_layout')=='landscape' and not entry.get('weekly_full_week')
                and ('ordinary_ready' not in inventory or entry.get('editorial_profile')!=experiment.TREATMENT)):
            planned.add(slug)
    return max(0,TARGET_LANDSCAPE_RESERVE-int(inventory.get('verified_landscape',0))-len(planned))


def retry_supply_needed(entry, landscape_admissions, experiment_needs):
    """Ordinary landscape stock cannot stand in for missing treatment stock."""
    if entry.get('output_layout')!='landscape' or landscape_admissions>0:
        return True
    return (entry.get('editorial_profile')==experiment.TREATMENT
            and experiment_needs.get('landscape',0)>0)


def pending_rule_recovery(entry):
    """One actual code repair may run even when the ordinary shelf is full."""
    if (entry.get('failed') or entry.get('source_quality_rejected') or not entry.get('source_url')
            or not entry.get('source_check_retry_after')
            or time.time()<float(entry['source_check_retry_after'])):
        return False
    marker=entry.get('rule_recovery_pending') or {}
    history=entry.get('automatic_rule_recoveries') or {}
    origin=entry.get('source_check_run_id')
    if marker:
        rule=marker.get('rule')
        proof=history.get(rule) or {}
        if (rule!='caption-standalone-reply-v1' or marker.get('run_id')!=origin
                or not marker.get('queued_at') or marker['queued_at']!=proof.get('ts')
                or marker.get('run_id')!=proof.get('run_id')):return False
    else:
        # Existing one-shot repairs may have been queued before the worker
        # learned this rule. Require the exact failed dispatch and media.
        if (type(origin) is not int or origin<=0 or entry.get('recovery_origin_run_id')!=origin
                or entry.get('repair_bvid') or entry.get('slug') in REVIEW_PAUSED_SLUGS
                or entry.get('asset_url') not in (None,'',entry['source_url'])):return False
        rule=next((r for r in ('caption-overlap-ownership-v1','medium-keynote-v1',WINDOW_RULE)
                   if (history.get(r) or {}).get('run_id')==origin),None)
        if not rule or not history[rule].get('ts'):return False
        summary=entry.get('production_failure_summary') or {}
        source=summary.get('source_context') if isinstance(summary,dict) else None
        if (not isinstance(source,dict) or source.get('passed') is not True
                or summary.get('slug')!=entry.get('slug') or summary.get('run_id')!=origin
                or type(summary.get('accepted')) is not int or summary['accepted']!=0
                or type(summary.get('artifact_id')) is not int or summary['artifact_id']<=0
                or source.get('source_url')!=entry['source_url']
                or not re.fullmatch('[a-f0-9]{64}',str(source.get('source_sha256') or ''))):
            return False
        if rule in ('medium-keynote-v1',WINDOW_RULE):
            if rule==WINDOW_RULE:
                if (history[rule].get('current_blob') not in (FIRST_WINDOW_PROPOSER,MEDIUM_PROPOSER)
                        or history[rule].get('previous_blob') not in (LONG_ONLY_PROPOSER,PRE_WINDOW_PROPOSER)
                        or not _window_candidate(entry,origin)):return False
            elif not _keynote_recovery_source_eligible(entry,{'id':origin},medium=True):return False
            size=source.get('resolution') or {}
            if not isinstance(size,dict) or type(size.get('short_edge')) is not int or size['short_edge']<720:
                return False
    from source_admission_guard import restriction
    return not restriction(entry['source_url'],[])


def request_inventory_refresh(st):
    """Request the existing verifier once; a missing index is not empty stock."""
    if time.time()-float(st.get('inventory_refresh_requested_at') or 0)<=15*60:
        return False
    try:
        gh('POST','/actions/workflows/linyuan-source-inventory.yml/dispatches',{'ref':'main'})
        st['inventory_refresh_requested_at']=int(time.time())
        save_state(st)
        log_event('inventory_refresh','已请求成片库存自动复核',
                  '只检查实际文件；供片缺口由原调度补齐，不改变发布档位或门禁')
        return True
    except Exception as exc:
        log.warning('库存复核请求暂不可用：%s',type(exc).__name__)
        return False


def refresh_after_experiment_publication(st, receipt):
    """Consumption/fallback must wake replenishment without waiting for cron."""
    if not receipt:return False
    # New steady-state slots (including regular ones) all consume the week.
    # Keep the completed comparison's trigger policy for its old receipts.
    if receipt.get('experiment_id')==experiment.EXPERIMENT_ID:
        if receipt.get('planned')!=experiment.TREATMENT:return False
    elif not experiment.delivery_receipt_matches(receipt):return False
    return request_inventory_refresh(st)


def backlog_candidate_has_room(candidate, inventory, state, active_runs,
        normal_needs, treatment_needs, *, known_long_available,
        ordinary_inflight, full_week=False):
    """No paid download/transfer for a backlog intent that cannot use a worker."""
    if not inventory_targets.active() or 'ordinary_ready' not in inventory:return True
    if full_week:return True  # Keep the existing weekly feature and shared global cap.
    treatment_missing=any(treatment_needs.values())
    can_treat=treatment_missing and (experiment.long_candidate(candidate)
        or experiment_duration_probe_allowed(candidate,state,active_runs,treatment_needs,
            known_long_available=known_long_available))
    can_ordinary=any(normal_needs.values()) and (not treatment_missing
        or ordinary_inflight<MAX_ACTIVE_SOURCES-2)
    return can_treat or can_ordinary


class ProductionReceiptUnconfirmed(RuntimeError):
    """The production POST was accepted. Never send it to the source retry queue."""


def _save_production_receipt(st, entry, response=None):
    """On an ambiguous write, retry only the state delta, never the POST."""
    slug = entry['slug']
    # Older dispatch responses can be empty. Never attach the preceding
    # attempt's run ID or send another POST just to obtain one.
    run_id = response.get('workflow_run_id') if isinstance(response,dict) else None
    entry.pop('production_dispatch_run_id',None)
    if type(run_id) is int and run_id>0:
        entry['production_dispatch_run_id']=run_id
    committed=False
    for _ in range(2):
        try:
            if not committed:
                committed=save_state(st) is not False
            if committed and 'production_dispatch_run_id' not in entry:
                return
        except Exception as exc:
            log.warning('%s 调度回执写入异常：%s', slug, type(exc).__name__)
        try:
            remote = load_state()
            current = next((row for row in _latest_dispatches(remote)
                            if row['slug'] == slug), None)
            if (remote is not st and current and current.get('ts') == entry['ts']
                    and remote.get('recent_context_probe_date') == st.get('recent_context_probe_date')):
                if all(key in current and current[key] == entry[key] for key in (
                        'key', 'video_id', 'source_url', 'asset_url', 'output_layout', 'editorial_profile',
                        'quality_retries', 'quality_reprocess_revision', 'quality_reprocess_artifact_id',
                        'last_retry', 'reprocessing_quality', 'production_dispatch_run_id') if key in entry):
                    return
            if current and float(current.get('ts') or 0) > entry['ts']:
                break  # Do not supersede a newer attempt with this stale receipt.
        except Exception as exc:
            log.warning('%s 调度回执回读异常：%s', slug, type(exc).__name__)
    log_event('state_lost', f'{slug} 已提交出片，调度回执未确认，停止本轮，禁止重复提交')
    raise ProductionReceiptUnconfirmed(slug)


def _dispatch_admitted(event=None, context=None, *, field_nominations=None):
    st = load_state()
    # Production/source gate failures happen in Actions after dispatch returns.
    # Consume their evidence before picking candidates so a terminally rejected
    # source cannot become retry-ready and get dispatched again.
    source_rejected = _collect_source_rejections(st)
    if source_rejected:
        save_state(st)
        log.info(f"已在调度前淘汰 {source_rejected} 条失败素材")
    # Person verification is CPU-local; an old external VLM 402 circuit no
    # longer blocks source production after this release.
    st.pop('quality_service_blocked_until',None)
    st.pop('quality_service_block_reason',None)
    today = time.strftime("%Y-%m-%d", time.gmtime(time.time()+8*3600))
    if (today == FRESH_SIX_DATE and FRESH_SIX_APPROVED
            and int(((st.get("daily_publish") or {}).get(fresh_six_counter(next(iter(FRESH_SIX_APPROVED.values()))["slug"])) or {}).get("count", 0)) < 6):
        # The six accepted files are already in hand. Avoid background state
        # writers racing with their sequential receipt updates during release.
        return {"dispatched": 0, "fresh_six_publication_in_progress": 1}
    target = MAX_PER_DAY
    if isinstance(event, dict) and event.get("_refill_count"):
        target = max(1, min(MAX_PER_DAY, int(event["_refill_count"])))
    inventory=source_inventory(st)
    if inventory.get('inventory_fresh') is False:
        # Unknown stock is not empty stock. Refresh evidence first; repeated
        # hourly dispatches must not create batches during an inventory outage.
        request_inventory_refresh(st)
        return {'dispatched':0,'inventory_unavailable':1,**inventory}
    week=inventory.get('week_reserve')
    if week and week['full']:
        # Stop before probes, retries or archive discovery. Publication and
        # the next scheduled inspection remain independent.
        return {'dispatched':0,'reserve_full':1,**inventory}
    deficits=replenishment_deficits(inventory)
    exp_needs=treatment_replenishment_deficits(inventory,st,[],time.time())
    deficits={layout:max(deficits[layout],exp_needs[layout]) for layout in deficits}
    landscape_needed=deficits['landscape']
    repair_slugs={e['slug'] for e in _latest_dispatches(st) if e['slug'] not in st.get('published',{})
                  and pending_rule_recovery(e)}
    repair_pending=bool(repair_slugs)
    recent_probe = not any(deficits.values()) and not repair_pending
    if recent_probe and st.get('recent_context_probe_date') == today:
        return {'dispatched':0,'reserve_full':1,'recent_context_probe_done':1,**inventory}
    active_runs=[run for status in ('in_progress','queued') for run in
        gh('GET',f'/actions/workflows/{WF_PRODUCE}/runs?status={status}&per_page=100',timeout=30).get('workflow_runs',[])]
    active=len(active_runs)
    busy_slugs={str(run.get('display_title') or '').partition(' · ')[2].strip() for run in active_runs}
    # When stock is full, use idle workers for separate failed mothers.
    # Keep at most one unbound legacy repair. An in-flight pilot owns its
    # entire media digest even when it uses another slug.
    occupied=set()
    def recovery_digest(e):
        summary=e.get('production_failure_summary')
        ctx=summary.get('source_context') if isinstance(summary,dict) else None
        return ctx.get('source_sha256') if isinstance(ctx,dict) else None
    recent_entries=list(_latest_dispatches(st))
    for e in recent_entries:
        if e['slug'] in busy_slugs:
            media=recovery_digest(e)
            if isinstance(media,str) and media:occupied.add(media)
    ready=set()
    for e in sorted((row for row in recent_entries if row['slug'] in repair_slugs-busy_slugs),
                    key=lambda row:float(row['source_check_retry_after'])):
        media=recovery_digest(e)
        if not isinstance(media,str) or not re.fullmatch('[a-f0-9]{64}',media):media=None
        if media in occupied:continue
        occupied.add(media)
        ready.add(e['slug'])
    repair_slugs=ready
    repair_pending=bool(ready)
    if week:
        normal_deficits,exp_needs=weekly_opportunities(inventory,st,active_runs)
        effective_deficits={k:normal_deficits[k]+exp_needs[k] for k in deficits}
        if not any(effective_deficits.values()):
            return {'dispatched':0,'waiting_for_active_sources':1,**inventory}
    else:
        exp_needs=treatment_replenishment_deficits(inventory,st,active_runs,time.time())
        normal_deficits=replenishment_deficits(inventory)
        effective_deficits={layout:max(normal_deficits[layout],exp_needs[layout]) for layout in deficits}
    initial_experiment_needs=dict(exp_needs)
    if not recent_probe and not any(effective_deficits.values()) and not repair_pending:
        return {'dispatched':0,'experiment_waiting_for_active_sources':1,**inventory}
    landscape_admissions=landscape_admission_deficit(inventory,st,active_runs)
    if active>=MAX_ACTIVE_SOURCES:
        return {'dispatched':0,'active_sources':active,**inventory}
    repair_limit=1 if any(effective_deficits.values()) else len(repair_slugs)
    target=min(target,MAX_ACTIVE_SOURCES-active,1 if recent_probe else
               max(sum(effective_deficits.values()),repair_limit if repair_pending else 0))
    # Admission uses actual active runs, never historical pending placeholders.
    items_raw = gh("GET", f"/contents/{DATA_JSON}?ref=main", raw=True)
    j = json.loads(items_raw.decode())
    items = j if isinstance(j, list) else j.get("items", [])
    admission = {}
    selection_state = dict(st, _reader_feedback=inventory.get('reader_feedback'))
    if (field_nominations is not None and week and week.get('priority_shortfall')
            and (event or {}).get('execution_backend')=='github'
            and os.environ.get('METERED_BACKGROUND')=='false' and os.environ.get('GITHUB_REPOSITORY')==REPO
            and os.environ.get('GITHUB_REF')=='refs/heads/main'):
        selection_state['_field_discovery']=True
        selection_state['_checked_event_pages']=event.get('_checked_event_pages')
    cands = pick_for_shortfall(items, selection_state, MAX_ATTEMPTS, admission,
                              treatment_needed=any(exp_needs.values()),
                              ordinary_needed=inventory_targets.active() and any(normal_deficits.values()),
                              field_nominations=field_nominations)
    if admission.get('event_nominations') is not None:
        window=admission.get('dispatch_window') or {}
        log.info("现场补源：目录 %s，有视频 %s，新增事件线索 %s，准入长片 %s，进入当轮长片 %s",
                 admission.get('records'),admission.get('video_records'),admission['event_nominations'],
                 window.get('known_long_candidates'),window.get('selected_known_long'))
    if repair_pending and not any(effective_deficits.values()):
        cands=[]  # The extra opportunity is for the proven repair only.
    if recent_probe:
        from source_priority import recording_recency_rank
        cands = [c for c in cands if recording_recency_rank(c, time.time()) == 0]
        if not cands:
            return {'dispatched':0,'reserve_full':1,'recent_context_candidates':0,**inventory}
    log_event('source_admission',
              f"采集 {admission['records']} 条 → 待验证原片候选 {admission['candidate_count']} 条",
              json.dumps(admission, ensure_ascii=False))
    log.info(f"候选 {len(cands)} 条，本轮目标成功 {target} 条")

    # Public-page admissions need no FC upload or staging release. Resolve it
    # lazily, only when the existing domestic transfer actually has media.
    rel = None
    tmp = Path(tempfile.mkdtemp())
    success = 0
    # A new editorial rule must not leave already transcribed mothers stranded
    # until the next publication hour. Reuse their raw offline evidence first.
    reserve={}
    story_reuse=[]
    try:
        reserve=json.loads(gh('GET',f'/contents/{SOURCE_INVENTORY_KEY}?ref=main',raw=True,timeout=20))
        if source_inventory(st,reserve)['inventory_fresh']:
            if not recent_probe and any(exp_needs.values()):
                story_reuse=list(experiment_reuse_candidates(st,reserve,items,active_runs))
                if any(r.get('historical_mother') and not r.get('run_id') for _,r in story_reuse):
                    # One read-only lookup recovers exact source-run IDs. The
                    # producer still accepts raw evidence only after source-
                    # hash validation; never import historical approvals.
                    try:
                        snapshot=json.loads(gh('GET','/contents/site/production_status.json?ref=main',raw=True,timeout=20))
                        for parent,record in story_reuse:
                            run=(snapshot.get('runs') or {}).get(parent['slug']) or {}
                            if (not record.get('run_id') and run.get('status')=='completed'
                                    and type(run.get('id')) is int
                                    and str(run.get('display_title','')).endswith(' · '+parent['slug'])):
                                record['run_id']=run['id']
                    except Exception as exc:
                        log.warning('历史原始转写索引暂不可读：%s',type(exc).__name__)
                story_reuse.sort(key=lambda pair:(bool(pair[1].get('historical_mother')),
                    not bool(pair[1].get('run_id')),
                    platform_of(pair[0].get('source',''))!='bilibili',
                    -float(pair[0].get('ts') or 0)))
            for entry,record in obsolete_review_candidates(st,reserve):
                if recent_probe: break  # This one slot is for a recent source, not an old retry.
                if story_reuse and inventory.get('daily_mix_usable',0)>=MAX_PUBLISH_PER_DAY:break
                if success>=target:break
                if week:
                    if not weekly_retry_fits(entry,normal_deficits,exp_needs):continue
                elif entry.get('output_layout')=='landscape' and landscape_admissions<=0:continue
                reason='当前母片需重新执行逐字原文审核，复用实际CPU原始转写'
                if _request_quality_reprocess(st,entry,entry['slug'],reason,record['artifact_id']):
                    success+=1
                    if week:
                        if entry.get('editorial_profile')==experiment.TREATMENT:
                            experiment.consume_production_need(exp_needs,entry.get('output_layout'))
                        else:normal_deficits['portrait']-=1
                    if entry.get('output_layout')=='landscape':landscape_admissions=max(0,landscape_admissions-1)
    except ProductionReceiptUnconfirmed as exc:
        return dict(dispatched=success, production_receipt_unconfirmed=1, slug=str(exc))
    except Exception as exc:
        log.warning('原始转写再利用队列暂不可读：%s',type(exc).__name__)
    # A unavailable checker is not evidence of a bad mother. Retry its exact
    # candidate with backoff, bounded by the same six-running-source limit.
    repaired=0
    for entry in sorted(_latest_dispatches(st),key=lambda e:(e['slug'] not in repair_slugs,
                        float(e.get('source_check_retry_after') or 0))):
        if recent_probe: break
        if success>=target:break
        retry_at=entry.get('source_check_retry_after')
        if not retry_at or time.time()<float(retry_at) or entry.get('failed'):continue
        if entry['slug'] in busy_slugs:continue
        priority_repair=entry['slug'] in repair_slugs and repaired<repair_limit
        if not any(effective_deficits.values()) and not priority_repair:continue
        retry_layout=experiment_retry_layout(entry,st,exp_needs,active_runs)
        planned_entry={**entry,'output_layout':retry_layout}
        if (story_reuse and inventory.get('daily_mix_usable',0)>=MAX_PUBLISH_PER_DAY
                and not (entry.get('editorial_profile')==experiment.TREATMENT
                         and exp_needs.get(retry_layout,0)>0) and not priority_repair):
            continue
        if week:
            if not weekly_retry_fits(planned_entry,normal_deficits,exp_needs):continue
        elif not retry_supply_needed(planned_entry,landscape_admissions,exp_needs) and not priority_repair:continue
        source=entry.get('asset_url') or entry.get('source_url')
        if not source:continue
        response=gh('POST',f'/actions/workflows/{WF_PRODUCE}/dispatches',{'return_run_details':True,
            'ref':'main','inputs':{'source':source,'slug':entry['slug'],'speaker':'林园',
                'occasion':entry.get('title','')[:30],'auto_publish':'false',
                'include_full':'true' if entry.get('weekly_full_week') else 'false',
                'output_layout':retry_layout,
                **experiment.workflow_input(entry),
                # Scheduled retries must reselect automatically; historical
                # editorial ranges and part numbers are not source evidence.
                **({'recovery_run_id':str(entry['source_check_run_id'])} if entry.get('source_check_run_id') else {}),
                'source_platform':platform_of(entry.get('source',''))}})
        if retry_layout!=entry.get('output_layout','auto'):
            entry['experiment_layout_recovery']=dict(previous=entry.get('output_layout'),
                requested=retry_layout,source_run_id=entry['source_check_run_id'],
                reason='same_mother_published_portrait_and_empty_failed_batch',ts=int(time.time()))
            entry['output_layout']=retry_layout
        entry['source_check_attempts']=int(entry.get('source_check_attempts') or 0)+1
        entry.pop('source_check_retry_after',None)
        if priority_repair:
            entry.pop('rule_recovery_pending',None)
            repaired+=1
        entry['ts']=int(time.time())
        try:
            _save_production_receipt(st,entry,response)
        except ProductionReceiptUnconfirmed as exc:
            return dict(dispatched=success, production_receipt_unconfirmed=1, slug=str(exc))
        success+=1
        if entry.get('output_layout')=='landscape':landscape_admissions=max(0,landscape_admissions-1)
        if entry.get('editorial_profile')==experiment.TREATMENT:
            layout=entry.get('output_layout')
            experiment.consume_production_need(exp_needs,layout)
        elif week:
            normal_deficits['portrait']-=1
        log_event('dispatch_ok', f"已恢复 {entry['slug']} 的当前版本出片",
                  entry.get('failure_stage', 'quality-service'))
    # The ledger may have no NEW admitted long mothers. Reuse verified raw
    # evidence under a new slug; keep the original baseline stock untouched.
    if not recent_probe and success<target and any(exp_needs.values()):
        for parent,record,layout in experiment_reuse_plan(story_reuse,st,exp_needs):
            if success>=target or not any(exp_needs.values()):break
            slug=experiment_reuse_slug(parent)
            response=gh('POST',f'/actions/workflows/{WF_PRODUCE}/dispatches',{'return_run_details':True,'ref':'main','inputs':{
                'source':parent['source_url'],'slug':slug,'speaker':'林园',
                'occasion':parent.get('title','')[:30],'auto_publish':'false',
                'include_full':'false','output_layout':layout,
                'editorial_profile':experiment.TREATMENT,
                'source_platform':platform_of(parent.get('source','')),
                **({'recovery_run_id':str(record['run_id'])} if record.get('run_id') else {})}})
            st['dispatched'].append({k:parent[k] for k in (
                'video_id','source_url','title','source','author','speech_date_context','publish_time')
                if k in parent}|dict(key=slug,slug=slug,ts=int(time.time()),
                    asset_url=parent['source_url'],delay_hours=0,
                    required_presentation_version=2,production_rules_version=PRODUCTION_RULES_VERSION,
                    editorial_profile=experiment.TREATMENT,output_layout=layout,
                    experiment_selection_revision=experiment.SELECTION_REVISION,
                    experiment_mother_sha256=parent.get('source_sha256'),
                    experiment_parent_slug=parent['slug'],recovery_origin_run_id=record['run_id'],
                    **({'experiment_proven_recall':parent['experiment_proven_recall']}
                       if parent.get('experiment_proven_recall') else {}),
                    **({'experiment_replenishment_basis':parent['experiment_replenishment_basis']}
                       if parent.get('experiment_replenishment_basis') else {})))
            try:
                _save_production_receipt(st,st['dispatched'][-1],response)
            except ProductionReceiptUnconfirmed as exc:
                return dict(dispatched=success, production_receipt_unconfirmed=1, slug=str(exc))
            success+=1;experiment.consume_production_need(exp_needs,layout)
            log_event('dispatch_ok',f'已调度故事实验 {slug}',f'复用已核验母片 {parent["slug"]}，原库存保留')
    # Only truly unmeasured, normally admitted sources may explore the story
    # route when the ledger has no known long mothers. This is a request, not
    # proof: the worker still measures 20 minutes and verifies every story.
    known_long_available = any(experiment.long_candidate(c) and
        (not week or fc_cost_policy.ALIYUN_FC_ENABLED or not dispatch_requires_mainland(c))
        for c in cands)
    latest_active={e['slug']:e for e in _latest_dispatches(st)}
    active_ordinary=sum((latest_active.get(str(r.get('display_title') or '').split(' · ')[-1]) or {})
        .get('editorial_profile')!=experiment.TREATMENT for r in active_runs)
    new_ordinary=0
    mainland_deferred = []
    urgent_wide_reserved=False
    for i, c in enumerate(cands):
        if success >= target:
            log.info(f"已达到本轮目标 {target} 条，停止调度")
            break
        full_week=weekly_full_request(c,st)
        if week and (not week['weekly_shortfall'] or not any(normal_deficits.values())):
            full_week=None
        if not recent_probe and not backlog_candidate_has_room(c,inventory,st,active_runs,normal_deficits,exp_needs,
                known_long_available=known_long_available,
                ordinary_inflight=active_ordinary+new_ordinary,full_week=bool(full_week)):
            continue
        if (not recent_probe and not any(normal_deficits.values()) and not full_week
                and not experiment.long_candidate(c) and dispatch_requires_mainland(c)):
            # Unknown-duration exploration uses the existing native-page CI
            # route. Do not start a paid domestic transfer just to discover
            # another ordinary mother while ordinary shelves are already full.
            continue
        if (not recent_probe and not any(normal_deficits.values()) and not full_week
                and not experiment.long_candidate(c)
                and not experiment_duration_probe_allowed(c,st,active_runs,exp_needs,
                    known_long_available=known_long_available,measured_duration=0)):
            # Ordinary stock cannot fill a story deficit. Keep these catalogue
            # candidates eligible for a future ordinary shortage; do not spend
            # transfer/worker quota, or mark the source rejected, just for C.
            continue
        staged=None
        if (event or {}).get('execution_backend') == 'github' and dispatch_requires_mainland(c):
            # The original admission, history and quota gates above still apply.
            if (c.get('key') and c['key']==retired.recut_slug(c.get('page_url'))
                    and candidate_duration(c)>0):
                try:
                    from private_delivery import archived_source
                    staged=archived_source(REPO,c,st['dispatched'],
                        lambda path:gh('GET',path,timeout=12))
                except Exception as exc:
                    log.warning('历史母片暂不可读，保留原转运路径 %s',type(exc).__name__)
        if not staged and (event or {}).get('execution_backend') == 'github' and dispatch_requires_mainland(c):
            # A domestic-only source must not block later Bilibili/Weibo
            # candidates. Keep it untouched, finish runnable admissions, then
            # release the lease before requesting FC for any remaining gap.
            mainland_deferred.append((c,bool(full_week)))
            continue
        import hashlib
        c["slug"] = "ly-" + time.strftime("%m%d") + "-" + \
                    hashlib.md5(c["key"].encode()).hexdigest()[:6]
        if c['key'] == retired.recut_slug(c.get('page_url') or c.get('video_url')):
            c['slug'] = c['key']
        log.info(f"[{i+1}/{len(cands)}] {c['title'][:40]}")
        try:
            if staged:
                # Duration is a planning hint. The producer rechecks the real file.
                asset_url=staged
                dur=candidate_duration(c)
            elif not c["video_url"] and "bilibili.com/video/" in c["page_url"]:
                # B站 API 在 CI 侧反而通（FC 的阿里云 IP 被 WAF 412 整体拉黑），
                # 页面 URL 直接传给 CI，取源阶段由 ci_fetch_bilibili.py 拉流。
                asset_url = c["page_url"]
                dur = 0
                log.info("    B站源 → 透传页面 URL 给 CI 下载")
            elif ci_public_source_page(c) and (event or {}).get('execution_backend')=='github':
                # Confirm this actual public player's finite source on CI.
                # Temporary or unsupported reads retain the original domestic
                # route; they are not evidence that the material is rejected.
                try:
                    # This branch is CI-only; the domestic ZIP deliberately
                    # keeps its existing transfer implementation and dependencies.
                    from importlib import import_module
                    origin=import_module('ci_fetch_netease').resolve(ci_public_source_page(c))
                except Exception as exc:
                    mainland_deferred.append((c,bool(full_week)))
                    log_event('source_transfer_fallback','公开原片CI预读取未确认，保留境内取源',type(exc).__name__)
                    continue
                dur=float(origin['declared_duration'])
                validate_source_duration(dur)
                asset_url=ci_public_source_page(c)
                log.info("    网易公开正文页 → 已验证CI取源，不经FC暂存")
            elif "news.qq.com" in (c["page_url"] or ""):
                # 腾讯新闻：yt-dlp 下不了 blob 页面，FC 直接解析真直链下载
                vurl, dur_hint = tencent_resolve_url(c["page_url"])
                if dur_hint and not (MIN_DUR <= dur_hint <= MAX_DUR):
                    validate_source_duration(dur_hint)
                dest = tmp / f"{c['slug']}.mp4"
                c2 = dict(c)
                c2["video_url"] = vurl
                dur = download(c2, dest)
                if rel is None:rel = staging_release_id()
                asset_url = upload_asset(rel, dest)
            elif "weibo.c" in (c["page_url"] or ""):
                # 微博 → 透传页面 URL 给 CI（2026-09-02 实测对比，见 test-source-fetch）：
                #   FC 下直链：720p / 62MB / 2分19秒，且直链带 Expires 会过期；
                #   CI 用 yt-dlp 吃页面 URL：**1080p** / 128MB / 1分47秒，且页面 URL 不过期。
                # 画质更高、FC 不再占用 600s 超时预算、直链过期问题一并消失。
                asset_url = c["page_url"]
                dur = 0
                log.info(f"    微博源 → 透传页面 URL 给 CI（yt-dlp 取 1080p）: {c['page_url'][:60]}")
            elif c["video_url"]:
                # 其余有直链的 → FC 下载后上传到 staging release
                dest = tmp / f"{c['slug']}.mp4"
                dur = download(c, dest)
                if rel is None:rel = staging_release_id()
                asset_url = upload_asset(rel, dest)
            elif c["page_url"]:
                # 非B站但无直链（腾讯新闻/抖音等）→ 透传页面 URL 给 CI
                # CI 用 yt-dlp 下载，可能失败
                asset_url = c["page_url"]
                dur = 0
                log.info(f"    非B站源 → 透传页面 URL 给 CI 下载: {c['page_url'][:60]}")
            else:
                raise RuntimeError("无可用 URL")
            output_layout = "landscape" if not full_week and landscape_admissions>0 else "portrait"
            editorial_profile=experiment.BASELINE
            long_source=(experiment.MIN_MOTHER_SECONDS<=dur<=MAX_DUR) if dur else experiment.long_candidate(c)
            duration_probe=(not recent_probe and not full_week and experiment_duration_probe_allowed(
                c,st,active_runs,exp_needs,known_long_available=known_long_available,
                measured_duration=dur))
            if ((long_source or duration_probe) and any(exp_needs.values())
                    and (not full_week or exp_needs['portrait'])):
                editorial_profile=experiment.TREATMENT
                # Fill today's uncovered afternoon before balancing remaining
                # two-day reserves. Running jobs and weekly/probe plans stay
                # unchanged; actual wide T can serve the flexible evening slot.
                output_layout=treatment_admission_layout(inventory,st,exp_needs,
                    full_week=bool(full_week),duration_probe=duration_probe,
                    urgent_wide_reserved=urgent_wide_reserved)
            if (dur==0 and editorial_profile!=experiment.TREATMENT and not recent_probe and not full_week
                    and normal_deficits.get(output_layout,0)<=0):
                # Another candidate may have consumed the remaining intent.
                # An actually measured admitted mother retains its existing
                # ordinary salvage path and source-duration evidence.
                continue
            planned_layout=output_layout
            if (inventory_targets.active() and 'ordinary_ready' in inventory
                    and editorial_profile==experiment.BASELINE and not full_week
                    and not recent_probe and not any(normal_deficits.values())):
                continue  # A measured ordinary source cannot overfill the new backlog goal.
            if (inventory_targets.active() and editorial_profile==experiment.BASELINE
                    and any(exp_needs.values()) and not full_week
                    and active_ordinary+new_ordinary>=MAX_ACTIVE_SOURCES-2):
                continue  # Keep two existing worker places available for missing real T.
            if (inventory_targets.active() and 'ordinary_ready' in inventory
                    and editorial_profile==experiment.BASELINE and not full_week):
                output_layout='auto'  # Preserve verified native geometry, not a forced portrait crop.
            probe_requested_at=int(time.time())
            response=gh("POST", f"/actions/workflows/{WF_PRODUCE}/dispatches", {"return_run_details":True,
                "ref": "main",
                "inputs": {"source": asset_url, "slug": c["slug"],
                           "include_full": "true" if full_week else "false",
                           "output_layout": output_layout,
                           **experiment.workflow_input({'editorial_profile':editorial_profile}),
                           "speaker": "林园", "occasion": c["title"][:30],
                           "delay_hours": "0", "auto_publish": "false",
                           "source_platform": platform_of(c.get("source", ""))}})
            st["dispatched"].append({"key": c["key"], "video_id": c["video_id"],
                                     "required_presentation_version": 2,
                                     "production_rules_version": PRODUCTION_RULES_VERSION,
                                     "weekly_full_week": full_week, "output_layout": output_layout,
                                     "editorial_profile": editorial_profile,
                                     **({'experiment_selection_revision':experiment.SELECTION_REVISION}
                                        if editorial_profile==experiment.TREATMENT else {}),
                                     **({'experiment_duration_probe':dict(requested_at=probe_requested_at,
                                          reason='missing_ledger_duration')} if duration_probe else {}),
                                     "slug": c["slug"], "ts": int(time.time()),
                                     "source_url": c["page_url"] or c["video_url"],
                                     "asset_url": asset_url,
                                     "title": c["title"], "delay_hours": 0,
                                     "source": c.get("source", ""),
                                     "author": c.get("author", ""),
                                     "speech_date_context": __import__('audience_copy').speech_date_evidence(c),
                                     "publish_time": c.get("publish_time", "")})
            if recent_probe:
                st['recent_context_probe_date'] = today
            _save_production_receipt(st, st["dispatched"][-1],response)
            success += 1
            if output_layout=='landscape':landscape_admissions=max(0,landscape_admissions-1)
            if editorial_profile==experiment.TREATMENT:
                experiment.consume_production_need(exp_needs,output_layout)
                urgent_wide_reserved=urgent_wide_reserved or output_layout=='landscape'
            else:
                new_ordinary+=1
                normal_deficits[planned_layout]=max(0,normal_deficits.get(planned_layout,0)-1)
            log_event("dispatch_ok", f"已调度 {c['slug']}（{dur:.0f}s）", c["title"][:60])
            log.info(f"    ✓ 已调度 {c['slug']}（{dur:.0f}s）")
        except ProductionReceiptUnconfirmed as exc:
            return dict(dispatched=success, production_receipt_unconfirmed=1, slug=str(exc))
        except Exception as e:
            log_event("fail", f"调度失败 {c.get('slug', c['key'])}", str(e)[:150])
            _record_failure(st, c, e)

    domestic_room=bool(mainland_deferred) if recent_probe else any(backlog_candidate_has_room(c,inventory,st,active_runs,
        normal_deficits,exp_needs,known_long_available=known_long_available,
        ordinary_inflight=active_ordinary+new_ordinary,full_week=weekly)
        for c,weekly in mainland_deferred)
    reserve=inventory_targets.field_reserve(inventory) if experiment.production_preparing() else None
    if domestic_room and success < target and (not week or fc_cost_policy.ALIYUN_FC_ENABLED):
        return {'dispatched': success, 'requires_mainland_transfer': True,
                **({'field_reserve':reserve} if reserve else {})}
    _process_retries(st)
    source_gap=(not cands or (week and domestic_room) or (any(initial_experiment_needs.values()) and not any(normal_deficits.values())))
    # A successful ordinary admission does not cure a field shortage.
    field_gap=(week and any(exp_needs.values()) and exp_needs==initial_experiment_needs
               and not known_long_available)
    if ((field_gap or (source_gap and not success))
            and time.time()-st.get('source_refresh_requested_at',0)>2*3600):
        try:
            gh('POST','/actions/workflows/linyuan-monitor.yml/dispatches',{'ref':'main'})
            st['source_refresh_requested_at']=int(time.time())
            save_state(st)
            log_event('source_refresh','当前缺口没有可派发候选，已请求自动补源','两小时内不重复请求')
        except Exception as exc:
            log.warning('自动补源请求失败：%s',type(exc).__name__)
    if not success:
        log_event('supply_empty', '本轮未补入生产任务',
                  f"候选={len(cands)}，运行中={active}，可用真人库存={inventory['daily_mix_usable']}，"
                  f"库存新鲜={inventory['inventory_fresh']}")
    result={"dispatched": success, "attempted": len(cands)}
    if week:
        result['week_reserve']=week
        if mainland_deferred:result['mainland_deferred']=len(mainland_deferred)
    if inventory_targets.active():result['backlog_progress']=inventory_targets.progress(inventory)
    if 'dispatch_window' in admission:
        result['candidate_window']=admission['dispatch_window']
    if experiment.production_preparing() and 'experiment_ready' in inventory:
        ready=inventory['experiment_ready']
        active_treatment=any(r.get('status') in {'queued','in_progress'} and any(
            e.get('editorial_profile')==experiment.TREATMENT
            and e['slug']==str(r.get('display_title') or '').split(' · ')[-1]
            for e in _latest_dispatches(st)) for r in active_runs)
        started_treatment=any(exp_needs[k]<initial_experiment_needs[k] for k in exp_needs)
        if reserve:result['field_reserve']=reserve
        # Keep the two-day operational alert separate from proactive weekly refill.
        enough=(reserve['complete_days']>=2 if reserve else
                int(ready.get('landscape') or 0)>=2 and sum(ready.values())>=4)
        if week and not week['priority_shortfall']:enough=True
        result['experiment_supply']=dict(verified_drafts=dict(ready),
            remaining_production_opportunities=dict(exp_needs),
            status='ready' if enough else 'replenishing' if active_treatment or started_treatment else 'stalled')
    return result


def treatment_admission_layout(stock,state,needs,*,full_week=False,duration_probe=False,
                               urgent_wide_reserved=False,now=None):
    """Cover today's actual afternoon gap before balancing two-day reserves.

    An active wide worker has no accepted draft yet. A larger portrait reserve
    gap must not route the only newly admitted long mother away from 14:00.
    Evening already accepts a real wide treatment. Never change running jobs,
    add quotas, infer unknown stock empty, or alter weekly/probe layouts.
    """
    if full_week or duration_probe:return 'portrait'
    now=time.time() if now is None else now
    today=time.strftime('%Y-%m-%d',time.gmtime(now+8*3600))
    afternoon=publication_slot_time(today+' 14')
    deadline=treatment_slot_deadline(experiment.production_assignment(now,today+' 14'))
    ready=stock.get('experiment_ready') or {}
    if (not urgent_wide_reserved and stock.get('inventory_fresh') is True
            and type(ready.get('landscape')) is int and ready['landscape']==0
            and any(needs.values()) and afternoon is not None and deadline is not None and now<deadline
            and not slot_published(state,afternoon)):
        return 'landscape'
    return 'portrait' if needs.get('portrait',0)>needs.get('landscape',0) else 'landscape'


def experiment_duration_probe_allowed(candidate, state, active_runs, needs, *,
                                      known_long_available, measured_duration=0, now=None):
    """Bound exploration of missing metadata, never approval of a long mother.

    Called only AFTER ordinary source admission. No retries, rights exclusions,
    history or stock are changed. A just-saved row also blocks the next candidate
    before Actions has exposed its new run; real active runs block across days.
    """
    if known_long_available or needs.get('portrait',0)<=0:
        return False
    if type(measured_duration) not in (int,float) or measured_duration!=0:
        return False
    extra=candidate.get('extra')
    if isinstance(extra,str):
        try:extra=json.loads(extra)
        except (ValueError,TypeError):return False
        if not isinstance(extra,dict):return False
    if extra is None:extra={}
    if not isinstance(extra,dict):return False
    duration=extra.get('duration')
    missing=(duration is None or (type(duration) is str and duration=='')
             or (type(duration) in (int,float) and duration==0))
    if not missing:return False
    now=time.time() if now is None else now
    day=int((now+8*3600)//86400)
    active={str(run.get('display_title') or '').split(' · ')[-1]
            for run in active_runs if run.get('status') in ('queued','in_progress')}
    probes={}
    for entry in state.get('dispatched') or []:
        marker=entry.get('experiment_duration_probe')
        if marker is None:continue
        requested_at=marker.get('requested_at') if isinstance(marker,dict) else None
        slug=entry.get('slug')
        if (not slug or type(requested_at) not in (int,float)
                or not math.isfinite(requested_at) or requested_at<=0 or requested_at>now):
            return False  # An unreadable budget is not an unused budget.
        probes[slug]=min(probes.get(slug,requested_at),requested_at)
    if sum(int((ts+8*3600)//86400)==day for ts in probes.values())>=MAX_EXPERIMENT_DURATION_PROBES_PER_DAY:
        return False
    latest={e['slug']:e for e in _latest_dispatches(state)}
    for slug,ts in probes.items():
        entry=latest[slug]
        if slug in active or (not entry.get('failed') and 0<=now-ts<3600):
            return False
    return True


def _record_failure(st, c, e):
    """Reject measured policy failures immediately; retry transient failures."""
    retry_list = st.setdefault("pending_retry", [])
    if isinstance(e, SourceDurationRejected):
        if not any(x.get('key') == c['key'] for x in st['rejected']):
            st['rejected'].append({'key': c['key'], 'video_id': c['video_id'],
                'ts': int(time.time()), 'error': str(e),
                'reason_code': 'source_duration_out_of_range',
                'duration_sec': e.duration})
        st['pending_retry'] = [x for x in retry_list
                               if x.get('key') != c['key'] and x.get('video_id') != c['video_id']]
        save_state(st)
        log_event('source_rejected', '源片时长不合格，停止重复下载', str(e))
        return
    existing = next((x for x in retry_list if x.get("key") == c["key"]), None)
    if existing:
        existing["retries"] = existing.get("retries", 0) + 1
        existing["last_error"] = str(e)
        existing["ts"] = int(time.time())
        if existing["retries"] >= 3:
            st["rejected"].append({"key": c["key"], "video_id": c["video_id"],
                                   "ts": int(time.time()), "error": str(e)})
            st["pending_retry"] = [x for x in retry_list if x.get("key") != c["key"]]
            log.warning(f"    ✗ {c.get('slug', c['key'])} 失败 3 次，移入 rejected: {e}")
        else:
            log.warning(f"    ✗ {c.get('slug', c['key'])} 失败 {existing['retries']}/3: {e}")
    else:
        retry_list.append({
            "key": c["key"], "video_id": c["video_id"],
            "title": c["title"], "video_url": c.get("video_url"),
            "page_url": c.get("page_url"), "source": c.get("source"),
            "extra": c.get("extra"), "retries": 1,
            "last_error": str(e), "ts": int(time.time())
        })
        log.warning(f"    ✗ {c.get('slug', c['key'])} 失败 1/3: {e}，稍后重试")
    save_state(st)


def _process_retries(st):
    """把冷却完成的重试项重新加入候选队列（在下次 dispatch 时重试）。"""
    retry_list = st.get("pending_retry", [])
    if not retry_list:
        return
    now = time.time()
    ready = [x for x in retry_list if now - x.get("ts", 0) > 30 * 60]
    if not ready:
        return
    # 重试项不在这里直接调度，只是从 retry 移到候选可见状态
    # 实际重试会在下次 dispatch 时由 pick() 重新处理
    log.info(f"有 {len(ready)} 条失败项达到重试冷却时间")


OWNER_MID = os.environ.get("BILI_MID", "275211725")  # 园来滚雪球


def fresh_six_publication_status():
    """Read actual public archive state after exact-hash upload receipts."""
    st=load_state()
    opener=bili_opener()
    rows=[]
    for slug,info in st.get('published',{}).items():
        for part in info.get('parts',[]):
            sha=(part.get('fingerprints') or {}).get('sha256')
            if (sha not in FRESH_SIX_APPROVED or part.get('status')!='published'
                    or part.get('fresh_six_date')!=FRESH_SIX_DATE or not part.get('bvid')):
                continue
            row={'sha256':sha,'bvid':part['bvid'],'title':part.get('title'),'public':False}
            try:
                req=urllib.request.Request('https://api.bilibili.com/x/web-interface/view?bvid='+part['bvid'],
                    headers={'Referer':'https://www.bilibili.com/'})
                response=json.loads(opener.open(req,timeout=15).read())
                data=response.get('data') or {}
                row.update(api_code=response.get('code'),archive_state=data.get('state'),
                    duration=data.get('duration'),owner_mid=(data.get('owner') or {}).get('mid'))
                row['public']=(response.get('code')==0 and data.get('state')==0
                    and str((data.get('owner') or {}).get('mid'))==str(OWNER_MID)
                    and data.get('bvid')==part['bvid'])
            except Exception as exc:
                row['error']=str(exc)[:160]
            rows.append(row)
    return {'receipts':len(rows),'public_count':sum(r['public'] for r in rows),'videos':rows}


def bili_find_duplicate(title):
    """查自己 B站空间是否已传过同标题视频。
    2026-08-19 事故复盘：publish 上传成功但 save_state 失败 → 每小时重复上传，
    单日出现 5 个相同视频。这是最后防线：投稿前查重，已存在直接补记状态。
    2026-08-21 加强：模糊匹配——标题前 15 字相同即视为同一视频
    （同一素材重出片时 LLM 会生成不同标题，精确匹配拦不住）。"""
    if not title:
        return None
    try:
        import urllib.parse as _up
        url = (f"https://api.bilibili.com/x/series/recArchivesByKeywords"
               f"?mid={OWNER_MID}&keywords={_up.quote(title[:12])}&ps=10&pn=1")
        # 裸请求会被 B站 WAF 412，必须走带 buvid 指纹的会话
        op = bili_opener()
        req = urllib.request.Request(url, headers={
            "Referer": f"https://space.bilibili.com/{OWNER_MID}/video",
            "Accept": "application/json"})
        data = json.loads(op.open(req, timeout=20).read().decode("utf-8", "ignore"))
        for v in (data.get("data") or {}).get("archives") or []:
            vt = (v.get("title") or "").strip()
            # 精确匹配 或 前 15 字相同（同一素材重出的不同 LLM 标题）
            if vt == title.strip() or (len(vt) >= 15 and len(title.strip()) >= 15
                                       and vt[:15] == title.strip()[:15]):
                return v.get("bvid")
    except Exception as e:
        log.warning(f"B站查重失败（不阻断，但无法防重复）: {e}")
    return None


# ---------- Handler 2：投稿 ----------

def processed_part_indices(entry):
    """Keep old contiguous progress while supporting independently handled parts."""
    return (set(range(max(0,int(entry.get('published_parts') or 0))))
            | {int(i) for i in entry.get('processed_part_indices',[]) if int(i)>=0})


def mark_part_processed(entry, index):
    done=processed_part_indices(entry)
    done.add(int(index))
    prefix=int(entry.get('published_parts') or 0)
    while prefix in done:
        prefix+=1
    entry['published_parts']=prefix
    entry['processed_part_indices']=sorted(i for i in done if i>=prefix)


def inventory_part_index(entry, artifact_id, records, daily, now=None, weekly_fallback=False,
                         publication_state=None):
    """Pick an inspected usable part without letting an early audio card block live ones.

    None means this inspected artifact has no remaining eligible part;
    absent inspection falls back to the normal full checks at the current index.
    Automatic publication uses the same current-history/rights/topic eligibility
    as stock counts and catch-up BEFORE downloading a known inspected file.
    """
    from source_priority import TopicPublicationPriority
    topic_priority = (TopicPublicationPriority(publication_state, time.time(), publication_state.get("_reader_feedback"))
                      if now is not None and publication_state is not None else None)
    for record in records:
        if record.get('slug')!=entry['slug'] or record.get('artifact_id')!=artifact_id:
            continue
        if not inventory_record_current(record):
            return None
        ready=sorted((p for p in record.get('parts',[])
                      if p.get('status')=='verified'
                      and (now is None or publication_state is None
                           or automatic_cover_policy_current(p,now))
                      and int(p['index']) not in processed_part_indices(entry)
                      and (publication_state is None
                           or not inventory_publication_error(p,entry,publication_state))),
                     key=lambda p:(dialogue.rank(p,experiment.production_assignment(now)) if now is not None else 0,
                                   slot_layout_rank(p,now) if now is not None else 0,
                                   topic_priority.rank(p) if topic_priority else 0,
                                   cover_source_rank(p) if now is not None and publication_state is not None else 0,
                                   int(p['index'])))
        if ready:
            return next((int(p['index']) for p in ready if not daily_mix_error(p,daily)
                         and (now is None or content_fits_slot(p,entry,now,weekly_fallback))),None)
        # An inspected rejection/consumed part is not a missing inspection.
        # Falling back to index zero redownloaded rejected stock at 21:00.
        return None
    return int(entry.get('published_parts') or 0)


def experiment_reuse_layouts(parent, record, state):
    """Observed same-mother geometry is a planning hint, never media approval."""
    mother=parent.get('source_sha256')
    if not re.fullmatch('[a-f0-9]{64}',str(mother or '')):return set()
    parts=[p for p in record.get('parts',[])+record.get('source_geometry_hints',[])
           if p.get('status')=='verified']
    parts += [p for p in ((state.get('published') or {}).get(parent.get('slug')) or {}).get('parts',[])
              if p.get('status')=='published' and p.get('bvid') and p.get('source_segments')]
    layouts=set()
    for part in parts:
        if (part.get('source_sha256')!=mother or part.get('content_type')=='full_interview'
                or part.get('render_mode') not in {'live_video_card','crop','crop_delogo','direct'}):continue
        size=part.get('resolution') or {};w=size.get('width');h=size.get('height')
        if type(w) is not int or type(h) is not int or min(w,h)<=0 or w==h:continue
        layouts.add('portrait' if h>w else 'landscape')
    return layouts


def experiment_retry_layout(entry, state, needs, active_runs):
    """Reroute only a completed zero-output experiment retry, never live stock."""
    original=entry.get('output_layout','auto')
    summary=entry.get('production_failure_summary') or {}
    run_id=entry.get('source_check_run_id')
    if (original!='landscape' or entry.get('editorial_profile')!=experiment.TREATMENT
            or needs.get('portrait',0)<=0 or type(run_id) is not int or run_id<=0
            or not isinstance(summary,dict) or summary.get('run_id')!=run_id
            or summary.get('slug')!=entry.get('slug') or type(summary.get('accepted')) is not int
            or summary['accepted']!=0 or type(summary.get('artifact_id')) is not int
            or summary['artifact_id']<=0):return original
    if any(r.get('status') in ('queued','in_progress') and
           str(r.get('display_title') or '').split(' · ')[-1]==entry.get('slug')
           for r in active_runs):return original
    latest={e['slug']:e for e in _latest_dispatches(state)}
    parent=latest.get(entry.get('experiment_parent_slug'))
    mother=entry.get('experiment_mother_sha256')
    if (not parent or not re.fullmatch('[a-f0-9]{64}',str(mother or ''))
            or parent.get('source_sha256') not in (None,mother)):return original
    observed=experiment_reuse_layouts({**parent,'source_sha256':mother},{},state)
    return 'portrait' if observed=={'portrait'} else original


def experiment_reuse_plan(candidates, state, needs):
    """Route already-admissible mothers to observed formats before guessing.

    Keep one attempt per mother and the caller's existing gap/worker limits.
    Old geometry cannot approve a new excerpt; all production gates still run.
    """
    pending=list(candidates);remaining=dict(needs);plan=[]
    while pending and any(remaining.values()):
        options=[]
        for i,(parent,record) in enumerate(pending):
            observed=experiment_reuse_layouts(parent,record,state)
            repair=parent.get('experiment_proven_recall')
            proven_layouts=set()
            if repair:
                for hint in record.get('source_geometry_hints',[]):
                    size=hint.get('resolution') or {}
                    if (hint.get('diagnostic_only') is True
                            and hint.get('source_sha256')==repair.get('source_sha256')
                            and hint.get('sha256')==repair.get('diagnostic_video_sha256')
                            and hint.get('geometry_run_id')==repair.get('diagnostic_run_id')
                            and hint.get('geometry_artifact_id')==repair.get('diagnostic_artifact_id')
                            and all(type(size.get(k)) is int and size[k]>0 for k in ('width','height'))
                            and size['width']!=size['height']):
                        proven_layouts.add('landscape' if size['width']>size['height'] else 'portrait')
            for order,layout in enumerate(('landscape','portrait')):
                # A bounded repair must reproduce its actual validated format,
                # not consume its one attempt guessing at the opposite gap.
                if repair and layout not in proven_layouts:continue
                demand=layout
                if (not repair and layout=='landscape' and not remaining.get(layout,0)
                        and remaining.get('portrait',0)>0 and observed=={'landscape'}):
                    demand='portrait'
                if remaining.get(demand,0)>0:
                    confidence=0 if layout in observed else 1 if not observed else 2
                    if demand!=layout:confidence=.5  # Prefer native portrait first, never force a crop.
                    options.append(((confidence,-remaining[demand],i,order),i,layout,demand))
        if not options:break
        _,index,layout,demand=min(options)
        parent,record=pending.pop(index)
        plan.append((parent,record,layout));remaining[demand]-=1
    return plan


def old_treatment_blocks_reselection(entry, record, state):
    """An old, unposted overlap is not proof the fixed selector already ran."""
    if (entry.get('failed') or entry.get('uploading') or not inventory_record_current(record)
            or any(p.get('status')=='published' and p.get('bvid') for p in
                   (state.get('published',{}).get(entry['slug']) or {}).get('parts',[]))):
        return True
    parts=[p for p in record.get('parts',[]) if p.get('status')=='verified'
           and experiment.actual_profile(p)==experiment.TREATMENT]
    if not parts:return True
    for part in parts:
        if (not re.fullmatch('[a-f0-9]{64}',str(part.get('source_sha256') or ''))
                or part.get('source_sha256')!=entry.get('experiment_mother_sha256')
                or type(part.get('index')) is not int
                or part['index'] in processed_part_indices(entry)):
            return True
        error=inventory_publication_error(part,entry,state)
        if not error or '与已经发布的母片时间段重叠' not in error:
            return True
    return False


def same_mother_scene_geometry(inventory, mother_sha):
    """Verified old pixels can guide format, never authorize another excerpt."""
    if not re.fullmatch('[a-f0-9]{64}',str(mother_sha or '')):return []
    hints=[]
    for record in inventory.get('artifacts',[]):
        if not inventory_record_current(record):continue
        for part in record.get('parts',[]):
            if (part.get('status')!='verified' or part.get('source_sha256')!=mother_sha
                    or experiment.actual_profile(part)!=experiment.TREATMENT):continue
            hints.append({k:part[k] for k in ('source_sha256','resolution','render_mode','status','sha256') if k in part}
                | dict(geometry_source_slug=record['slug'],geometry_artifact_id=record.get('artifact_id'),
                       geometry_run_id=record.get('run_id')))
    return hints


# Empty until an immutable full-source/negative-control and actual-media trial
# passes. These rows permit one NEW normal job, never approve its output.
PROVEN_COMPANY_RECALLS = (
    {'id': '6f5d-guest-holding-context-v1-20261024',
     'parent_slug': 'ly-story-7524eb9e46',
     'parent_artifact_id': 12426894030,
     'parent_run_id': 39771146000,
     'source_url': 'https://www.bilibili.com/video/BV1se411H7tj',
     'source_sha256': '6f5ddecc6db4f2045e37a83f63a7d3a122f08287ee1258e9c6f085abdb2b9c2d',
     'selection_policy_sha256': 'cfb222984a1595049b4759034c9a6013998af33be7c4e5ed8c9f03f0e4ea4d69',
     'expires_at': 1793030400,
     'diagnostic_run_id': 40029308527,
     'diagnostic_artifact_id': 12535431731,
     'diagnostic_video_sha256': 'dd4f9996c7df2099e34874a826ffc8e30fa39bd49e6c98b99976a5bfe53b5c25',
     'diagnostic_resolution': {'width': 1742, 'height': 922},
     'diagnostic_render_mode': 'crop_delogo'},
)


def experiment_reuse_slug(parent):
    key=[experiment.EXPERIMENT_ID,parent.get('source_sha256') or parent['source_url'],
         experiment.SELECTION_REVISION]
    repair=parent.get('experiment_proven_recall')
    if repair:key.append(repair['id'])
    replenishment=parent.get('experiment_replenishment_basis')
    if replenishment:key.append(replenishment['publication_digest'])
    return 'ly-story-'+experiment.digest(key)[:10]


def verified_publication_parent(root, child, publication, sha):
    """A later published revision can supply its own verified source evidence.

    A failed verification service alone never unlocks a mother. Require the
    original source proof, a different successful child and the consumed
    publication to identify the same source. Never reset the failed attempt.
    """
    if not root.get('failed'):return root
    if (not child.get('slug') or child['slug']==root.get('slug')
            or child.get('experiment_parent_slug')!=root.get('slug')
            or root.get('failure_stage')!='quality-service'
            or root.get('source_quality_rejected') is not False
            or any(e.get('slug') in REVIEW_PAUSED_SLUGS or e.get('author') in COMPETITOR_AUTHORS
                   or e.get('source_quality_rejected') or e.get('weekly_full_week')
                   or e.get('uploading') or e.get('source_check_retry_after') for e in (root,child))
            or child.get('failed') or child.get('editorial_profile')!=experiment.TREATMENT
            or child.get('experiment_mother_sha256')!=sha or child.get('source_sha256') not in (None,sha)
            or type(child.get('production_dispatch_run_id')) is not int or child['production_dispatch_run_id']<=0
            or root.get('source_sha256') not in (None,sha)):return None
    failure=root.get('production_failure_summary')
    ctx=failure.get('source_context') if isinstance(failure,dict) else None
    if (not isinstance(ctx,dict) or ctx.get('passed') is not True or ctx.get('source_sha256')!=sha
            or type(failure.get('run_id')) is not int or failure['run_id']<=0
            or failure['run_id']!=root.get('source_check_run_id')
            or child['production_dispatch_run_id']==failure['run_id']):return None
    url=root.get('source_url')
    if not url or any(x.get('source_url')!=url for x in (child,ctx,publication)):return None
    return child


def experiment_replenishment_candidates(state, inventory, items, active_runs=()):
    """One new automatic selection after a real T publication, never a retry loop.

    Only a newly consumed, source/file-bound treatment changes the budget.
    Ordinary fallbacks and failed jobs cannot earn another attempt. Every new
    job reselects against current publication history and all original gates.
    """
    from source_admission_guard import restriction
    latest={e['slug']:e for e in _latest_dispatches(state)}
    records={r.get('slug'):r for r in inventory.get('artifacts',[])}
    running={str(r.get('display_title') or '').split(' · ')[-1] for r in active_runs
             if r.get('status') in {'queued','in_progress'}}
    publications=state.get('published') or {}
    mothers={}
    for slug,info in publications.items():
        entry=latest.get(slug) or {}
        for part in info.get('parts') or []:
            proof=part.get('publishing_experiment') or {}
            sha=part.get('source_sha256');file_sha=(part.get('fingerprints') or {}).get('sha256')
            if (part.get('status')!='published' or not part.get('bvid')
                    or not experiment.delivery_receipt_matches(proof)
                    or proof.get('planned')!=experiment.TREATMENT
                    or proof.get('actual')!=experiment.TREATMENT or proof.get('compliant') is not True
                    or proof.get('selection_kind') not in {'personal_story','company_case'}
                    or not experiment.long_candidate(dict(extra=dict(duration=proof.get('source_duration_sec'))))
                    or not part.get('source_segments')
                    or not re.fullmatch('[a-f0-9]{64}',str(sha or ''))
                    or not re.fullmatch('[a-f0-9]{64}',str(file_sha or ''))):continue
            original=latest.get(entry.get('experiment_parent_slug')) or entry
            root=verified_publication_parent(original,entry,info,sha)
            if not root:continue
            url=root.get('source_url')
            ranges=editorial.intervals(part.get('source_segments'))
            if (not url or url!=entry.get('source_url') or root.get('failed')
                    or root.get('source_sha256') not in (None,sha)
                    or not ranges or sum(b-a for a,b in ranges)<20
                    or max(b for a,b in ranges)>float(proof['source_duration_sec'])):continue
            group=mothers.setdefault(sha,dict(parent=root,url=url,parts=[]))
            group['parts'].append(dict(bvid=part['bvid'],file_sha256=file_sha,
                source_segments=part['source_segments']))
    for sha,group in mothers.items():
        parent=group['parent'];url=group['url']
        if parent['slug'] in REVIEW_PAUSED_SLUGS or restriction(url,[]):continue
        related=[e for e in latest.values() if e.get('source_url')==url
                 or e.get('experiment_mother_sha256')==sha]
        if any(e['slug'] in running or e.get('uploading')
               or not e.get('failed') and e.get('source_check_retry_after') for e in related):continue
        # Unknown old outcomes stay closed until inventory or a public receipt
        # proves completion. A missing file is never an exhausted delivery.
        if any(e.get('experiment_parent_slug') and not e.get('failed')
               and e['slug'] not in records
               and not any(p.get('status')=='published' and p.get('bvid') for p in
                   (publications.get(e['slug']) or {}).get('parts',[])) for e in related):continue
        if any(inventory_record_current(records[e['slug']]) and any(
                p.get('status')=='verified' and experiment.actual_profile(p)==experiment.TREATMENT
                and int(p.get('index',-1)) not in processed_part_indices(e)
                and not inventory_publication_error(p,e,state)
                for p in records[e['slug']].get('parts',[]))
               for e in related if e['slug'] in records):continue
        basis=dict(source_sha256=sha,publication_digest=experiment.digest(
            sorted({p['file_sha256'] for p in group['parts']})))
        if any(e.get('experiment_replenishment_basis')==basis for e in related):continue
        matches=[i for i in items if url in (i.get('page_url'),i.get('video_url'),i.get('url'))]
        if not any(experiment.long_candidate(i) and i.get('author','') not in COMPETITOR_AUTHORS
                and not ((i.get('extra') or {}).get('no_reprint')==1
                    or (i.get('extra') or {}).get('source_role') in {'reference','catalog_only'}
                    or (i.get('extra') or {}).get('direct_dispatch') is False)
                for i in matches if isinstance(i.get('extra'),dict)):continue
        record=records.get(parent['slug']) or {}
        yield {**parent,'source_sha256':sha,'experiment_replenishment_basis':basis},dict(
            run_id=record.get('run_id') or parent.get('production_dispatch_run_id')
                or parent.get('recovery_origin_run_id') or parent.get('source_check_run_id'),
            historical_mother=True,provenance='consumed_verified_treatment',
            source_geometry_hints=same_mother_scene_geometry(inventory,sha))


def proven_company_recall_candidates(state, inventory, items, active_runs=()):
    """One source/code-bound child; preserve all old stock, receipts and budgets."""
    import hashlib
    from source_admission_guard import restriction
    latest={e['slug']:e for e in _latest_dispatches(state)}
    records={r.get('slug'):r for r in inventory.get('artifacts',[])}
    running={str(r.get('display_title') or '').split(' · ')[-1] for r in active_runs
             if r.get('status') in {'queued','in_progress'}}
    policy=hashlib.sha256(Path(experiment.__file__).read_bytes()).hexdigest()
    for scope in PROVEN_COMPANY_RECALLS:
        if (time.time()>=scope['expires_at'] or policy!=scope['selection_policy_sha256']
                or any((e.get('experiment_proven_recall') or {}).get('id')==scope['id']
                       for e in state.get('dispatched',[]))):continue
        entry=latest.get(scope['parent_slug']);record=records.get(scope['parent_slug'])
        if (not entry or entry.get('uploading')
                or entry['slug'] in REVIEW_PAUSED_SLUGS or entry.get('weekly_full_week')
                or entry.get('source_url')!=scope['source_url']
                or restriction(scope['source_url'],[])):continue
        failed_parent=scope.get('failed_parent_sha256')
        if failed_parent:
            # One immutable, explicitly proven source repair may create a NEW
            # job. The failed parent and its counters are never reset. A trial
            # can guide geometry, but is not a verified inventory record.
            if (not re.fullmatch('[a-f0-9]{64}',str(failed_parent))
                    or entry.get('failed') is not True or record
                    or experiment.digest(entry)!=failed_parent
                    or (state.get('published',{}).get(entry['slug']) or {}).get('parts')
                    or type(scope.get('diagnostic_run_id')) is not int or scope['diagnostic_run_id']<=0
                    or type(scope.get('diagnostic_artifact_id')) is not int or scope['diagnostic_artifact_id']<=0
                    or not re.fullmatch('[a-f0-9]{64}',str(scope.get('diagnostic_video_sha256') or ''))
                    or not re.fullmatch('[a-f0-9]{64}',str(scope.get('source_sha256') or ''))
                    or not experiment.long_candidate(dict(extra=dict(duration=scope.get('diagnostic_source_duration_sec'))))):continue
            record=dict(run_id=None,parts=[])
        elif (entry.get('failed') or not record
                or record.get('artifact_id')!=scope['parent_artifact_id']
                or record.get('run_id')!=scope['parent_run_id']
                or not inventory_record_current(record)):continue
        related=[e for e in latest.values() if e.get('source_url')==scope['source_url']
                 or e.get('experiment_mother_sha256')==scope['source_sha256']]
        if any(e['slug'] in running or e.get('uploading') or e.get('source_check_retry_after')
               or (e.get('experiment_parent_slug') and not e.get('failed')
                   and e['slug'] not in records
                   and not any(p.get('status')=='published' and p.get('bvid') for p in
                       (state.get('published',{}).get(e['slug']) or {}).get('parts',[])))
               for e in related):continue
        matches=[i for i in items if scope['source_url'] in
                 (i.get('page_url'),i.get('video_url'),i.get('url'))]
        if failed_parent:
            # Collection metadata may describe all parts. The actual passed
            # trial measures this exact requested page, not the collection.
            matches=[{**i,'extra':{**i['extra'],'duration':scope['diagnostic_source_duration_sec']}}
                     for i in matches if isinstance(i.get('extra'),dict)]
        if not any(experiment.long_candidate(i) and i.get('author','') not in COMPETITOR_AUTHORS
                and not (i['extra'].get('no_reprint')==1
                         or i['extra'].get('source_role') in {'reference','catalog_only'}
                         or i['extra'].get('direct_dispatch') is False)
                for i in matches if isinstance(i.get('extra'),dict)):continue
        parts=[p for p in record.get('parts',[]) if p.get('status')=='verified']
        if not failed_parent and (not parts or any(p.get('source_sha256')!=scope['source_sha256'] for p in parts)
                or not any(int(p.get('index',-1)) not in processed_part_indices(entry)
                           and not inventory_publication_error(p,entry,state) for p in parts)):continue
        provenance={k:scope[k] for k in ('id','source_sha256','selection_policy_sha256',
            'diagnostic_run_id','diagnostic_artifact_id','diagnostic_video_sha256')}
        planning=record
        size=scope.get('diagnostic_resolution') or {}
        if (type(size.get('width')) is int and type(size.get('height')) is int
                and min(size['width'],size['height'])>0 and size['width']!=size['height']
                and scope.get('diagnostic_render_mode') in {'crop','crop_delogo','direct','live_video_card'}):
            # The passed trial's actual T format is more informative than an
            # old C layout. This copy guides planning only; never put diagnostic
            # clips into stock or mutate the parent's verified parts.
            hint=dict(source_sha256=scope['source_sha256'],resolution=size,
                render_mode=scope['diagnostic_render_mode'],status='verified',
                sha256=scope['diagnostic_video_sha256'],diagnostic_only=True,
                geometry_run_id=scope['diagnostic_run_id'],
                geometry_artifact_id=scope['diagnostic_artifact_id'])
            planning={**record,'parts':[],'source_geometry_hints':[hint]}
        elif failed_parent:continue  # A new format needs actual passed media geometry.
        yield {**entry,'source_sha256':scope['source_sha256'],
               'experiment_proven_recall':provenance},planning


def experiment_mother_feasible(record,source_sha):
    """Do not spend another T job on a measured impossible native cover.

    Unknown/conflicting geometry remains eligible. This never rejects ordinary
    stock, approves media, or substitutes final-card dimensions for the mother.
    """
    if not re.fullmatch('[a-f0-9]{64}',str(source_sha or '')):return True
    parts=[p for p in record.get('parts',[]) if p.get('source_sha256')==source_sha
           and p.get('status') in {'verified','published'}]
    if not parts:return True
    sizes=set()
    for part in parts:
        size=part.get('mother_source_resolution') or {}
        if not isinstance(size,dict):return True
        w,h=size.get('width'),size.get('height')
        if type(w) is not int or type(h) is not int or min(w,h)<=0:return True
        sizes.add((w,h))
    if len(sizes)!=1:return True
    from source_profile_feasibility import native_scene_unavailable
    return native_scene_unavailable(*next(iter(sizes))) is None


def experiment_reuse_candidates(state, inventory, items, active_runs=()):
    """One bounded automatic attempt per verified long mother, never relabel stock."""
    if not experiment.production_preparing() or not source_inventory(state,inventory)['inventory_fresh']:return
    from source_admission_guard import restriction
    proven=list(proven_company_recall_candidates(state,inventory,items,active_runs))
    yield from proven
    proven_sources={e.get('source_url') for e,_ in proven}
    proven_hashes={e.get('source_sha256') for e,_ in proven}
    replenished=[(e,r) for e,r in experiment_replenishment_candidates(state,inventory,items,active_runs)
                 if e.get('source_url') not in proven_sources and e.get('source_sha256') not in proven_hashes]
    yield from replenished
    latest={e['slug']:e for e in _latest_dispatches(state)}
    # One fresh attempt per mother for the fixed selector. Old fallback jobs
    # are not evidence this revision ran. Never cancel them or relabel output.
    active_or_current={e['slug']:e for e in latest.values() if
        e.get('experiment_selection_revision')==experiment.SELECTION_REVISION}
    current_records={r.get('slug'):r for r in inventory.get('artifacts',[])}
    for slug,e in latest.items():
        record=current_records.get(slug,{})
        inspected=[p for p in record.get('parts',[]) if p.get('status')=='verified']
        hashes={p.get('source_sha256') for p in inspected}
        current_request=(inventory_record_current(record) and len(hashes)==1
            and all(re.fullmatch('[a-f0-9]{64}',str(h or '')) for h in hashes)
            and e.get('source_sha256') in (None,next(iter(hashes)))
            and any(p.get('requested_editorial_profile')==experiment.TREATMENT
                    and p.get('experiment_selection_revision')==experiment.SELECTION_REVISION for p in inspected))
        if current_request:
            active_or_current[slug]=e
        elif (any(p.get('status')=='verified' and experiment.actual_profile(p)==experiment.TREATMENT
                for p in record.get('parts',[]))
                and (e.get('experiment_selection_revision')==experiment.SELECTION_REVISION
                     or old_treatment_blocks_reselection(e,record,state))):
            active_or_current[slug]=e
        elif e.get('experiment_parent_slug') and not e.get('failed') and not record:
            active_or_current[slug]=e  # Unknown/in-flight old outcome: do not duplicate it.
    used={e.get('experiment_parent_slug') or slug for slug,e in active_or_current.items()}
    used_sources={e.get('source_url') for e in active_or_current.values() if e.get('source_url')}
    used_hashes={e.get('experiment_mother_sha256') for e in active_or_current.values() if e.get('experiment_mother_sha256')}
    used_sources.update(e['source_url'] for e,_ in proven)
    used_hashes.update(e['source_sha256'] for e,_ in proven)
    used_sources.update(e['source_url'] for e,_ in replenished)
    used_hashes.update(e['source_sha256'] for e,_ in replenished)
    # Older experiment dispatches omitted the hash, although their parent
    # artifact retained it. Reconstruct it read-only before admitting mirrors.
    for record in inventory.get('artifacts',[]):
        if record.get('slug') not in used:continue
        hashes={p.get('source_sha256') for p in record.get('parts',[])
                if p.get('status')=='verified' and re.fullmatch('[a-f0-9]{64}',str(p.get('source_sha256') or ''))}
        if len(hashes)==1:used_hashes.update(hashes)
    for record in inventory.get('artifacts',[]):
        entry=latest.get(record.get('slug'))
        if (not entry or entry.get('failed') or entry['slug'] in used
                or entry['slug'] in REVIEW_PAUSED_SLUGS or entry.get('weekly_full_week')
                or entry.get('experiment_parent_slug') or not record.get('run_id')
                or not inventory_record_current(record)):continue
        url=entry.get('source_url')
        # Dispatch rows often predate rendering and have no source hash. Use
        # the actual verified artifact evidence, not a URL/slug or MP4 hash.
        hashes={p.get('source_sha256') for p in record.get('parts',[])
                if p.get('status')=='verified' and p.get('source_sha256')}
        if len(hashes)>1 or any(not re.fullmatch('[a-f0-9]{64}',str(h)) for h in hashes):continue
        mother_sha=next(iter(hashes),entry.get('source_sha256'))
        if not experiment_mother_feasible(record,mother_sha):continue
        if entry.get('source_sha256') and mother_sha!=entry['source_sha256']:continue
        if not url or url in used_sources or (mother_sha and mother_sha in used_hashes) or restriction(url,[]):continue
        matches=[i for i in items if url in (i.get('page_url'),i.get('video_url'),i.get('url'))]
        if not any(experiment.long_candidate(i) and i.get('author','') not in COMPETITOR_AUTHORS and not (
                (i.get('extra') or {}).get('no_reprint')==1
                or (i.get('extra') or {}).get('source_role') in {'reference','catalog_only'}
                or (i.get('extra') or {}).get('direct_dispatch') is False)
                for i in matches if isinstance(i.get('extra'),dict)):continue
        remaining=[p for p in record.get('parts',[]) if p.get('status')=='verified'
                   and int(p.get('index',-1)) not in processed_part_indices(entry)
                   and not inventory_publication_error(p,entry,state)]
        if not remaining:continue
        used_sources.add(url)
        if mother_sha:used_hashes.add(mother_sha)
        hints=same_mother_scene_geometry(inventory,mother_sha)
        yield ({**entry,'source_sha256':mother_sha} if mother_sha else entry),(
            {**record,'source_geometry_hints':hints} if hints else record)

    # A consumed delivery is not an exhausted raw mother. The old loop only
    # revisited mothers that still had ordinary stock, hiding older verified
    # interviews with unpublished answers. Use immutable publication receipts
    # as provenance; do NOT mark any old output as a story or reuse approvals.
    # Normal live source restrictions, full raw production, original-range /
    # audio / text dedup and the six-worker cap still run after admission.
    paused_urls={e.get('source_url') for e in latest.values() if e['slug'] in REVIEW_PAUSED_SLUGS}
    receipts=state.get('published') or {}
    for slug,entry in latest.items():
        url=entry.get('source_url')
        if (entry.get('failed') or entry.get('experiment_parent_slug') or slug in used
                or slug in REVIEW_PAUSED_SLUGS or not url or url in paused_urls
                or url in used_sources or restriction(url,[])):continue
        published=(receipts.get(slug) or {}).get('parts') or []
        hashes={p.get('source_sha256') for p in published if p.get('status')=='published'
                and p.get('bvid') and p.get('source_segments')
                and re.fullmatch('[a-f0-9]{64}',str(p.get('source_sha256') or ''))}
        if len(hashes)!=1:continue
        mother_sha=next(iter(hashes))
        if not experiment_mother_feasible(dict(parts=published),mother_sha):continue
        if mother_sha in used_hashes:continue
        matches=[i for i in items if url in (i.get('page_url'),i.get('video_url'),i.get('url'))]
        if not any(experiment.long_candidate(i) and i.get('author','') not in COMPETITOR_AUTHORS
                and not ((i.get('extra') or {}).get('no_reprint')==1
                    or (i.get('extra') or {}).get('source_role') in {'reference','catalog_only'}
                    or (i.get('extra') or {}).get('direct_dispatch') is False)
                for i in matches if isinstance(i.get('extra'),dict)):continue
        if entry.get('source_sha256') and entry['source_sha256']!=mother_sha:continue
        used_sources.add(url);used_hashes.add(mother_sha)
        recovery=entry.get('recovery_origin_run_id') or entry.get('source_check_run_id')
        hints=same_mother_scene_geometry(inventory,mother_sha)
        if not recovery:
            recovery=next((h['geometry_run_id'] for h in hints if type(h.get('geometry_run_id')) is int
                           and h['geometry_run_id']>0),None)
        yield {**entry,'source_sha256':mother_sha},dict(run_id=recovery,
            provenance='published_source_sha256',historical_mother=True,
            **(dict(source_geometry_hints=hints) if hints else {}))


def obsolete_review_candidates(state, inventory):
    """Only reprocess obsolete reviews, never overwrite usable inspected parts."""
    latest={e['slug']:e for e in _latest_dispatches(state)}
    for record in inventory.get('artifacts',[]):
        entry=latest.get(record.get('slug'))
        if (not entry or entry.get('failed') or entry['slug'] in REVIEW_PAUSED_SLUGS
                or quality_retries_current(entry)>=2
                or (entry.get('quality_reprocess_revision')==QUALITY_REPROCESS_REVISION
                    and entry.get('quality_reprocess_artifact_id')==record.get('artifact_id'))):
            continue
        remaining=[p for p in record.get('parts',[])
                   if int(p['index']) not in processed_part_indices(entry)]
        if (remaining and all(p.get('status')=='rejected' for p in remaining)
                and any(any(reason in str(p.get('reason','')) for reason in (
                    'CPU Qwen 成片尚未通过逐字开场/结尾与识别疑点复核',
                    '标题存在口头残句、指代不明或语气词',
                    '标题是关键词目录', '标题重写证明不合格',
                    '画面复核发现来源角标','缺少新版间歇角标复核')) for p in remaining)):
            yield entry,record


def _has_unpublished_part(e, st):
    """判断 dispatched 条目是否还有未投的 part（长视频多条分次投稿）。
    单条/旧记录（无 parts_total 或 parts_total<=1）已投完就不算 pending。"""
    pub = st.get("published", {}).get(e["slug"])
    if not pub:
        total = e.get("parts_total", 0)
        return not total or e.get("published_parts", 0) < total
    parts_total = pub.get("parts_total", 1)
    # 本次已授权 V4 批次曾被旧同源规则误记为已发布，但实际新批次进度仍为 0。
    # 保留历史记录本身，只把该精确状态视为“仍待投”，不删除任何 BV 证据。
    if (e.get("slug") == "ly-parity-v3-14-0905"
            and int(e.get("published_parts") or 0) == 0
            and pub.get("note") == "同源素材已发布过，防重入拦截"):
        return True
    if parts_total <= 1:
        return False  # 单条/旧记录已投完，不再 pending
    published_parts = e.get("published_parts", 0)
    return published_parts < parts_total


def _record_skipped_part(st, e, slug, part, parts_total, index, title, reason):
    """重复 part 视为已处理，避免每小时反复尝试同一个文件。"""
    e["parts_total"] = parts_total
    mark_part_processed(e,index)
    prev = dict((st.get("published") or {}).get(slug) or {})
    parts_log = list(prev.get("parts") or [])
    parts_log.append({
        "status": "skipped", "title": title, "ts": int(time.time()),
        "part_index": index,
        "reason": reason, "fingerprints": part.get("fingerprints") or {},
    })
    prev.update({
        "parts": parts_log, "parts_total": parts_total,
        "title": prev.get("title") or title,
        "source_url": prev.get("source_url") or e.get("source_url", ""),
        "source_platform": (prev.get("source_platform")
                            or part.get("source_platform")
                            or platform_of(e.get("source", ""))),
    })
    st.setdefault("published", {})[slug] = prev
    save_state(st)


def presentation_quality_error(meta):
    """Validate the selected layout against real encoded dimensions, not portrait constants."""
    layout = meta.get("layout_proof") or {}
    resolution = meta.get("resolution") or {}
    canvas = layout.get("canvas") or {}
    mode = layout.get("mode")
    try:
        w, h = int(canvas["width"]), int(canvas["height"])
        region = layout["subtitle_region"]
        x,y,rw,rh = (int(region[k]) for k in ("x","y","width","height"))
        font = int(layout["subtitle_font_px"])
    except (KeyError, TypeError, ValueError):
        return "多版式尺寸证明缺失"
    if (w,h) != (resolution.get("width"),resolution.get("height")):
        return "版式与实际成片尺寸不一致"
    if not (0<=x and 0<=y and rw>0 and rh>0 and x+rw<=w and y+rh<=h):
        return "字幕安全区域越界"
    if mode not in {"landscape","portrait","square","audio_card"}:
        return "未知版式"
    if mode == "landscape" and w <= h*1.15:
        return "横版尺寸不符"
    if mode == "portrait" and h <= w*1.15:
        return "竖版尺寸不符"
    if mode == "square" and not (w<=h*1.15 and h<=w*1.15):
        return "方版尺寸不符"
    if mode == "audio_card" and ((w,h)!=(720,1280) or meta.get("render_mode") not in {"audio_card", "live_video_card"}):
        return "人物资料卡模式不符"
    expected_lines = 1 if layout.get('subtitle_layout_version',0)>=5 else 2
    if (layout.get("subtitle_max_lines")!=expected_lines or layout.get("subtitle_vertical_alignment")!="center"
            or layout.get("subtitle_layout_version",0)<3 or not 28<=font<=min(w,h)*.10
            or rh < 2*font
            or layout.get("word_boundary_policy")!="semantic-v1"
            or meta.get("subtitle_word_boundaries_verified") is not True):
        return "缺少完整词句字幕证明"
    checks=meta.get("render_checks") or {}
    if (checks.get("frames_checked",0)<12 or checks.get("dimensions_match") is not True
            or checks.get("qr_detected") is not False):
        return "缺少实际多版式抽帧证明"
    return cover_quality_error(meta.get("cover_proof") or {})


def archive_pixels(cover):
    from portrait_library import KIND, CARDS
    return (cover.get('source_kind')==KIND and cover.get('archive_key') in CARDS
            and cover.get('sha256')==CARDS[cover['archive_key']]['asset'])


def cover_quality_error(cover):
    # Existing verified inventory predates the feed-square receipt. New
    # renderers always emit feed_safe_crop, which makes the stronger gate
    # mandatory without invalidating an already immutable historical artifact.
    modern_feed_safe = cover.get('feed_safe_crop') is not None
    wide = cover.get('cover_layout_version') == 3
    if cover.get('cover_layout_version') not in (None, 3):
        return '未知封面布局版本'
    if wide and cover.get('style') not in {'dark','light','editorial','scene'}:
        return '宽版封面不能用未知风格绕过人物和文字裁切验收'
    expected_crop = [160,0,1120,720] if wide else [280,0,1000,720]
    feed_name = cover.get('feed_preview') if wide else cover.get('feed_square')
    if wide and (not modern_feed_safe or cover.get('feed_aspect_ratio') != '4:3'
                 or not re.fullmatch(r'[a-f0-9]{64}',str(cover.get('feed_preview_sha256','')))
                 or not re.fullmatch(r'[a-f0-9]{64}',str(cover.get('sha256','')))):
        return '宽版封面缺少实际4:3裁切及文件指纹'
    def in_feed_safe(box):
        try:
            x0,y0,x1,y1 = map(float, box)
            lo,hi = (176,1104) if wide else (296,984)
            return lo <= x0 <= x1 <= hi and 16 <= y0 <= y1 <= 704
        except (TypeError, ValueError):
            return False
    if cover.get('style') == 'scene':
        identity = cover.get('source_identity') or {}
        resolution = cover.get('source_resolution') or {}
        try:
            good = (cover.get('canvas') == dict(width=1280,height=720)
                and (cover.get('source_kind') == 'verified_source_frame' or archive_pixels(cover))
                and cover.get('headline_lines') == [] and cover.get('text_boxes') == []
                and cover.get('font_px') == 0 and cover.get('thumbnail_font_px') == 0
                and all(cover.get(k) is True for k in ('no_added_text','no_overflow',
                    'face_fully_visible','no_black_bars','no_qr'))
                and resolution.get('width',0) >= 960 and resolution.get('height',0) >= 540
                and identity.get('engine') == 'opencv_yunet_sface_cpu'
                and identity.get('cosine_score',0) >= max(.363,identity.get('threshold',1))
                and identity.get('sharpness',0) >= 60 and cover.get('thumbnail')
                and re.fullmatch(r'[a-f0-9]{64}',str(cover.get('sha256','')))
                and (not modern_feed_safe or (
                    cover.get('feed_safe_crop') == expected_crop
                    and isinstance(feed_name,str)
                    and cover.get('feed_safe_face') is True
                    and cover.get('feed_safe_text') is True
                    and in_feed_safe(cover.get('face_box')))))
        except (TypeError,ValueError):
            good = False
        return None if good else '现场原画封面缺少身份、清晰度或无字画面证明'
    lines=cover.get('headline_lines') or []
    boxes=cover.get('text_boxes') or []
    try:
        bounds = ((176,190,1104,650) if wide else
                  (296,300,984,650) if modern_feed_safe else (48,190,912,600))
        three_line=(len(lines)==3 and cover.get('headline_layout')=='three_line_statement'
            and (cover.get('style') in ('dark','editorial') or wide and cover.get('style')=='light') and len(boxes)==3
            and all(len(b)==4 and bounds[0]<=b[0]<b[2]<=bounds[2]
                    and bounds[1]<=b[1]<b[3]<=bounds[3] for b in boxes)
            and all(a[3]<=b[1] for a,b in zip(boxes,boxes[1:])))
    except (TypeError,ValueError):
        three_line=False
    if (cover.get("font_px",0)<(112 if wide else 96) or cover.get("thumbnail_font_px",0)<(14 if wide else 12)
            or not (1<=len(lines)<=2 or three_line)
            or cover.get("no_overflow") is not True or not cover.get("thumbnail")):
        return "封面未通过列表缩略图大字门禁"
    if modern_feed_safe and (cover.get('style') in ('dark','editorial') or wide and cover.get('style')=='light'):
        if (cover.get('feed_safe_crop') != expected_crop
                or not isinstance(feed_name,str)
                or cover.get('feed_safe_text') is not True
                or cover.get('feed_safe_face') is not True
                or not all(in_feed_safe(box) for box in boxes)
                or not in_feed_safe(cover.get('face_box'))):
            return '封面未通过双列信息流中心安全区门禁'
        if wide:
            face=cover['face_box']
            if any(not (box[2]<=face[0] or box[0]>=face[2]
                         or box[3]<=face[1] or box[1]>=face[3]) for box in boxes):
                return '宽版封面标题覆盖人物脸部'
    return None


def artifact_cover_error(meta, directory):
    proof = meta.get('cover_proof') or {}
    if proof.get('style') == 'scene' or proof.get('cover_layout_version') == 3:
        import hashlib
        name = meta.get('cover')
        if not isinstance(name,str) or Path(name).name != name:
            return '现场封面文件名无效'
        path = Path(directory)/name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != proof.get('sha256'):
            return '现场封面原图与质检指纹不一致'
    if proof.get('feed_safe_crop') is not None:
        feed_name=proof.get('feed_preview') or proof.get('feed_square')
        if (not isinstance(feed_name,str) or Path(feed_name).name!=feed_name
                or not (Path(directory)/feed_name).is_file()):
            return '信息流封面裁切验收件缺失'
        if proof.get('cover_layout_version') == 3:
            import hashlib
            if hashlib.sha256((Path(directory)/feed_name).read_bytes()).hexdigest()!=proof.get('feed_preview_sha256'):
                return '信息流4:3封面验收件与原始指纹不一致'
        return cover_quality_error(proof)
    if proof.get('style') != 'scene':
        return None
    return cover_quality_error(proof)


def apply_inspected_delivery_index(arts, art_ids, records):
    """The fresh inspected index is canonical even for non-producer repairs.

    The caller has verified inventory freshness/version. Every selected ZIP
    still goes through actual media/subtitle/cover gates before publication.
    Keeping a producer run's older ZIP shadowed a repaired delivery artifact.
    Rejected but present records also remain visible to avoid false missing-file
    retries; this helper never upgrades an inspection verdict.
    """
    for record in records:
        if not inventory_record_current(record):
            continue
        slug = record['slug']
        aid = int(record['artifact_id'])
        arts[slug] = API + f'/actions/artifacts/{aid}/zip'
        art_ids[slug] = aid


def daily_mix_error(meta, daily):
    """The extra landscape slot preserves the current live-footage-only policy."""
    if meta.get("render_mode") in {"live_video_card", "stage_context", "direct", "delogo", "crop", "crop_delogo"}:
        return None
    if meta.get("render_mode") == "audio_card":
        return "音频卡额度不可用，四条日上限均保留真人动态视频"
    return "内容形态不明，不能计入真人动态配额"


def restore_inventory_motion(meta, video, record):
    """Use measured stock evidence only for the exact downloaded MP4 bytes."""
    import hashlib
    proof = record.get('motion') or {}
    if (record.get('status') != 'verified' or proof.get('version') != 2026091201
            or proof.get('passed') is not True
            or record.get('source_sha256') != meta.get('source_sha256')):
        return False
    digest = hashlib.sha256(Path(video).read_bytes()).hexdigest()
    if digest != record.get('sha256') or digest != (meta.get('fingerprints') or {}).get('sha256'):
        return False
    meta.setdefault('final_live_identity', {})['motion'] = proof
    return True


def artifact_quality_error(meta):
    """校验成片携带的新质量证明；旧 artifact 默认不可信，必须重做。"""
    if not isinstance(meta, dict):
        return "meta.json 不是对象"
    issue=reviewed_output_error(meta)
    if issue:return issue
    if meta.get('layout_review_only') is True:
        return "排版实跑仅供审阅，禁止进入发布库存"
    if meta.get('editorial_profile')==experiment.TREATMENT:
        issue=experiment.proof_error(meta)
        if issue:return '现场故事实验缺少完整证据：'+issue
    # Exact reported mother: old tracking chased a seated guest in 3042/3057
    # frames without a camera cut. Do not keep releasing its visibly unstable
    # siblings from cached inventory; retain the evidence for bounded repair.
    if meta.get('source_sha256') == 'ced49dbeb34439f98149da57e9d361a18f8d62c852dea4a49b6b54729d2b73ea':
        for framing in meta.get('framing_proofs') or []:
            moving = int(framing.get('pan_frames') or 0)
            held = int(framing.get('held_frames') or 0)
            if (int(framing.get('version') or 0) < 2026101401
                    and not framing.get('cut_frames') and moving+held >= 300
                    and moving / (moving+held) > .8):
                return '已确认同源成片存在持续追脸裁切，须用防抖取景重做'
    # Some producers may still finish an older in-flight v6 job after the
    # default drafting prompt is restored. Research output is not permission
    # to publish it; keep the experiment out of the real reserve as well.
    experimental_profile = 'yuanyuan-v6-concrete-reader-value-20261010'
    if any(isinstance(meta.get(container), dict)
            and meta[container].get(field) == experimental_profile
            for container,field in (('title_rewrite','style_profile'),
                                    ('copy_identity','title_style_profile'))):
        return '实验标题草拟尚未通过真实同源对照验收，不能进入发布库存；须按稳定提示重新审核标题'
    # Actual Sep 13 landscape pixels at 36s retain the Weibo icon/text after
    # a wide-shot cut. Metadata or a title-only edit cannot make these clean.
    if (meta.get('fingerprints') or {}).get('sha256')=='165008328d7f0a023e78f3f851638bb30110d62f7c4b2f2b4038ac8c38d7143d':
        return '画面复核发现来源角标：36秒仍有微博标识，须从原素材重新取景'
    # Fixed100 35618921193 / 88 passed the old edge-only scan with animated
    # source subtitles over the face. Quarantine these exact audited bytes so
    # an old cached approval cannot bypass the new temporal source-text gate.
    # Other clips from this mother remain eligible for normal verification.
    if (meta.get('fingerprints') or {}).get('sha256')=='ff83ec0b2505bf302d610af0ae2ba4c3b2427aff800a27644a3921a769cbaec3':
        return '实际成片人物区残留动态原字幕；旧通过证明失效，须重新取景并复核'
    if meta.get('source_sha256')=='e6e7afee52ec9f7cb8ba390c312a1071489aab445130d64a7e123b4d5b413f47':
        review=meta.get('corner_review') or {}
        if (review.get('version')!=2026091302 or review.get('passed') is not True
                or review.get('media_sha256')!=(meta.get('fingerprints') or {}).get('sha256')):
            return '缺少新版间歇角标复核（含底部原素材文字），不能只重编码或改标题后放行'
    try:
        version = int(meta.get("quality_gate_version", 0))
    except (TypeError, ValueError):
        version = 0
    if version < QUALITY_GATE_VERSION:
        return f"旧成片缺少质量闸门 v{QUALITY_GATE_VERSION} 证明"
    if meta.get('asr_model') == 'sensevoice':
        return 'SenseVoice 在多场林园母片出现影响理解的识别错误，须用新版 CPU 离线识别重做并复核'
    if (meta.get('asr_model')=='qwen3'
            and not editorial.model_review_skipped(meta.get('editorial_review'))
            and (meta.get('editorial_review') or {}).get('review_protocol') not in {2,3}):
        return 'CPU Qwen 成片尚未通过逐字开场/结尾与识别疑点复核，不能仅凭旧摘要放行'
    editorial_error = editorial.metadata_error(meta)
    if editorial_error:
        return editorial_error
    if meta.get("speaker") != "林园":
        return "成片人物字段不是林园"
    if int(meta.get("visual_standard_version") or 0) < VISUAL_STANDARD_VERSION:
        return "成片没有应用 v3 对标视觉标准"
    if int(meta.get("cover_standard_version") or 0) < COVER_STANDARD_VERSION:
        return "封面没有应用 v4 真人图强制标准"
    if meta.get("cover_person_image_verified") is not True:
        return "封面没有已核验真人图证明"
    if meta.get("cover_person_image_source") not in {
            "authority_reference", "verified_source_frame", "verified_archive_portrait"}:
        return "封面人物图来源不可验证"
    if (meta.get('cover_person_image_source')=='verified_archive_portrait'
            or (meta.get('cover_proof') or {}).get('source_kind')=='verified_archive_portrait'):
        if not eligible_person_cover(meta):
            return '资料人像与原片、成片或实际出镜人不匹配'
    from headline_policy import complete, body
    from title_rewrite import metadata_error as rewrite_error, summary_heading
    if summary_heading(meta.get('title')):
        return '标题是关键词目录，需重新提炼中心观点'
    rewritten=meta.get('title_rewrite')
    if rewritten and rewrite_error(meta.get('title'),rewritten):return '标题重写证明不合格'
    if not rewritten and '完整访谈' not in str(meta.get('title', '')) and not complete(body(meta.get('title'))):
        return '标题存在口头残句、指代不明或语气词'
    if meta.get("title_quality_verified") is not True:
        return "标题没有通过原话/重复/ASR 污染质检"
    if any(word in (meta.get("title") or "") for word in TITLE_ASR_BLACKLIST):
        return "标题仍含 ASR 污染词"
    if meta.get("review_assets_verified") is not True:
        return "缺少30秒预览和6帧接触表质检证明"
    if not meta.get("preview_30s") or not meta.get("contact_sheet_6"):
        return "预发布质检产物记录不完整"

    layout = meta.get("layout_proof") or {}
    if meta.get("presentation_version") in (1, 2, 3, 4):
        error = presentation_quality_error(meta)
        if error:
            return error
    elif meta.get("presentation_version") not in (None, 0):
        return "不支持的版式版本"
    elif (layout.get("live_region") != {"x": 44, "y": 360,
                                      "width": 632, "height": 470}
            or layout.get("subtitle_region") != {
                "x": 38, "y": 874, "width": 644, "height": 166}
            or int(layout.get("subtitle_max_lines") or 0) != 2
            or int(layout.get("subtitle_layout_version") or 0) < 2
            or layout.get("subtitle_vertical_alignment") != "center"
            or not 38 <= int(layout.get("subtitle_font_px") or 0) <= 42):
        return "v3 画面/字幕固定版式证明不完整"

    visual = meta.get("visual_identity") or {}
    same = {x for x in (visual.get("same_person_frames") or [])
            if isinstance(x, int) and x > 0}
    try:
        confidence = float(visual.get("confidence", 0))
    except (TypeError, ValueError):
        confidence = 0
    if meta.get('render_mode')=='stage_context':
        from stage_context import proof_error
        stage=meta.get('stage_context') or {}
        problem=proof_error(stage)
        if problem:return problem
        if (stage.get('source_sha256')!=meta.get('source_sha256')
                or not (stage.get('final_presenter_motion') or {}).get('passed')
                or not (stage.get('overlay_scan') or {}).get('passed')):
            return '舞台成片缺少真人动作或旧字幕清理证明'
    elif visual.get("speaker") != "林园" or len(same) < 2 or confidence < 0.75:
        return "人物多帧核验记录不完整或未通过"

    resolution = meta.get("resolution") or {}
    try:
        short_edge = int(resolution.get("short_edge", 0))
    except (TypeError, ValueError):
        short_edge = 0
    if short_edge < MIN_SHORT_EDGE:
        return f"裁切后成片短边 {short_edge} < {MIN_SHORT_EDGE}"
    if meta.get("watermark_verified") is not True:
        return "成片没有通过外部角标复检"
    if meta.get("live_region_verified") is not True:
        return "真人动态区没有通过逐帧复检"
    if meta.get("no_qr_verified") is not True:
        return "成片没有通过二维码复检"
    if meta.get("render_mode") == "live_video_card" and meta.get("partial_qr_verified") is not True:
        return "真人窗口缺少残缺二维码复检，旧漏检成片不得投稿"
    if meta.get("render_mode") == "live_video_card" and int(meta.get("full_face_frames") or 0) < 5:
        return "真人窗口缺少完整人脸取景复检，旧裁头成片必须重做"
    identity_error=final_live_identity_error(meta)
    if identity_error:
        return identity_error
    if meta.get('render_mode') == 'live_video_card':
        motion = (meta.get('final_live_identity') or {}).get('motion') or {}
        if motion.get('version') != 2026091201 or motion.get('passed') is not True:
            return '缺少去除镜头平移缩放后的真人局部动作证明，须重新验证或制作'
        for framing in meta.get('framing_proofs') or []:
            for sample in framing.get('crop_samples') or []:
                crop = sample.get('crop') or []
                if (len(crop) != 4 or crop[3] < 235 or (crop[2] < 316 and not (
                        portrait_release_ready(meta) and fixed_panel_size_valid(framing,crop)))):
                    return '真人取景源区域过小，不能放大背景板头像'
    if meta.get("subtitle_semantic_groups_verified") is not True:
        return "缺少完整意群字幕复检，旧碎句成片必须重做"
    if (not meta.get("subtitle_files")
            or not re.fullmatch(r"[a-f0-9]{64}", str(meta.get("subtitle_text_sha256") or ""))):
        return "缺少真实ASS字幕文本指纹，不能只信完整意群布尔字段"
    if meta.get("no_black_bars_verified") is not True:
        return "成片没有通过黑边/取景复检"
    if meta.get("brand_watermark_applied") is not True:
        return "成片没有叠加园来滚雪球品牌水印"
    if meta.get("has_existing_subtitles") is not False:
        return "源素材含内嵌字幕或缺少无源字幕证明"
    if meta.get("subtitles_burned") is not True:
        return "成片没有烧录统一字幕"
    reframe=meta.get('landscape_reframe') or {}
    if reframe:
        timing=meta.get('subtitle_timing_proof') or reframe.get('subtitle_timing_proof') or {}
        try:
            offset=abs(float(timing.get('av_offset_sec')))
        except (TypeError,ValueError):
            offset=float('inf')
        if (meta.get('subtitle_timing_verified') is not True
                or reframe.get('audio_timeline_normalized') is not True
                or timing.get('passed') is not True or offset>.08):
            return '横版成片缺少音频零时间轴与字幕同步证明'
    if meta.get("clean_strategy") not in {
            "direct", "delogo", "crop", "crop_delogo", "audio_card"}:
        return "成片缺少可复现的干净画面策略"
    if (meta.get("clean_strategy") == "audio_card"
            and meta.get("render_mode") not in {"live_video_card", "audio_card"}):
        return "音频卡渲染模式不可验证"
    if meta.get("clean_filter_verified") is not True:
        return "成片清理方案未经复检"

    fp = meta.get("fingerprints") or {}
    if (not fp.get("sha256") or len(fp.get("video_dhash") or []) < 4
            or len(fp.get("audio_chromaprint") or []) < 4
            or not ((fp.get("transcript_ngrams") or [])
                    or (fp.get("transcript_simhash") or []))):
        return "成片内容指纹不完整"
    return None


def artifact_subtitle_error(meta, delivery_dir):
    """Inspect the actual ASS files carried beside the MP4 before upload."""
    try:
        text = editorial.subtitle_files_text(delivery_dir, meta.get("subtitle_files"))
    except (OSError, UnicodeError, ValueError) as exc:
        return f"真实ASS字幕读取失败：{exc}"
    if not text:
        return "真实ASS字幕为空"
    if editorial.text_digest(text) != meta.get("subtitle_text_sha256"):
        return "真实ASS字幕与meta文本指纹不一致"
    holding_selection=((meta.get('experiment_proof') or {}).get('selection') or {})
    recall=experiment.holding_evidence(holding_selection)
    holding_scope=recall or (holding_selection.get('kind')=='company_case' and experiment.future_holding_subject(holding_selection.get('subject_quote')))
    if holding_scope and (not meta.get('title_rewrite') or meta.get('subtitle_edit_proof_version')!=1):
        return '公司持仓复核缺少完整原始字幕编辑证明，不能凭摘录通过'
    if meta.get('title_rewrite'):
        from title_rewrite import error as rewrite_error, compact
        source_text=text
        if meta.get('subtitle_edit_proof_version')==1:
            try:
                from caption_readability import replay_edit_proof, display_payload_text
                names=meta.get('subtitle_edit_proofs')
                if not isinstance(names,list) or not names:raise ValueError('缺少字幕编辑证明文件')
                originals=[];displays=[]
                for name in names:
                    if (not isinstance(name,str) or Path(name).name!=name
                            or not name.startswith('subtitle_edit_proof') or not name.endswith('.json')):
                        raise ValueError('字幕编辑证明路径不合法')
                    proof=json.loads((Path(delivery_dir)/name).read_text())
                    raw,display=replay_edit_proof(proof)
                    originals.append(raw);displays.append(display)
                if display_payload_text(''.join(displays))!=display_payload_text(text):
                    raise ValueError('编辑证明与真实ASS字幕不一致')
                source_text=''.join(originals)
                if holding_scope:
                    problem=experiment.company_holding_context_error(source_text)
                    if problem:return problem
                import hashlib
                if hashlib.sha256(compact(source_text).encode()).hexdigest()!=meta['title_rewrite'].get('source_sha256'):
                    raise ValueError('编辑前原文与标题核对的母片原话不一致')
            except (OSError,ValueError,KeyError,TypeError) as exc:
                return '标题/字幕编辑证明无法重放：'+str(exc)
        if holding_scope and experiment.proof_error(meta):
            return '公司持仓事例证明未通过，不能降为常规片绕过：'+experiment.proof_error(meta)
        problem=rewrite_error(meta.get('title'),meta['title_rewrite'],source_text)
        if problem:return problem
    return editorial.transcript_integrity_error(text)


def _spoken_range_audit_false_positive(reason):
    """Only a recorded numeric complaint that explicitly admits no conflict."""
    return (str(reason).startswith('原始ASR存在影响理解的疑点，禁止猜改后发布：')
            and all(token in str(reason) for token in (
                'ambiguous_number_or_negation','口语','范围','非精确数值冲突')))


def _text_only_audit_audio_claim(reason):
    from transcript_review_evidence import AUDIO_ACCESS_CLAIM
    return (str(reason).startswith('原始ASR存在影响理解的疑点，禁止猜改后发布：')
            and bool(AUDIO_ACCESS_CLAIM.search(str(reason))))


def _scene_cover_recovery_context(st,candidate,run):
    """Recover only a measured clean native scene, never a tiny-face card."""
    context=candidate.get('scene_cover_recovery_context') or {}
    if not isinstance(context,dict) or context.get('run_id')!=run['id']:
        try:
            import tempfile,zipfile
            artifacts=gh('GET',f"/actions/runs/{run['id']}/artifacts").get('artifacts',[])
            artifact=next(a for a in artifacts if a.get('name')=='editorial-'+candidate['slug']
                and not a.get('expired') and 0<a.get('size_in_bytes',0)<=2_000_000
                and (a.get('workflow_run') or {}).get('id')==run['id'])
            with tempfile.TemporaryDirectory() as folder:
                archive=Path(folder)/'source.zip'
                download_reviewed_zip(artifact['id'],archive,attempts=1,timeout_sec=30,max_bytes=2_000_000)
                with zipfile.ZipFile(archive) as z:
                    names=[i for i in z.infolist() if i.filename.endswith('/source_quality.json')]
                    if len(names)!=1 or names[0].file_size>1_000_000:return False
                    source=json.loads(z.read(names[0]))
            context=dict(run_id=run['id'],artifact_id=artifact['id'],
                source_url=candidate['source_url'],**{k:source.get(k) for k in (
                    'passed','source_sha256','duration_sec','resolution',
                    'clean_strategy','clean_filter_verified','clean_output_resolution')})
            candidate['scene_cover_recovery_context']=context
            save_state(st)  # Measured metadata only; no retry/approval is imported.
        except Exception as exc:
            log.warning('现场封面恢复上下文暂不可读：%s',type(exc).__name__)
            return False
    duration=context.get('duration_sec');size=context.get('clean_output_resolution') or {}
    if (context.get('source_url')!=candidate.get('source_url') or context.get('passed') is not True
            or type(context.get('artifact_id')) is not int or context['artifact_id']<=0
            or not re.fullmatch(r'[a-f0-9]{64}',str(context.get('source_sha256')))
            or type(duration) not in (int,float) or not math.isfinite(duration) or not 1200<=duration<=5400
            or context.get('clean_filter_verified') is not True
            or context.get('clean_strategy') not in ('crop','crop_delogo') or not isinstance(size,dict)):
        return False
    from source_profile_feasibility import native_scene_unavailable
    w,h=size.get('width'),size.get('height')
    return (type(w) is int and type(h) is int and min(w,h)>0
            and native_scene_unavailable(w,h) is None)


def _keynote_recovery_source_eligible(candidate, run, *, medium=False):
    """Bind each proposal repair to its measured source and duration band."""
    summary=candidate.get('production_failure_summary') or {}
    if (not isinstance(summary,dict) or summary.get('slug')!=candidate.get('slug') or summary.get('run_id')!=run.get('id')
            or type(summary.get('accepted')) is not int or summary['accepted']!=0
            or type(summary.get('artifact_id')) is not int or summary['artifact_id']<=0):
        return False
    source=summary.get('source_context')
    if not isinstance(source,dict):return False
    duration=source.get('duration_sec')
    if (source.get('passed') is not True
            or type(duration) not in (int,float) or not math.isfinite(duration)
            or not (60<=duration<900 if medium else 900<=duration<=5400)
            or not re.fullmatch(r'[a-f0-9]{64}',str(source.get('source_sha256')))
            or editorial.source_key(source.get('source_url'))!=editorial.source_key(candidate.get('source_url'))):
        return False
    from publishing_experiment import TREATMENT
    if candidate.get('editorial_profile')==TREATMENT:
        from source_profile_feasibility import native_scene_unavailable
        size=source.get('resolution') or {}
        if not isinstance(size,dict):return False
        w,h=size.get('width'),size.get('height')
        if (type(w) is not int or type(h) is not int or min(w,h)<=0
                or native_scene_unavailable(w,h) is not None):return False
    return True


# Reviewed blobs of keynote_proposals.py. In the old file the only eligible
# source duration is 900..5400; the new one adds 60..899 under reference_v1.
# Do not infer this delta from a failed comparison or an unrelated commit.
LONG_ONLY_PROPOSER='dc5be170edb01ca7a84d5a9ca23cd3e67f7c4f61'
PRE_WINDOW_PROPOSER='f71a8905bc6007d5b387cb507d226b1f974cdc32'
FIRST_WINDOW_PROPOSER='1e68e9efc8017b296cc433b59a3af2e147be1b83'
MEDIUM_PROPOSER='b91a32464042f9058884cc377d137878dd0eb6c7'
WINDOW_RULE='measured-window-v1'
WINDOW_REASONS=('整段取景预检：源 ','动态取景连续','动态取景剩余帧即使全部匹配也达不到80%',
                '原画无法通过真人画面清理门禁','来源角标无法避开且保留完整人脸',
                '与已发布内容文字指纹重复：转写片段重合','原始ASR存在影响理解的疑点，禁止猜改后发布：')


def _window_candidate(e,origin):
    # Historical, same-file failed zero batches only. The job must rediscover
    # the actual conflict from the current transcript, never trust old bounds.
    r=e.get('production_failure_summary')
    if not isinstance(r,dict) or type(origin) is not int or origin<=0:return False
    c=r.get('source_context')
    if (not isinstance(c,dict) or c.get('passed') is not True
            or r.get('slug')!=e.get('slug') or r.get('run_id')!=origin
            or type(r.get('accepted')) is not int or r['accepted']!=0
            or type(r.get('artifact_id')) is not int or r['artifact_id']<=0
            or not e.get('source_url') or c.get('source_url')!=e['source_url']
            or not re.fullmatch('[0-9a-f]{64}',str(c.get('source_sha256') or ''))
            or e.get('editorial_profile')!='baseline'):return False
    duration=c.get('duration_sec')
    if type(duration) not in (float,int) or not 20<=duration<=5400:return False
    reason=str(e.get('last_error') or '')
    rows=r.get('failures')
    if not isinstance(rows,list) or not rows or not all(isinstance(x,dict) for x in rows):return False
    if reason.startswith('原文中未找到满足20秒') and '起止边界明确' in reason:
        return duration<60 and len(rows)==1 and rows[0].get('stage')=='editorial-selection' and rows[0].get('reason')==reason
    if duration<60 or not any(x.get('reason')==reason for x in rows):return False
    if not all(x.get('stage')=='part-quality' and str(x.get('reason')).startswith(WINDOW_REASONS) for x in rows):return False
    # ASR isolation needs a complete, uniquely locatable quoted sentence.
    audit=[str(x['reason']).startswith(WINDOW_REASONS[-1]) for x in rows]
    return not any(audit) or all(audit)



def _historical_medium_runs(st,eligible):
    """Look beyond the last 1000 failures only for retained, exact zero batches."""
    if editorial.CONTENT_POLICY!='reference_v1':return []
    def digest(e):
        summary=e.get('production_failure_summary')
        source=summary.get('source_context') if isinstance(summary,dict) else None
        return source.get('source_sha256') if isinstance(source,dict) else None
    entries=list(_latest_dispatches(st))
    # Match the actual idle-worker admission rule. Older recovery marks may
    # be deferred for normal supply (e.g. 480p) or point to identical media.
    # Neither represents an additional dispatchable recovery slot.
    pending=len({digest(e) for e in entries if e.get('slug') not in st.get('published',{})
                 and e.get('source_check_retry_after')
                 and any(k in (e.get('automatic_rule_recoveries') or {}) for k in ('medium-keynote-v1',WINDOW_RULE))
                 and pending_rule_recovery(e) and isinstance(digest(e),str)})
    if pending>=MAX_ACTIVE_SOURCES:return []
    occupied={digest(e) for e in entries if isinstance(digest(e),str) and (
        not e.get('failed') or any(k in (e.get('automatic_rule_recoveries') or {}) for k in ('medium-keynote-v1',WINDOW_RULE)))}
    for published in st.get('published',{}).values():
        if not isinstance(published,dict):continue
        for part in published.get('parts') or []:
            if isinstance(part,dict) and isinstance(part.get('source_sha256'),str):
                occupied.add(part['source_sha256'])
    candidates=[]
    for slug,e in eligible.items():
        if (not e.get('failed') or e.get('slug')!=slug or slug in st.get('published',{})
                or slug in REVIEW_PAUSED_SLUGS or e.get('repair_bvid') or e.get('experiment_parent_slug')
                or e.get('production_rules_version')!=PRODUCTION_RULES_VERSION
                or e.get('asset_url') not in (None,'',e.get('source_url'))
                or not e.get('source_url') or processed_part_indices(e)):continue
        proof=e.get('failure_evidence')
        if not isinstance(proof,dict) or proof.get('retained') is not True:continue
        origin=proof.get('run_id')
        if (type(origin) is not int or origin<=0 or proof.get('name')!='production-reject-'+slug
                or proof.get('artifact_id') is None):continue
        reason=str(e.get('last_error') or '')
        if not (_window_candidate(e,origin) or (reason.startswith('原文中未找到满足20秒')
                and '起止边界明确' in reason and _keynote_recovery_source_eligible(e,{'id':origin},medium=True))):continue
        report=e['production_failure_summary'];source=report['source_context']
        size=source.get('resolution')
        if (report['artifact_id']!=proof.get('artifact_id') or source['source_url']!=e['source_url']
                or not isinstance(size,dict) or type(size.get('short_edge')) is not int
                or size['short_edge']<720 or digest(e) in occupied):continue
        candidates.append((origin,slug,digest(e)))
    if not candidates:return []
    # Page through stored failed run IDs, never select a merely similar URL.
    candidates.sort(reverse=True)
    cursor=int(st.get('medium_history_cursor') or 0)%len(candidates)
    batch=(candidates[cursor:]+candidates[:cursor])[:min(3,MAX_ACTIVE_SOURCES-pending)]
    result=[]
    for origin,slug,media in batch:
        if media in occupied:continue
        try:
            run=gh('GET',f'/actions/runs/{origin}')
            if (run.get('id')!=origin or run.get('conclusion')!='failure'
                    or run.get('status')!='completed' or not run.get('updated_at')
                    or run.get('path')!='.github/workflows/'+WF_PRODUCE
                    or run.get('head_branch')!='main' or run.get('display_title')!='中文源出片 · '+slug
                    or not re.fullmatch('[0-9a-f]{40}',str(run.get('head_sha') or ''))):continue
            if _window_candidate(eligible[slug],origin):
                run=dict(run,checked_window_candidate=True)
            result.append(run);occupied.add(media)
        except (OSError,ValueError,TypeError,AttributeError):
            continue
    st['medium_history_cursor']=(cursor+len(batch))%len(candidates)
    return result


def _medium_file_change(run,window=False):
    ref=run.get('head_sha')
    if not isinstance(ref,str) or not re.fullmatch('[0-9a-f]{40}',ref):return False
    try:
        for rev,expected in ((ref,LONG_ONLY_PROPOSER),('main',MEDIUM_PROPOSER)):
            doc=gh('GET','/contents/linyuan/keynote_proposals.py?ref='+rev)
            if (doc.get('path')!='linyuan/keynote_proposals.py' or doc.get('type')!='file'
                    or doc.get('sha') not in ((LONG_ONLY_PROPOSER,PRE_WINDOW_PROPOSER)
                        if window and rev==ref else (expected,))):return False
            if rev==ref:original=doc['sha']
    except (OSError,ValueError,TypeError,AttributeError):
        return False
    return original if window else True


def _recover_changed_production_rule(st, candidate, run):
    """Reopen affected old failures once per repair, never quality in general.

    The failure history and lifetime counters remain. Admission uses the normal
    active-source ceiling, and publication still requires accepted artifacts.
    """
    if (not candidate or not candidate.get('failed') or run.get('conclusion')!='failure'
            or candidate['slug'] in REVIEW_PAUSED_SLUGS
            or candidate['slug'] in st.get('published',{})
            or candidate.get('repair_bvid') or not candidate.get('source_url')):
        return False
    # A finished report must not supersede a more recent dispatch intent.
    finished=str(run.get('updated_at') or '')
    since=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(candidate.get('ts',0)))
    if finished and finished<=since:return False
    reason=str(candidate.get('last_error') or '')
    summary=candidate.get('production_failure_summary') or {}
    secondary=[]
    if (isinstance(summary,dict) and summary.get('run_id')==run.get('id')
            and summary.get('slug')==candidate['slug']
            and type(summary.get('accepted')) is int and summary['accepted']==0
            and type(summary.get('artifact_id')) is int and summary['artifact_id']>0):
        secondary=[row['reason'] for row in summary.get('failures') or []
                   if isinstance(row,dict) and row.get('stage')=='part-quality'
                   and isinstance(row.get('reason'),str)]
    cases=[('scene-aware-selection-v1',('来源角标无法避开','原画无法通过真人画面清理门禁',
                                      '真人动态区仍有原素材字幕','整段取景预检'),
            ('linyuan/scene_text.py','linyuan/visual_selection.py')),
           ('scene-cover-frame-text-v1',('封面生成/人物/角标复检失败：现场封面原像素取景未通过',),
            ('linyuan/produce_cn.py',)),
           ('native-cover-borders-v1',('封面生成/人物/角标复检失败：现场原画封面存在黑色填充边',),
            ('linyuan/cover_scene_geometry.py',)),
           ('live-geometry-v1',('来源角标无法避开','原画无法通过真人画面清理门禁'),
            ('linyuan/live_tracking.py',)),
           ('download-prefix-v2',('CDN内容版本改变','取源达到总时间预算',
                                '取源未完成：RuntimeError: embed 页没有 __playinfo__'),
            ('linyuan/ci_fetch_bilibili.py',)),
           ('download-prefix-progress-v3',('CDN前缀核对响应截断','CDN前缀核对连续无进度',
                                         'CDN前缀核对尚无进度'),
            ('linyuan/ci_fetch_bilibili.py',)),
           ('source-boundaries-v19',('原文中未找到满足120秒','NoStructuralCandidate'),
            ('linyuan/source_selection.py',)),
           ('automatic-source-context-v10',('原文中未找到满足20秒',
                    '本轮选段没有返回通过', '标题文案待重试'),
            ('linyuan/source_selection.py','linyuan/produce_cn.py','linyuan/title_rewrite.py')),
           ('medium-source-opening-v41',('原文中未找到满足20秒',),
            ('linyuan/source_selection.py',)),
           ('concessive-guest-answer-v1',('标题文案待重试：未确认嘉宾原话归属',),
            ('linyuan/title_rewrite.py',)),
           ('transcript-spoken-ranges-v1',('原始ASR存在影响理解的疑点，禁止猜改后发布',),
            ('linyuan/transcript_audit.py',)),
           ('transcript-text-only-evidence-v1',('原始ASR存在影响理解的疑点，禁止猜改后发布',),
            ('linyuan/transcript_audit.py',)),
           ('transcript-valid-negatives-v4',('独立文字识别疑点审核不可用',),
            ('linyuan/transcript_audit.py',)),
           ('transcript-review-model-v3',('独立文字识别疑点审核不可用',
                    '原始ASR存在影响理解的疑点，禁止猜改后发布'),
            ('linyuan/transcript_audit.py','.github/workflows/linyuan-produce-cn.yml')),
           ('editorial-claim-range-v10',('观点审核服务未提供可对照的实际原文证据：观点证据包含采访者提问',),
            ('linyuan/editorial_evidence.py',)),
           ('feed-cover-three-lines-v1',('封面生成/人物/角标复检失败：完整词句无法放入两行',),
            ('linyuan/presentation.py',)),
           ('caption-source-clock-v5',('完整词句无法放入两行','意群分组',
                    '单屏跨越超过8秒','字幕时间重叠到零长度'),
            ('linyuan/caption_lines.py','linyuan/presentation.py','linyuan/produce_cn.py')),
           ('caption-shared-end-clock-v1',('字幕逐字时间倒退或重叠',),
            ('linyuan/caption_lines.py','linyuan/caption_readability.py')),
           ('caption-standalone-reply-v1',('超长意群局部复分失败',),
            ('linyuan/produce_cn.py',)),
           ('visual-preflight-v2',('持续黑色填充边','来源角标无法避开','真人动态区仍有原素材字幕',
                                  '原画无法通过真人画面清理门禁'),
            ('linyuan/produce_cn.py','linyuan/source_geometry.py'))]
    cases.append(('tracked-source-strips-v1',('持续黑色填充边',),('linyuan/live_tracking.py',)))
    # The new public-player adapter repairs an extractor failure, not a media
    # verdict. Reopen only its exact supported page shape, once, after proving
    # this adapter changed since that failed run. Never retry other unsupported
    # platforms, signed URLs, protected pages or present source-quality rejects.
    if (reason=='下载器不支持此素材地址，需更换来源或接通专用下载器'
            and re.fullmatch(r'https://(?:www|m)\.163\.com/v/video/V[A-Z0-9]+\.html',
                             candidate.get('source_url',''))):
        from source_admission_guard import restriction
        if not restriction(candidate['source_url'],[]):
            cases.append(('download-netease-player-v1',(reason,),
                          ('linyuan/ci_fetch_netease.py',)))
    # The adapter now resolves the real player, but its first production
    # request exhausted legacy attempts on a connect timeout. The separately
    # tested bounded network-read repair may reopen THIS failure once. It
    # never reuses old MP4/ASR identity or treats a timeout as media approval.
    if (candidate.get('failure_stage')=='source-fetch'
            and candidate.get('source_quality_rejected') is not True
            and candidate.get('source_check_run_id')==run.get('id')
            and reason in ('取源未完成：URLError: <urlopen error timed out>',
                           '取源未完成：TimeoutError: timed out')
            and re.fullmatch(r'https://(?:www|m)\.163\.com/v/video/V[A-Z0-9]+\.html',
                             candidate.get('source_url',''))):
        from source_admission_guard import restriction
        if not restriction(candidate['source_url'],[]):
            cases.append(('download-netease-network-v2',(reason,),
                          ('linyuan/ci_fetch_netease.py',)))
    if (reason=='字幕逐字时间倒退或重叠' and isinstance(summary,dict)
            and summary.get('slug')==candidate['slug'] and summary.get('run_id')==run.get('id')
            and type(summary.get('accepted')) is int and summary['accepted']==0
            and type(summary.get('artifact_id')) is int and summary['artifact_id']>0):
        source=summary.get('source_context')
        if (isinstance(source,dict) and source.get('passed') is True
                and re.fullmatch('[a-f0-9]{64}',str(source.get('source_sha256') or ''))
                and editorial.source_key(source.get('source_url'))==editorial.source_key(candidate['source_url'])
                and type(source.get('duration_sec')) in (int,float)
                and 30<source['duration_sec']<=7200):
            cases.insert(0,('caption-overlap-ownership-v1',(reason,),('linyuan/qwen_asr_evidence.py',)))
    if (editorial.CONTENT_POLICY=='reference_v1' and '起止边界明确' in reason
            and _keynote_recovery_source_eligible(candidate,run,medium=True)):
        cases.insert(0,('medium-keynote-v1',('原文中未找到满足20秒',),
                        ('linyuan/keynote_proposals.py',)))
    window_blob=None
    if run.get('checked_window_candidate') is True:
        if (not _window_candidate(candidate,run['id']) or editorial.CONTENT_POLICY!='reference_v1'
                or WINDOW_RULE in (candidate.get('automatic_rule_recoveries') or {})):return False
        window_blob=_medium_file_change(run,window=True)
        if not window_blob:return False
        cases=[(WINDOW_RULE,(reason,),('linyuan/keynote_proposals.py',))]
    history=candidate.setdefault('automatic_rule_recoveries',{})
    matches=[x for x in cases if x[0] not in history and any(
             s in value for s in x[1] for value in ([reason]+secondary
             if x[0] in ('tracked-source-strips-v1','transcript-spoken-ranges-v1',
                         'transcript-text-only-evidence-v1') else [reason]))
             and not (x[0]=='caption-source-clock-v5' and reason.startswith('封面生成/'))]
    if not matches:return False
    file_change=window_blob or (matches[0][0]=='medium-keynote-v1' and _medium_file_change(run))
    if file_change:
        changed=[]
    else:
        try:
            changed=gh('GET',f"/compare/{run['head_sha']}...main").get('files',[])
        except urllib.error.HTTPError as exc:
            if exc.code!=422:raise
            # Old/oversized comparisons are unavailable evidence, not proof that
            # a rejected source is repaired. Keep it rejected and admit other stock.
            log_event('rule_recovery_deferred','历史版本差异暂不可读取，保留原质检结论',
                      str(candidate.get('slug') or ''))
            return False
    def affected(case,file):
        if file.get('filename') not in case[2]:return False
        if case[0]=='caption-overlap-ownership-v1':
            added={line[1:].strip() for line in str(file.get('patch') or '').splitlines()
                   if line.startswith('+')}
            return ('WORD_OWNERSHIP_VERSION = 2026121201' in added and
                    'elif match := matching_word_seam(left, right, seam):' in added)
        if case[0]=='medium-keynote-v1':
            return any(line.startswith('+') and line[1:].strip()==
                       "MEDIUM_SOURCE_MIN_SECONDS = 60"
                       for line in str(file.get('patch') or '').splitlines())
        if case[0]=='caption-standalone-reply-v1':
            patch=str(file.get('patch') or '')
            return ('def caption_affirmation_ends(' in patch
                and any(line.startswith('+') and '也是(?=' in line
                        for line in patch.splitlines()))
        if case[0]=='scene-cover-frame-text-v1':
            from publishing_experiment import TREATMENT
            summary_bound=(isinstance(summary,dict) and summary.get('slug')==candidate['slug']
                and summary.get('run_id')==run['id'] and type(summary.get('accepted')) is int
                and summary['accepted']==0 and type(summary.get('artifact_id')) is int
                and summary['artifact_id']>0)
            return bool(candidate.get('editorial_profile')==TREATMENT and summary_bound
                and '原始像素中没有避开来源文字且保留完整人物的清晰现场封面' in reason
                and re.search(r'^\+def source_frame_edge_text_exclusions\(',str(file.get('patch') or ''),re.M)
                and _scene_cover_recovery_context(st,candidate,run))
        range_policy_patch=(file.get('filename')=='linyuan/transcript_audit.py'
            and re.search(r'^\+SPOKEN_RANGE_POLICY_VERSION\s*=\s*20261023(?:0[5-9]|1[0-2])\s*$',
                          str(file.get('patch') or ''),re.M))
        text_only_patch=(file.get('filename')=='linyuan/transcript_audit.py'
            and re.search(r'^\+SPOKEN_RANGE_POLICY_VERSION\s*=\s*20261023(?:0[6-9]|1[0-2])\s*$',
                          str(file.get('patch') or ''),re.M))
        if case[0]=='transcript-text-only-evidence-v1':
            return bool(text_only_patch and any(_text_only_audit_audio_claim(r)
                                               for r in [reason]+secondary))
        review_cache_patch=(file.get('filename')=='linyuan/transcript_audit.py'
            and re.search(r'^\+SPOKEN_RANGE_POLICY_VERSION\s*=\s*\d+\s*$',
                          str(file.get('patch') or ''),re.M))
        if review_cache_patch and case[0] in ('transcript-valid-negatives-v4','transcript-review-model-v3'):
            # Do not use an unchanged legacy catch-all to replay real corrupt
            # words/numbers merely because the review protocol changed. An
            # unknown future cache version must fail closed too.
            return False
        if case[0]=='transcript-spoken-ranges-v1' or (range_policy_patch and case[0] in (
                'transcript-valid-negatives-v4','transcript-review-model-v3')):
            # This prompt-only repair cannot fix corrupt names/numbers, ASR
            # coverage or unavailable services. Preserve true blockers and the
            # lifetime counters; a secondary eligible part is enough to retry.
            return bool(range_policy_patch and any(_spoken_range_audit_false_positive(r)
                                                    for r in [reason]+secondary))
        structural_failure=(case[0]=='automatic-source-context-v10'
                            and reason.startswith(('原文中未找到满足20秒','本轮选段没有返回通过')))
        # A title/qualifier repair cannot create a missing continuous source
        # candidate. Actual e3b8e2 was restarted after the title-only PR168,
        # although its structural selector and original transcript were unchanged.
        if structural_failure and file.get('filename')=='linyuan/title_rewrite.py':
            return False
        if file.get('filename')=='linyuan/produce_cn.py':
            # Moving the unchanged transcript audit after picture preflight
            # repairs CPU ordering, NOT old geometry/caption/title verdicts.
            # Require an observed operation delta for these producer-wide
            # cases; file-touch alone must not occupy production workers.
            operations={
                'visual-preflight-v2':r'\b(?:reviewed_native_cleanup|selected_native_clean_plan|'
                    r'refine_native_crop|landscape_crop_plan|verify_live_region_after_render|'
                    r'render_tracked|source_exclusions|audio_card_live_crop|candidate_crop|'
                    r'live_crop|prepared_live|clean_vf|crop_w|crop_h|native_plan)\b',
                'caption-source-clock-v5':r'\b(?:caption_[A-Za-z_]+|subtitle_[A-Za-z_]+|'
                    r'make_ass|semantic_paragraphs|semantic_groups)\b',
                # A source-only proposal repair runs only when there were no
                # candidates. It cannot repair a title that already failed.
                'automatic-source-context-v10':r'\b(?:copywrite|title_[A-Za-z_]+|story_[A-Za-z_]+)\b',
            }
            pattern=(r'\b(?:pick_highlights|source_picks|source_selection|chunks|work_items|editorial_rank)\b'
                     if structural_failure else operations.get(case[0]))
            if pattern:
                code=[line[1:].strip() for line in str(file.get('patch') or '').splitlines()
                      if line[:1] in ('+','-') and not line.startswith(('+++','---'))]
                hits=[line for line in code if line and not line.startswith('#') and re.search(pattern,line)]
                keynote_only=(structural_failure and any('keynote_review' in line for line in hits)
                    and all('keynote_' in line or line.startswith(
                        'if (not source_picks and automatic_only()') for line in hits))
                if keynote_only:
                    return _keynote_recovery_source_eligible(candidate,run)
                portrait_only=(case[0]=='visual-preflight-v2' and hits
                    and any(line.startswith('def _produce_with_layout_preference(') for line in code)
                    and 'if portrait_story:' in code
                    and all(line=='crop_w,crop_h=AUDIO_CARD_WIDTH,AUDIO_CARD_HEIGHT' for line in hits))
                if portrait_only:
                    # This branch changes only explicitly requested portrait T
                    # pictures. It cannot repair an ordinary/native crop reject.
                    from publishing_experiment import TREATMENT
                    return (candidate.get('editorial_profile')==TREATMENT
                            and candidate.get('output_layout')=='portrait')
                return bool(hits)
        if (case[0]=='transcript-review-model-v3'
                and file.get('filename')=='.github/workflows/linyuan-produce-cn.yml'):
            # Actual Oct22: adding asr_prepare's step ID / failure reporting
            # reopened unchanged ASR rejects and occupied production slots.
            # A workflow edit must actually change the text-review runtime.
            return any(re.match(r'^[+-]\s*(?:RUN_TEXT_MODEL|LOCAL_LLM_MODEL|'
                r'LOCAL_LLM_TIMEOUT_SEC|TEXT_BACKEND)\s*:',line)
                for line in str(file.get('patch') or '').splitlines())
        return True
    case=matches[0] if file_change else next((x for x in matches if any(affected(x,f) for f in changed)),None)
    if not case:return False
    version,_,paths=case
    history[version]=dict(run_id=run['id'],reason=reason,ts=int(time.time()))
    if file_change:
        history[version].update(previous_blob=window_blob or LONG_ONLY_PROPOSER,current_blob=MEDIUM_PROPOSER)
    if version=='scene-cover-frame-text-v1':
        history[version]['source_context_artifact_id']=candidate['scene_cover_recovery_context']['artifact_id']
    if version=='tracked-source-strips-v1':
        history[version]['failure_artifact_id']=summary.get('artifact_id')
        history[version]['matched_failure']='持续黑色填充边'
    if version=='transcript-valid-negatives-v4':
        # This current-code replay also includes the older model repair. Do not
        # queue another replay of the same failure through the legacy case.
        history.setdefault('transcript-review-model-v3',dict(history[version]))
    if version=='transcript-spoken-ranges-v1':
        history.setdefault('transcript-review-model-v3',dict(history[version]))
        history.setdefault('transcript-valid-negatives-v4',dict(history[version]))
    if version=='transcript-text-only-evidence-v1':
        history.setdefault('transcript-review-model-v3',dict(history[version]))
        history.setdefault('transcript-valid-negatives-v4',dict(history[version]))
    candidate.update(failed=False,source_quality_rejected=False,source_check_exhausted=False,
        source_check_retry_after=int(time.time())-1,recovery_origin_run_id=run['id'],ts=int(time.time()))
    if version=='caption-standalone-reply-v1':
        candidate['rule_recovery_pending']=dict(rule=version,run_id=run['id'],
            queued_at=history[version]['ts'])
    # Download-only failures have no ASR. Other recoveries restore the original
    # evidence; the restore helper validates source identity before reuse.
    if version.startswith('download-'):candidate.pop('source_check_run_id',None)
    else:candidate['source_check_run_id']=run['id']
    save_state(st)
    log_event('quality',f"{candidate['slug']} 已检测到对应代码修复，自动恢复一次",version)
    return True


def _observe_zero_batch_failures(candidate,run):
    """Read only a same-slug terminal zero-output report, never approvals."""
    import io
    import tempfile
    from pathlib import Path
    import zipfile
    if run.get('conclusion')!='failure':return False
    observed=candidate.get('production_failure_summary') or {}
    if isinstance(observed,dict) and observed.get('run_id')==run.get('id'):return False
    if (candidate.get('batch_failure_lookup') or {}).get('run_id')==run.get('id'):return False
    slug=candidate['slug']
    try:
        artifacts=gh('GET',f"/actions/runs/{run['id']}/artifacts").get('artifacts',[])
    except Exception as exc:
        log.warning('零合格批次工件列表暂不可用 %s: %s',slug,type(exc).__name__)
        return False
    for artifact in artifacts:
        if (artifact.get('name') not in ('editorial-'+slug,'production-reject-'+slug)
                or artifact.get('expired') or not 0<artifact.get('size_in_bytes',0)<=2_000_000):continue
        try:
            with tempfile.TemporaryDirectory() as directory:
                target=Path(directory)/'batch.zip'
                download_reviewed_zip(artifact['id'],target,attempts=1,timeout_sec=20,max_bytes=2_000_000)
                payload=target.read_bytes()
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                names=[n for n in archive.namelist() if n=='batch_report.json' or n.endswith('/batch_report.json')]
                if len(names)!=1 or archive.getinfo(names[0]).file_size>1_000_000:continue
                report=json.loads(archive.read(names[0]))
            if (report.get('slug')!=slug or type(report.get('accepted')) is not int
                    or report['accepted']!=0):continue
            rows=report.get('rejected')
            if not isinstance(rows,list):continue
            candidate['production_failure_summary']=dict(slug=slug,run_id=run['id'],
                artifact_id=artifact['id'],accepted=0,
                failures=[dict(stage=f.get('stage'),reason=f['reason'][:320]) for f in rows[:40]
                    if isinstance(f,dict) and isinstance(f.get('reason'),str)])
            return True
        except Exception as exc:
            # A transient download is not an immutable missing-evidence result.
            log.warning('零合格批次证据暂不可用 %s: %s',slug,type(exc).__name__)
            return False
    candidate['batch_failure_lookup']=dict(run_id=run['id'],result='no_matching_zero_batch')
    return True


def _verified_recovery_runs(st,eligible):
    """Prioritize bounded actual-output pilots, not source IDs or title answers."""
    if not eligible:return []
    import base64
    try:
        response=gh('GET','/contents/linyuan/asr_production_config.json?ref=main')
        raw=response.get('content')
        if (response.get('encoding')!='base64' or not isinstance(raw,str)
                or len(raw)>90_000):return []
        config=json.loads(base64.b64decode(raw))
        pilots=[];lookups=0
        for source_sha,choice in (config.get('source_overrides') or {}).items():
            if (not re.fullmatch('[a-f0-9]{64}',source_sha)
                    or choice.get('recognition_context_profile')!='finance-v1'
                    or type(choice.get('recognition_validation_run_id')) is not int
                    or choice['recognition_validation_run_id']<=0
                    or not re.fullmatch('[a-f0-9]{64}',str(choice.get('recognition_validated_mp4_sha256') or ''))
                    or type(choice.get('production_recovery_run_id')) is not int
                    or choice['production_recovery_run_id']<=0):continue
            key=editorial.source_key(choice.get('source_origin_url') or '')
            if not key.startswith('BV'):continue
            matches=[e for e in eligible.values() if editorial.source_key(e['source_url'])==key
                     and e['slug'] not in st.get('published',{})
                     and 'tracked-source-strips-v1' not in (e.get('automatic_rule_recoveries') or {})]
            if not matches:continue
            if lookups>=2:break
            lookups+=1
            run=gh('GET',f"/actions/runs/{choice['production_recovery_run_id']}")
            slug=str(run.get('display_title') or '').partition(' · ')[2].strip()
            if (run.get('id')==choice['production_recovery_run_id']
                    and run.get('status')=='completed' and run.get('conclusion')=='failure'
                    and run.get('path')=='.github/workflows/'+WF_PRODUCE
                    and run.get('head_sha') and any(e['slug']==slug for e in matches)):
                pilots.append(run)
            if len(pilots)>=2:break
        return pilots
    except Exception as exc:
        log.warning('已验证母片恢复优先级暂不可用: %s',type(exc).__name__)
        return []


def _recover_rule_backlog(st, by_slug):
    """Inspect one bounded historical page; old failures must not fall off 30 runs.

    This only queues code-specific repairs. Normal concurrency, source identity,
    deduplication and artifact acceptance still govern production/publication.
    """
    eligible={s:e for s,e in by_slug.items() if e.get('failed') and e.get('source_url')
              and s not in st.get('published',{}) and s not in REVIEW_PAUSED_SLUGS
              and any(t in str(e.get('last_error') or '') for t in (
                  '原文中未找到满足20秒','本轮选段没有返回通过','标题文案待重试',
                  '完整词句无法放入两行','意群分组','单屏跨越超过8秒',
                  '超长意群局部复分失败','字幕逐字时间倒退或重叠',
                  '独立文字识别疑点审核不可用',
                  '原始ASR存在影响理解的疑点','持续黑色填充边',
                  '封面生成/人物/角标复检失败：现场原画封面存在黑色填充边',
                  'CDN前缀核对响应截断','CDN前缀核对连续无进度','CDN前缀核对尚无进度',
                  '观点审核服务未提供可对照的实际原文证据：观点证据包含采访者提问'))}
    window_entries={s:e for s,e in by_slug.items() if e.get('failed')
                    and str(e.get('last_error') or '').startswith(WINDOW_REASONS)}
    if not eligible and not window_entries:return 0
    page=int(st.get('rule_recovery_page') or 1)
    runs=gh('GET',f'/actions/workflows/{WF_PRODUCE}/runs?status=failure&per_page=100&page={page}').get('workflow_runs',[])
    page_size=len(runs)
    prioritized=_verified_recovery_runs(st,eligible)+_historical_medium_runs(st,by_slug)
    runs=prioritized+[r for r in runs if r.get('id') not in {p['id'] for p in prioritized}]
    restored=0;seen=set();batch_lookups=0
    for run in runs:
        slug=str(run.get('display_title') or '').partition(' · ')[2].strip()
        if slug in seen:continue
        seen.add(slug)
        if run.get('checked_window_candidate') is True and slug in window_entries:
            entry=window_entries[slug]
        elif slug in eligible:entry=eligible[slug]
        else:continue
        if _recover_changed_production_rule(st,entry,run):
            restored+=1
            if restored>=MAX_ACTIVE_SOURCES:break
            continue
        if batch_lookups<3 and any(t in str(entry.get('last_error') or '')
                for t in ('原始ASR存在影响理解的疑点','持续黑色填充边')):
            # Existing workflows may retain batch_report only in editorial
            # evidence, not production-reject. Inspect at most three archived
            # failed sources per invocation; never scan the entire library.
            summary=entry.get('production_failure_summary') or {}
            missing=(not isinstance(summary,dict) or summary.get('run_id')!=run.get('id'))
            if missing and (entry.get('batch_failure_lookup') or {}).get('run_id')!=run.get('id'):
                batch_lookups+=1
                _observe_zero_batch_failures(entry,run)
        if slug in eligible and _recover_changed_production_rule(st,eligible[slug],run):
            restored+=1
            if restored>=MAX_ACTIVE_SOURCES:break
    # Revisit the same page if its repair budget was used, otherwise advance.
    # Ten bounded pages cover 1,000 real jobs without scanning each artifact ZIP.
    st['rule_recovery_page']=page if restored>=MAX_ACTIVE_SOURCES else (page+1 if page_size==100 and page<10 else 1)
    save_state(st)
    return restored



def _superseded_render_rejection(run, report, completed):
    """A later completed producer can retire only an earlier render verdict.

    This never approves an artifact. The inventory reader still downloads and
    verifies the exact MP4 before admission. Source and rights holds stand.
    """
    slug = str(run.get('display_title') or '').partition(' · ')[2].strip()
    if (not slug or report.get('name') != 'production-reject-'+slug
            or run.get('conclusion') != 'failure' or not run.get('id')):
        return False
    import datetime as dt
    def stamp(raw):
        try:
            value=dt.datetime.fromisoformat(str(raw).replace('Z','+00:00'))
            return value.timestamp() if value.tzinfo else 0
        except (ValueError,OverflowError,OSError):
            return 0
    rejected=stamp(report.get('created_at'))
    if not rejected:return False
    for fresh, files in completed:
        if (fresh.get('id')==run['id'] or not fresh.get('id')
                or fresh.get('display_title')!=run['display_title']
                or fresh.get('conclusion')!='success' or fresh.get('head_branch')!='main'
                or fresh.get('event')!='workflow_dispatch'
                or fresh.get('workflow_id')!=run.get('workflow_id') or not fresh.get('workflow_id')):
            continue
        started=stamp(fresh.get('created_at'))
        if started<=rejected:continue
        for artifact in files:
            if (artifact.get('name')=='deliver-'+slug and artifact.get('id')
                    and (artifact.get('workflow_run') or {}).get('id',fresh['id'])==fresh['id']
                    and artifact.get('expired') is False and inventory_record_current(artifact)
                    and (artifact.get('size_in_bytes') or 0)>0
                    and stamp(artifact.get('created_at'))>=started):
                return True
    return False


def _collect_source_rejections(st):
    """读取失败工作流的素材质检报告，立即淘汰，避免无成片干等 6 小时。"""
    prefixes = ("source-reject-", "production-reject-")
    rejected = 0
    runs = gh("GET", f"/actions/workflows/{WF_PRODUCE}/runs"
                     "?status=completed&per_page=30").get("workflow_runs", [])
    by_slug = {}
    for entry in st.get("dispatched", []):
        slug = entry.get("slug")
        if not slug:
            continue
        current = by_slug.get(slug)
        if current is None or float(entry.get("ts") or 0) >= float(current.get("ts") or 0):
            by_slug[slug] = entry
    _recover_rule_backlog(st,by_slug)
    # Inspect the same bounded page once. API order is not an outcome order.
    completed = [(r, gh("GET", f"/actions/runs/{r['id']}/artifacts").get(
        "artifacts", [])) for r in runs]
    seen_preflight_slugs = set()
    for run, artifacts in completed:
        run_slug = str(run.get('display_title') or '').partition(' · ')[2].strip()
        if run_slug and run_slug not in seen_preflight_slugs:
            seen_preflight_slugs.add(run_slug)
            _recover_preflight_failure(st, by_slug.get(run_slug), run, artifacts)
            _recover_changed_production_rule(st, by_slug.get(run_slug), run)
        for artifact in artifacts:
            name = artifact.get("name", "")
            prefix = next((p for p in prefixes if name.startswith(p)), None)
            if not prefix or artifact.get("expired"):
                continue
            slug = name[len(prefix):]
            candidate = by_slug.get(slug)
            if not candidate or candidate.get("failed"):
                continue
            if candidate.get('source_check_report_id')==artifact['id']:
                continue
            # 同一 slug 可能曾有失败重跑。只处理候选创建之后产生的拒绝报告；
            # 更早的 source-reject artifact 属于历史运行，不能污染新成片批次。
            artifact_created = str(artifact.get("created_at") or "")
            candidate_created = time.strftime(
                "%Y-%m-%dT%H:%M:%SZ",
                time.gmtime(int(candidate.get("ts") or 0)))
            if artifact_created and artifact_created <= candidate_created:
                continue
            reason = "素材质量门禁未通过"
            try:
                # Obtain the signed URL separately. The GitHub credential must
                # not follow the redirect to the blob host (which rejects it).
                with tempfile.TemporaryDirectory() as report_dir:
                    report_zip=Path(report_dir)/'report.zip'
                    download_reviewed_zip(artifact['id'],report_zip,attempts=1,
                                          timeout_sec=30,max_bytes=2_000_000)
                    payload=report_zip.read_bytes()
                with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                    report_name = next(
                        n for n in archive.namelist()
                        if n.endswith(("source_quality.json", "batch_report.json")))
                    report = json.loads(archive.read(report_name).decode("utf-8"))
                if prefix == "production-reject-" and report.get("accepted", 0):
                    continue  # 有合格片的严格批次交给其显式验收流程，不淘汰全源
                failures = report.get("rejected") or []
                if (prefix == 'production-reject-' and not report.get('accepted')
                        and not failures and not report.get('reason')
                        and report.get('selection_completed') is not True):
                    # Old selectors swallowed inference timeouts and wrote an
                    # empty report. That report is not a quality verdict.
                    report['retryable'] = True
                    report['reason'] = '旧版空选段报告没有完成审核的证据，保留CPU转写后有界重试'
                # Selection may legitimately skip an unrelated block before a
                # selected part fails. Report the actual recoverable failure,
                # or the final render failure, instead of that first skip.
                from production_diagnostics import ordered_failures,version_conflict
                failures=ordered_failures(failures)
                reason = report.get("reason") or (failures[0].get("reason") if failures else None) or reason
                if failures and version_conflict(failures[0].get('reason')):
                    reason=failures[0]['reason'];report['retryable']=False
                    report['failure_stage']='source-version'
                if (prefix=='production-reject-' and report.get('slug')==slug
                        and report.get('failure_stage') not in ('source-quality','source-version')
                        and _superseded_render_rejection(run,artifact,completed)):
                    continue
                if (prefix=='production-reject-' and report.get('slug')==slug
                        and type(report.get('accepted')) is int and report['accepted']==0):
                    # A mother can fail ASR in part1 but only a repairable bar
                    # in part8. Keep exact report provenance for bounded,
                    # code-specific recovery rather than discard all parts
                    # after the first error. Never import an approval here.
                    candidate['production_failure_summary']=dict(
                        slug=slug,run_id=run['id'],artifact_id=artifact['id'],accepted=0,
                        source_context=report.get('source_context'),
                        failures=[dict(stage=f.get('stage'),reason=f['reason'][:320])
                            for f in failures[:40] if isinstance(f,dict)
                            and isinstance(f.get('reason'),str)])
                    if _recover_changed_production_rule(st,candidate,run):
                        continue
            except Exception as exc:
                log.warning(f"{slug} 素材拒绝报告读取失败: {exc}")
                # Do not fabricate a source verdict from an unavailable ZIP.
                continue
            if report.get('retryable') is True or reason.startswith(('人物 VLM 校验不可用','素材质检不可用')):
                candidate['source_check_report_id']=artifact['id']
                if report.get('failure_stage')=='media-tools-runtime' and report.get('source_downloaded') is False:
                    # A preparation-only report has no raw mother or ASR.
                    # Never ask the next job to restore its empty evidence.
                    if candidate.get('source_check_run_id')==run['id']:candidate.pop('source_check_run_id',None)
                    if candidate.get('recovery_origin_run_id')==run['id']:candidate.pop('recovery_origin_run_id',None)
                else:
                    candidate['source_check_run_id']=run['id']
                candidate['last_error']=reason
                candidate['failure_stage']=report.get('failure_stage') or 'quality-service'
                attempts=int(candidate.get('source_check_attempts') or 0)
                # 402 means the configured visual service cannot accept more
                # work. Retrying other mothers only burns Actions minutes and
                # produces the same non-verdict, so open one shared circuit.
                if '402' in reason or 'Payment Required' in reason:
                    candidate['source_check_exhausted']=True
                    candidate.pop('source_check_retry_after',None)
                    st['quality_service_blocked_until']=int(time.time())+6*3600
                    st['quality_service_block_reason']=reason
                elif attempts<2:
                    candidate['source_check_retry_after']=int(time.time())+900*(attempts+1)
                else:
                    candidate['failed']=True
                    candidate['source_check_exhausted']=True
                save_state(st)
                log_event('quality',f'{slug} 质检服务未完成，保留原素材',reason[:150])
                continue
            candidate["failed"] = True
            candidate['failure_evidence']=dict(run_id=run['id'],artifact_id=artifact['id'],
                name=artifact['name'],retained=True)
            candidate["last_error"] = reason
            version_block=report.get('failure_stage')=='source-version'
            candidate["source_quality_rejected"] = not version_block
            if version_block:candidate['source_version_unresolved']=True
            candidate['failure_stage']=(report.get('failure_stage') if report.get('failure_stage')=='source-version'
                else 'editorial-or-render' if prefix=='production-reject-' else 'source-quality')
            # A deterministic slug may have several dispatch rows after prior
            # retries.  The artifact rejects the source/slug, not merely the
            # newest row, so close every duplicate row as well.
            for row in st.get("dispatched", []):
                if row.get("slug") == slug:
                    row["failed"] = True
                    row["last_error"] = reason
                    row["source_quality_rejected"] = not version_block
                    if version_block:row['source_version_unresolved']=True
            # A gate rejection is terminal for this exact source.  Leaving the
            # old retry record behind would make pick() subtract the rejected
            # key from `done` after its cooldown and dispatch it again.
            candidate_key = candidate.get("key")
            candidate_source = (candidate.get("source_url") or "").strip()
            st["pending_retry"] = [
                row for row in st.get("pending_retry", [])
                if row.get("key") != candidate_key
                and (row.get("page_url") or row.get("video_url") or "").strip()
                != candidate_source
            ]
            if not any(x.get("slug") == slug for x in st.setdefault("rejected", [])):
                st["rejected"].append({
                    "slug": slug, "key": candidate.get("key"),
                    "video_id": candidate.get("video_id"),
                    "ts": int(time.time()), "error": reason,
                })
            log_event("fail", f"素材淘汰 {slug}", reason[:150])
            log.info(f"✗ 素材门禁淘汰 {slug}: {reason}")
            rejected += 1
            # Keep the exact negative proof for later code-specific recovery
            # and the fixed mother-yield audit. Recording a reason is not a
            # substitute for the original report; normal artifact expiry
            # remains unchanged, but consuming it must not delete it.
    return rejected


def _recover_media_tools_preparation(st,candidate,run,artifacts):
    """One proven installer-only repair; no source/ASR/media verdict changes."""
    version='media-tools-preparation-2026102301'
    if (not candidate or candidate.get('failed') or candidate.get('uploading')
            or candidate.get('source_quality_rejected') or candidate.get('repair_bvid')
            or candidate.get('slug') in st.get('published',{})
            or candidate.get('slug') in REVIEW_PAUSED_SLUGS or not candidate.get('source_url')
            or int(candidate.get('source_check_attempts') or 0)>=2
            or run.get('conclusion')!='failure' or not run.get('head_sha')
            or run.get('path')!='.github/workflows/'+WF_PRODUCE
            or str(run.get('display_title') or '').partition(' · ')[2]!=candidate['slug']
            or version in (candidate.get('automatic_rule_recoveries') or {})):
        return False
    created=str(run.get('created_at') or '')
    earliest=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(
        max(float(candidate.get('ts') or 0),float(candidate.get('last_retry') or 0))-90))
    if not created or created<earliest:return False
    from source_admission_guard import restriction
    if restriction(candidate['source_url'],[]):return False
    if any(not a.get('expired') and a.get('name','').startswith((
            'deliver-','source-reject-','mother-media-','raw-asr-','editorial-','render-evidence-'))
           for a in artifacts):return False
    jobs=gh('GET',f"/actions/runs/{run['id']}/jobs").get('jobs',[])
    steps=[s for job in jobs for s in job.get('steps',[])]
    failed=[s for s in steps if s.get('conclusion')=='failure']
    if (not failed or any(s.get('name')!='安装 ffmpeg 与中文字体' for s in failed)
            or any(s.get('name') in {'素材质量门禁','出片','准备CPU离线Qwen识别及逐字对齐'}
                   and s.get('conclusion')=='success' for s in steps)):
        return False
    changes=gh('GET',f"/compare/{run['head_sha']}...main").get('files',[])
    if not any(f.get('filename')=='linyuan/ci_install_media_tools.sh' and re.search(
            r'^\+MEDIA_TOOLS_POLICY_VERSION=2026102301$',str(f.get('patch') or ''),re.M)
            for f in changes):return False
    now=int(time.time())
    candidate.setdefault('automatic_rule_recoveries',{})[version]=dict(
        run_id=run['id'],ts=now,stage='media-tools-runtime',source_approved=False,asr_imported=False)
    if candidate.get('source_check_run_id')==run['id']:candidate.pop('source_check_run_id',None)
    if candidate.get('recovery_origin_run_id')==run['id']:candidate.pop('recovery_origin_run_id',None)
    candidate.update(ts=now,source_check_retry_after=now-1,failure_stage='media-tools-runtime',
        last_error='媒体工具准备失败；已核对安装代码修复，按原素材有界重试，不导入空转写证据')
    save_state(st)
    log_event('quality',candidate['slug']+' 工具准备修复后恢复一次',version)
    return True


def _recover_preflight_failure(st, candidate, run, artifacts):
    """Resume preflight failures, plus the two inspected obsolete-title failures."""
    if _recover_media_tools_preparation(st,candidate,run,artifacts):return True
    # Historical fresh-source ASR preparation had no step ID, so the failure
    # reporter saw no failed step and uploaded no production-reject artifact.
    # Only exact job metadata and a matching preparation-code fix can reopen
    # this path; no generic rendering or content rejection is recoverable here.
    asr_prepare_eligible=bool(candidate and candidate.get('source_url')
        and not candidate.get('failed') and not candidate.get('repair_bvid')
        and candidate.get('slug') not in st.get('published',{})
        and candidate.get('slug') not in REVIEW_PAUSED_SLUGS)
    if asr_prepare_eligible:
        from source_admission_guard import restriction
        asr_prepare_eligible=not restriction(candidate['source_url'],[])
    # Exact inspected failure: native 1838x864 cleaning passed, but the old
    # question branch forced a 272x202 face crop. One repair after routing to
    # verified native video; preserve the historical retry counters.
    native_interview=bool(candidate and candidate.get('slug')=='ly-0910-interview-clean-v4-wide0911v2'
                          and run.get('id')==34743799382)
    native_crop_error='真人取景源区域仅272x202像素，超过2倍放大上限，疑似远景小头像'
    inspected_native_rejection=bool(native_interview and candidate.get('failed')
        and candidate.get('source_quality_rejected')
        and candidate.get('failure_stage')=='editorial-or-render'
        and candidate.get('last_error')==native_crop_error)
    if (not candidate or not (asr_prepare_eligible or candidate.get('reprocessing_quality') or
            candidate.get('source_check_run_id') and int(candidate.get('source_check_attempts') or 0)>0)
            or (candidate.get('failed') and not inspected_native_rejection)
            or not _has_unpublished_part(candidate, st)
            or run.get('conclusion') != 'failure'
            or candidate.get('preflight_failure_run_id') == run.get('id')
            or (int(candidate.get('source_check_attempts') or 0) >= 2 and not native_interview)):
        return False
    created = str(run.get('created_at') or '')
    # FC records dispatch a few seconds after GitHub accepts it. Older failures
    # must not contaminate a newly requested run of the same deterministic slug.
    earliest = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(
        max(float(candidate.get('ts') or 0), float(candidate.get('last_retry') or 0)) - 90))
    if not created or created < earliest or not run.get('head_sha'):
        return False
    if any(a.get('name', '').startswith(('deliver-', 'source-reject-', 'production-reject-'))
           for a in artifacts if not a.get('expired')):
        return False
    jobs = gh('GET', f"/actions/runs/{run['id']}/jobs").get('jobs', [])
    failed = [s for j in jobs for s in j.get('steps', []) if s.get('conclusion') == 'failure']
    gate = 'CPU离线ASR与完整观点规则回归（失败不进入实产）'
    # Both exact runs stopped in stock_upgrade_plan before rendering because
    # the old reviewed-title rule refused rewriting. Their logs were inspected;
    # do not infer that any other rendering failure has the same safe cause.
    stock_title=(candidate.get('slug')=='ly-0910-interview-clean-v4-wide0911v2'
                 and run.get('id') in {34735812094,34741749753})
    restore_step='复用同源失败任务的已完成证据'
    restore_failure=bool(candidate.get('source_check_run_id') and failed
        and all(s.get('name')==restore_step for s in failed)
        and any(s.get('name')=='素材质量门禁' and s.get('conclusion')=='success'
                for j in jobs for s in j.get('steps',[])))
    asr_prepare_failure=bool(asr_prepare_eligible and failed
        and all(s.get('name')=='准备CPU离线Qwen识别及逐字对齐' for s in failed)
        and any(s.get('name')=='素材质量门禁' and s.get('conclusion')=='success'
                for j in jobs for s in j.get('steps',[])))
    if not candidate.get('reprocessing_quality') and not restore_failure and not asr_prepare_failure:return False
    expected_step=('准备CPU离线Qwen识别及逐字对齐' if asr_prepare_failure else restore_step
                   if restore_failure else '出片' if stock_title or native_interview else gate)
    if not failed or any(s.get('name') != expected_step for s in failed):
        return False
    # State/log-only commits do not fix a test failure. Require a changed
    # production module, production workflow, or test before spending a retry.
    changes = gh('GET', f"/compare/{run['head_sha']}...main").get('files', [])
    changed = [f.get('filename', '') for f in changes]
    if stock_title and 'linyuan/stock_upgrade_plan.py' not in changed:
        return False
    if native_interview and 'linyuan/produce_cn.py' not in changed:
        return False
    if restore_failure and 'linyuan/restore_production_evidence.py' not in changed:
        return False
    if asr_prepare_failure and 'linyuan/prepare_asr_runtime.py' not in changed:
        return False
    if not any((p.startswith('linyuan/') and '/fc/' not in p and p.endswith('.py'))
               or (p.startswith('tests/') and p.endswith('.py'))
               or p == '.github/workflows/linyuan-produce-cn.yml' for p in changed):
        return False
    if inspected_native_rejection:
        # The collector may already have consumed the render report. Reopen
        # only its exact audited routing failure; retain the rejection history
        # and all counters, and never reopen a different media-quality verdict.
        candidate['failed']=False
        candidate['source_quality_rejected']=False
        candidate['recovered_render_failure']={
            'run_id':run['id'],'reason':native_crop_error,'ts':int(time.time())}
    candidate['preflight_failure_run_id'] = run['id']
    candidate['failure_stage'] = 'asr-preparation-runtime' if asr_prepare_failure else 'cache-recovery' if restore_failure else 'native-interview' if native_interview else 'stock-title' if stock_title else 'workflow-preflight'
    candidate['last_error'] = ('旧识别准备步骤失败未生成报告；对应准备代码已修复，恢复当前完整CPU识别，不导入空任务证据' if asr_prepare_failure else '旧取源失败记录不含ASR，缓存恢复已修复，复用本次已通过质检的完整母片' if restore_failure else '横屏原画已验收，旧代码强制放大远景人脸失败；保留原区间以原画恢复'
                               if native_interview else '旧库存标题在渲染前被拦；自动文案规则已修复，保持原区间重做'
                               if stock_title else '旧代码回归失败，未进入取源/出片；代码已更新，使用当前版本恢复')
    candidate['source_check_retry_after'] = int(time.time()) - 1
    # A preflight-only run contains no ASR artifact. The normal mother-hash
    # cache restores earlier raw evidence; do not request this empty run's ZIP.
    if stock_title or native_interview or restore_failure:
        candidate['source_check_run_id']=run['id']
    else:
        candidate.pop('source_check_run_id', None)
    save_state(st)
    log_event('quality', f"{candidate['slug']} 检测到已修复规则留下的滞留任务，已安排恢复",
              f"run={run['id']}；旧素材未被判定为不合格")
    return True


def quality_retries_current(entry):
    return (int(entry.get('quality_retries') or 0)
            if entry.get('quality_reprocess_revision')==QUALITY_REPROCESS_REVISION else 0)


def publisher_code_is_current():
    """An older publisher cannot repair a newer artifact by reproducing it."""
    import hashlib
    current=gh('GET','/contents/linyuan/fc/index.py?ref=main',raw=True,timeout=20)
    if not isinstance(current,bytes) or not current:
        raise ValueError('无法核对发布器版本，暂缓重复出片')
    return hashlib.sha256(current).digest()==hashlib.sha256(Path(__file__).read_bytes()).digest()


def _request_quality_reprocess(st, e, slug, reason, artifact_id=None):
    """隔离旧 artifact，并用原素材触发新版流水线重新生成。"""
    active_runs=[r for status in ('in_progress','queued')
                 for r in gh('GET',f'/actions/workflows/{WF_PRODUCE}/runs?status={status}&per_page=100',timeout=30)
                 .get('workflow_runs',[])]
    if any(r.get('display_title') == '中文源出片 · '+slug for r in active_runs):
        return False
    if len(active_runs)>=MAX_ACTIVE_SOURCES:
        e['quality_failure']=reason
        save_state(st)
        log_event('quality',f'{slug} 等待 CPU 重识别空位',reason)
        return False
    source = e.get("asset_url") or e.get("source_url")
    retries = quality_retries_current(e)
    if not source or retries >= 2:
        e["failed"] = True
        e["quality_failure"] = reason
        save_state(st)
        log_event("fail", f"⛔ {slug} 旧成片无法安全重做", reason)
        return False
    try:
        if not publisher_code_is_current():
            e['quality_failure']='发布器修复尚未上线，保留现有成片等待新版核验：'+reason
            save_state(st)
            return False
    except Exception as exc:
        e['quality_failure']='发布器版本核对暂不可用，保留成片并稍后重查：'+type(exc).__name__
        save_state(st)
        return False
    try:
        recovery={}
        if artifact_id:
            # Retain the old evidence and reuse its original ASR. Current
            # inventory gates keep it unpublished while the new run validates.
            try:
                old=gh('GET',f'/actions/artifacts/{artifact_id}')
                if (old.get('workflow_run') or {}).get('id'):
                    recovery['recovery_run_id']=str(old['workflow_run']['id'])
            except Exception:
                pass
        response=gh("POST", f"/actions/workflows/{WF_PRODUCE}/dispatches", {"return_run_details":True,
            "ref": "main",
            "inputs": {"source": source, "slug": slug,
                       "speaker": "林园", "occasion": e.get("title", "")[:30],
                       "output_layout": e.get("output_layout", "auto"),
                       **experiment.workflow_input(e),
                       "delay_hours": "0", "auto_publish": "false",
                       **recovery,
                       # Keep delivery format and original evidence, never
                       # replay per-source editorial choices or fixed counts.
                       **({"include_full": "true"} if e.get("weekly_full_week") else {})}})
    except Exception as exc:
        e["quality_failure"] = f"{reason}；重做触发失败：{exc}"
        save_state(st)
        log_event("fail", f"⛔ {slug} 旧成片重做触发失败", str(exc)[:120])
        return False
    e["quality_retries"] = retries + 1
    e['quality_reprocess_revision']=QUALITY_REPROCESS_REVISION
    e['quality_reprocess_artifact_id']=artifact_id
    e["last_retry"] = int(time.time())
    e["reprocessing_quality"] = True
    e["production_rules_version"] = PRODUCTION_RULES_VERSION
    e["ts"] = int(time.time())
    e["quality_failure"] = reason
    _save_production_receipt(st, e,response)
    log_event("quality", f"♻️ {slug} 旧成片已隔离并重新出片", reason)
    return True


# An external or manually locked request cannot opt in to automatic reselection.
_AUTO_SLOT = object()


def _continue_after_rejection(event, context, slug, result, cleanup_dir=None):
    """本候选被拦后在同一时段换下一条，仍保证最多实际上传一条。"""
    if cleanup_dir:
        shutil.rmtree(cleanup_dir, ignore_errors=True)
    attempted = set((event or {}).get("_attempted_slugs") or []) \
        if isinstance(event, dict) else set()
    next_event = dict(event or {}) if isinstance(event, dict) else {}
    slot = next_event.get('makeup_slot') or next_event.get('_timer_slot')
    if (next_event.get('_auto_slot') is _AUTO_SLOT and slot and
            (experiment.production_assignment(makeup_slot=slot) or {}).get('planned_column') == dialogue.COLUMN):
        # Only pre-submit rejections reach here. Retry a different verified
        # file, including a sibling in the same batch, under the same lease.
        rejected = set(next_event.get('_rejected_parts') or [])
        rejected.add(next_event.get('expected_sha256') or next_event.get('_timer_sha'))
        if None in rejected or len(rejected) + len(attempted) >= REJECT_REFILL_LIMIT:
            return result
        state = load_state()
        if makeup_request_error(next_event, state):
            return result
        payload = json.loads(gh('GET', f'/contents/{SOURCE_INVENTORY_KEY}?ref=main', raw=True, timeout=20))
        payload['artifacts'] = [dict(r,parts=[p for p in r.get('parts',[]) if p.get('sha256') not in rejected])
                                for r in payload.get('artifacts', []) if r.get('slug') not in attempted]
        replacement = inventory_catchup_request(state, payload, only_slot=slot)
        if not replacement:
            return result
        next_event = dict(replacement, force_publish=True, _auto_slot=_AUTO_SLOT,
                          _rejected_parts=sorted(rejected))
    else:
        attempted.add(slug)
        if len(attempted) >= REJECT_REFILL_LIMIT:
            return result
    next_event["_attempted_slugs"] = sorted(attempted)
    follow = publish_handler(next_event, context)
    merged = dict(result)
    for key, value in (follow or {}).items():
        if isinstance(value, (int, float)):
            merged[key] = merged.get(key, 0) + value
        else:
            merged[key] = value
    return merged


def _latest_dispatches(st):
    """Return one current state row per deterministic production slug."""
    latest_by_slug = {}
    for entry in st.get("dispatched", []):
        slug = entry.get("slug")
        if not slug:
            continue
        current = latest_by_slug.get(slug)
        if current is None or float(entry.get("ts") or 0) >= float(current.get("ts") or 0):
            latest_by_slug[slug] = entry
    return list(latest_by_slug.values())


def _pending_final_count(st):
    """待投成片总数（所有素材剩余未投 part 之和），调度端用它防积压。"""
    total = 0
    # Retries keep historical dispatch rows for auditability.  Inventory is a
    # current-state metric, so count only the newest row of each slug.
    for e in _latest_dispatches(st):
        if not (e.get("slug") and not e.get("failed")):
            continue
        if e.get("production_rules_version") != PRODUCTION_RULES_VERSION:
            continue  # Obsolete unverified inventory cannot block fresh production.
        pub = st.get("published", {}).get(e["slug"])
        if pub:
            parts_total = pub.get("parts_total", 1)
            if parts_total <= 1:
                continue  # 单条已投完
            total += len(set(range(parts_total))-processed_part_indices(e))
        elif time.time() - float(e.get("ts") or 0) < 6 * 3600:
            total += 1  # 只把六小时内在制任务计入库存；老失败占位不能阻塞补量
    return total


def publish_handler(event=None, context=None):
    event = event if isinstance(event, dict) else {}
    batch_slug = str(event.get("batch_slug") or "").strip()
    try:
        requested_artifact_id = int(event.get("artifact_id") or 0)
    except (TypeError, ValueError):
        requested_artifact_id = 0
    explicit_v4_batch = batch_slug == "ly-parity-v3-14-0905"
    force_publish = bool(event.get("force_publish"))
    if batch_slug in REVIEW_PAUSED_SLUGS:
        log.warning(f"{batch_slug} 等待新版真实样片验收，投稿已熔断")
        return {"published": 0, "review_paused": 1, "slug": batch_slug}
    if not batch_slug and not force_publish and not is_regular_publish_hour():
        hour = time.gmtime(time.time() + 8 * 3600).tm_hour
        log.info(f"北京时间 {hour:02d} 时不在普通投稿窗口，跳过")
        return {"published": 0, "outside_publish_window": 1}
    st = load_state()
    recovery=reconcile_upload_intents(st)
    if recovery.get('persist_failed'):
        return {'published':0,'upload_reconciliation_not_saved':1}
    if recovery['pending']:
        return {'published':0,'upload_reconciliation_pending':recovery['pending']}
    makeup_slot = event.get('makeup_slot')
    makeup_error = makeup_request_error(event, st)
    if makeup_error:
        return {'published': 0, makeup_error: 1}
    if not batch_slug and slot_published(st):
        return {'published': 0, 'slot_already_published': 1}
    if batch_slug and not any(e.get("slug") == batch_slug
                              for e in st.get("dispatched", [])):
        st.setdefault("dispatched", []).append({
            "slug": batch_slug,
            "title": str(event.get("title") or "林园完整访谈对标批次"),
            "source_url": str(event.get("source_url") or ""),
            "asset_url": str(event.get("source_url") or ""),
            "source": str(event.get("source_url") or ""),
            "ts": int(time.time()),
            "published_parts": 0,
            "production_rules_version": PRODUCTION_RULES_VERSION,
            "required_presentation_version": 2,
        })
        save_state(st)
    now = time.time()
    # 指定的已验收批次已有独立 14 条门禁证据，无需每个 part 重扫
    # 最近 30 次出片运行；普通自动队列仍保留素材淘汰扫描。
    reviewed_batch = any(row.get("slug") == batch_slug
                         for row in FRESH_SIX_APPROVED.values())
    source_rejected = (0 if explicit_v4_batch or reviewed_batch
                       else _collect_source_rejections(st))
    if source_rejected:
        save_state(st)
        try:
            refill={"_refill_count": source_rejected}
            if not fc_cost_policy.ALIYUN_FC_ENABLED:refill['execution_backend']='github'
            dispatch_handler(refill,context)
            st = load_state()
            log.info(f"已为 {source_rejected} 条不合格素材补调候选")
        except Exception as exc:
            log.warning(f"素材淘汰后的自动补位失败: {exc}")
    # 每天投片上限：长视频拆多条排队分天发，每天最多投 MAX_PUBLISH_PER_DAY 条成片
    today = time.strftime("%Y-%m-%d", time.gmtime(now + 8 * 3600))  # 北京时间
    dp = st.get("daily_publish") or {}
    if dp.get("date") != today:
        dp = {"date": today, "count": 0}
        st["daily_publish"] = dp
    fresh_budget = fresh_six_budget(dp, batch_slug, today)
    budget = fresh_budget if fresh_budget is not None else dp
    if budget.get("count", 0) >= MAX_PUBLISH_PER_DAY:
        log.info(f"本配额已投 {budget['count']} 条，达上限 {MAX_PUBLISH_PER_DAY}")
        save_state(st)
        return {"published": 0}
    plan=experiment.production_assignment(now)
    publication_stock=source_inventory(st) if not batch_slug and not force_publish and plan else None
    if publication_stock is not None and not publication_stock['inventory_fresh']:
        # With no fresh index, the latest-30-run scan can omit an older accepted
        # treatment and silently publish a control instead. A control slot can
        # also consume treatment stock without the inspected ranking. Do not infer that
        # treatment is absent, relabel a control, or mark old stock missing.
        # Release the publisher lease now. The existing verifier then uses the
        # exact original-slot catch-up path, normal daily cap and full gates.
        requested=request_inventory_refresh(st)
        return dict(published=0,inventory_unavailable=1,
                    inventory_refresh_requested=int(requested))
    waiting_until=treatment_wait_until(publication_stock or {},plan,now)
    if waiting_until is not None:
        requested=request_inventory_refresh(st)
        log_event('experiment_wait','实验档位等待合格实验稿，暂不消耗普通稿补位',
            json.dumps(dict(slot=plan['slot'],wait_until=waiting_until,
                            required_treatment_slot=required_treatment_slot(plan)),ensure_ascii=False))
        waiting=({'treatment_deadline':waiting_until,'required_treatment_slot':1}
                 if required_treatment_slot(plan) else {'fallback_after':waiting_until})
        return dict(published=0,waiting_for_treatment=1,**waiting,
                    inventory_refresh_requested=int(requested))
    attempted = set((event or {}).get("_attempted_slugs") or []) \
        if isinstance(event, dict) else set()
    pending = [e for e in _latest_dispatches(st)
               if e.get("slug") and not e.get("failed")
               and e.get("slug") not in REVIEW_PAUSED_SLUGS
               and e.get("slug") not in attempted
               and (not batch_slug or e.get("slug") == batch_slug)
               and _has_unpublished_part(e, st)]
    # 轮转：已投条数最少的素材优先（防长视频霸占额度、新素材饿死 2026-08-27）
    from source_priority import recording_recency_rank
    pending.sort(key=lambda e: (e.get("production_rules_version") != PRODUCTION_RULES_VERSION,
                                recording_recency_rank(e, now),
                                e.get("published_parts", 0)))
    if not batch_slug:
        local = time.gmtime(now + 8 * 3600)
        full_hour=16 if experiment.production_assignment(now) else WEEKLY_FULL_SLOT[1]
        if (local.tm_wday, local.tm_hour) == (WEEKLY_FULL_SLOT[0],full_hour):
            pending.sort(key=lambda e: not bool(e.get('weekly_full_week')))
        else:
            pending = [e for e in pending if not e.get('weekly_full_week')
                       or e.get('editorial_profile')==experiment.TREATMENT]
    if not pending:
        log.info("无待投稿件")
        return {"published": 0}

    arts = {}
    art_ids = {}
    reserve_records = []
    if makeup_slot:
        reserve = json.loads(gh('GET', f'/contents/{SOURCE_INVENTORY_KEY}?ref=main', raw=True, timeout=20))
        if not source_inventory(st, reserve)['inventory_fresh']:
            return {'published': 0, 'makeup_inventory_stale': 1}
        reserve_records = [r for r in reserve.get('artifacts', [])
                           if r.get('slug') == batch_slug and r.get('artifact_id') == requested_artifact_id]
        reserve_records = bound_slot_records(reserve_records, event['expected_sha256'])
        if not any(r['parts'] for r in reserve_records):
            return {'published': 0, 'makeup_inventory_mismatch': 1}
    if batch_slug:
        # 用户验收后可绑定精确 Artifact。Release 成品库长期累积后可能达到
        # asset 数量上限；此时不能让可发布视频因为可选镜像失败而丢失。
        if requested_artifact_id > 0:
            if requested_artifact_id>=4_000_000_000_000_000:
                from private_bundle import describe
                artifact=describe(requested_artifact_id)
            else:
                artifact = gh("GET", f"/actions/artifacts/{requested_artifact_id}")
            if (artifact.get("name") != f"deliver-{batch_slug}"
                    or artifact.get("expired")):
                log.error(f"✗ {batch_slug} 指定 Artifact 与 slug 不匹配或已过期")
                return {"published": 0, "artifact_mismatch": 1}
            arts[batch_slug] = artifact.get("archive_download_url")
            art_ids[batch_slug] = requested_artifact_id
        else:
            # 指定批次优先从 deliver Release 逐条取件，不重扫最近 30 次运行。
            arts[batch_slug] = None
    else:
        runs = gh("GET", f"/actions/workflows/{WF_PRODUCE}/runs"
                         "?status=completed&per_page=30").get("workflow_runs", [])
        for run in runs:
            for a in gh("GET", f"/actions/runs/{run['id']}/artifacts").get("artifacts", []):
                if a["name"].startswith("deliver-") and not a.get("expired"):
                    slug_key = a["name"][8:]
                    # Runs are newest first. Keep the latest accepted delivery;
                    # a later optional Release-mirror error does not invalidate it.
                    if slug_key not in arts:
                        arts[slug_key] = a["archive_download_url"]
                        art_ids[slug_key] = a["id"]
        try:
            reserve=json.loads(gh('GET',f'/contents/{SOURCE_INVENTORY_KEY}?ref=main',raw=True,timeout=20))
            fresh, candidates = delivery_candidates(st,reserve,now)
            if fresh['inventory_fresh']:
                reserve_records=candidates
                apply_inspected_delivery_index(arts,art_ids,reserve_records)
        except Exception as exc:
            log.warning('Reserve artifact index unavailable: %s',type(exc).__name__)

    publication_plan=experiment.production_assignment(now,makeup_slot) if not batch_slug or makeup_slot else None
    from source_priority import TopicPublicationPriority
    feedback = (publication_stock or {}).get('reader_feedback')
    topic_priority = TopicPublicationPriority(st, now, feedback) if publication_plan else None
    if publication_plan:
        def pending_rank(entry):
            usable=[p for r in reserve_records if r.get('slug')==entry['slug']
                    and r.get('artifact_id')==art_ids.get(entry['slug']) and inventory_record_current(r)
                    for p in r.get('parts',[]) if p.get('status')=='verified'
                    and automatic_cover_policy_current(p,now)
                    and int(p['index']) not in processed_part_indices(entry)
                    and not inventory_publication_error(p,entry,st)
                    and content_fits_slot(p,entry,publication_slot_time(makeup_slot) if makeup_slot else now)]
            slot_time=publication_slot_time(makeup_slot) if makeup_slot else now
            return min(((dialogue.rank(p,publication_plan), slot_layout_rank(p,slot_time),
                         topic_priority.rank(p), cover_source_rank(p))
                        for p in usable),default=(2,0,4,1))
        pending.sort(key=pending_rank)
    # 遍历 pending，找到第一个有 artifact 的
    # 无 artifact 且未超重试次数 → 自动重试出片
    # 超过 6 小时无 artifact → 标记为 failed，避免永远 pending
    e = None
    slug = None
    retried = 0
    selected_part_index = None
    for candidate in pending:
        s = candidate["slug"]
        from source_admission_guard import restriction
        rights_error=restriction(candidate.get('source_url') or '',[])
        if rights_error:
            log_event('quality',f'{s} 已知源页限制，保留成片证据但禁止发布',rights_error)
            continue
        if candidate.get('uploading') or candidate.get('publication_quarantined'):
            continue
        if s in arts:
            selected_part_index=inventory_part_index(candidate,art_ids.get(s),reserve_records,budget,
                now=publication_slot_time(makeup_slot) if makeup_slot else (None if batch_slug else now),
                weekly_fallback=bool(makeup_slot and event.get('weekly_full_fallback')),
                publication_state=dict(st, _reader_feedback=feedback) if not batch_slug or makeup_slot else None)
            if selected_part_index is None:
                reasons=[p.get('reason') for r in reserve_records if r.get('slug')==s
                         for p in r.get('parts',[]) if p.get('reason')]
                log.info('%s 已有成片，本时段无可发布片段：%s',s,
                         '；'.join(reasons) or '已处理、预留或发布形态限制')
                continue
            e = candidate
            slug = s
            break
        age = now - max(candidate.get("ts", 0), candidate.get("last_retry", 0))
        retries = candidate.get("retries", 0)
        last_retry = candidate.get("last_retry", 0)
        if age > 6 * 3600:
            candidate["failed"] = True
            log_event("fail", f"{s} 超过 6h 无成片，标记失败", (candidate.get("title") or "")[:60])
            log.info(f"{s} 超过 6h 无 artifact，标记失败")
        elif retries < 2 and now - max(candidate.get("ts", 0), last_retry) > 2 * 3600:
            # 自动重试出片：用之前保存的 asset_url 重新触发 workflow
            # 注意用 max(ts, last_retry)：刚调度的条目（出片还在跑）不能重触发
            asset_url = candidate.get("asset_url") or candidate.get("source_url")
            if asset_url:
                try:
                    # Use the same actual-run admission and parameter-preserving
                    # path as quality recovery. An elapsed clock alone must not
                    # duplicate a still-running source or exceed six workers.
                    if _request_quality_reprocess(st,candidate,s,'运行结束后仍无成片，保留范围恢复',
                                                  candidate.get('source_check_report_id')):
                        candidate["retries"] = retries + 1
                        candidate["last_retry"] = int(now)
                        retried += 1
                        log.info(f"{s} 无 artifact，自动重试出片 ({retries+1}/2)")
                except ProductionReceiptUnconfirmed as exc:
                    return dict(published=0, production_receipt_unconfirmed=1, slug=str(exc))
                except Exception as retry_err:
                    log.warning(f"{s} 重试触发失败: {retry_err}")
            else:
                log.warning(f"{s} 无可用 asset_url，无法重试")
        else:
            log.info(f"{s} 成片未就绪，跳过")

    # 保存 failed 标记和重试记录
    if any(c.get("failed") for c in pending) or retried > 0:
        save_state(st)

    if e is None:
        if retried > 0:
            log.info(f"已触发 {retried} 条重试，等待出片完成")
        else:
            log.info("无可投稿件（所有待发布视频都无 artifact 或已超时）")
        return {"published": 0}

    log.info(f"准备投稿: {slug} (共 {len(pending)} 条待发布，本次只投 1 条)")

    tmp = Path(tempfile.mkdtemp())
    tmp.mkdir(parents=True, exist_ok=True)
    with open(tmp / "cookies.json", "w") as f:
        f.write(COOKIES_JSON)
    os.chmod(tmp / "cookies.json", 0o600)

    done = 0
    used_release = False
    delivery_dir = tmp / slug
    delivery_dir.mkdir(parents=True, exist_ok=True)
    if slug in art_ids:
        used_release=download_inventory_part(art_ids[slug],selected_part_index,delivery_dir)
        if not used_release:
            # A transient download failure is not a source-quality rejection.
            # Do not spend 27 minutes on another unbounded copy of this bundle.
            shutil.rmtree(tmp,ignore_errors=True)
            return {'published':0,'artifact_download_retryable':1}
    if not used_release and not e.get("reprocessing_quality"):
        part_index = selected_part_index
        used_release = download_v4_fast_part(slug, part_index, delivery_dir)
        if not used_release and any(row.get('slug')==slug and row.get('part_index')==part_index
                                    for row in FRESH_SIX_APPROVED.values()):
            # Reviewed packages can select sparse original files. A Release's
            # original indices may point at a different, unapproved part.
            shutil.rmtree(tmp,ignore_errors=True)
            return {'published':0,'artifact_download_retryable':1}
        if not used_release:
            used_release = download_release_part(slug, part_index, delivery_dir)

    if not used_release:
        shutil.rmtree(delivery_dir, ignore_errors=True)
        delivery_dir.mkdir(parents=True, exist_ok=True)
        zf = tmp / f"{slug}.zip"
        artifact_url = arts.get(slug)
        if not artifact_url:
            log.error(f"✗ {slug} 逐条 Release 不完整且无 Artifact 可回退")
            shutil.rmtree(tmp, ignore_errors=True)
            return {"published": 0}
        dl = subprocess.run(["curl", "-sfL", "--max-time", "1620", "-C", "-",
                             "-H", f"Authorization: Bearer {TOKEN}",
                             "-o", str(zf), artifact_url], capture_output=True)
        if dl.returncode != 0:
            log.error(f"✗ {slug} artifact 下载失败: {dl.stderr.decode()[:200]}")
            e["failed"] = True
            save_state(st)
            log.info(f"{slug} artifact 不可用，标记为失败")
            shutil.rmtree(tmp, ignore_errors=True)
            return {"published": 0}
        subprocess.run(["unzip", "-oq", str(zf), "-d", str(tmp / slug)], check=True)
    else:
        log.info(f"{slug} 已取到目标成片及配套文件；具体传输方式见取件日志")
    # 长视频拆多条：检测所有 final*.mp4（final.mp4 / final_1.mp4 ...）
    final_videos = sorted((tmp / slug).glob("final*.mp4"), key=lambda p: p.name)
    if not final_videos:
        log.error(f"✗ {slug} 成片不存在")
        shutil.rmtree(tmp, ignore_errors=True)
        return {"published": 0}

    # meta.json：可能是 dict（单条）或 list（多条），统一成 parts 列表
    meta_info = {}
    meta_f = tmp / slug / "meta.json"
    parts = []
    if meta_f.exists():
        try:
            mj = json.loads(meta_f.read_text(encoding="utf-8"))
            parts = mj if isinstance(mj, list) else [mj]
        except Exception:
            parts = []
    if not parts:
        parts = [{}]
    parts_total = len(parts)
    e["parts_total"] = parts_total

    # 库存可独立选择后面的真人片；进度只在实际发布或明确跳过后更新。
    k = selected_part_index
    if k >= parts_total:
        log.info(f"{slug} 的 {parts_total} 条已全部投完")
        shutil.rmtree(tmp, ignore_errors=True)
        return {"published": 0}
    # Rebuild the selected column from the downloaded file. The inventory is a
    # ranking hint only. Do not change the accepted artifact or its fingerprints.
    if publication_plan and publication_plan.get('planned_column') == dialogue.COLUMN:
        for item in parts:
            if not item.get('column') and item.get('editorial_profile') == experiment.TREATMENT:
                item.update(dialogue.inspect(item, tmp / slug))
    # Rebind caption-free motion measurements before either selection path.
    # Earlier large cards stored motion for the complete picture (including text).
    for record in reserve_records:
        if record.get('slug')!=slug or record.get('artifact_id')!=art_ids.get(slug):
            continue
        for measured in record.get('parts',[]):
            i=measured.get('index')
            if type(i) is not int or not 0<=i<len(parts):
                continue
            item=parts[i]
            if item.get('render_mode')!='live_video_card' or portrait_release_ready(item):
                continue
            name=item.get('final') or 'final.mp4'
            if isinstance(name,str) and Path(name).name==name and (tmp/slug/name).is_file():
                restore_inventory_motion(item,tmp/slug/name,measured)
    if not batch_slug:
        inspected = next((r for r in reserve_records if r.get('slug') == slug
                          and r.get('artifact_id') == art_ids.get(slug)), None)
        verified = ({int(p['index']) for p in inspected.get('parts', [])
                     if p.get('status') == 'verified'} if inspected else set(range(len(parts))))
        # A range download includes the complete metadata but only ONE file.
        # Never switch to a sibling with different captions or video evidence.
        if (not force_publish and publication_plan and publication_plan.get('planned_column') == dialogue.COLUMN
                and inspected and k in verified and (parts[k].get('fingerprints') or {}).get('sha256')):
            event = dict(event, _auto_slot=_AUTO_SLOT, _timer_slot=publication_plan['slot'],
                         _timer_sha=parts[k]['fingerprints']['sha256'])
        usable = [i for i, item in enumerate(parts)
                  if (not used_release or i == selected_part_index)
                  and i not in processed_part_indices(e)
                  and i in verified
                  and automatic_cover_policy_current(item,now)
                  and content_fits_slot(item, e, now)
                  and not daily_mix_error(item, budget)]
        if not usable:
            return _continue_after_rejection(event, context, slug,
                {'published': 0, 'no_content_for_slot': 1}, tmp)
        usable.sort(key=lambda i: (dialogue.rank(parts[i], publication_plan),
            slot_layout_rank(parts[i], now), topic_priority.rank(parts[i]) if topic_priority else 0,
            cover_source_rank(parts[i])))
        k = usable[0] if publication_plan else k if k in usable else usable[0]
    part = dialogue.for_slot(parts[k], publication_plan)
    if now >= REAL_CLIP_SINCE and not portrait_release_ready(part):
        return _continue_after_rejection(event, context, slug,
            {'published': 0, 'portrait_upgrade_pending': 1}, tmp)
    if now >= REAL_CLIP_SINCE and not (eligible_person_cover(part) and final_person_verified(part,delivery=True)):
        return _continue_after_rejection(event, context, slug,
            {'published': 0, 'missing_final_person_or_retained_cover': 1}, tmp)
    if publication_plan and not automatic_cover_policy_current(part,now):
        return _continue_after_rejection(event, context, slug,
            {'published': 0, 'cover_policy_pending': 1}, tmp)
    if makeup_slot and (not content_fits_slot(part, e, publication_slot_time(makeup_slot),
                                             weekly_fallback=bool(event.get('weekly_full_fallback')))
                        or part.get('title') != event.get('title')
                        or e.get('source_url') != event.get('source_url')):
        shutil.rmtree(tmp, ignore_errors=True)
        return {'published': 0, 'makeup_content_mismatch': 1}
    video = tmp / slug / part.get("final", "final.mp4")
    if not video.exists():
        video = final_videos[k] if k < len(final_videos) else final_videos[0]

    for record in reserve_records:
        if record.get('slug') == slug and record.get('artifact_id') == art_ids.get(slug):
            for measured in record.get('parts', []):
                if measured.get('index') == k:
                    restore_inventory_motion(part, video, measured)

    expected_sha256 = str(event.get("expected_sha256") or "").strip().lower()
    if expected_sha256:
        import hashlib
        if (not re.fullmatch(r"[a-f0-9]{64}", expected_sha256)
                or hashlib.sha256(video.read_bytes()).hexdigest() != expected_sha256
                or (part.get("fingerprints") or {}).get("sha256") != expected_sha256):
            log.error(f"✗ {slug} 指定成片与用户验收哈希不一致")
            shutil.rmtree(tmp, ignore_errors=True)
            return {"published": 0, "reviewed_checksum_mismatch": 1}

    # 优先用当前 part 的 meta 文案 + 封面
    meta_info = part
    title = (part.get("title") or e.get("title") or slug)
    from audience_copy import dated_description, publication_description
    try:
        publication_description(title + "\n" + (part.get("desc") or ""))
        desc = dated_description(clean_publish_desc(part.get("desc", "")), part, e)
    except ValueError:
        log.warning("稿件声明需单独复核，暂停本次投稿 %s",slug)
        shutil.rmtree(tmp,ignore_errors=True)
        return {"published":0,"declaration_review_required":1}

    cover = None
    if part.get("cover") and (tmp / slug / part["cover"]).exists():
        cover = tmp / slug / part["cover"]
    # 标题必须含「林园」（硬性要求），但改为前缀式而非「｜林园」后缀。
    # 2026-09-01 竞品实测：高播放标题是「林园：+原话金句」，我们的「…｜林园」
    # 后缀是第三人称摘要体，同期播放中位 23 vs 竞品 584~1956（差 33 倍）。
    if "林园" not in title:
        title = f"林园：{title}"
    title = title[:78]

    # 老库存是在人物/水印/分辨率/指纹闸门上线前生成的，不能凭“文件存在”继续投。
    # 隔离后用原素材重做，并在本时段继续寻找下一条，避免空耗发布时段。
    quality_error = (editorial.metadata_error(part, mp4_duration(video))
                     or artifact_quality_error(part)
                     or artifact_subtitle_error(part, tmp / slug)
                     or artifact_cover_error(part, tmp / slug))
    if e.get("required_presentation_version", 0) >= 1 and int(part.get("presentation_version") or 0) < e["required_presentation_version"]:
        quality_error = "新日常任务缺少多版式通用规则证明，禁止沿用旧库存"
    if quality_error:
        try:
            started = _request_quality_reprocess(
                st, e, slug, quality_error, art_ids.get(slug))
        except ProductionReceiptUnconfirmed as exc:
            shutil.rmtree(tmp, ignore_errors=True)
            return dict(published=0, production_receipt_unconfirmed=1, slug=str(exc))
        result = {"published": 0, "reprocessing": int(started),
                  "quality_rejected": 1}
        return _continue_after_rejection(event, context, slug, result, tmp)
    
    # Bind the upload to the selected file before making any platform request.
    # Explicitly bound makeup jobs have already verified the actual bytes above.
    receipt_digest = (part.get('fingerprints') or {}).get('sha256')
    if not expected_sha256:
        import hashlib
        actual = hashlib.sha256()
        with video.open('rb') as fh:
            for block in iter(lambda:fh.read(1024*1024), b''):
                actual.update(block)
        if actual.hexdigest() != receipt_digest:
            shutil.rmtree(tmp, ignore_errors=True)
            return {"published":0,"upload_receipt_invalid":1}

    # Enrich queued clips too, using the actual hash-checked ASS, never source titles.
    if (not batch_slug and not expected_sha256 and not force_publish and fresh_budget is None
            and title==part.get('title') and (desc==title or desc.startswith(title+'\n'))
            and (part.get('editorial_review') or {}).get('minor_spoken_issues')):
        try:
            from audience_copy import reviewed_closing_quote
            subtitle_text=editorial.subtitle_files_text(tmp / slug,part.get('subtitle_files'))
            closing=reviewed_closing_quote(part,subtitle_text)
            if closing and closing!=title:
                publication_description(closing)
                desc=closing+desc[len(title):]
                title=closing
                log.info('已用核对过的原话结尾避开标题中的转写疑点 %s',slug)
        except (OSError,KeyError,ValueError,TypeError,AttributeError,IndexError):
            log.info('未找到独立核验的完整结尾，保持已验收文案 %s',slug)
    import navigation_plan
    desc, navigation = navigation_plan.for_upload(
        desc, title, part, tmp / slug, st,
        lambda: navigation_plan.registry_reader(gh) if TOKEN else {})
    log.info('新稿导航 主题=%s 章节=%d 已核同集推荐=%d', navigation['theme'], len(navigation['marks']),
             len(navigation['targets']))
    tags = ",".join(editorial.publication_tags(
        editorial.subtitle_files_text(tmp / slug, part.get('subtitle_files')),
        speaker=part.get('speaker') or '林园', existing=part.get('tags'),
        content_type=part.get('content_type'), title=title))

    if fresh_budget is not None:
        review_error = fresh_six_review_error(part, video, slug, e.get("source_url") or "")
        if review_error:
            log.warning(f"{slug}: {review_error}")
            shutil.rmtree(tmp, ignore_errors=True)
            return {"published": 0, "review_required": 1}

    mix_error = daily_mix_error(part, budget)
    if mix_error:
        log.info(f"{slug}: {mix_error}")
        return _continue_after_rejection(event, context, slug,
                                         {"published": 0, "mix_deferred": 1}, tmp)

    # FC 依赖层路径：尝试多个可能的路径
    import sys
    possible_paths = ["/opt/python", "/opt/python/lib/python3.10/site-packages", "/code/python"]
    log.info(f"Python 路径: {sys.path}")
    for path in possible_paths:
        if os.path.exists(path):
            log.info(f"层路径存在: {path}")
            if path not in sys.path:
                sys.path.insert(0, path)
                log.info(f"添加层路径: {path}")
        else:
            log.info(f"层路径不存在: {path}")
    
    # The reviewed CI backend imports biliup only in the domestic FC worker.
    upload_backend = os.environ.get("LINYUAN_PUBLISH_BACKEND")
    remote_upload = upload_backend == "reviewed-upload"
    ci_primary = upload_backend == "ci-preferred"
    try:
        if not (remote_upload or ci_primary):
            import biliup
            log.info(f"✓ biliup 可用: {biliup.__file__}")
    except ImportError as e:
        log.error(f"✗ biliup 不可用: {e}")
        log.error(f"  sys.path: {sys.path}")
        shutil.rmtree(tmp, ignore_errors=True)
        return {"published": 0}
    
    # 使用 subprocess 调用 biliup CLI，设置 PYTHONPATH 环境变量
    log.info(f"准备投稿: {slug}")
    
    # 构造命令
    cmd = [sys.executable, "-m", "biliup",
           "-u", str(tmp / "cookies.json"), "upload", str(video),
           "--title", title, "--tid", str(TID), "--copyright", str(COPYRIGHT),
           "--source", publication_source_label({
               **e,
               "source_platform": (meta_info.get("source_platform")
                                   or e.get("source_platform")),
           }),
           "--desc", desc, "--tag", tags, "--limit", "1"]
    # The web submit route is the route with confirmed production receipts.
    cmd += ["--submit", "web"]
    if cover:
        cmd += ["--cover", str(cover)]
    
    # 立即发布：cron 已按 4 时段（10/14/16/21）唤醒 + 每次只投 1 条，
    # 天然分散不扎堆，无需再算延迟发布时间（2026-08-29 去掉 pick_publish_slot 双轨制）
    log.info("立即发布（cron 时段已分散，无需延迟）")

    # ── 投稿前双重防护（2026-08-19 五连发事故）──
    # 0) 同母片按连续时间段查重；不同观点可继续使用，未知旧范围仍阻断。
    src_url = (e.get("source_url") or "").strip()
    # 仅本次已明确授权的 V4 全量批次允许同母片重制后再次投递。
    # 其他命名批次仍保留全部历史查重闸门。
    # Reviewed new excerpts can continue a previously used long interview.
    # Their exact MP4 hashes are allowlisted above; content/topic/title checks
    # below still reject old excerpts, including copies under different URLs.
    release_state = retired.comparison(st,slug,src_url,part)
    if src_url and not explicit_v4_batch and fresh_budget is None:
        reuse_error=editorial.source_reuse_error(part,src_url,experiment.comparison_state(part,release_state))
        if reuse_error:
            _record_skipped_part(st,e,slug,part,parts_total,k,title,reuse_error)
            log_event('dedup',f'同源选段拦截 {slug}',reuse_error)
            return _continue_after_rejection(event,context,slug,
                {'published':0,'skipped':1,'source_overlap':1},tmp)
    # 1) 内容指纹：不同 URL、不同平台、重新压缩/裁切、换标题都要能拦。
    replacement_state = replacement_comparison_state(release_state, part, slug)
    comparison_state = experiment.comparison_state(part,replacement_state)
    content_dup = (None if explicit_v4_batch else
                   find_content_duplicate(part.get("fingerprints") or {}, comparison_state))
    if content_dup:
        reason = (f"与 {content_dup['bvid'] or content_dup['slug']} 重复："
                  f"{content_dup['reason']}")
        _record_skipped_part(st, e, slug, part, parts_total, k, title, reason)
        if e['published_parts'] >= parts_total and slug in art_ids:
            try:
                gh("DELETE", f"/actions/artifacts/{art_ids[slug]}")
            except Exception as ae:
                log.warning(f"删除已处理 artifact 失败: {ae}")
        log_event("dedup", f"⛔ 跳过重复成片 {slug}[{k+1}]", reason)
        log.info(f"⛔ 跳过重复成片 {slug}[{k+1}]：{reason}")
        return _continue_after_rejection(
            event, context, slug, {"published": 0, "skipped": 1}, tmp)

    # 2) 主题冷却：即使不是逐字同片，同一个观点 14 天内也不再发布。
    # 同一条长母片的不同 part 本来就要多角度发布；内容指纹已经在前一步拦截
    # 真重复。主题冷却只拦截其他母片的重复观点，不能让同源切片互相误杀。
    topic_dup = (None if explicit_v4_batch else
                 find_recent_topic(title, comparison_state, now=now, exclude_slug=slug))
    if topic_dup:
        reason = (f"主题与 {topic_dup['bvid'] or topic_dup['slug']} "
                  f"相似 {topic_dup['score']:.0%}，14 天冷却")
        _record_skipped_part(st, e, slug, part, parts_total, k, title, reason)
        if e['published_parts'] >= parts_total and slug in art_ids:
            try:
                gh("DELETE", f"/actions/artifacts/{art_ids[slug]}")
            except Exception as ae:
                log.warning(f"删除已处理 artifact 失败: {ae}")
        log_event("dedup", f"⛔ 跳过重复主题 {slug}[{k+1}]", reason)
        log.info(f"⛔ 跳过重复主题 {slug}[{k+1}]：{reason}")
        return _continue_after_rejection(
            event, context, slug, {"published": 0, "skipped": 1}, tmp)

    # 3) 普通批次查同标题；本次授权批次由上传租约和进度防重。
    dup = None if explicit_v4_batch else bili_find_duplicate(title)
    if replacement_state is not release_state and dup in HIDDEN_SHORT_SIX_BVIDS:
        dup = None  # Explicitly superseded hidden short; all other titles remain protected.
    if dup:
        _record_skipped_part(st,e,slug,part,parts_total,k,title,
            f'空间标题搜索命中 {dup}，仅阻止重传，不据此创建文件或实验发布回执')
        log.info(f"⛔ {slug} 标题搜索命中（{dup}），跳过上传，不计新发布")
        return _continue_after_rejection(
            event, context, slug, {"published": 0, "existing": 1}, tmp)
    from activity_topics import append_topic_argument, select_topic
    topic = None
    try:
        topic = select_topic(gh, (meta_info.get('fingerprints') or {}).get('sha256'),
                             part.get('duration_sec') or meta_info.get('duration_sec'), time.time(),part=dict(part,title=title))
    except (KeyError, OSError, TypeError, ValueError) as exc:
        log.warning('官方活动话题查询失败，按常规投稿: %s', type(exc).__name__)
    if topic:
        append_topic_argument(cmd, topic)
        if '--topic-id' not in cmd:
            topic = None
    requested_copyright = 1 if topic else COPYRIGHT
    # 4) 落盘上传意图：万一上传后崩溃，下轮凭 uploading 标记走恢复逻辑而非重传
    e["uploading"] = True
    e["uploading_ts"] = int(time.time())
    e["upload_title"] = title
    for old_result in ('upload_process_result','upload_reconciliation','upload_reconciled_at',
                       'upload_transport','upload_transport_result','upload_ci_pre_submit_failure'):
        e.pop(old_result,None)
    e['upload_part_index'] = k
    e['upload_parts_total'] = parts_total
    e['upload_artifact_id'] = art_ids.get(slug)
    e['upload_expected_sha256'] = (meta_info.get('fingerprints') or {}).get('sha256')
    e['upload_receipt_intent'] = dict(
        navigation=navigation, title=title, slug=slug, part_index=k, artifact_id=art_ids.get(slug),
        cover_style=part.get("cover_style") or (part.get("cover_proof") or {}).get("style"),
        duration_sec=part.get('duration_sec') or meta_info.get('duration_sec'),
        fingerprints=meta_info.get('fingerprints') or {},
        source_sha256=part.get('source_sha256'), source_segments=part.get('segments') or [],
        editorial_profile=part.get('editorial_profile','baseline'),
        long_story_family=part.get('long_story_family'), render_mode=part.get('render_mode'),
        content_type=part.get('content_type'), resolution=part.get('resolution') or {},
        copyright_requested=requested_copyright, tags=tags.split(','),
        click_packaging_policy=(part.get('copy_identity') or meta_info.get('copy_identity') or {}).get('click_packaging_policy'),
        publishing_experiment=experiment.receipt(part,now,makeup_slot) if publication_plan else None,
        **({'scheduled_slot':publication_plan['slot']} if publication_plan else {}),
        **({'makeup_slot':makeup_slot} if makeup_slot else {}))
    column_receipt = {}
    if dialogue.eligible(part):
        column_receipt = dict(column=dialogue.COLUMN, field_dialogue=part['field_dialogue'])
        e['upload_receipt_intent'].update(column_receipt)
    publication_topic = topic_priority.receipt({**part, 'title': title}) if topic_priority else None
    if publication_topic:
        e['upload_receipt_intent']['publication_topic'] = publication_topic
    if topic:
        e['upload_receipt_intent']['activity_topic'] = topic
    experiment_receipt=experiment.receipt(part,now,makeup_slot) if publication_plan else None
    if experiment_receipt:e['upload_experiment']=experiment_receipt
    else:e.pop('upload_experiment',None)
    if makeup_slot:
        e['upload_makeup_slot'] = makeup_slot
        e['upload_expected_sha256'] = expected_sha256
    if remote_upload:
        # The adapter is CI-only; the FC ZIP carries just upload_transport.
        from importlib import import_module
        upload_client=import_module("reviewed_upload_client")
        binding=upload_client.prepare(sys.modules[__name__],tmp/slug,part,e,cmd)
        binding['video_sha256']=(part.get('fingerprints') or {}).get('sha256')
    if save_state(st) is False:
        shutil.rmtree(tmp, ignore_errors=True)
        return {'published': 0, 'upload_intent_not_saved': 1}
    
    # 设置 PYTHONPATH 环境变量
    env = os.environ.copy()
    env["PYTHONPATH"] = ":".join(sys.path)
    
    # 调用 biliup CLI
    try:
        if remote_upload:
            r = upload_client.execute(binding)
        elif ci_primary:
            from importlib import import_module
            ci_client=import_module("ci_upload_client")
            try:
                r=ci_client.execute(sys.modules[__name__],st,e,part,cmd,tmp/slug)
            except ci_client.UploadDefinitelyNotStarted:
                # Positive evidence: CI accepted no submission and FC was never
                # invoked. This is distinct from any ambiguous upload outcome.
                e.pop("uploading",None);e.pop("uploading_ts",None)
                e["upload_process_result"]=dict(completed_at=int(time.time()),outcome="not_started")
                save_state(st)
                shutil.rmtree(tmp,ignore_errors=True)
                return {"published":0,"upload_definitely_not_started":1}
        elif topic:
            from ci_upload import UploadNotSubmitted, execute
            try:
                r = execute(cmd, e['upload_expected_sha256'], OWNER_MID,
                            topic_closes_at=topic['closes_at'])
            except UploadNotSubmitted:
                e.pop('uploading', None)
                e.pop('uploading_ts', None)
                e['upload_process_result'] = dict(completed_at=int(time.time()), outcome='not_started')
                save_state(st)
                shutil.rmtree(tmp, ignore_errors=True)
                return {'published': 0, 'upload_definitely_not_started': 1}
        else:
            r = subprocess.run(cmd, capture_output=True, text=True,
                               timeout=1620, env=env)
    except upload_transport.RemoteUploadPending:
        # Remote work may still be running: do not record a fictitious process
        # completion, release its intent, or issue a second upload.
        task_id=(e.get("upload_transport") or {}).get("task_id")
        log_event("upload_pending",f"{slug} 等待上传回执",task_id or "CI submit response pending")
        shutil.rmtree(tmp,ignore_errors=True)
        return {"published":0,"upload_remote_pending":1,"task_id":task_id}
    except subprocess.TimeoutExpired:
        e['upload_process_result']=dict(completed_at=int(time.time()),outcome='timeout')
        save_state(st)
        log_event("fail", f"✗ {slug} 投稿超过 27 分钟", title[:80])
        log.error(f"✗ {slug} 投稿超时；保留上传租约供下轮查重恢复")
        shutil.rmtree(tmp, ignore_errors=True)
        return {"published": 0, "upload_timeout": 1}
    if topic and (getattr(r,'upload_metrics',None) or {}).get('topic_attached') is False:
        topic=None
        requested_copyright=COPYRIGHT
        e['upload_receipt_intent'].pop('activity_topic',None)
        e['upload_receipt_intent']['copyright_requested']=COPYRIGHT
    out = (r.stdout or "") + (r.stderr or "")
    e['upload_process_result']=dict(completed_at=int(time.time()),returncode=r.returncode)
    if (remote_upload or ci_primary) and getattr(r,'upload_metrics',None):
        e['upload_transport_result']=r.upload_metrics
    if save_state(st) is False:
        shutil.rmtree(tmp, ignore_errors=True)
        return {'published':0,'upload_result_not_saved':1}
    uploaded = navigation_plan.uploaded_ids(out, desc)
    if r.returncode == 0 and len(uploaded) == 1:
        bvid = next(iter(uploaded))
        # The previous durable snapshot still owns the upload lease. Stage the
        # entire transition separately so a failed commit leaves it recoverable.
        from copy import deepcopy
        st, e, fresh_budget = deepcopy((st, e, fresh_budget))

        def unconfirmed_receipt(reason):
            log.error("%s %s 已返回 BV，最终回执未确认 (%s)，保留附件等待对账", slug, bvid, reason)
            shutil.rmtree(tmp, ignore_errors=True)
            return {"published": 0, reason: 1, "bvid": bvid, "slug": slug}

        digest = (meta_info.get("fingerprints") or {}).get("sha256")
        if digest != receipt_digest or digest != e.get("upload_expected_sha256"):
            return unconfirmed_receipt("upload_receipt_invalid")
        e.pop("uploading", None)
        e.pop("uploading_ts", None)
        e.pop("upload_title", None)
        e.pop("reprocessing_quality", None)
        e.pop("quality_failure", None)
        # 记录这次投到第几条了（长视频多条时分次投稿）
        mark_part_processed(e,k)
        e.pop('upload_part_index',None)
        # Record slot ownership and the exact hash with the real platform BVID.
        receipt_time = int(time.time())
        slot_receipt = dict(status='published', bvid=bvid, title=title, slug=slug,
                            ts=receipt_time, expected_sha256=expected_sha256,
                            artifact_id=art_ids.get(slug))
        record_publication_slot(st, slot_receipt, receipt_time, makeup_slot,
                                planned_slot=publication_plan['slot'] if publication_plan else None)
        e.pop('upload_makeup_slot', None)
        e.pop('upload_expected_sha256', None)
        mode_counter = "audio_card_count" if part.get("render_mode") == "audio_card" else "live_video_count"
        st["daily_publish"][mode_counter] = st["daily_publish"].get(mode_counter, 0) + 1
        if fresh_budget is not None:
            fresh_budget["count"] += 1
            fresh_budget[mode_counter] = fresh_budget.get(mode_counter, 0) + 1
        prev_pub = st.get("published", {}).get(slug, {})
        prev_bvids = prev_pub.get("bvids", []) + [bvid]
        # parts 列表：每条 part 记 bvid+title+ts，修复「长视频拆多条标题丢全」的 bug（2026-08-27）
        parts_log = list(prev_pub.get("parts", []))
        parts_log.append({"status": "published", "bvid": bvid, "title": title,
                          "upload_backend": (getattr(r,"upload_metrics",{}) or {}).get("backend",
                              "fc-reviewed" if remote_upload or ci_primary else "fc-legacy"),
                          "upload_metrics": getattr(r,"upload_metrics",None),
                          "click_packaging_policy": (part.get('copy_identity') or meta_info.get('copy_identity') or {}).get('click_packaging_policy'),
                          "publishing_experiment": experiment_receipt,
                          **({'scheduled_slot':publication_plan['slot']} if publication_plan else {}),
                          "editorial_profile": part.get('editorial_profile','baseline'),
                          "long_story_family": part.get('long_story_family'),
                          "duration_sec": part.get('duration_sec'),
                          "copyright_requested": requested_copyright,
                          **({'makeup_slot': makeup_slot} if makeup_slot else {}),
                          "part_index": k, "tags": tags.split(","),
                          "cover_style": part.get("cover_style") or (part.get("cover_proof") or {}).get("style"),
                          "resolution": part.get("resolution") or {},
                          "render_mode": part.get("render_mode"),
                          "content_type": part.get("content_type"),
                          "fresh_six_date": FRESH_SIX_DATE if fresh_budget is not None else None,
                          "fresh_six_batch": fresh_six_counter(slug) if fresh_budget is not None else None,
                          "source_segments": part.get("segments") or [],
                          "mother_source_resolution": part.get('mother_source_resolution'),
                          "source_sha256": part.get("source_sha256"),
                          "ts": int(time.time()),
                          "fingerprints": meta_info.get("fingerprints") or {}})
        parts_log[-1]['navigation'] = navigation
        parts_log[-1].update(column_receipt)
        if publication_topic:
            parts_log[-1]['publication_topic'] = publication_topic
        if topic:
            parts_log[-1]['activity_topic'] = topic
        e.pop('upload_experiment',None)
        st["published"][slug] = {
            "bvid": bvid,  # 最新一条的 bvid
            "bvids": prev_bvids,
            "parts": parts_log,
            "parts_total": parts_total,
            "ts": int(time.time()),
            "title": title,
            "copyright_requested": requested_copyright,
            "source_platform": meta_info.get("source_platform") or platform_of(e.get("source", "")),
            "source_url": e.get("source_url", ""),
            "watermark_cropped": meta_info.get("watermark_cropped", True),
            "subtitles_burned": meta_info.get("subtitles_burned", True),
            "has_existing_subtitles": meta_info.get("has_existing_subtitles", False),
            "vertical": meta_info.get("vertical", False),
            "duration_sec": meta_info.get("duration_sec", 0),
            "resolution": meta_info.get("resolution") or {},
            "fingerprints": meta_info.get("fingerprints") or {},
            "publish_time": e.get("publish_time", "") or time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        # 投稿成功 → 从 pending_retry 清理对应 key/source_url，防止重复派发
        st["pending_retry"] = [x for x in st.get("pending_retry", [])
                               if x.get("key") != e.get("key")
                               and (x.get("page_url") or "").strip() != (e.get("source_url") or "").strip()]
        # Persist first. A successful CAS can still merge with a competing
        # update, so verify the exact part, slot and progress on the main branch.
        expected_part = json.loads(json.dumps(parts_log[-1]))
        try:
            saved = save_state(st)
        except Exception:
            log.exception("%s 保存最终回执异常", slug)
            saved = False
        if saved is False:
            return unconfirmed_receipt("upload_receipt_not_saved")
        for attempt in range(3):
            if attempt:
                time.sleep(attempt)
            try:
                confirmed = load_state()
                published = confirmed["published"][slug]
                current = next(row for row in _latest_dispatches(confirmed) if row["slug"] == slug)
                daily = confirmed["daily_publish"]
                if (published["bvid"] == bvid and bvid in published["bvids"]
                        and expected_part in published["parts"]
                        and published["parts_total"] == parts_total
                        and current.get("ts") == e.get("ts")
                        and not current.get("uploading")
                        and k in processed_part_indices(current)
                        and daily["date"] == st["daily_publish"]["date"]
                        and daily["count"] >= st["daily_publish"]["count"]
                        and set(st["daily_publish"].get("published_hours", ())).issubset(
                            daily.get("published_hours", ()))
                        and (not makeup_slot or confirmed["makeup_receipts"][makeup_slot]
                             == st["makeup_receipts"][makeup_slot])):
                    break
            except Exception as exc:
                log.warning("%s 第 %d 次回读回执失败: %s", slug, attempt+1, type(exc).__name__)
        else:
            return unconfirmed_receipt("upload_receipt_unconfirmed")

        if (slug in art_ids and e['published_parts'] >= parts_total
                and current.get("published_parts", 0) >= parts_total
                and current.get("parts_total") == parts_total
                and current.get("upload_artifact_id") == art_ids[slug]):
            try:
                gh("DELETE", f"/actions/artifacts/{art_ids[slug]}")
                log.info(f"✓ 已删除 artifact: deliver-{slug}")
            except Exception as ae:
                log.warning(f"删除 artifact 失败: {ae}")
        if topic:
            from activity_topics import reconcile_topics
            if reconcile_topics(st, int(time.time())):
                save_state(st)
        refresh_after_experiment_publication(st,experiment_receipt)
        if experiment_receipt and not experiment_receipt['compliant']:
            log_event('experiment_fallback','实验分组使用合格库存补位，单独统计',
                      json.dumps(experiment_receipt,ensure_ascii=False))
        log_event("publish_ok", f"✅ 已投[{k+1}/{parts_total}] https://www.bilibili.com/video/{bvid}", title[:50])
        log.info(f"✅ 已投[{k+1}/{parts_total}] https://www.bilibili.com/video/{bvid}")
        done += 1
    else:
        # 输出完整错误信息，方便调试
        log_event("fail", f"✗ {slug} 投稿失败", f"rc={r.returncode} tail={out[-1800:]}")
        log.error(f"✗ {slug} 投稿失败")
        log.error(f"  返回码: {r.returncode}")
        log.error(f"  stdout: {r.stdout[:500]}")
        log.error(f"  stderr: {r.stderr[:500]}")
        # 尝试提取错误代码
        tail = [ln for ln in out.splitlines() if "code" in ln or "Error" in ln or "error" in ln][-3:]
        if tail:
            log.error(f"  错误信息: {'; '.join(tail)[:300]}")

    shutil.rmtree(tmp, ignore_errors=True)
    return {"published": done}

# Deployment marker: visual quality gate v11.


def publish_tv_wine_review_once(event):
    """Exact user-authorized replacement; isolated receipt, no queue resets or refill."""
    import base64
    import hashlib
    slug = "ly-tv-wine-review-0905"
    if (event.get("slug") != slug
            or event.get("review_of_bvid") != "BV1Ngt163EZ4"):
        raise ValueError("review target does not match authorization")
    receipt_path = f"linyuan/.automation/{slug}-receipt.json"
    # A successful creation of this distinct file is our durable upload lock.
    # Existing/unknown attempts never initiate a second upload.
    try:
        old = gh("GET", f"/contents/{receipt_path}?ref=main")
        return json.loads(base64.b64decode(old["content"]))
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
    with tempfile.TemporaryDirectory(prefix="tv-review-") as directory:
        tmp = Path(directory)
        artifact_id = int(event.get("artifact_id") or 0)
        if artifact_id <= 0 or not re.fullmatch(r"[a-f0-9]{64}", str(event.get("expected_sha256") or "")):
            raise ValueError("exact reviewed artifact and checksum are required")
        artifact = gh("GET", f"/actions/artifacts/{artifact_id}")
        if artifact.get("name") != "tv-wine-review" or artifact.get("expired"):
            raise ValueError("wrong or expired review artifact")
        import requests
        redirect = requests.get(API + f"/actions/artifacts/{artifact_id}/zip",
            headers={"Authorization": f"Bearer {TOKEN}"}, allow_redirects=False, timeout=60)
        if redirect.status_code != 302 or not redirect.headers.get("Location", "").startswith("https://"):
            raise RuntimeError("could not resolve exact review artifact")
        archive_path = tmp / "review.zip"
        # Do not forward the GitHub credential to the signed blob URL.
        with requests.get(redirect.headers["Location"], stream=True, timeout=120) as response:
            response.raise_for_status()
            size = 0
            with archive_path.open("wb") as target:
                for block in response.iter_content(1024 * 1024):
                    size += len(block)
                    if size > 512 * 1024 * 1024:
                        raise RuntimeError("review artifact exceeds size limit")
                    target.write(block)
        with zipfile.ZipFile(archive_path) as archive:
            # Extract only the three exact top-level files, never arbitrary paths.
            for name in ("meta.json", "final.mp4", "cover.jpg"):
                with archive.open(name) as source, (tmp / name).open("wb") as target:
                    shutil.copyfileobj(source, target)
        part = json.loads((tmp / "meta.json").read_text())
        if (not isinstance(part, dict) or part.get("slug") != slug
                or part.get("review_of_bvid") != "BV1Ngt163EZ4"
                or part.get("source_sha256") !=
                "14ef8887af5fe638e7c731a071695131827f079f0e0309a5bf8cccaad6f977bb"
                or part.get("segments") != [{"start": 239.46, "end": 477.54}]):
            raise ValueError("review metadata does not identify the selected clip")
        error = artifact_quality_error(part)
        if error:
            raise ValueError(error)
        video = tmp / "final.mp4"
        if part["fingerprints"]["sha256"] != event["expected_sha256"]:
            raise ValueError("artifact differs from visually reviewed file")
        if hashlib.sha256(video.read_bytes()).hexdigest() != part["fingerprints"]["sha256"]:
            raise ValueError("review video checksum mismatch")
        receipt = {"slug": slug, "review_of_bvid": "BV1Ngt163EZ4",
                   "status": "uploading", "ts": int(time.time()),
                   "sha256": part["fingerprints"]["sha256"], "title": part["title"]}
        def encoded():
            return base64.b64encode(json.dumps(receipt, ensure_ascii=False).encode()).decode()
        locked = gh("PUT", f"/contents/{receipt_path}", {
            "message": "ops: reserve single authorized TV/wine review upload",
            "content": encoded()})
        lock_sha = locked["content"]["sha"]
        cookies = tmp / "cookies.json"
        cookies.write_text(COOKIES_JSON)
        os.chmod(cookies, 0o600)
        env = os.environ.copy()
        env["PYTHONPATH"] = ":".join(sys.path + ["/opt/python"])
        cmd = [sys.executable, "-m", "biliup", "-u", str(cookies), "upload", str(video),
               "--title", part["title"], "--tid", str(TID), "--copyright", "2",
               "--source", "央视公开访谈资料", "--desc", clean_publish_desc(part["desc"]),
               "--tag", ",".join(part["tags"]), "--cover", str(tmp / "cover.jpg"), "--limit", "1"]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=1620, env=env)
        match = re.search(r"BV[a-zA-Z0-9]{10}", (result.stdout or "") + (result.stderr or ""))
        if result.returncode == 0 and match:
            receipt.update(status="published", bvid=match.group(0), ts=int(time.time()))
        else:
            receipt.update(status="upload_result_unknown", returncode=result.returncode)
        gh("PUT", f"/contents/{receipt_path}", {
            "message": "ops: record single TV/wine review upload result",
            "sha": lock_sha, "content": encoded()})
        log_event("review_publish", json.dumps(receipt, ensure_ascii=False))
        return receipt
