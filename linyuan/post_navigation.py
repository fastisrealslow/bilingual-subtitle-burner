"""Check actual description, add to a managed theme and verify one linked pin."""
import argparse
import json
import os
import time
from pathlib import Path

import linked_pin
import navigation_plan as nav
import new_episode
from collection_registry import Store
from navigation_receipts import reserve
from platform_collections import Client, CollectionError
from platform_comments import valid
from platform_chapters import recent


def connect(client, state, part, registry, *, apply, persist, claim=reserve):
    bvid = part['bvid']
    plan = part['navigation']
    theme = plan.get('theme')
    row = dict(bvid=bvid, theme=theme, description='no_links', collection='not_checked',
               comment='not_checked')
    binding = nav.binding_for(registry, theme)
    if (not binding or plan.get('version') != 1 or theme != nav.theme_for(part)
            or plan.get('season_id', binding['season_id']) != binding['season_id']
            or any(bvid in b.get('bvids', []) and b is not binding
                   for b in registry['collections'].values())):
        return dict(row, collection='binding_missing_or_changed')
    video = client.video(bvid)
    if not valid(video, part) or video['pages'][0]['cid'] != video['cid']:
        return dict(row, collection='receipt_changed')
    expected = plan.get('targets') or []
    if expected:
        found = {m[1] for m in linked_pin.LINK.finditer(video.get('desc') or '')}
        row['description'] = ('links_present' if all(t['bvid'] in found for t in expected)
                              else 'links_missing')
    episode = new_episode.ensure(client, video, binding, apply=apply, reserve=claim)
    row.update(collection=episode['status'])
    if episode['status'] != 'verified':
        if episode.get('reason'):
            row['reason'] = episode['reason']
        return row
    # Do not publish a "same collection" claim until the public BV confirms it.
    video = client.video(bvid)
    sid = binding['season_id']
    if not valid(video, part) or not nav.member(video, bvid, sid):
        return dict(row, collection='pending')
    if apply and bvid not in binding['bvids']:
        binding['bvids'].append(bvid)
        persist(registry)
    if expected and row['description'] != 'links_present':
        return dict(row, comment='description_changed')
    # A transient lookup outage at submission need not also cost the pinned link.
    candidates = expected or nav.targets(state, binding, part['title'], plan.get('marks') or [],
                                         client.video, exclude=bvid, column=plan.get('column'))
    for target in candidates:
        other = target['bvid']
        if other == bvid or not nav.BV.fullmatch(other) or other not in binding['bvids']:
            continue
        try:
            dest = client.video(other)
        except CollectionError as exc:
            if str(exc) in ('api_-404', 'api_62002', 'api_62004', 'api_62012'):
                continue
            raise
        if not nav.member(dest, other, sid):
            continue
        short = nav.label(dest['title'])
        if not short or short != target['title']:
            continue
        prefix = '现场对话 · ' if plan.get('column') == 'field-dialogue-v1' else ''
        message = f"{prefix}同合集「{nav.NAMES[theme]}」还可以看这条\n{short}\n{nav.url(other)}"
        result = linked_pin.ensure(client, video, message, apply=apply, reserve=claim)
        return dict(row, comment=result['status'], target=other,
                    jump_verified=result.get('link_recognized') is True)
    return dict(row, comment='no_verified_destination')


def run(client, state, registry, *, now, apply, persist, claim=reserve):
    rows = []
    parts = recent(state, now, navigation_only=True)
    if parts:
        client.identity()
    # The first completed join may still be propagating. Reconcile it before the next join.
    for part in reversed(parts):
        try:
            row = connect(client, state, part, registry, apply=apply, persist=persist, claim=claim)
        except CollectionError as exc:
            row = dict(bvid=part['bvid'], collection='unavailable', reason=str(exc))
        rows.append(row)
        reason = row.get('reason', '')
        if reason.startswith(('http_', 'api_', 'transport_', 'login_')) and reason not in (
                'api_-404', 'api_62002', 'api_62004', 'api_62012', 'api_20083'):
            break
    return rows


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    client = Client(os.environ['BILIBILI_COOKIES'])
    store = Store(nav.REGISTRY)
    state = json.loads(Path('linyuan/.automation/fc_state.json').read_text())
    rows = run(client, state, store.load(), now=time.time(), apply=args.apply, persist=store.save)
    print(json.dumps(dict(apply=args.apply, checked=len(rows), rows=rows), ensure_ascii=False))
    with open(os.environ.get('GITHUB_STEP_SUMMARY', os.devnull), 'a') as out:
        print('### 新稿导航核验\n\n|视频|简介|合集|置顶|跳转|\n|---|---|---|---|---|', file=out)
        for row in rows:
            print('|[{}]({})|{}|{}|{}|{}|'.format(row['bvid'], nav.url(row['bvid']),
                  row.get('description', '-'), row['collection'], row.get('comment', '-'),
                  row.get('target', '-')), file=out)
    if any(row['collection'] in ('unavailable', 'blocked', 'binding_missing_or_changed')
           or row.get('description') == 'links_missing' for row in rows):
        raise SystemExit(1)
