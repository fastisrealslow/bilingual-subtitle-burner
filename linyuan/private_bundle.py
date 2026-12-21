"""Private, content-bound transport for compacted deliveries only."""
from datetime import datetime, timezone, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile
from private_delivery import transfer

REPO = 'fastisrealslow/bilingual-subtitle-burner'
# Distinct integer namespace, representable by JavaScript without rounding.
BASE = 4_000_000_000_000_000
TAG = 'private-delivery-v1'
PATTERN = re.compile(r'([1-9]\d*)-([A-Za-z0-9][A-Za-z0-9_-]{0,115})-([a-f0-9]{64})\.zip')


def api(path):
    if not os.getenv('GH_TOKEN'):
        import requests
        r=requests.get('https://api.github.com/repos/'+REPO+('/'+path if path else ''),
                       headers={'Authorization':'Bearer '+os.environ['GITHUB_TOKEN']},allow_redirects=False,timeout=25)
        r.raise_for_status()
        return r.json()
    return json.loads(subprocess.check_output(['gh','api','repos/'+REPO+('/'+path if path else '')],
                                             timeout=60, stderr=subprocess.PIPE))


def private():
    if os.getenv('FC_FUNCTION_NAME') and not os.getenv('GITHUB_ACTIONS') and not os.getenv('GH_TOKEN'):
        if api('')['private'] is not True:raise ValueError('Private storage required')
        return
    if os.getenv('GITHUB_REPOSITORY') != REPO or os.getenv('GITHUB_REF') != 'refs/heads/main':
        raise ValueError('Production branch required')
    if api('')['private'] is not True:
        raise ValueError('Private storage required')


def bucket(day):
    monday=day-timedelta(days=day.weekday())
    return TAG+'-'+monday.strftime('%Y%m%d')


def record(a):
    m = PATTERN.fullmatch(a['name'])
    tag=a['browser_download_url'].split('/')[-2] if '/' in a['browser_download_url'] else ''
    if (not re.fullmatch(re.escape(TAG)+r'(?:-[0-9]{8})?',tag) or not m or a['state'] != 'uploaded' or a.get('digest') != 'sha256:'+m[3]
            or not 0 < a['id'] < 10**14 or not 0 < a['size'] <= 1024**3
            or a.get('uploader',{}).get('login') != 'github-actions[bot]'
            or a['browser_download_url'] != f"https://github.com/{REPO}/releases/download/{tag}/"+a['name']):
        raise ValueError('Invalid private delivery identity')
    expiry = datetime.fromisoformat(a['created_at'].replace('Z','+00:00')) + timedelta(days=90)
    return dict(name='deliver-'+m[2], id=BASE+a['id'], workflow_run=dict(id=int(m[1])),
                expired=expiry<=datetime.now(timezone.utc),expires_at=expiry.isoformat(),
                created_at=a['created_at'], archive_download_url=a['browser_download_url'])


def release(tag,create=False):
    try:
        return api('releases/tags/'+tag)
    except subprocess.CalledProcessError as e:
        if b'HTTP 404' not in (e.stderr or b''):raise
    if not create:return None
    subprocess.run(['gh','release','create',tag,'--repo',REPO,'--target',os.environ['GITHUB_SHA'],
                    '--prerelease','--latest=false','--title','Private verified delivery bundles',
                    '--notes','Private transport for production builds.'],timeout=60)
    return api('releases/tags/'+tag)


def items():
    private()
    today=datetime.now(timezone.utc).date()
    valid={TAG}|{bucket(today-timedelta(days=7*i)) for i in range(15)}
    prefix='refs/tags/'
    tags={r['ref'][len(prefix):] for r in api('git/matching-refs/tags/'+TAG) if r['ref'].startswith(prefix)}
    for tag in sorted(tags & valid,reverse=True):
        yield from release_items(tag)


def release_items(tag):
    rel = release(tag)
    if not rel:return
    for i in range(1,12):
        batch=api(f"releases/{rel['id']}/assets?per_page=100&page={i}")
        for a in batch:
            if a['state']!='uploaded' or not PATTERN.fullmatch(a['name']):continue
            row=record(a)
            if not row['expired']:yield row
        if len(batch)<100:return
    raise RuntimeError('Rotate delivery tag before adding more assets')


