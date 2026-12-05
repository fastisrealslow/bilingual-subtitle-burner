"""Migrate explicitly reviewed, owned episodes via the creation-center API."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import time
from urllib.parse import urlsplit

from batch_delivery import write_json
from collection_registry import Store, RegistryError
from platform_collections import Client, CollectionError, THEMES, THEME_SOURCE, section_id

BASE = Path(__file__).resolve().parent
ADD = '/x2/creative/web/season/section/episodes/add'
REMOVE = '/x2/creative/web/season/section/episode/del'
VERIFY = '/x2/creative/web/season/section/episode/verify'
TOPICS = {key: ('林园｜' + title, copy) for key, title, copy, _ in THEMES}


def create_target(client, registry, store, item, video):
    theme = item['theme']
    source = THEME_SOURCE + theme
    key = hashlib.sha256(source.encode()).hexdigest()[:20]
    bindings = registry['collections']
    if key in bindings:
        if not bindings[key].get('season_id'):
            raise CollectionError('prior_theme_creation_outcome_unknown')
        return bindings[key]
    cover = str(video.get('pic') or '').replace('http://', 'https://', 1)
    parsed = urlsplit(cover)
    if parsed.scheme != 'https' or not (parsed.hostname or '').endswith('.hdslb.com'):
        raise CollectionError('invalid_platform_cover')
    binding = dict(slug='theme-' + theme, source_url=source, bvids=[],
                   status='create_requested', requested_at=int(time.time()))
    bindings[key] = binding
    store.save(registry)
    title, description = TOPICS[theme]
    season = client.call('/x2/creative/web/season/add', payload={
        'cover': cover, 'title': title, 'desc': description, 'captcha_token': ''})
    if type(season) is not int or season <= 0:
        raise CollectionError('unrecognized_create_response')
    binding.update(season_id=season, status='created')
    store.save(registry)
    return binding


def add_episode(client, section, episode):
    client.call(ADD, payload={'sectionId': section, 'csrf': client.csrf, 'episodes': [
        dict(aid=episode['aid'], cid=episode['cid'], title=episode['title'], charging_pay=0)]})


def membership(client, section, aid):
    rows = [row for row in client.episodes(section) if row.get('aid') == aid]
    if len(rows) > 1:
        raise CollectionError('ambiguous_episode_membership')
    return rows[0] if rows else None


def date_source(registry, item):
    date_rows = [row for row in registry['collections'].values()
                 if row.get('season_id') == item['source'] and row['slug'].startswith('daily-')]
    if len(date_rows) != 1:
        raise CollectionError('source_not_managed_date_collection')
    return date_rows[0]


def eligible_episode(episode, video):
    return (episode and episode.get('id') and episode.get('cid') == video['pages'][0]['cid']
            and episode.get('archiveState', 0) == 0 and not episode.get('charging_pay')
            and not episode.get('member_first') and not episode.get('pugv_pay')
            and episode.get('aid_owner') is not False)


def leave_standalone(client, store, registry, item):
    bvid = item['bvid']
    standalone = registry.setdefault('standalone_date_episodes', [])
    source = date_source(registry, item)
    if bvid in standalone and bvid not in source['bvids']:
        return 'already_verified'
    if bvid not in source['bvids']:
        raise CollectionError('source_bvid_not_registered')
    stamp = dict(bvid=bvid, source=item['source'], theme=None)
    pending = registry.get('pending_date_move')
    if pending and pending != stamp:
        raise CollectionError('other_date_move_pending')
    video = client.video(bvid)
    public_season = video.get('_existing_season')
    if (not pending and public_season != item['source']) or public_season not in (None, item['source']):
        raise CollectionError('public_source_membership_changed')
    seasons = {row['season']['id']: row for row in client.seasons()}
    if item['source'] not in seasons:
        raise CollectionError('migration_collection_not_visible')
    section = section_id(seasons[item['source']])
    episode = membership(client, section, video['aid'])
    if not pending:
        if not eligible_episode(episode, video):
            raise CollectionError('source_episode_not_eligible')
        registry['pending_date_move'] = stamp
        store.save(registry)
    if episode:
        client.call(REMOVE, payload={'id': episode['id']}, form=True)
    if membership(client, section, video['aid']) or client.video(bvid).get('_existing_season'):
        raise CollectionError('public_standalone_status_not_verified')
    source['bvids'].remove(bvid)
    standalone.append(bvid)
    registry.pop('pending_date_move')
    store.save(registry)
    return 'standalone'


def migrate(client, store, registry, item):
    bvid = item['bvid']
    bindings = registry['collections']
    source = date_source(registry, item)
    theme_source = THEME_SOURCE + item['theme']
    existing = next((v for v in bindings.values() if v.get('source_url') == theme_source), None)
    if existing and bvid in existing['bvids'] and bvid not in source['bvids']:
        return 'already_verified'
    if bvid not in source['bvids']:
        raise CollectionError('source_bvid_not_registered')
    pending = registry.get('pending_date_move')
    if pending and (pending['bvid'] != bvid or pending['source'] != item['source']
                    or pending['theme'] != item['theme']):
        raise CollectionError('other_date_move_pending')
    video = client.video(bvid)
    public_season = video.get('_existing_season')
    if not pending and public_season != item['source']:
        raise CollectionError('public_source_membership_changed')
    target = existing or create_target(client, registry, store, item, video)
    if not target.get('season_id'):
        raise CollectionError('prior_theme_creation_outcome_unknown')
    seasons = {row['season']['id']: row for row in client.seasons()}
    if item['source'] not in seasons or target['season_id'] not in seasons:
        raise CollectionError('migration_collection_not_visible')
    if seasons[target['season_id']]['season'].get('title') != TOPICS[item['theme']][0]:
        raise CollectionError('destination_title_changed')
    source_section = section_id(seasons[item['source']])
    target_section = section_id(seasons[target['season_id']])
    aid = video['aid']
    old = membership(client, source_section, aid)
    new = membership(client, target_section, aid)
    if old and new:
        raise CollectionError('episode_present_in_both_collections')
    if not pending:
        cid = video['pages'][0]['cid']
        if not eligible_episode(old, video) or new:
            raise CollectionError('source_episode_not_eligible')
        pending = dict(bvid=bvid, source=item['source'], theme=item['theme'],
                       target=target['season_id'], aid=aid, cid=cid,
                       title=old.get('title') or video['title'])
        registry['pending_date_move'] = pending
        store.save(registry)
    elif (pending['target'] != target['season_id'] or pending['aid'] != aid
          or pending['cid'] != video['pages'][0]['cid']):
        raise CollectionError('pending_episode_identity_changed')

    if old:
        client.call(REMOVE, payload={'id': old['id']}, form=True)
        if membership(client, source_section, aid):
            raise CollectionError('source_episode_removal_not_verified')
    if not new:
        try:
            client.call(VERIFY, params={'aid': aid, 'from': 0})
            add_episode(client, target_section, pending)
        except CollectionError:
            # Transport or permission failures leave the durable move pending.
            # Resume from both live memberships before issuing another mutation.
            raise
    if not membership(client, target_section, aid) or membership(client, source_section, aid):
        raise CollectionError('destination_episode_membership_not_verified')
    source['bvids'].remove(bvid)
    target['bvids'].append(bvid)
    target['status'] = 'verified'
    registry.pop('pending_date_move')
    store.save(registry)
    return 'moved'


def run(client, store, plan):
    registry = store.load()
    if not client.identity()['season_enabled']:
        raise CollectionError('account_season_permission_disabled')
    records = plan['items']
    if len({item['bvid'] for item in records}) != len(records):
        raise CollectionError('duplicate_migration_bvid')
    limit = plan['apply_limit']
    if type(limit) is not int or not 1 <= limit <= len(records):
        raise CollectionError('invalid_migration_limit')
    pending = registry.get('pending_date_move')
    if pending:
        records = sorted(records, key=lambda item: item['bvid'] != pending['bvid'])
    summary = Counter()
    errors = []
    for item in records:
        keep_standalone = item.get('disposition') == 'standalone'
        if not item['theme'] and not keep_standalone:
            summary['awaiting_editorial_review'] += 1
            continue
        if summary['moved'] + summary['standalone'] >= limit:
            break
        try:
            operation = leave_standalone if keep_standalone else migrate
            state = operation(client, store, registry, item)
        except (CollectionError, RegistryError) as exc:
            errors.append(dict(bvid=item['bvid'], source=item['source'], theme=item['theme'],
                               error=str(exc)))
            break
        summary[state] += 1
        if state in ('moved', 'standalone'):
            print(json.dumps(dict(bvid=item['bvid'], theme=item['theme'], status=state)), flush=True)
    return dict(summary=dict(summary), errors=errors, pending=registry.get('pending_date_move'))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        client = Client(os.environ.get('BILIBILI_COOKIES', ''))
        store = Store(BASE / '.automation/managed_collections.json')
        result = run(client, store, json.loads((BASE / 'collection_reorganization.json').read_text()))
    except (CollectionError, RegistryError) as exc:
        result = dict(errors=[dict(error=str(exc))])
    write_json(args.output, result)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    if result.get('errors'):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
