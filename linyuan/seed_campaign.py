"""Read-only seed census and live metadata research; never approves media."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3

import monitor_v2 as monitor
from source_catalogue_duration import eligible_duration

BASE = Path(__file__).resolve().parent
BVID = re.compile(r'^BV[0-9A-Za-z]{10}$')
NO_MEDIA = re.compile(r'纯音频|纯录音|会议录音|音频版|录音版|文字版|图文|张海辉|'
    r'解读|解说|点评|人物记|林园群|林园长|红枫林园|林园酒店|虎林园|园林|'
    r'林园[”】]?大?弟子[”】]?(?:余军|：|:)|护林员之路|林园完成度|观林园电梯|#观林园(?:\s|#|$)|'
    r'【价值事务所】【张坤[^】]{0,55}林园\s*但斌|林园[”"]?将在.{0,20}独家路演直播|观点文字整理|'
    r'林园烧烤|锐评(?:股神)?林园|林园的最爱.{0,30}价值事务所|'
    r'侏罗纪公园.{0,24}重振林园|大连.{0,32}拿地.{0,32}美林园|'
    r'林园·(?:四角亭|篮球场|(?:林间|[东南西北]侧)步道)|大型纪录片.{0,12}林园传奇.{0,12}麦克阿瑟|皓林园|路演直播来袭|路演十大观点总结|阁林园|七宝林园|烈士林园|云中林园|女守林园|林园贷款供他出国|百万爱情宝贝|马天宇.{0,15}林园|演员林园|'
    r'林园[”】]?亲传大?弟子[，,：: ]*余军|重组大牛.{0,28}林园.{0,8}全仓梭哈|'
    r'林园(?:好友|朋友|徒弟|粉丝)|林园与散户乙')


def census(base=BASE, *, profile=None):
    """Count unique parent videos, not collection parts or reference videos."""
    counts = {}
    for kind, filename, key in (
        ('douyin', 'douyin_seeds.json', 'urls'),
        ('haokan', 'haokan_seeds.json', 'vids'),
        ('netease', 'netease_seeds.json', 'vcodes'),
        ('yicai', 'yicai_seeds.json', 'ids'),
        ('weibo', 'weibo_seeds.json', 'urls'),
    ):
        data = json.loads((base / filename).read_text())
        values = data[key]
        if kind == 'weibo':
            values = [re.search(r'/(\d{10,25})/?$', value)[1] for value in values]
        counts[kind] = len(set(values))
    roots = set()
    from seed_manager import publisher_counts
    configs = json.loads((base / 'monitor_v2_config.json').read_text())
    counts.update(publisher_counts(configs, base, **(dict(profile=profile) if profile else {})))
    for config in configs:
        if config['type'] not in {'bilibili_collection', 'bilibili_series'}:
            continue
        roots.update(s['bvid'] for s in config.get('seeds', []))
        path = base / config.get('seeds_file', 'bilibili_seeds.json')
        if config.get('seeds_file') and path.exists():
            roots.update(s['bvid'] for s in json.loads(path.read_text())['seeds'])
    counts['bilibili'] = len(roots)
    return dict(counts=counts, total=sum(counts.values()),
                reference_only=len(json.loads((base / 'up_videos.json').read_text())),
                counting_policy='unique_parent_video_id_not_parts_or_search_queries')


def catalog_candidates(db=BASE / 'monitor_v2.db'):
    from fc import index as fc
    candidates = {}
    with sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True) as conn:
        conn.row_factory = sqlite3.Row
        for record in conn.execute('SELECT * FROM items ORDER BY publish_time DESC'):
            row = dict(record)
            if row['source'] not in {'bilibili_search', 'reference_origin_search', 'bilibili_collection'}:
                continue
            extra = json.loads(row['extra'] or '{}')
            bvid = extra.get('bvid', '')
            if not BVID.fullmatch(bvid) or bvid in candidates:
                continue
            if row['author'] in {'', '园园滚雪球', '园来滚雪球', '账号已注销', '已注销'}:
                continue
            if not eligible_duration(monitor.duration_seconds(extra.get('duration'))):
                continue
            title = row['title'] or ''
            if not fc.item_has_target_speaker(row, extra) or fc.NOISE.search(title) or NO_MEDIA.search(title):
                continue
            if fc.CLIP_TITLE_PAT.search(title) and not fc.FULL_TITLE_PAT.search(title):
                continue
            if extra.get('direct_dispatch') is False or extra.get('source_role') == 'reference':
                continue
            candidates[bvid] = dict(bvid=bvid, discovery='historical_catalog_revalidated',
                catalog_id=row['id'], catalog_title=title, catalog_author=row['author'])
    return list(candidates.values())


def metadata_session():
    """One normal browser session for the whole bounded metadata pass.

    Initialise before the first request, never switch endpoints or identities
    after a restriction. Existing provider cooldowns remain authoritative.
    """
    session = None
    def fetch(url, referer=None, ua=None, timeout=25):
        nonlocal session
        import urllib.request
        from urllib.parse import urlsplit
        if urlsplit(url).scheme != 'https' or urlsplit(url).hostname != 'api.bilibili.com':
            raise ValueError('Metadata session only supports the official HTTPS API')
        if session is None:
            from ci_fetch_bilibili import opener
            session = opener()
        request = urllib.request.Request(url, headers={
            'Referer': referer or 'https://www.bilibili.com/',
            'Accept': 'application/json'})
        with session.open(request, timeout=timeout) as response:
            return response.read().decode('utf-8')
    return fetch


def verify_seed(candidate, fetch=monitor.http_get, *, series_leads=None, profile=None):
    from fc import index as fc
    bvid = candidate['bvid']
    observation={}
    try:
        payload = json.loads(fetch('https://api.bilibili.com/x/web-interface/view?bvid=' + bvid,
                                  referer='https://www.bilibili.com/', timeout=12))
        if type(payload.get('code')) is int:observation['api_code']=payload['code']
        data = payload.get('data')
        if payload.get('code') != 0 or not isinstance(data, dict) or data.get('bvid') != bvid:
            raise ValueError('exact video metadata unavailable')
        title = data.get('title') or ''
        author = (data.get('owner') or {}).get('name') or ''
        if (not profile.title_allowed(title) if profile else ('林园' not in title or fc.NOISE.search(title) or fc.AI_NOISE.search(title)
                or monitor.YicaiVideoSource.NOISE.search(title) or NO_MEDIA.search(title))):
            raise ValueError('unrelated or non-live title')
        if (not profile.author_allowed(author, (data.get('owner') or {}).get('mid')) if profile else (author in {'', '园园滚雪球', '园来滚雪球', '账号已注销', '已注销'}
                or (data.get('owner') or {}).get('mid') in {1700344493, 275211725})):
            raise ValueError('unknown, reference-only or self publisher')
        source_pages = data.get('pages') or []
        pages = [dict(page=int(p['page']), cid=int(p['cid']),
                      duration=monitor.duration_seconds(p.get('duration')), title=p.get('part', ''))
                 for p in source_pages
                 if eligible_duration(monitor.duration_seconds(p.get('duration')), len(source_pages))
                 and not (profile.non_media(p.get('part') or '') if profile else NO_MEDIA.search(p.get('part') or ''))]
        if not pages or any(p['page'] < 1 or p['cid'] < 1 for p in pages):
            raise ValueError('no eligible real video pages')
        no_reprint = (data.get('rights') or {}).get('no_reprint')
        target_evidence = profile.speaker_title_hint(title) if profile else fc.title_has_target_speaker(title)
        dispatch = profile is None and no_reprint != 1 and target_evidence
        if series_leads is not None and data.get('ugc_season'):
            from bilibili_series import episode_items
            try:
                episodes = episode_items(data, monitor.duration_seconds, monitor.source_publish_time, **(dict(profile=profile) if profile else {}))
            except (AttributeError, TypeError, ValueError, OverflowError):
                # A malformed optional playlist must not invalidate the exact parent.
                episodes = []
            for episode in episodes:
                info = json.loads(episode['extra'])
                other = info['bvid']
                if other != bvid:
                    series_leads.setdefault(other, dict(bvid=other, discovery='uploader_series',
                        catalog_title=episode['title'], catalog_author=episode['author'],
                        catalog_duration=info['duration']))
        return dict(candidate, status='verified_metadata', title=title, observed_author=author,
            owner_mid=(data.get('owner') or {}).get('mid'),
            url='https://www.bilibili.com/video/' + bvid,
            published_at=monitor.source_publish_time(data.get('pubdate')),
            metadata_provenance='bilibili_view_exact_id_author_pages',
            checked_at=datetime.now(timezone.utc).isoformat(), pages=pages,
            media_verified=False, editorial_approved=False, rights_status='not_determined',
            origin_role='repost_or_lead', no_reprint=no_reprint,
            target_speaker_title_evidence=target_evidence,
            source_role='mother_candidate' if dispatch else 'catalog_only',
            direct_dispatch=dispatch)
    except Exception as exc:
        if type(getattr(exc,'code',None)) is int:observation['http_status']=exc.code
        # Static reason codes only: do not serialize arbitrary exception text,
        # signed URLs, headers or credentials from the configured session.
        reasons={'exact video metadata unavailable':'exact_metadata_unavailable',
            'unrelated or non-live title':'unrelated_or_non_live_title',
            'unknown, reference-only or self publisher':'ineligible_publisher',
            'no eligible real video pages':'no_eligible_video_pages'}
        if isinstance(exc,ValueError) and str(exc) in reasons:
            observation['rejection_reason']=reasons[str(exc)]
        return dict(**candidate, status='not_verified', error=type(exc).__name__,**observation)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('--census', action='store_true')
    parser.add_argument('--web-leads', type=Path)
    parser.add_argument('--workers', type=int, default=3)
    args = parser.parse_args()
    if args.census:
        print(json.dumps(census(), ensure_ascii=False))
        return
    candidates = catalog_candidates()
    if args.web_leads:
        web = json.loads(args.web_leads.read_text())
        candidates = list({c['bvid']: c for c in candidates + web}.values())
    report = dict(baseline=census(), counting_policy='distinct_parent_bvid',
                  accepted_mp4_count=0, production_dispatch=False)
    if args.verify:
        with ThreadPoolExecutor(max_workers=min(4, max(1, args.workers))) as executor:
            rows = list(executor.map(verify_seed, candidates))
        report.update(verified=[r for r in rows if r['status'] == 'verified_metadata'],
                      rejected=[r for r in rows if r['status'] != 'verified_metadata'])
    else:
        report['candidates'] = candidates
    print(json.dumps(report, ensure_ascii=False, separators=(',', ':')))


if __name__ == '__main__':
    main()
