#!/usr/bin/env python3
"""
种子池管理：供 agent / 子 agent 调用，把搜索发现的链接合并进种子文件。

设计原因：
  Pod 内直连搜索引擎均不可用（Bing 不收录抖音/好看视频页、百度返回风控页、
  DDG 超时、好看视频站内搜索重定向首页、相关推荐与主题无关）。
  搜索发现能力只存在于 OpenClaw 的 web_search 工具中，Python 侧无法调用。
  因此种子发现由 agent 侧完成，本模块只负责「合并 + 去重 + 持久化」这段确定性逻辑。

用法：
  python3 seed_manager.py add-douyin <url|id> [...]
  python3 seed_manager.py add-haokan <vid|url> [...]
  python3 seed_manager.py add-netease <vcode|url> [...]
  python3 seed_manager.py add-yicai <article-id|url> [...]
  python3 seed_manager.py add-douyin --stdin      # 从 stdin 读，每行一个
  python3 seed_manager.py stats
"""
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).parent
DOUYIN_SEEDS = BASE / "douyin_seeds.json"
HAOKAN_SEEDS = BASE / "haokan_seeds.json"
NETEASE_SEEDS = BASE / "netease_seeds.json"
YICAI_SEEDS = BASE / "yicai_seeds.json"
WEIBO_SEEDS = BASE / "weibo_seeds.json"

DOUYIN_ID_RE = re.compile(r"(\d{15,25})")
HAOKAN_VID_RE = re.compile(r"(\d{15,25})")
NETEASE_URL_RE = re.compile(r"/v/video/([A-Za-z0-9]{7,16})\.html", re.I)
NETEASE_VCODE_RE = re.compile(r"^[A-Za-z0-9]{7,16}$")
YICAI_URL_RE = re.compile(r"/video/(\d{6,12})\.html", re.I)
YICAI_ID_RE = re.compile(r"^\d{6,12}$")


def _load(path, key):
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"_comment": "", "updated_at": "", key: []}


