"""Bounded, resumable seed growth. Metadata is never accepted media or rights."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import sqlite3
import time

import monitor_v2 as monitor
from seed_campaign import BASE, BVID, NO_MEDIA, census, verify_seed
from seed_scan import rotating_batch
from source_catalogue_duration import eligible_duration
import inventory_targets

from source_profile import load_source_profile, require_review_workspace

_DEFAULT_PROFILE = load_source_profile('linyuan')
QUERIES = _DEFAULT_PROFILE.queries
LONG_QUERIES = _DEFAULT_PROFILE.long_queries
ARCHIVE_QUERIES = _DEFAULT_PROFILE.archive_queries
INTERVIEW_QUERIES = _DEFAULT_PROFILE.interview_queries
BROAD_ARCHIVE_QUERIES = _DEFAULT_PROFILE.broad_archive_queries


def archive_batch(path, state, limit, *, broaden=False, profile=None):
    """Reserve up to one in three archive slots for a productive next page."""
    archive = profile.archive_queries if profile else ARCHIVE_QUERIES
    breadth = profile.broad_archive_queries if profile else BROAD_ARCHIVE_QUERIES
    ordinary = rotating_batch('archive_queries', archive, path, limit, state=state)
    broad = rotating_batch('broad_archive_queries', breadth, path, limit, state=state)
    queue = state.setdefault('archive_followups', [])
    prior = list(queue)
    used = set()
    for index in range(limit):
        query = None
        if index % 3 == 2:
            while prior:
                candidate = prior.pop(0)
                if candidate in archive + breadth and candidate in queue and candidate not in used:
                    query = candidate
                    queue.remove(candidate)
                    break
        if query is None and broaden and index % 3 == 1:
            query = next((q for q in broad if q not in used), None)
        if query is None:
            query = next((q for q in ordinary if q not in used), None)
        if query is None:
            return
        used.add(query)
        yield query


def discovery_queries(path, prefer_long=False, state=None, *, profile=None):
    """Keep six search pages, but don't starve the broader discovery catalogue.

    A T shortage used to pin every query to the small long-only list forever.
    Reserve two queries for long mothers and one for the remaining themes,
    years and programme names. This changes discovery only, not admission.
    """
    general = profile.queries if profile else QUERIES
    long = profile.long_queries if profile else LONG_QUERIES
    if not prefer_long:
        yield from rotating_batch('queries',general,path,3,state=state)
        return
    breadth=[query for query in general if query not in long]
    yield from rotating_batch('long_queries',long,path,2 if breadth else 3,state=state)
    if breadth:
        yield from rotating_batch('breadth_queries',breadth,path,1,state=state)


def discovery_exclusion(lead, *, profile=None):
    """Save exact-lookup slots, never infer approval from discovery metadata.

    Missing uploader/title can still be resolved by the exact lookup. Known
    ineligible metadata cannot spend that budget until a fresh discovery
    supplies a different author/title; durable leads remain in the queue.
    """
    author=lead.get('catalog_author')
    if profile is not None:
        if author and author in profile.excluded_authors:
            return 'ineligible_author'
        if lead.get('catalog_title') and not profile.title_allowed(lead['catalog_title']):
            return 'unrelated_or_non_live_title'
        return None
    if isinstance(author,str) and author.strip() in {'园园滚雪球','园来滚雪球','账号已注销','已注销'}:
        return 'ineligible_author'
    title=lead.get('catalog_title')
    if isinstance(title,str) and title:
        from fc import index as fc
        if ('林园' not in title or fc.NOISE.search(title) or fc.AI_NOISE.search(title)
                or monitor.YicaiVideoSource.NOISE.search(title) or NO_MEDIA.search(title)):
            return 'unrelated_or_non_live_title'
    return None


def concentrated_queue(ready, budget):
    # A few other publishers must not hide a dominant playlist. Unknown
    # uploader names are not evidence that two videos share a publisher.
    if budget < 8 or len(ready) * 2 < budget:
        return False
    counts = Counter(r['catalog_author'] for r in ready if r.get('catalog_author'))
    return max(counts.values(), default=0) * 3 >= len(ready) * 2


def restricted_history(seeds):
    """Scheduling hint only. Every result still needs its own rights check."""
    counts = Counter()
    denied = Counter()
    for seed in seeds:
        author = seed.get('observed_author')
        flag = seed.get('no_reprint')
        if not author or type(flag) is not int or flag not in (0, 1):
            continue
        counts[author] += 1
        denied[author] += flag
    return {name for name, total in counts.items() if total >= 20 and denied[name] >= .9 * total}


def uploader_queries(seeds):
    """Search by prior title evidence, never inherit a video's permissions."""
    authors = Counter()
    for row in seeds:
        name = row.get('observed_author')
        if (not name or not re.fullmatch(r'[A-Za-z0-9一-鿿_-]{2,24}', name)
                or name in {'园园滚雪球','园来滚雪球','账号已注销','已注销'}
                or row.get('owner_mid') in {1700344493,275211725}
                or row.get('metadata_provenance') != 'bilibili_view_exact_id_author_pages'
                or row.get('no_reprint') != 0 or row.get('direct_dispatch') is not True
                or row.get('reuse_hold_reason')):
            continue
        authors[name] += 1
    return ['林园 ' + name for name,count in authors.most_common() if count >= 5]


