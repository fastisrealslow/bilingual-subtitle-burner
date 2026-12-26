"""Sync only official chapters on own public, single-part videos. No archive edits."""
import argparse
import hashlib
import json
import os
import re
import time
from pathlib import Path

from platform_collections import Client, CollectionError, OWNER_MID


def plan(desc, duration):
    """Use only the initial, contiguous chapter list. Never infer a new investment claim."""
    if type(duration) is not int or duration <= 0:
        return []
    # An official topic and its introduction may precede the chapter block.
    blocks = (desc or '').replace('\r\n', '\n').strip().split('\n\n')
    if (len(blocks) >= 2 and re.fullmatch(r'#[^#\n]{1,40}#(?:\n[^\n]{1,220})?', blocks[0])
            and not re.search(r'\d+[:：]\d+', blocks[0]) and blocks[1].startswith('00:00 ')):
        desc = '\n\n'.join(blocks[1:])
    else:
        # Mission uploads prepend their topic with a single newline.
        desc = re.sub(r'\A#[^#\n]{1,40}#\r?\n(?=[0-9]{2}:[0-5][0-9] )', '', (desc or '').strip())
    marks = []
    for line in (desc or '').strip().splitlines():
        match = re.fullmatch(r'([0-9]{2}):([0-5][0-9]) +([一-龥a-zA-Z0-9]{1,16})', line.strip())
        if not match:
            if not marks or re.match(r'\s*\d+[:：]', line):
                return []
            break
        m, s, title = match.groups()
        start = int(m) * 60 + int(s)
        if start >= duration or (marks and start <= marks[-1][0]):
            return []
        marks.append((start, title))
    if len(marks) < 2 or len({name for _, name in marks}) != len(marks):
        return []
    if marks[0][0] > 0:
        marks.insert(0, (0, '开场'))
    if len(marks) > 10 or len(set(name for _, name in marks)) != len(marks):
        return []
    cards = []
    for index, (start, title) in enumerate(marks):
        end = marks[index + 1][0] if index + 1 < len(marks) else duration
        if end - start < (5 if index else 1):
            return []
        cards.append({'from': start, 'to': end, 'content': title})
    return cards


def matches(rows, cards):
    if not isinstance(rows, list) or len(rows) != len(cards):
        return False
    return all(isinstance(r, dict) and r.get('type', 2) == 2 and all(r.get(k) == c[k] for k in ('from', 'to', 'content')) for r, c in zip(rows, cards))


def _v1(part):
    nav = part.get('navigation')
    return isinstance(nav, dict) and type(nav.get('version')) is int and nav['version'] == 1


def _navigation_matches(part, cards):
    if not _v1(part):
        return False
    marks = part['navigation'].get('marks')
    return (isinstance(marks, list) and len(marks) == len(cards)
            and all(isinstance(mark, dict) and type(mark.get('from')) is int
                    and mark == {'from': card['from'], 'content': card['content']}
                    for mark, card in zip(marks, cards)))


def _rule_failure(rules, cards):
    if not isinstance(rules, dict):
        raise CollectionError('unknown_chapter_rules')
    limit = rules.get('limit', 0)
    first = rules.get('first_min_duration', 1)
    stay = rules.get('stay', 5)
    if any(type(n) is not int or n < 0 for n in (limit, first, stay)):
        raise CollectionError('unknown_chapter_rules')
    if not limit:
        # Relay only the known creator message. Never log arbitrary response text.
        if rules.get('msg') == '时长过短，无法使用视频章节':
            return rules['msg']
        return 'chapters_disabled'
    if len(cards) > limit:
        return 'chapter_limit'
    if any(c['to'] - c['from'] < (stay if i else first) for i, c in enumerate(cards)):
        return 'chapter_duration'
    return None


