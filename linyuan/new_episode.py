"""Append one new upload to a managed theme. Never move, create, sort or edit."""
from hashlib import sha256

from platform_collections import CollectionError, OWNER_MID, section_id

BASE = '/x2/creative/web/season/section/'


def _section(client, season_id):
    identity = client.identity()
    if (identity.get('logged_in') is not True or identity.get('owner_mid') != OWNER_MID
            or identity.get('season_enabled') is not True):
        raise CollectionError('season_permission_required')
    hits = [row for row in client.seasons() if row['season']['id'] == season_id]
    if len(hits) != 1:
        raise CollectionError('season_not_unique')
    section = section_id(hits[0])
    if type(section) is not int or section <= 0:
        raise CollectionError('invalid_section')
    return section


def _public_member(video, season_id):
    ids = {video.get('_existing_season'), (video.get('ugc_season') or {}).get('id'),
           video.get('season_id')}
    ids.discard(None)
    ids.discard(0)
    if ids - {season_id}:
        raise CollectionError('already_in_other_season')
    return season_id in ids


def _membership(client, video, binding, section, known):
    bvid, aid = video['bvid'], video['aid']
    current = client.video(bvid)
    if (current.get('state') != 0 or current.get('bvid') != bvid or current.get('aid') != aid
            or current['pages'][0]['cid'] != video['pages'][0]['cid']
            or current['title'] != video['title']):
        raise CollectionError('video_changed')
    visible = _public_member(current, binding['season_id'])
    for group in (current.get('ugc_season') or {}).get('sections') or []:
        for item in group.get('episodes') or []:
            if item.get('aid') and item.get('bvid'):
                known[item['aid']] = item['bvid']

    members = set()
    aids = set()
    for row in client.episodes(section):
        other = row['aid']
        if type(other) is not int or other <= 0 or other in aids:
            raise CollectionError('ambiguous_episode')
        aids.add(other)
        member = row.get('bvid') or (row.get('arc') or {}).get('bvid')
        if other == aid:
            if (member and member != bvid) or row.get('cid', video['pages'][0]['cid']) != video['pages'][0]['cid']:
                raise CollectionError('episode_changed')
            member = bvid
        elif not member:
            # Some creator responses only expose aid. Resolve it without eligibility checks.
            if other not in known:
                detail = client.call('/x/web-interface/view', public=True, params={'aid': other})
                if detail.get('aid') != other or (detail.get('owner') or {}).get('mid') != OWNER_MID:
                    raise CollectionError('unresolved_episode')
                known[other] = detail['bvid']
            member = known[other]
        if (member in members or (other != aid and (member == bvid or member not in binding['bvids']))):
            raise CollectionError('unmanaged_episode')
        members.add(member)
    if visible and bvid in members:
        return 'verified'
    if visible or bvid in members or bvid in binding['bvids']:
        return 'pending'
    if not members:
        raise CollectionError('empty_managed_section')
    return 'absent'


def ensure(client, video, binding, *, apply, reserve):
    """Caller owns registry updates, destination selection and the durable join reservation."""
    season = binding.get('season_id')
    submitted = False
    try:
        if (type(season) is not int or season <= 0 or binding.get('status') != 'verified'
                or not isinstance(binding.get('bvids'), list) or not binding['bvids']):
            raise CollectionError('invalid_binding')
        bvid, aid, cid = video['bvid'], video['aid'], video['pages'][0]['cid']
        if any(type(value) is not int or value <= 0 for value in (aid, cid)):
            raise CollectionError('invalid_video')
        was_visible = _public_member(video, season)
        section = _section(client, season)
        known = {}
        status = _membership(client, video, binding, section, known)
        if status != 'absent':
            return dict(status=status, season_id=season)
        if was_visible:
            return dict(status='pending', season_id=season)
        if not apply:
            return dict(status='preview', season_id=season)
        client.call(BASE + 'episode/verify', params={'aid': aid, 'from': 0})
        digest = sha256(f'{bvid}:{aid}:{cid}:{season}:{section}'.encode()).hexdigest()
        if reserve('join', bvid, digest) is not True:
            return dict(status='pending', season_id=season)
        if _section(client, season) != section:
            raise CollectionError('section_changed')
        status = _membership(client, video, binding, section, known)
        if status != 'absent':
            return dict(status=status, season_id=season)
        submitted = True
        client.call(BASE + 'episodes/add', payload={
            'sectionId': section, 'csrf': client.csrf, 'episodes': [
                dict(aid=aid, cid=cid, title=video['title'], charging_pay=0)]})
        status = _membership(client, video, binding, section, known)
        return dict(status='verified' if status == 'verified' else 'pending', season_id=season)
    except CollectionError as exc:
        return dict(status='pending' if submitted else 'blocked', season_id=season, reason=str(exc))
    except (KeyError, TypeError, AttributeError, IndexError):
        return dict(status='pending' if submitted else 'blocked', season_id=season, reason='unexpected_response')
