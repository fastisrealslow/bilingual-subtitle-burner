"""Create-only leases shared by new release workflows. No credentials or copy stored."""
import base64
from hashlib import sha1
import json
import os
import re

from collection_registry import REPO, Store, RegistryError


def reserve(action, bvid, digest):
    if (os.getenv('GITHUB_ACTIONS') != 'true' or os.getenv('GITHUB_REPOSITORY') != REPO
            or os.getenv('GITHUB_REF') != 'refs/heads/main'
            or os.getenv('GITHUB_EVENT_NAME') not in ('workflow_run', 'workflow_dispatch', 'schedule')
            or action not in ('chapters', 'join', 'comment', 'pin')
            or not re.fullmatch('BV[a-zA-Z0-9]{10}', bvid)
            or not re.fullmatch('[a-f0-9]{64}', digest)):
        return False
    path = f'linyuan/.automation/navigation/{bvid}/{action}.json'
    store = Store(path)
    if store.path.exists():
        return False
    raw = (json.dumps(dict(version=1, action=action, bvid=bvid, sha256=digest,
                           run=os.environ['GITHUB_RUN_ID']), sort_keys=True) + '\n').encode()
    payload = dict(message=f'chore(navigation): reserve {action} for {bvid}',
                   branch='main', content=base64.b64encode(raw).decode())
    # PUT without sha is create-only, even with a stale checkout or different content.
    result = store.request(['--method', 'PUT', f'repos/{REPO}/contents/{path}', '--input', '-'],
                           input=json.dumps(payload))
    if result.returncode:
        if '(HTTP 422)' in result.stderr or '(HTTP 409)' in result.stderr:
            exists = store.request([f'repos/{REPO}/contents/{path}?ref=main'])
            if not exists.returncode and json.loads(exists.stdout)['path'] == path:
                return False
        raise RegistryError('navigation_reservation_failed')
    expected = sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()
    content = json.loads(result.stdout)['content']
    if content['path'] != path or content['sha'] != expected:
        raise RegistryError('navigation_reservation_unconfirmed')
    return True
