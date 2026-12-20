"""Check creator rules and existing chapters for our own single-page releases."""
import os
import json
from platform_collections import Client, CollectionError


def inspect(client, bvid):
    video = client.video(bvid)
    ids = dict(aid=video['aid'], cid=video['cid'])
    rules = client.call('/x/web/viewpoint/rule', params=dict(ids, bvid=bvid))
    cards = client.call('/x/web/allcards', params=ids)
    return dict(bvid=bvid, duration=video['duration'], rules=rules.get('chapters'),
                keys=list(cards or {}), catalog=[row.get('type') for row in (cards or {}).get('catalog') or []])


if __name__ == '__main__':
    client = Client(os.environ['BILIBILI_COOKIES'])
    client.identity()
    result = []
    for bvid in ['BV1stmozTEux', 'BV1jbmUzeEEN']:
        try:
            result.append(inspect(client, bvid))
        except CollectionError as exc:
            result.append(dict(bvid=bvid, error=str(exc)))
    print(json.dumps(result, ensure_ascii=False))
