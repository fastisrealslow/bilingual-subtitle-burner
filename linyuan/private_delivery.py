"""Repository-bound Release transport. Never relay GitHub auth to blob storage."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import tempfile
import time
import urllib.request as web
from urllib.parse import urlsplit


def lookup(repo, source, get):
    source,sep,pin=source.partition('#')
    if sep and not re.fullmatch('sha256:[0-9a-f]{64}',pin):
        raise ValueError('Invalid staging pin')
    prefix='https://github.com/'+repo+'/releases/download/'
    if not source.startswith(prefix):
        raise ValueError('Untrusted source')
    match=re.fullmatch(r'(staging)/([a-zA-Z0-9_-][a-zA-Z0-9._-]{0,180}\.mp4)',source[len(prefix):])
    if not match:
        raise ValueError('Invalid staging locator')
    tag,name=match.groups()
    release=get('/releases/tags/'+tag)
    if release.get('tag_name')!=tag or type(release.get('id'))!=int:
        raise ValueError('Invalid release')
    for page in range(1,101):
        assets=get(f"/releases/{release['id']}/assets?per_page=100&page={page}")
        for asset in assets:
            if asset.get('name')==name and asset.get('state')=='uploaded':
                if sep and asset.get('digest')!=pin:
                    raise ValueError('Staged source has changed')
                return asset
        if len(assets)<100:break
    raise ValueError('Staged asset not found')


def archived_source(repo, candidate, history, get):
    """Only reuse the exact original mother for an already admitted recut."""
    page=candidate.get('page_url')
    if not page or not page.startswith(('https://','http://')):
        return None
    prefix='https://github.com/'+repo+'/releases/download/staging/'
    links={e['asset_url'] for e in history if e.get('source_url')==page
           and re.fullmatch(r'[a-zA-Z0-9_-]{1,160}',e.get('slug') or '')
           and e.get('asset_url')==prefix+e['slug']+'.mp4'}
    if len(links)!=1:
        return None
    source=links.pop()
    asset=lookup(repo,source,get)
    if (asset.get('browser_download_url')!=source or type(asset.get('id'))!=int
            or asset['id']<=0 or type(asset.get('size'))!=int or not 0<asset['size']<2**31
            or not re.fullmatch('sha256:[0-9a-f]{64}',asset.get('digest') or '')):
        return None
    return source+'#'+asset['digest']


def transfer(repo, token, asset, dest, max_time=1620, opener=None):
    ident=asset.get('id')
    size=asset.get('size')
    digest=asset.get('digest')
    if (not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',repo)
            or not token or type(ident)!=int or ident<=0 or type(size)!=int or not 0<size<2**31
            or not re.fullmatch('sha256:[a-f0-9]{64}',str(digest))):
        raise ValueError('Missing immutable Release metadata')
    dest=Path(dest)
    dest.parent.mkdir(exist_ok=True,parents=True)
    request=web.Request(f'https://api.github.com/repos/{repo}/releases/assets/{ident}',
                        headers={'Accept':'application/octet-stream'})
    request.add_unredirected_header('Authorization','Bearer '+token)
    start=time.monotonic()
    temp=None
    try:
        with (opener or web.urlopen)(request,timeout=min(120,max_time)) as response:
            target=urlsplit(response.geturl())
            if target.scheme!='https' or target.hostname not in {
                    'api.github.com','release-assets.githubusercontent.com','objects.githubusercontent.com'}:
                raise ValueError('Unexpected asset host')
            with tempfile.NamedTemporaryFile(dir=dest.parent,delete=False) as out:
                temp=Path(out.name)
                h=hashlib.sha256()
                while chunk:=response.read(1024*1024):
                    if time.monotonic()-start>max_time or out.tell()+len(chunk)>size:
                        raise ValueError('Transfer limit exceeded')
                    h.update(chunk);out.write(chunk)
                if out.tell()!=size or not hmac.compare_digest('sha256:'+h.hexdigest(),digest):
                    raise ValueError('Release checksum mismatch')
        temp.replace(dest)
    finally:
        if temp:temp.unlink(missing_ok=True)
    return True


if __name__=='__main__':
    repo=os.environ['GITHUB_REPOSITORY']
    if repo!='fastisrealslow/bilingual-subtitle-burner':
        raise SystemExit('Private origin only')
    token=os.environ['GH_TOKEN']
    def get(path):
        req=web.Request('https://api.github.com/repos/'+repo+path)
        req.add_unredirected_header('Authorization','Bearer '+token)
        with web.urlopen(req,timeout=30) as response:return json.load(response)
    try:
        transfer(repo,token,lookup(repo,os.environ['SOURCE'],get),'_src/video.mp4',3000)
    except Exception as exc:
        raise SystemExit('Staging read failed: '+type(exc).__name__) from None
