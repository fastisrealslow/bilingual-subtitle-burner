import concurrent.futures
import json
import os
from pathlib import Path
import tempfile
import zipfile

import requests

from artifact_range import RangeFile


def check(batch):
    api = f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/actions/artifacts/{batch['artifact_id']}"
    auth = {'Authorization': 'Bearer ' + os.environ['GH_TOKEN']}
    response = requests.get(api, headers=auth, timeout=20)
    response.raise_for_status()
    artifact = response.json()
    if (artifact['name'], artifact['workflow_run']['id'], artifact['expired']) != (
            'deliver-' + batch['slug'], batch['run_id'], False):
        raise ValueError('Original delivery identity mismatch')
    response = requests.get(api + '/zip', headers=auth, allow_redirects=False, timeout=20)
    url = response.headers['Location']
    try:
        with RangeFile(url, timeout_sec=45) as remote, zipfile.ZipFile(remote) as archive:
            raw = archive.read('meta.json')
    except (OSError, ValueError, zipfile.BadZipFile, requests.RequestException):
        with tempfile.TemporaryFile() as file, requests.get(url, stream=True, timeout=(20, 60)) as download:
            download.raise_for_status()
            for chunk in download.iter_content(1024**2):
                file.write(chunk)
            with zipfile.ZipFile(file) as archive:
                raw = archive.read('meta.json')
    parts = json.loads(raw)
    by_hash = {part['fingerprints']['sha256']: part for part in (parts if isinstance(parts, list) else [parts])
               if (part.get('fingerprints') or {}).get('sha256')}
    result = []
    for expected in batch['parts']:
        part = by_hash[expected['sha256']]
        if part['title'] != expected['title'] or part['render_mode'] != expected['render_mode']:
            raise ValueError('Original part identity mismatch')
        layout = part.get('layout_proof') or {}
        native = part.get('native_context_proof') or {}
        result.append(dict(**expected, slug=batch['slug'], artifact_id=batch['artifact_id'],
                           subtitle_position=layout.get('subtitle_position'),
                           template=layout.get('template'),
                           subtitle_strip_xywh=native.get('subtitle_strip_xywh'),
                           layout_keys=sorted(layout),
                           version=part.get('presentation_version')))
    return result


batches = json.loads(Path('linyuan/.automation/native-body-audit-20261212.json').read_text())
result = []
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    jobs = {pool.submit(check, batch): batch for batch in batches}
    for job in concurrent.futures.as_completed(jobs):
        batch = jobs[job]
        try:
            result.extend(job.result())
        except (ValueError, KeyError, OSError, requests.RequestException, zipfile.BadZipFile) as exc:
            result.extend(dict(**part, slug=batch['slug'], error=type(exc).__name__) for part in batch['parts'])
print(json.dumps(result, ensure_ascii=False))
Path('/tmp/native-stock-body-audit.json').write_text(json.dumps(result, ensure_ascii=False))