def merge(found, candidates, rows):
    for row in rows:
        slug=row['name'][8:]
        if slug not in candidates or row['expired']:continue
        other=found.get(slug)
        if not other or (row['created_at'],row['id'])>(other.get('created_at') or '',other['id']):
            found[slug]=row


def download(ident,dest,limit=1024**3,timeout=600):
    private()
    a=api('releases/assets/'+str(int(ident)-BASE))
    row=record(a)
    if row['expired'] or row['id']!=ident or a['size']>limit:
        raise ValueError('Unavailable release delivery')
    transfer(REPO,os.getenv('GH_TOKEN') or os.environ['GITHUB_TOKEN'],a,dest,max_time=timeout)
    with zipfile.ZipFile(dest) as z:
        if z.testzip() is not None:raise ValueError('Invalid delivery ZIP')
        validate(z,row['name'][8:])
    return a['size']


def validate(z,slug):
    names=z.namelist()
    if len(set(names))!=len(names) or any(n in ('','.','..') or '/' in n or '\\' in n for n in names):
        raise ValueError('Expected flat compact delivery')
    if sum(m.file_size for m in z.infolist())>1024**3:raise ValueError('Delivery too large')
    data=json.loads(z.read('meta.json'))
    rows=data if isinstance(data,list) else [data]
    if not rows:raise ValueError('Empty delivery')
    for row in rows:
        if (row['slug']!=slug or row.get('publishable') is False or row.get('final_clean_verified') is False
                or not row['final'].endswith('.mp4') or
                hashlib.sha256(z.read(row['final'])).hexdigest()!=row['fingerprints']['sha256']):
            raise ValueError('Unverified delivery')


def save(root,slug):
    private()
    root=Path(root)
    if root.name!='_publish_ready' or root.is_symlink() or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,115}',slug):
        raise ValueError('Only compact deliveries may be saved')
    run=os.environ['GITHUB_RUN_ID']
    with tempfile.TemporaryDirectory() as t:
        path=Path(t)/'compact.zip'
        with zipfile.ZipFile(path,'w') as z:
            for f in sorted(root.iterdir()):
                if not f.is_file() or f.is_symlink():raise ValueError('Invalid delivery entry')
                z.write(f,f.name)
        with zipfile.ZipFile(path) as z:validate(z,slug)
        with path.open('rb') as f:digest=hashlib.file_digest(f,'sha256').hexdigest()
        source=path.rename(path.with_name(f'{run}-{slug}-{digest}.zip'))
        tag=bucket(datetime.now(timezone.utc).date())
        release(tag,True)
        subprocess.run(['gh','release','upload',tag,str(source),'--repo',REPO],timeout=600)
        rows=[r for r in release_items(tag) if r['archive_download_url'].endswith('/'+source.name)]
        if len(rows)!=1:raise RuntimeError('Private delivery missing after upload')
        download(rows[0]['id'],path)
        print('Verified private delivery round trip',rows[0]['id'],digest)
        return rows[0]['id']


if __name__=='__main__':
    import sys
    save(*sys.argv[1:])
    with open(os.environ['GITHUB_OUTPUT'],'a') as out:print('saved=yes',file=out)


def describe(ident):
    private()
    row=record(api('releases/assets/'+str(int(ident)-BASE)))
    if row['id']!=ident or row['expired']:raise ValueError('Missing private delivery')
    return row


def restore_cover(env, dest):
    ident=int(env['ORIGIN_ARTIFACT'])
    row=describe(ident)
    if row['name']!='deliver-'+env['SLUG'] or row['workflow_run']['id']!=int(env['ORIGIN_RUN']):
        raise ValueError('Wrong batch for cover repair')
    with tempfile.TemporaryDirectory() as t:
        path=Path(t)/'input.zip'
        download(ident,path)
        with zipfile.ZipFile(path) as z:z.extractall(dest)
