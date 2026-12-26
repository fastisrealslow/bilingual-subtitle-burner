"""One linked top-level comment and pin per BV, with anonymous verification."""
from copy import copy
from hashlib import sha256
from pathlib import Path
import re

from platform_collections import CollectionError, OWNER_MID

ROOT = Path('linyuan/.automation')
LINK = re.compile(r'https://www\.bilibili\.com/video/(BV[A-Za-z0-9]{10})/?(?=\s|$)')
BLOCKED = dict(status='existing_or_incomplete')
PENDING = dict(status='pending_verification')


def _anonymous(client):
    # Client.call(public=True) chooses the API host but still sends session cookies.
    import requests
    reader = copy(client)
    reader.session = requests.Session()
    reader.session.trust_env = False
    reader.session.headers.update({'User-Agent': 'Mozilla/5.0', 'Referer': 'https://www.bilibili.com/'})
    return reader


def _target(client, video):
    identity = client.identity()
    if identity.get('logged_in') is not True or identity.get('owner_mid') != OWNER_MID:
        return False
    current = client.video(video['bvid'])
    return (current.get('state') == 0 and (current.get('owner') or {}).get('mid') == OWNER_MID
            and all(current.get(k) == v for k, v in video.items()
                    if k in ('aid', 'bvid', 'cid', 'title', 'state', 'pubdate'))
            and (current.get('ugc_season') or {}).get('id') == (video.get('ugc_season') or {}).get('id'))


def _inspect(client, aid, message, url):
    data = client.call('/x/v2/reply/main', public=True,
                       params=dict(type=1, oid=aid, next=0, mode=2))
    if not isinstance(data, dict):
        return BLOCKED
    top = data.get('top') or {}
    if not isinstance(top, dict) or any(v for k, v in top.items() if k != 'upper'):
        return BLOCKED
    upper = top.get('upper')
    tops = data.get('top_replies') or []
    rows = data.get('replies') or []
    if not isinstance(tops, list) or not isinstance(rows, list):
        return BLOCKED
    if tops and not upper:
        return BLOCKED
    matches = {}
    for row in ([upper] if upper else []) + tops + rows:
        if not isinstance(row, dict) or not row.get('mid') or str(row.get('oid', aid)) != str(aid):
            return BLOCKED
        pinned = row is upper or row in tops or (row.get('reply_control') or {}).get('is_up_top')
        if str(row['mid']) != str(OWNER_MID):
            if pinned:
                return BLOCKED
            continue
        body = row.get('content') or {}
        rid = str(row.get('rpid', ''))
        if (row.get('state') != 0 or body.get('message') != message or
                not re.fullmatch('[1-9][0-9]*', rid) or str(row.get('root', 0)) != '0'):
            return BLOCKED
        jumps = body.get('jump_url') or {}
        recognized = any((jumps.get(key) or {}).get('state') == 0
                         for key in (url.rstrip('/'), url.rstrip('/') + '/'))
        if pinned and (not upper or rid != str(upper.get('rpid'))):
            return BLOCKED
        matches.setdefault(rid, recognized)
    if len(matches) > 1:
        return BLOCKED
    if matches:
        rid, recognized = next(iter(matches.items()))
        return dict(status=('pinned' if upper else 'public') if recognized else 'pending_verification',
                    rpid=rid, link_recognized=recognized)
    cursor = data.get('cursor') or {}
    count = cursor.get('all_count')
    # all_count may include user replies below a root. Reconcile the actual
    # child list too, without treating a viewer conversation as a missing root.
    children = 0
    for row in rows:
        replies = row.get('replies') or []
        if (not isinstance(replies, list) or row.get('rcount', len(replies)) != len(replies)
                or any(not isinstance(child, dict) or not child.get('mid')
                       or (child.get('content') or {}).get('message') == message for child in replies)):
            return BLOCKED
        children += len(replies)
    if (cursor.get('is_end') is not True or 'all_count' not in cursor
            or not ((count is None and not rows)
                    or (type(count) is int and count in (len(rows), len(rows) + children)))):
        return BLOCKED
    return dict(status='empty')


def _post(client, bvid, path, **payload):
    headers = client.session.headers
    before = dict(headers)
    try:
        headers.update(Referer='https://www.bilibili.com/video/' + bvid + '/',
                       Origin='https://www.bilibili.com')
        return client.call(path, public=True, form=True, payload=payload)
    finally:
        headers.clear()
        headers.update(before)


def ensure(client, video, message, *, apply, reserve):
    """Caller verifies the linked destination and serializes reservations by action and BV."""
    bvid = video.get('bvid')
    aid = video.get('aid')
    links = list(LINK.finditer(message))
    if (not re.fullmatch('BV[A-Za-z0-9]{10}', bvid or '') or type(aid) is not int or aid <= 0
            or len(links) != 1 or links[0][1] == bvid or len(re.findall(r'https?://', message)) != 1):
        return dict(status='invalid_target')
    url = links[0][0]
    digest = sha256(message.encode()).hexdigest()
    legacy = ROOT / 'comment_receipts' / (bvid + '.json')
    public = _anonymous(client)
    try:
        def inspect(reader):
            try:
                return _inspect(reader, aid, message, url)
            except (AttributeError, TypeError, KeyError):
                return BLOCKED

        if not _target(client, video):
            return dict(status='changed')
        observed = inspect(public)
        if observed['status'] not in ('empty', 'public'):
            return observed
        if inspect(client) != observed:
            return PENDING
        for action in ('comment', 'pin'):
            if action == 'comment':
                if observed['status'] == 'public':
                    continue
                if legacy.exists():
                    return dict(status='reserved', action=action)
            if not apply:
                return dict(status='preview', action=action)
            if reserve(action, bvid, digest) is not True:
                return dict(status='reserved', action=action)
            # A durable reservation can take several seconds. Check again before each POST.
            if (not _target(client, video) or inspect(public) != observed or inspect(client) != observed
                    or (action == 'comment' and legacy.exists())):
                return dict(status='changed', action=action)
            if action == 'comment':
                result = _post(client, bvid, '/x/v2/reply/add', type=1, oid=aid,
                               message=message, plat=1, root=0, parent=0)
                rid = str((result or {}).get('rpid'))
                observed = inspect(public)
                if observed.get('rpid') != rid or observed.get('status') != 'public':
                    return PENDING
            else:
                rid = observed['rpid']
                _post(client, bvid, '/x/v2/reply/top', type=1, oid=aid, rpid=int(rid), action=1)
                final = inspect(public)
                if final.get('status') == 'pinned' and final.get('rpid') == rid:
                    return final
                return PENDING
    except CollectionError:
        return PENDING
    finally:
        public.session.close()