def sync(client, bvid, apply=False, expected_cid=None, receipt=None, reserve=None):
    try:
        video = client.video(bvid)
        if (not isinstance(video, dict) or not video.get('aid') or not video.get('cid')
                or not isinstance(video.get('desc'), str) or type(video.get('duration')) is not int
                or not isinstance(video.get('owner'), dict) or not isinstance(video.get('pages'), list)
                or len(video['pages']) != 1 or not isinstance(video['pages'][0], dict)):
            raise CollectionError('invalid_video_data')
    except (AttributeError, TypeError, KeyError, IndexError):
        raise CollectionError('invalid_video_data') from None
    ids = dict(aid=video['aid'], cid=video['cid'])
    result = dict(bvid=bvid, cid=ids['cid'])
    if (video.get('state') != 0 or video.get('owner', {}).get('mid') != OWNER_MID
            or video.get('bvid') != bvid or video['pages'][0].get('cid') != ids['cid']
            or (expected_cid and ids['cid'] != expected_cid)):
        return dict(result, status='video_changed')
    if receipt is not None:
        try:
            close_duration = abs(float(receipt.get('duration_sec') or 0) - video['duration']) <= 2
            close_time = abs(video['pubdate'] - receipt['ts']) <= 86400
        except (KeyError, ValueError, TypeError, OverflowError):
            return dict(result, status='receipt_changed')
        if not (video.get('title') == receipt.get('title') and close_duration and close_time):
            return dict(result, status='receipt_changed')
    cards = plan(video['desc'], video['duration'])
    if not cards:
        return dict(result, status='no_index')
    if receipt is not None and 'navigation' in receipt and not _navigation_matches(receipt, cards):
        return dict(result, status='navigation_mismatch')
    result.update(cards=cards)

    def player():
        data = client.call('/x/player/v2', public=True, params=dict(ids, ts=int(time.time())))
        if (not isinstance(data, dict) or data.get('cid') != ids['cid'] or data.get('aid') != ids['aid']
                or 'view_points' not in data or not isinstance(data['view_points'], (list, type(None)))):
            raise CollectionError('unknown_player')
        return data.get('view_points') or []

    def catalog():
        data = client.call('/x/web/allcards', params=ids)
        if data is None:
            return []
        if (not isinstance(data, dict) or 'catalog' not in data
                or not isinstance(data['catalog'], (list, type(None)))
                or not all(isinstance(r, dict) for r in data['catalog'] or [])):
            raise CollectionError('unknown_catalog')
        return data['catalog'] or []

    points = player()
    if points:
        return dict(result, status='verified' if matches(points, cards) else 'existing_player')
    rows = catalog()
    if rows:
        saved = any(r.get('type') == 2 and matches(r.get('cards'), cards) for r in rows)
        return dict(result, status='pending_player' if saved else 'existing_editor')
    # An existing submission can still propagate after eligibility changes.
    data = client.call('/x/web/viewpoint/rule', params=dict(ids, bvid=bvid))
    reason = _rule_failure(data.get('chapters') if isinstance(data, dict) else None, cards)
    if reason:
        return dict(result, status='ineligible', reason=reason)
    if not apply:
        return dict(result, status='ready')
    encoded = json.dumps(cards, ensure_ascii=False, separators=(',', ':'))
    if reserve is not None:
        digest = hashlib.sha256(encoded.encode('utf-8')).hexdigest()
        if reserve('chapters', bvid, digest) is not True:
            return dict(result, status='reserved')
    # Never retry an ambiguous mutation. Only re-read the creator and player views.
    try:
        client.call('/x/web/card/submit', form=True,
                    payload=dict(ids, type=2, permanent='true',
                                 cards=encoded))
    except CollectionError as exc:
        return dict(result, status='unconfirmed', error=str(exc))
    result.update(status='accepted')
    try:
        rows = catalog()
        result['editor_match'] = any(r.get('type') == 2 and matches(r.get('cards'), cards) for r in rows)
        points = player()
        if matches(points, cards):
            result['status'] = 'verified'
    except CollectionError as exc:
        result['read_error'] = str(exc)
    return result


def recent(state, now, navigation_only=False):
    unique = {}
    for release in state['published'].values():
        for part in release.get('parts') or []:
            if navigation_only and not _v1(part):
                continue
            bvid = part.get('bvid') or ''
            ts = part.get('ts')
            if (part.get('status') == 'published' and re.fullmatch(r'BV[a-zA-Z0-9]{10}', bvid)
                    and isinstance(ts, (int, float)) and 0 <= now - ts < 48 * 3600
                    and part.get('title') and part.get('duration_sec')):
                unique[bvid] = part
    return sorted(unique.values(), key=lambda part: -part['ts'])[:8]


# Only isolated lookup failures are safe to skip. Stop for authentication,
# throttling, transport failures, and any ambiguous POST.
_LOCAL_ERRORS = {'api_-404', 'http_404', 'api_62002', 'api_62004', 'api_62012',
                 'video_not_single_page', 'video_owner_mismatch', 'unknown_player',
                 'unknown_catalog', 'unknown_chapter_rules', 'invalid_video_data'}


def _stop(row):
    problem = row.get('error') or row.get('read_error')
    return row['status'] == 'unconfirmed' or (problem is not None and problem not in _LOCAL_ERRORS)


def run(client, state, now, apply=False, reserve=None, navigation_only=False):
    client.identity()
    results = []
    for part in recent(state, now, navigation_only=navigation_only):
        bvid = part['bvid']
        try:
            row = sync(client, bvid, apply, receipt=part, reserve=reserve)
        except CollectionError as exc:
            row = dict(bvid=bvid, status='read_failed', error=str(exc))
        results.append(row)
        if _stop(row):
            break
    return results


def verify_accepted(client, rows, sleep=time.sleep):
    # Player propagation normally lags editor acceptance. All subsequent checks are read-only.
    if any(_stop(row) for row in rows):
        return
    pending = {'accepted', 'pending_player', 'reserved'}
    for delay in (100, 80):
        if not any(row['status'] in pending for row in rows):
            return
        sleep(delay)
        for row in rows:
            if row['status'] not in pending:
                continue
            try:
                check = sync(client, row['bvid'], expected_cid=row['cid'])
                if check['status'] == 'verified' and check['cards'] == row['cards']:
                    row['status'] = 'verified'
                    row.pop('recheck', None)
                    row.pop('read_error', None)
                else:
                    row['recheck'] = check['status']
            except CollectionError as exc:
                row['read_error'] = str(exc)
                if _stop(row):
                    return


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    client = Client(os.environ['BILIBILI_COOKIES'])
    state = json.loads((Path(__file__).parent / '.automation/fc_state.json').read_text())
    reserve = None
    if args.apply:
        from navigation_receipts import reserve
    rows = run(client, state, time.time(), apply=args.apply, reserve=reserve, navigation_only=args.apply)
    verify_accepted(client, rows)
    print(json.dumps(rows, ensure_ascii=False))
    if any(row['status'] == 'read_failed' or _stop(row) for row in rows):
        raise SystemExit(1)