def long_uploader_queries(seeds):
    """Use past interview metadata for discovery, never for admission."""
    history = [s for s in seeds if any(1200 <= (p.get('duration') or 0) <= 5400
                                        for p in s.get('pages', []))]
    return uploader_queries(history)


def series_anchors(seeds, roots, *, short=False):
    """Round-robin across uploaders within a single duration lane."""
    from collections import defaultdict
    grouped = defaultdict(list)
    for row in seeds:
        bvid = row.get('bvid')
        if (not bvid or bvid not in roots or not BVID.fullmatch(bvid)
                or row.get('direct_dispatch') is not True or row.get('no_reprint') != 0
                or row.get('reuse_hold_reason') or not row.get('observed_author')
                or row.get('source_role') != 'mother_candidate'
                or row.get('metadata_provenance') != 'bilibili_view_exact_id_author_pages'
                or row.get('owner_mid') in {1700344493,275211725}):
            continue
        duration = max((p.get('duration') or 0 for p in row.get('pages', [])), default=0)
        if type(duration) not in (int,float) or not 20 <= duration <= 5400:
            continue
        if short != (duration < 1200):
            continue
        anchor = dict(bvid=bvid, catalog_author=row['observed_author'], catalog_title=row.get('title'),
                      catalog_duration=duration, discovery='series_anchor')
        if not discovery_exclusion(anchor):
            grouped[row['observed_author']].append(anchor)
    return [row for _,_,row in sorted((index, author, item)
            for author, group in grouped.items() for index, item in enumerate(group))]


def rotating_anchors(seeds, roots, path, prefer_long, covered=None, *, budget=12):
    """Borrow unused exact checks only. Advance a cursor only on consumption."""
    scan = json.loads(path.read_text()) if path.exists() else {}
    # A successful series is a search hint only. Each new episode still
    # requires its own metadata, uploader, rights and title checks.
    owners = {r['bvid']:r.get('owner_mid') for r in seeds if r.get('bvid') in roots}
    successful = {r['bvid'] for r in seeds if r.get('bvid') in roots
                  and r.get('discovery') == 'uploader_series'
                  and r.get('metadata_provenance') == 'bilibili_view_exact_id_author_pages'
                  and r.get('direct_dispatch') is True and r.get('no_reprint') == 0
                  and not r.get('reuse_hold_reason') and type(r.get('owner_mid')) is int
                  and r['owner_mid'] > 0}
    counts = Counter(owners[bvid] for bvid in successful)
    sent, represented = set(), set()

    def lane(short):
        from batch_delivery import write_json
        name = 'series_anchor_short' if short else 'series_anchor'
        items = series_anchors(seeds, roots, short=short)
        proven = [r for r in items if counts[owners[r['bvid']]] >= 2]

        def candidates(cursor, rows, priority=False):
            for row in rotating_batch(cursor, rows, None, len(rows), key=lambda r:r['bvid'], state=scan):
                bvid = row['bvid']
                if bvid in sent or (covered and bvid in covered):
                    continue
                if priority and owners[bvid] in represented:
                    continue
                yield row

        regular = candidates(name, items)
        priority = candidates(name + '_proven', proven, True)
        # Reserve at least three of every four slots for the existing
        # rotation. Fall back immediately if no new publisher qualifies.
        for index in range(len(items)):
            item = next(priority, None) if index % 4 == 2 else None
            if item is None:
                item = next(regular, None)
            if item is None:
                break
            sent.add(item['bvid'])
            represented.add(owners[item['bvid']])
            path.parent.mkdir(parents=True, exist_ok=True)
            write_json(path, scan)
            yield item
    from itertools import islice
    long, short = lane(False), lane(True)
    def probes():
        # Keep the original long-first allocation for six probes per lane. Then
        # borrow unused slots, skipping siblings discovered by earlier probes.
        if prefer_long:
            yield from islice(long, 6)
            yield from islice(short, 6)
        while True:
            found = False
            for group in (long, short):
                record = next(group, None)
                if record is not None:
                    found = True
                    yield record
            if not found:
                return
    yield from islice(probes(), max(0, min(64, budget)))


def distinct_footage_order(rows, previous):
    """Soft scheduling hint only. Same length is not proof of a duplicate."""
    seen = set(previous)
    rank = Counter()
    fresh, similar = [], []
    for row in rows:
        author = row.get('catalog_author')
        duration = monitor.duration_seconds(row.get('catalog_duration'))
        key = (author, duration)
        # Short highlights routinely share a round runtime.
        if author and duration and duration >= 1200 and key in seen:
            similar.append(row)
            continue
        seen.add(key)
        rank[author] += 1
        fresh.append((rank[author], row))
    return [row for _, row in sorted(fresh, key=lambda pair: pair[0])], similar


