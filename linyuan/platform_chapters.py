"""Sync only official chapters on own public, single-part videos. No archive edits."""
import argparse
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
    if len(marks) > 10:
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
    return all(r.get('type', 2) == 2 and all(r.get(k) == c[k] for k in ('from', 'to', 'content')) for r, c in zip(rows, cards))


def sync(client, bvid, apply=False, expected_cid=None, receipt=None):
    video = client.video(bvid)
    ids = dict(aid=video['aid'], cid=video['cid'])
    result = dict(bvid=bvid, cid=ids['cid'])
    if (video.get('state') != 0 or video.get('owner', {}).get('mid') != OWNER_MID
            or video.get('bvid') != bvid or video['pages'][0]['cid'] != ids['cid']
            or (expected_cid and ids['cid'] != expected_cid)):
        return dict(result, status='video_changed')
    if receipt is not None:
        if (receipt.get('title') != video['title'] or
                abs(float(receipt.get('duration_sec') or 0) - video['duration']) > 2 or
                abs(video['pubdate'] - receipt['ts']) > 86400):
            return dict(result, status='receipt_changed')
    cards = plan(video['desc'], video['duration'])
    if not cards:
        return dict(result, status='no_index')
    rules = client.call('/x/web/viewpoint/rule', params=dict(ids, bvid=bvid)).get('chapters') or {}
    if (len(cards) > (rules.get('limit') or 0)
            or any(c['to'] - c['from'] < (rules.get('stay', 5) if i else rules.get('first_min_duration', 1))
                   for i, c in enumerate(cards))):
        return dict(result, status='ineligible')
    result.update(cards=cards)

    def player():
        data = client.call('/x/player/v2', public=True, params=dict(ids, ts=int(time.time())))
        if data.get('cid') != ids['cid'] or data.get('aid') != ids['aid'] or 'view_points' not in data:
            raise CollectionError('unknown_player')
        return data.get('view_points') or []

    def catalog():
        data = client.call('/x/web/allcards', params=ids)
        if data is None:
            return []
        if 'catalog' not in data:
            raise CollectionError('unknown_catalog')
        return data['catalog'] or []

    points = player()
    if points:
        return dict(result, status='verified' if matches(points, cards) else 'existing_player')
    rows = catalog()
    if rows:
        saved = any(r.get('type') == 2 and matches(r.get('cards'), cards) for r in rows)
        return dict(result, status='pending_player' if saved else 'existing_editor')
    if not apply:
        return dict(result, status='ready')
    # Never retry an ambiguous mutation. Only re-read the creator and player views.
    try:
        client.call('/x/web/card/submit', form=True,
                    payload=dict(ids, type=2, permanent='true',
                                 cards=json.dumps(cards, ensure_ascii=False, separators=(',', ':'))))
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


def recent(state, now):
    unique = {}
    for release in state['published'].values():
        for part in release.get('parts') or []:
            bvid = part.get('bvid') or ''
            ts = part.get('ts')
            if (part.get('status') == 'published' and re.fullmatch(r'BV[a-zA-Z0-9]{10}', bvid)
                    and isinstance(ts, (int, float)) and 0 <= now - ts < 48 * 3600
                    and part.get('title') and part.get('duration_sec')):
                unique[bvid] = part
    return sorted(unique.values(), key=lambda part: -part['ts'])[:8]


def run(client, state, now, apply=False):
    client.identity()
    results = []
    for part in recent(state, now):
        bvid = part['bvid']
        try:
            row = sync(client, bvid, apply, receipt=part)
        except CollectionError as exc:
            row = dict(bvid=bvid, status='read_failed', error=str(exc))
        results.append(row)
        if row['status'] in ('unconfirmed', 'read_failed'):
            break
    return results


def verify_accepted(client, rows, sleep=time.sleep):
    # Player propagation normally lags editor acceptance. All subsequent checks are read-only.
    for delay in (100, 80):
        if not any(row['status'] == 'accepted' for row in rows):
            return
        sleep(delay)
        for row in rows:
            if row['status'] != 'accepted':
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


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    client = Client(os.environ['BILIBILI_COOKIES'])
    state = json.loads((Path(__file__).parent / '.automation/fc_state.json').read_text())
    rows = run(client, state, time.time(), apply=args.apply)
    verify_accepted(client, rows)
    print(json.dumps(rows, ensure_ascii=False))
    if any(row['status'] in ('unconfirmed', 'read_failed') for row in rows):
        raise SystemExit(1)