def _save(path, data, key):
    data["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return len(data[key])


def normalize_douyin(raw):
    """接受完整 URL 或纯数字 id，统一输出标准视频页 URL。"""
    raw = raw.strip().strip('"\'')
    if not raw:
        return None
    m = DOUYIN_ID_RE.search(raw)
    if not m:
        return None
    return f"https://www.douyin.com/video/{m.group(1)}"


def normalize_haokan(raw):
    """接受完整 URL 或纯 vid，统一输出 vid 字符串。"""
    raw = raw.strip().strip('"\'')
    if not raw:
        return None
    m = HAOKAN_VID_RE.search(raw)
    return m.group(1) if m else None


def normalize_netease(raw):
    """接受网易播放页或 vcode，统一输出大写 vcode。"""
    raw = raw.strip().strip('"\'')
    if not raw:
        return None
    match = NETEASE_URL_RE.search(raw)
    value = match.group(1) if match else raw
    return value.upper() if NETEASE_VCODE_RE.fullmatch(value) else None


def normalize_yicai(raw):
    """接受第一财经播放页或文章数字 ID。"""
    raw = raw.strip().strip('"\'')
    if not raw:
        return None
    match = YICAI_URL_RE.search(raw)
    value = match.group(1) if match else raw
    return value if YICAI_ID_RE.fullmatch(value) else None


def add_seeds(kind, raw_items):
    if kind == "douyin":
        path, key, norm = DOUYIN_SEEDS, "urls", normalize_douyin
    elif kind == "haokan":
        path, key, norm = HAOKAN_SEEDS, "vids", normalize_haokan
    elif kind == "netease":
        path, key, norm = NETEASE_SEEDS, "vcodes", normalize_netease
    elif kind == "yicai":
        path, key, norm = YICAI_SEEDS, "ids", normalize_yicai
    else:
        raise ValueError(f"不支持的种子类型: {kind}")

    data = _load(path, key)
    existing = list(data.get(key, []))
    existing_ids = set()
    for entry in existing:
        normalized = norm(str(entry))
        if normalized:
            existing_ids.add(normalized)

    added, skipped, invalid = [], 0, 0
    for raw in raw_items:
        v = norm(raw)
        if not v:
            invalid += 1
            continue
        if v in existing_ids:
            skipped += 1
            continue
        existing_ids.add(v)
        existing.append(v)
        added.append(v)

    data[key] = existing
    total = _save(path, data, key)
    return {"added": added, "added_count": len(added), "skipped": skipped,
            "invalid": invalid, "total": total, "file": path.name}


def archive_seeds(config, base=None, *, profile=None):
    """Yield distinct, documented public video identities for catalogue intake."""
    hosts = {
        'youtube_video': ('www.youtube.com',),
        'xueqiu_video': ('xueqiu.com',),
        'sina_video': ('video.sina.com.cn', 'finance.sina.com.cn', 'k.sina.com.cn'),
        'cctv_video': ('tv.cctv.com',),
        'stcn_video': ('www.stcn.com',),
        '21jingji_video': ('m.21jingji.com',),
        'nbd_video': ('www.nbd.com.cn',),
        'thepaper_video': ('www.thepaper.cn', 'm.thepaper.cn'),
    }
    from urllib.parse import urlsplit
    seen = set()
    rows = list(config.get('seeds', []))
    if config.get('archive_file') == 'public_video_seeds.json':
        rows.extend(_load(Path(base or BASE) / 'public_video_seeds.json', 'seeds')['seeds'])
    for row in rows:
        page = urlsplit(row.get('url', ''))
        key = row.get('source'), row.get('media_id')
        if key[0] == 'sina_video' and page.netloc == 'k.sina.com.cn' and not (
                re.fullmatch(r'https://k[.]sina[.]com[.]cn/article_[0-9]+_m[0-9a-z]+[.]html', row['url'])
                and re.fullmatch(r'[0-9]{6,13}', key[1] or '') and row.get('id') == key[1]
                and row.get('evidence') == 'sina_public_player_video_id_title_duration_v1'):
            continue
        if key[0] == 'youtube_video' and not (
                re.fullmatch(r'[A-Za-z0-9_-]{11}', key[1] or '')
                and row.get('id') == key[1]
                and row['url'] == 'https://www.youtube.com/watch?v=' + key[1]
                and row.get('evidence') == 'youtube_public_watch_videoDetails_v1'):
            continue
        if key[0] == 'xueqiu_video' and not (
                re.fullmatch(r'[0-9]{15,25}', key[1] or '')
                and row.get('id') == key[1] and re.fullmatch(
                    r'https://xueqiu[.]com/vod/' + key[1] + r'/[0-9]{6,16}', row['url'])
                and row.get('evidence') == 'xueqiu_public_vod_info_v1'):
            continue
        duration = row.get('duration_sec')
        if (page.scheme != 'https' or page.netloc not in hosts.get(key[0], ())
                or not page.path.strip('/') or row.get('metadata_verified') is not True
                or not row.get('evidence') or not row.get('author') or not row.get('id')
                or row.get('source_role') != 'catalog_only' or row.get('direct_dispatch') is not False
                or (row.get('profile') != profile.id or not profile.title_allowed(row.get('title','')) if profile else '林园' not in row.get('title', '')) or type(duration) not in (float, int)
                or not 20 <= duration <= 5400 or not re.fullmatch(r'[\w.-]{5,150}', key[1] or '')
                or key in seen):
            continue
        seen.add(key)
        yield row


def publisher_counts(configs, base=None, *, profile=None):
    """Count only independently identified publisher videos, never feed URLs."""
    providers = {
        'p5w_video': ('p5w', r'https://www\.p5w\.net/v/ip/typyq/20\d{4}/t20\d{6}_\d+\.htm',
                      r'[0-9a-f]{32}\.m3u8', 'p5w_page_videoUrl_finite_public_hls_v1'),
        'tencent_live': ('tencent', r'https://news\.qq\.com/rain/a/\d{8}V\w+',
                         r'[a-zA-Z0-9]{11}', 'tencent_getWebVideo_exact_article_vid'),
    }
    roots = {}
    for config in configs:
        if config.get('type') == 'publisher_catalog':
            for row in archive_seeds(config, base, **(dict(profile=profile) if profile else {})):
                roots.setdefault(row['source'].removesuffix('_video'), set()).add(row['media_id'])
            continue
        if profile or config.get('type') not in providers:
            continue
        name, page, media, evidence = providers[config['type']]
        for seed in config.get('seeds', []):
            duration = seed.get('duration_sec')
            if (seed.get('metadata_verified') is True and seed.get('evidence') == evidence
                    and seed.get('source_role') != 'reference' and '林园' in seed.get('title', '')
                    and type(duration) in (int, float) and 20 <= duration <= 5400
                    and re.fullmatch(page, seed.get('url', ''))
                    and re.fullmatch(media, seed.get('media_id', ''))):
                roots.setdefault(name, set()).add(seed['media_id'])
    return {name: len(ids) for name, ids in roots.items()}


def stats():
    out = {}
    for kind, path, key in (("douyin", DOUYIN_SEEDS, "urls"),
                            ("haokan", HAOKAN_SEEDS, "vids"),
                            ("netease", NETEASE_SEEDS, "vcodes"),
                            ("yicai", YICAI_SEEDS, "ids"),
                            ("weibo", WEIBO_SEEDS, "urls")):
        d = _load(path, key)
        values = d.get(key, [])
        if kind == 'weibo':
            values = [re.search(r'/(\d{10,25})/?$', value)[1] for value in values]
        out[kind] = {"count": len(set(values)), "updated_at": d.get("updated_at", "")}
    roots = set()
    config_path = BASE / 'monitor_v2_config.json'
    if config_path.exists():
        configs = json.loads(config_path.read_text())
        for name, count in publisher_counts(configs).items():
            out[name] = dict(count=count, updated_at='')
        for config in configs:
            if config.get('type') not in {'bilibili_collection', 'bilibili_series'}:
                continue
            roots.update(seed['bvid'] for seed in config.get('seeds', []))
            if config.get('seeds_file'):
                roots.update(seed['bvid'] for seed in json.loads(
                    (BASE / config['seeds_file']).read_text())['seeds'])
    out['bilibili'] = dict(count=len(roots), updated_at='')
    return out


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    cmd = sys.argv[1]
    args = sys.argv[2:]

    if cmd == "stats":
        counts = stats()
        for k, v in counts.items():
            print(f"{k:8} {v['count']:3} 个种子   更新于 {v['updated_at']}")
        print(f"合计 {sum(v['count'] for v in counts.values())} 个独立视频种子（不含竞品参考和合集分P）")
        return 0

    if cmd in ("add-douyin", "add-haokan", "add-netease", "add-yicai"):
        kind = cmd.removeprefix("add-")
        if args and args[0] == "--stdin":
            items = [ln for ln in sys.stdin.read().splitlines() if ln.strip()]
        else:
            items = args
        if not items:
            print("没有输入任何种子", file=sys.stderr)
            return 1
        r = add_seeds(kind, items)
        print(f"[{kind}] 新增 {r['added_count']}，重复跳过 {r['skipped']}，"
              f"无效 {r['invalid']}，当前共 {r['total']} 个 → {r['file']}")
        for a in r["added"]:
            print("  +", a)
        return 0

    print(f"未知命令: {cmd}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