def verification_batch(candidates,path,limit,prefer_long=False,restricted=(),previous=()):
    """Reserve existing verification slots for long needs, retaining short news."""
    def select(name, rows, count):
        fresh, similar = distinct_footage_order(rows, previous)
        if not fresh or not similar or count >= len(rows):
            yield from rotating_batch(name, fresh + similar, path, count, key=lambda r:r['bvid'])
            return
        # Preserve occasional checks for matching runtimes and lend unused
        # capacity in both directions. Separate cursors prevent starvation.
        first = min(len(fresh), max(count - count//8, count - len(similar)))
        yield from rotating_batch(name, fresh, path, first, key=lambda r:r['bvid'])
        if count > first:
            yield from rotating_batch(name+'_same_runtime', similar, path, count-first, key=lambda r:r['bvid'])
    if not prefer_long and not restricted:
        yield from select('parents', candidates, limit)
        return
    long=[r for r in candidates if 1200<=float(r.get('catalog_duration') or 0)<=5400]
    other=[r for r in candidates if not 1200<=float(r.get('catalog_duration') or 0)<=5400]
    other_count=min(len(other),limit//4)
    long_count=min(len(long),limit-other_count)
    other_count=min(len(other),limit-long_count)
    lanes = [('long_parents',long,long_count),('other_parents',other,other_count)]
    if not prefer_long:
        lanes = [('parents',candidates,min(limit,len(candidates)))]
    for name,rows,count in lanes:
        if not count:
            continue
        # Preserve both duration lanes. Where prior metadata is overwhelmingly
        # no-reprint, keep a quarter for those uploaders and lend unused slots.
        regular = [r for r in rows if r.get('catalog_author') not in restricted]
        low = [r for r in rows if r.get('catalog_author') in restricted]
        if not regular or not low or count < 4:
            yield from select(name, rows, count)
            continue
        first = min(len(regular), max(count - count // 4, count - len(low)))
        yield from select(name, regular, first)
        if count > first:
            yield from select(name+'_restricted_history', low, count-first)


def existing_roots(base):
    roots = set()
    for config in json.loads((base / 'monitor_v2_config.json').read_text()):
        if config.get('type') not in {'bilibili_collection', 'bilibili_series'}:
            continue
        roots.update(s['bvid'] for s in config.get('seeds', []))
        if config.get('seeds_file'):
            roots.update(s['bvid'] for s in json.loads((base / config['seeds_file']).read_text())['seeds'])
    return roots


def catalog_leads(db, *, profile=None):
    """Unapproved archive leads; includes historical programme titles, not rivals."""
    rows = {}
    with sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True) as conn:
        conn.row_factory = sqlite3.Row
        for row in conn.execute('SELECT * FROM items ORDER BY publish_time DESC'):
            if row['source'] not in {'bilibili_search', 'reference_origin_search',
                                      'bilibili_collection', 'bilibili_series'}:
                continue
            extra = json.loads(row['extra'] or '{}')
            bvid = extra.get('bvid', '')
            if (not BVID.fullmatch(bvid) or (not profile.title_allowed(row['title']) if profile else ('林园' not in row['title'] or NO_MEDIA.search(row['title'])))
                    or (not profile.author_allowed(row['author']) if profile else row['author'] in {'', '园园滚雪球', '园来滚雪球', '账号已注销', '已注销'})
                    or extra.get('source_role') == 'reference'):
                continue
            duration = monitor.duration_seconds(extra.get('duration'))
            if not eligible_duration(duration):
                continue
            lead = dict(bvid=bvid, discovery='historical_catalog_revalidated',
                catalog_title=row['title'], catalog_author=row['author'], catalog_duration=duration)
            if (discovery_exclusion(lead, profile=profile) if profile else discovery_exclusion(lead)):
                continue
            if duration > rows.get(bvid, {}).get('catalog_duration', 0):
                rows[bvid] = lead
    return sorted(rows.values(), key=lambda r: (-r['catalog_duration'], r['bvid']))


def single_video_hint(entry):
    # Never collapse episodes of a multi-part parent or match generic titles.
    pages = entry.get('pages') or []
    if len(pages) != 1:
        return None
    duration = pages[0].get('duration')
    title = re.sub(r'[\W_]+', '', entry.get('title') or '')
    if len(title) >= 12 and '林园' in title and type(duration) is int and duration >= 20:
        return (title, duration)
    return None


def admit_verified(seed_data, rows, existing, limit):
    """Exact parent dedup; never promote metadata into media/editorial approval."""
    seen = {key for record in seed_data['seeds'] if (key := single_video_hint(record))}
    added = []
    for row in rows:
        if len(added) >= max(0, limit):
            break
        bvid = row.get('bvid', '')
        if (row.get('status') != 'verified_metadata' or not BVID.fullmatch(bvid)
                or bvid in existing or NO_MEDIA.search(row.get('title') or '')
                or row.get('owner_mid') in {1700344493, 275211725}
                or row.get('observed_author') in {'', '园园滚雪球', '园来滚雪球', '账号已注销', '已注销'}):
            continue
        entry = {key: row[key] for key in ('bvid', 'title', 'observed_author', 'owner_mid',
            'url', 'published_at', 'metadata_provenance', 'checked_at', 'pages', 'no_reprint',
            'discovery', 'rights_status', 'origin_role') if key in row}
        from fc import index as fc
        if fc.NOISE.search(entry['title']) or fc.AI_NOISE.search(entry['title']):
            continue
        evidence = fc.title_has_target_speaker(entry['title'])
        from source_admission_guard import restriction
        hold = restriction(entry.get('url') or 'https://www.bilibili.com/video/'+bvid, [])
        # A matching date/title is a lead, not audio identity proof or reuse
        # permission. Keep possible copies of the restricted 15 Oct roadshow
        # in the catalogue until origin/permission checks resolve them.
        programme_hint = (re.search(r'2026[-./年]?10[-./月]?15',entry['title'])
            or str(row.get('published_at') or '').startswith('2026-10')
            and re.search(r'10[./月]15',entry['title']))
        if programme_hint:
            hold = hold or 'restricted_20261015_programme_match_pending'
        dispatch = row.get('no_reprint') != 1 and evidence and not hold
        entry.update(media_verified=False, editorial_approved=False,
            target_speaker_title_evidence=evidence,
            source_role='mother_candidate' if dispatch else 'catalog_only',
            direct_dispatch=dispatch)
        if hold:
            entry['reuse_hold_reason'] = hold
        # A title date is only an uploader clue. Do not infer filming from upload.
        match = re.search(r'(?<!\d)(20\d{2})[-./年](\d{1,2})[-./月](\d{1,2})(?:日)?(?!\d)', entry['title'])
        if match:
            from datetime import date
            try:
                entry['content_date_hint'] = date(*map(int, match.groups())).isoformat()
                entry['content_date_hint_provenance'] = 'uploader_title_unverified'
            except ValueError:
                pass
        key = single_video_hint(entry)
        if key and key in seen:
            # Metadata is only a similarity hint. Retain the entire record for review.
            seed_data.setdefault('quarantined_possible_reposts', []).append(
                dict(entry, direct_dispatch=False, source_role='catalog_only'))
            existing.add(bvid)
            continue
        if key:
            seen.add(key)
        seed_data['seeds'].append(entry)
        existing.add(bvid)
        added.append(entry)
    return added


def pending_leads(path, *, profile=None):
    """Unverified discovery work survives a batch; it never enters census."""
    if not path.exists():
        return {}
    data = json.loads(path.read_text())
    if data.get('version') != 1 or not isinstance(data.get('leads'), list):
        raise ValueError('Invalid pending seed discovery queue')
    return {r['bvid']: r for r in data['leads'] if isinstance(r, dict)
            and BVID.fullmatch(str(r.get('bvid', '')))
            and (eligible_duration(monitor.duration_seconds(r.get('catalog_duration')))
                 or (r.get('discovery') == 'indexed_public_video'
                     and r.get('catalog_duration') is None
                     and isinstance(r.get('catalog_title'), str)
                     and (profile.title_allowed(r['catalog_title']) and not discovery_exclusion(r, profile=profile) if profile else '林园' in r['catalog_title'] and not discovery_exclusion(r))))}


def save_pending_leads(path, leads):
    from batch_delivery import write_json
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path, dict(version=1, counting_policy='unverified_not_seed_or_stock',
                         leads=list(leads.values())))


def pause_provider(state, observation):
    from batch_delivery import write_json
    scan = json.loads(state.read_text()) if state.exists() else {}
    cooldown = dict(until=time.time()+3600,reason='provider_restricted',
        http_status=observation.get('http_status'),api_code=observation.get('api_code'))
    scan['verification_cooldown'] = cooldown
    state.parent.mkdir(parents=True,exist_ok=True)
    write_json(state,scan)
    return cooldown


def long_replenishment_budget(base):
    """Catalogue target is a floor; a proven T shortage gets a bounded refill."""
    from datetime import datetime, timezone, timedelta
    from fc import index as fc
    try:
        state=json.loads((base/'.automation/fc_state.json').read_text())
        inventory=json.loads((base/'.automation/source_inventory.json').read_text())
        stock=fc.source_inventory(state,inventory)
        admission=inventory['source_admission']
        seeds=json.loads((base/'bilibili_seeds.json').read_text())['seeds']
    except (OSError,ValueError,KeyError,TypeError):return 0
    if not stock['inventory_fresh'] or not fc.experiment.production_preparing():return 0
    # Extra discovery beyond the source catalogue goal follows the same
    # verified field deficit as admission. It cannot mint verified inventory.
    week=stock.get('week_reserve')
    if week and not week['priority_shortfall']:return 0
    ready=stock.get('experiment_ready') or {}
    target=(inventory_targets.TREATMENT_TARGET if 'ordinary_ready' in stock else 4)
    minimum_wide=(inventory_targets.TREATMENT_MIN_LANDSCAPE if 'ordinary_ready' in stock else 2)
    if not week and int(ready.get('landscape') or 0)>=minimum_wide and sum(ready.values())>=target:return 0
    if not isinstance(admission.get('candidates'),list):return 0
    available=sum(fc.experiment.long_candidate(dict(extra=dict(duration=row.get('duration_sec'))))
                  for row in admission['candidates'])
    if available>=6:return 0
    day=datetime.fromtimestamp(time.time(),timezone(timedelta(hours=8))).date().isoformat()
    added=sum(e.get('long_replenishment_added_on')==day for e in seeds)
    return min(4,max(0,8-added))


def admit_review_metadata(seed_data, rows, existing, limit, profile):
    added = []
    for row in rows:
        if len(added) >= limit:
            break
        bvid = row.get('bvid', '')
        if (row.get('status') != 'verified_metadata' or not BVID.fullmatch(bvid)
                or bvid in existing or not profile.title_allowed(row.get('title', ''))
                or not profile.author_allowed(row.get('observed_author'), row.get('owner_mid'))):
            continue
        # Metadata does not authorize download, identity, publication or reuse.
        entry = {key: row[key] for key in ('bvid', 'title', 'observed_author', 'owner_mid',
            'url', 'published_at', 'metadata_provenance', 'checked_at', 'pages', 'no_reprint',
            'discovery', 'target_speaker_title_evidence') if key in row}
        entry.update(profile=profile.id, media_verified=False, editorial_approved=False,
                     rights_status='not_determined', source_role='catalog_only',
                     origin_role='repost_or_lead', direct_dispatch=False)
        if row.get('no_reprint') == 1:
            entry['reuse_hold_reason'] = 'provider_no_reprint'
        seed_data['seeds'].append(entry)
        existing.add(bvid)
        added.append(entry)
    return added


def run(base=BASE, *, target=inventory_targets.SEED_TARGET, limit=48, search=True, verify=None,replenish_long=False, profile=None):
    if profile is not None:
        base = require_review_workspace(base, profile)
        if os.environ.get('BILIBILI_COOKIES'):
            raise ValueError('review profile cannot use production Bilibili cookies')
        if replenish_long:
            raise ValueError("production replenishment unavailable for review profiles")
    exclude = (lambda lead: discovery_exclusion(lead, profile=profile)) if profile else discovery_exclusion
    archive_queries = profile.archive_queries if profile else ARCHIVE_QUERIES
    broad_queries = profile.broad_archive_queries if profile else BROAD_ARCHIVE_QUERIES
    interview_queries = profile.interview_queries if profile else INTERVIEW_QUERIES
    census_options = dict(profile=profile) if profile else {}
    deadline = time.monotonic() + 210
    before = census(base, **census_options)
    roots = existing_roots(base)
    remaining = max(0, target - before['total'])
    report = dict(baseline=before, target=target, accepted_mp4_count=0,
                  rights_approved_count=0, production_dispatch=False, added_count=0,
                  errors=[], counting_policy='unique_parent_id_not_parts_or_stock')
    replenishing=remaining==0 and replenish_long
    # A growing 5000-parent directory is not a reason to postpone today's T
    # source shortage. Keep total requests fixed, choosing relevant queries
    # and independent parent cursors before reaching that catalogue target.
    prefer_long=bool(replenish_long and long_replenishment_budget(base)>0)
    if profile:
        report['profile'] = profile.id
        prefer_long = True
    report['long_discovery_priority']=prefer_long
    report['search_query_policy']='two_long_one_breadth' if prefer_long else 'three_general'
    if replenishing:
        remaining=long_replenishment_budget(base)
        limit=min(limit,12)
        report.update(long_replenishment=True,target_is_minimum=True,replenishment_budget=remaining)
    if remaining == 0:
        report['after'] = before
        return report
    state = base / '.automation/seed_growth_scan.json'
    scan = json.loads(state.read_text()) if state.exists() else {}
    cooldown = scan.get('verification_cooldown') or {}
    if cooldown.get('until', 0) > time.time():
        report.update(after=before, verification_paused=cooldown)
        return report
    data = json.loads((base / 'bilibili_seeds.json').read_text())
    # Excluded IDs block rediscovery, but never contribute to the census.
    for key in ('quarantined_non_target', 'quarantined_possible_reposts'):
        roots.update(row['bvid'] for row in data.get(key, []) if row.get('bvid'))
    from seed_campaign import metadata_session
    request = metadata_session()
    series_leads = {}
    inspect_anchors = (profile is None and verify is None and not replenishing
                       and os.environ.get('LINYUAN_SEED_ARCHIVE_SEARCH') == '1')
    # A sibling is still an unverified lead. Suppress only redundant playlist
    # probes of already catalogued videos, never an episode's exact lookup.
    now = int(time.time())
    covered = {k:v for k,v in scan.get('series_covered_until', {}).items()
               if v > now and k in roots}
    if verify is None:
        def verify(candidate):
            siblings = {}
            result = verify_seed(candidate, fetch=request,
                series_leads=None if replenishing else siblings, **(dict(profile=profile) if profile else {}))
            for key, lead in siblings.items():
                series_leads.setdefault(key, lead)
            if inspect_anchors and result.get('status') == 'verified_metadata':
                covered[candidate['bvid']] = now + 86400
                for key in siblings:
                    covered[key] = now + 86400
            return result
    pending_path = base / '.automation/seed_growth_leads.json'
    pending = {key: row for key, row in (pending_leads(pending_path, profile=profile) if profile else pending_leads(pending_path)).items() if key not in roots}
    for row in (catalog_leads(base / 'monitor_v2.db', profile=profile) if profile else catalog_leads(base / 'monitor_v2.db')):
        if row['bvid'] not in roots:
            # A cached catalogue row has no newer observation timestamp: it
            # must not clear a pending denial or reset exact-lookup budgets.
            prior = pending.get(row['bvid'], {})
            if prior.get('discovery') == 'indexed_public_video':
                # Upgrade the search snippet with actual catalogue metadata.
                # The earlier retry deadline still applies.
                pending[row['bvid']] = {**prior, **row}
            else:
                pending[row['bvid']] = {**row, **prior}
    previous = {(r.get('observed_author'), pages[0].get('duration'))
                for r in data['seeds'] if len(pages := r.get('pages') or []) == 1}
    recent = data['seeds'][-64:]
    # A short-only backlog can fill every ordinary search budget even when
    # none of the latest long videos passed the initial speaker/rights checks.
    recover_long = (profile is None and search and not prefer_long and not replenishing
                    and os.getenv('LINYUAN_SEED_ARCHIVE_SEARCH') == '1'
                    and len(recent) == 64 and not any(
                        r.get('direct_dispatch') is True and r.get('no_reprint') == 0
                        and any(1200 <= (p.get('duration') or 0) <= 5400 for p in r.get('pages', []))
                        for r in recent))
    if recover_long:
        prefer_long = True
        report.update(long_discovery_priority=True, search_query_policy='recover_long_interviews')
    discovery_excluded=Counter()
    if search:
        search_scan = json.loads(state.read_text()) if state.exists() else {}
        def initial_queries():
            if recover_long and (publishers := long_uploader_queries(data['seeds'])):
                # Replace one generic query, retain one long and one broad search.
                query = next(rotating_batch('long_uploaders', publishers, state, 1, state=search_scan))
                report['long_uploader_search'] = query
                yield query
                yield from rotating_batch('long_queries', LONG_QUERIES, state, 1, state=search_scan)
                breadth = [q for q in QUERIES if q not in LONG_QUERIES]
                yield from rotating_batch('breadth_queries', breadth or QUERIES, state, 1, state=search_scan)
            else:
                yield from discovery_queries(state, prefer_long, state=search_scan, **(dict(profile=profile) if profile else {}))
        def queries():
            for query in initial_queries():
                yield query, False
            if (profile is None and os.environ.get('LINYUAN_SEED_ARCHIVE_SEARCH') != '1') or replenishing:
                return
            archive = archive_batch(state, search_scan, min(9, len(archive_queries)) if profile else 9, broaden=len(data['seeds']) >= 500, **(dict(profile=profile) if profile else {}))
            authors = [] if profile else uploader_queries(data['seeds'])
            by_author = rotating_batch('uploader_queries', authors, state, 1, state=search_scan)
            interviews = rotating_batch('interview_queries', interview_queries, state, 3, state=search_scan)
            for extra in range(min(9, len(archive_queries))):
                if time.monotonic() >= deadline - 110:
                    break
                ready = [row for row in pending.values() if not exclude(row)
                         and float(row.get('verification_retry_after') or 0) <= time.time()]
                older = False
                budget = min(remaining, limit)
                if (extra < 2 and authors and (extra == 0 or len(ready) >= budget)
                        and concentrated_queue(ready, budget)):
                    # Borrow at most two existing slots for interviews. A
                    # partially filled queue retains its recent search slot.
                    query = next(interviews)
                    report.setdefault('diversity_searches', []).append(query)
                elif len(ready) >= budget:
                    # A full queue of short clips must not prevent long discovery.
                    # Only borrow unused archive slots, never increase exact calls.
                    long_count = sum(1200 <= float(r.get('catalog_duration') or 0) <= 5400 for r in ready)
                    if not prefer_long or extra >= 3 or long_count >= min(6, budget):
                        break
                    query = next(interviews)
                    report.setdefault('interview_searches', []).append(query)
                elif authors and extra in (1, 4):
                    query = '林园' if extra == 1 else '股神 林园'
                    report.setdefault('recent_searches', []).append(query)
                elif authors and extra == 3 and len(data['seeds']) >= 500:
                    # Borrow one general slot for older date-sorted results.
                    # Recent searches keep their independent 1–20 rotation.
                    query = next(rotating_batch('older_search_terms', ('股神 林园','林园'),
                                                state, 1, state=search_scan))
                    older = True
                    report['older_search'] = query
                elif authors and extra == 7:
                    query = next(by_author)
                    report['uploader_search'] = query
                else:
                    query = next(archive)
                time.sleep(1)
                yield query, older

        for index, (query, older) in enumerate(queries()):
            if time.monotonic() >= deadline:
                report['errors'].append(dict(stage='budget', error='time_budget_reached'))
                break
            try:
                # Bilibili buckets 3 and 2 are 30–60 and 10–30 minutes.
                # Search both within the existing page budget. Exact page
                # metadata still determines whether a lead is 20–90 minutes.
                duration_filter = (3,2)[index] if prefer_long and index<2 else None
                if query in interview_queries:
                    duration_filter = (3, 2, None)[index % 3]
                cursor_key = ('query_page_cursors' if duration_filter is None
                    else f'duration_{duration_filter}_query_page_cursors')
                latest = older or query in report.get('recent_searches', ())
                if latest:
                    cursor_key = 'older_page_cursors' if older else 'recent_page_cursors'
                depths = search_scan.setdefault(cursor_key, {})
                low, high = (21, 49) if older else (1, 19)
                first_page = depths.get(query, low)
                if type(first_page) is not int or not low <= first_page <= high or first_page % 2 == 0:
                    raise ValueError('Invalid bounded search-page cursor')
                depths[query] = first_page + 2 if first_page < high else low
                from batch_delivery import write_json
                write_json(state, search_scan)
                label = query + ' [older]' if older else query
                report.setdefault('search_pages', {})[label] = [first_page, first_page+1]
                if duration_filter is not None:
                    report.setdefault('search_duration_filters', {})[query] = duration_filter
                source = monitor.BilibiliSearchSource(dict(pages=2, start_page=first_page,
                    duration_filter=duration_filter, latest_first=latest), {})
                source.http_get = request
                previous_size = len(pending)
                for row in source._fetch_via_api(query):
                    bvid = row.get('bvid', '')
                    if (BVID.fullmatch(bvid) and bvid not in roots
                            and (profile.title_allowed(row.get('title', '')) if profile else ('林园' in row.get('title', '') and not NO_MEDIA.search(row['title'])))
                            and (profile.author_allowed(row.get('up')) if profile else row.get('up') not in {'', '园园滚雪球', '园来滚雪球'})
                            and eligible_duration(monitor.duration_seconds(row.get('duration')))):
                        was_pending=bvid in pending
                        pending[bvid] = {**pending.get(bvid, {}), **dict(
                            bvid=bvid, discovery='normal_public_search',
                            catalog_title=row['title'], catalog_author=row['up'],
                            catalog_duration=row['duration'])}
                        exclusion=exclude(pending[bvid])
                        if exclusion:
                            # Keep existing clues for audit/re-discovery, but
                            # do not add known-ineligible new search results.
                            if not was_pending:
                                pending.pop(bvid)
                            discovery_excluded[exclusion]+=1
                # Count distinct, eligible leads only. Do not count them as
                # verified, change retry clocks or spend extra request slots.
                new_count = len(pending) - previous_size
                report.setdefault('search_new_leads', {})[label] = new_count
                if query in archive_queries + broad_queries and duration_filter is None:
                    queue = search_scan.setdefault('archive_followups', [])
                    if query in queue:
                        queue.remove(query)
                    if new_count >= 3 and first_page < 19:
                        queue.append(query)
                    write_json(state, search_scan)
            except Exception as exc:
                observation = {}
                if getattr(exc,'code',None) in {403,412,429}:
                    observation['http_status'] = exc.code
                api_code = re.search(r'\bcode=(-?\d+)\b',str(exc))
                if api_code:
                    observation['api_code'] = int(api_code[1])
                restricted = (observation.get('http_status') in {403,412,429}
                    or observation.get('api_code') in {-352,-412,-509})
                report['errors'].append(dict(stage='search',error=type(exc).__name__,
                    reason='provider_restricted' if restricted else 'search_unavailable',**observation))
                if restricted:
                    report['verification_paused'] = pause_provider(state,observation)
                    break
    # Save ALL discoveries before the bounded verifier starts. Previously the
    # unselected tail of each search disappeared when the process exited.
    save_pending_leads(pending_path, pending)
    report['discovery_excluded']=dict(discovery_excluded)
    report['preverification_excluded']=dict(Counter(
        reason for lead in pending.values() if (reason:=exclude(lead))))
    report['pending_eligible_lead_count']=sum(exclude(lead) is None for lead in pending.values())
    if report.get('verification_paused'):
        report.update(after=census(base, **census_options),pending_lead_count=len(pending))
        return report
    candidates = sorted((r for r in pending.values()
                         if float(r.get('verification_retry_after') or 0) <= time.time()
                         and exclude(r) is None
                         and (not replenishing or 1200<=float(r.get('catalog_duration') or 0)<=5400)),
                        key=lambda r: (-(r.get('catalog_duration') or 0), r['bvid']))
    report['verification_ready_lead_count']=len(candidates)
    report['verification_deferred_lead_count']=sum(exclude(lead) is None for lead in pending.values())-len(candidates)
    rows = []
    check_budget = min(64, max(1, limit))
    restricted = restricted_history(data['seeds'])
    report['ready_from_high_restriction_uploaders'] = sum(
        r.get('catalog_author') in restricted for r in candidates)
    report['same_runtime_hints'] = len(distinct_footage_order(candidates, previous)[1])
    def with_series():
        yield from verification_batch(candidates, state, check_budget, prefer_long, restricted, previous)
        # Newly discovered episodes must pass their own exact lookup. Never
        # refresh cooldowns, reuse the parent's author or count a chapter.
        anchors = None
        while len(rows) < check_budget:
            if series_leads:
                _, lead = series_leads.popitem()
                if lead['bvid'] in roots or lead['bvid'] in pending or exclude(lead):
                    continue
                pending[lead['bvid']] = lead
                yield lead
                continue
            if not inspect_anchors or time.monotonic() >= deadline - 15:
                break
            if anchors is None:
                anchors = rotating_anchors(data['seeds'], roots, state, prefer_long, covered,
                                           budget=check_budget-len(rows))
            anchor = next(anchors,None)
            if anchor is None:
                break
            yield anchor

    for candidate in with_series():
        if time.monotonic() >= deadline:
            report['errors'].append(dict(stage='budget', error='time_budget_reached'))
            break
        result = verify(candidate)
        rows.append(result)
        if (result.get('status') == 'not_verified' and
                (result.get('http_status') in {403, 412, 429} or result.get('api_code') in {-352,-412,-509})):
            # A provider restriction is not evidence against the footage. Stop
            # this batch; the lazy cursor has advanced only for actual requests.
            # Persist across immediate monitor refreshes, not just this process.
            report['verification_paused'] = pause_provider(state,result)
            break
        if candidate.get('discovery') == 'series_anchor':
            # Only the separately verified episodes may enter the pool. The
            # known record is never refreshed or dispatched by this lookup.
            report['anchor_checks'] = report.get('anchor_checks', 0) + 1
            if candidate['catalog_duration'] < 1200:
                report['short_anchor_checks'] = report.get('short_anchor_checks', 0) + 1
            time.sleep(.5)
            continue
        if result.get('status') == 'not_verified':
            # A failed exact lookup is not a seed. Retain it for a later
            # metadata refresh without querying the same dead lead each batch.
            stable = (result.get('api_code') in {-404, 62002, 62012}
                      or result.get('api_code') == 0 and result.get('error') == 'ValueError')
            lead = pending[candidate['bvid']]
            delay = 86400 if stable else 1800
            # Keep the first retry unchanged. Recurring exact publisher
            # rejections shouldn't consume fresh metadata slots every day.
            if stable and result.get('rejection_reason') == 'ineligible_publisher':
                if lead.get('publisher_rejected_once') is True:
                    delay = 7 * 86400
                lead['publisher_rejected_once'] = True
            lead['verification_retry_after'] = time.time() + delay
        time.sleep(.5)
    for bvid, lead in series_leads.items():
        if bvid not in roots and bvid not in pending and not exclude(lead):
            pending[bvid] = lead
    report['indexed_checks'] = sum(row.get('discovery') == 'indexed_public_video' for row in rows)
    report['series_checks'] = sum(row.get('discovery') == 'uploader_series' for row in rows)
    prior_holds = len(data.get('quarantined_possible_reposts', []))
    if replenishing:
        # Reuse the same identity/no-reprint/programme-hold checks, then keep
        # only dispatchable long metadata. Rejected research leads do not grow
        # the catalogue beyond its target or count toward actual clip stock.
        staging=dict(seeds=[])
        proposals=admit_verified(staging,rows,set(roots),len(rows))
        eligible=[e for e in proposals if e.get('direct_dispatch') is True
               and type(e.get('no_reprint')) is int and e['no_reprint']==0
               and any(1200<=p['duration']<=5400 for p in e.get('pages',[]))]
        added=eligible[:min(remaining,limit)]
        eligible_ids={e['bvid'] for e in eligible}
        from datetime import datetime, timezone, timedelta
        day=datetime.fromtimestamp(time.time(),timezone(timedelta(hours=8))).date().isoformat()
        for entry in added:entry['long_replenishment_added_on']=day
        data['seeds'].extend(added);roots.update(e['bvid'] for e in added)
        for row in rows:
            if row.get('status')=='verified_metadata' and row['bvid'] not in roots|eligible_ids:
                pending[row['bvid']]['verification_retry_after']=time.time()+86400
    elif profile:
        added = admit_review_metadata(data, rows, roots, min(remaining, limit), profile)
    else:
        added = admit_verified(data, rows, roots, min(remaining, limit))
    from batch_delivery import write_json
    report['new_possible_reposts'] = len(data.get('quarantined_possible_reposts', [])) - prior_holds
    if added or report['new_possible_reposts']:
        from datetime import datetime, timezone
        data['updated_at'] = datetime.now(timezone.utc).strftime('%Y-%m-%d')
        write_json(base / 'bilibili_seeds.json', data)
    if inspect_anchors and covered:
        latest = json.loads(state.read_text()) if state.exists() else {}
        latest['series_covered_until'] = {k:v for k,v in covered.items() if k in roots}
        report['covered_anchor_count'] = len(latest['series_covered_until'])
        write_json(state, latest)
    # Commit seeds first: an interruption must not remove a verified lead
    # before its actual catalogue record has been saved. Root dedup repairs a
    # repeated queue entry safely on the next run.
    pending = {key: row for key, row in pending.items() if key not in roots}
    report['series_pending'] = sum(row.get('discovery') == 'uploader_series' for row in pending.values())
    save_pending_leads(pending_path, pending)
    report.update(exact_checks=len(rows),added_count=len(added), added_bvids=[r['bvid'] for r in added],
        pending_lead_count=len(pending),
        pending_eligible_lead_count=sum(exclude(lead) is None for lead in pending.values()),
        roles=dict(Counter(r['source_role'] for r in added)),
        new_long_parent_count=sum(any(p['duration'] >= 900 for p in r['pages']) for r in added),
        verification=dict(Counter(r['status'] for r in rows)), after=census(base, **census_options))
    failed=[r for r in rows if r['status']!='verified_metadata']
    # Provider availability is not a media-quality rejection. Keep safe codes,
    # never response bodies, credentials, or a failed lead's rights approval.
    report.update(verification_errors=dict(Counter(r.get('error','unknown') for r in failed)),
        verification_rejections=dict(Counter(r['rejection_reason'] for r in failed if r.get('rejection_reason'))),
        verification_http_status=dict(Counter(str(r['http_status']) for r in failed if 'http_status' in r)),
        verification_api_codes=dict(Counter(str(r['api_code']) for r in failed if 'api_code' in r)))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', type=int, default=inventory_targets.SEED_TARGET)
    parser.add_argument('--limit', type=int, default=48)
    parser.add_argument('--replenish-long',action='store_true',
        help='After the catalogue target, replenish proven long-source shortages within a daily cap')
    parser.add_argument('--output', type=Path, default=BASE / '.automation/seed_growth_report.json')
    args = parser.parse_args()
    if not 1 <= args.limit <= 64 or not 1 <= args.target <= inventory_targets.SEED_TARGET:
        parser.error('bounded target/limit required')
    report = run(target=args.target, limit=args.limit,replenish_long=args.replenish_long)
    from batch_delivery import write_json
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, report)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
