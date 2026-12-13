"""Optional second cover from the same Bilibili page and instant.

Never replace the accepted mother or its fingerprint. Only image assets leave
the temporary directory. Do not send creator credentials to the media CDN.
"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time
import urllib.request
from urllib.parse import urlsplit

from ci_fetch_bilibili import UA, requested_page, via_pagelist

MAX_BYTES = 256 * 1024 * 1024


def public_copy(url, duration, target):
    match = re.fullmatch(r'https://www\.bilibili\.com/video/(BV[a-zA-Z0-9]{10})/?(?:\?p=\d+)?',url)
    if not match:
        raise ValueError('Unsupported origin')
    bvid, page = match[1], requested_page(url)
    op = urllib.request.build_opener()
    op.addheaders = [('User-Agent',UA),('Referer','https://www.bilibili.com/')]
    metadata = via_pagelist(op,bvid,page,include_metadata=True)
    cid = int(metadata['cid'])
    if cid <= 0 or abs(metadata['expected_duration'] - duration) > 1.5:
        raise ValueError('Page duration differs from mother')
    endpoint = (f'https://api.bilibili.com/x/player/playurl?bvid={bvid}&cid={cid}'
                '&qn=64&fnval=0&platform=html5')
    with op.open(endpoint,timeout=10) as response:
        result = json.load(response)
    data = result.get('data') or {}
    if result.get('code') != 0 or data.get('quality') != 64 or len(data.get('durl',[])) != 1:
        raise ValueError('No complete public 720p representation')
    track = data['durl'][0]
    size = int(track['size'])
    media = urlsplit(track['url'])
    host = media.hostname or ''
    trusted = (host.endswith(('.bilivideo.com','.bilivideo.cn'))
               or re.fullmatch(r'upos-[a-z0-9]+-mirrorakam\.akamaized\.net',host))
    if (not 0 < size <= MAX_BYTES or abs(track['length']/1000-duration) > .5
            or media.scheme not in ('http','https') or not trusted
            or media.username or media.port):
        raise ValueError('Unexpected public track')
    digest = fetch_track(op,media._replace(scheme='https').geturl(),size,target)
    return dict(bvid=bvid,page=page,cid=cid,rendition_sha256=digest)


def fetch_track(op, url, size, target, *, block=4*1024*1024):
    """Bound concurrent reads to four ranges of one version of the same file."""
    deadline = time.monotonic()+210
    def read(start, etag=None):
        end=min(start+block,size)-1
        if time.monotonic() >= deadline:
            raise TimeoutError('Public track budget exceeded')
        headers={'Range':f'bytes={start}-{end}'}
        if etag:
            headers['If-Range']=etag
        with op.open(urllib.request.Request(url,headers=headers),timeout=20) as stream:
            version=stream.headers.get('ETag')
            if size>block:
                if (stream.status!=206 or stream.headers.get('Content-Range')!=f'bytes {start}-{end}/{size}'
                        or not version or version.startswith('W/') or (etag and version!=etag)):
                    raise ValueError('Range or version mismatch')
            elif stream.status not in (200,206):
                raise ValueError('Incomplete track')
            payload=stream.read(end-start+2)
            if len(payload)!=end-start+1:
                raise ValueError('Truncated public track')
            return version,payload
    digest=hashlib.sha256()
    etag,first=read(0)
    with target.open('xb') as dest, ThreadPoolExecutor(max_workers=4) as pool:
        dest.write(first)
        digest.update(first)
        for offset in range(block,size,4*block):
            starts=range(offset,min(size,offset+4*block),block)
            for _,payload in pool.map(lambda start:read(start,etag),starts):
                dest.write(payload)
                digest.update(payload)
        if dest.tell()!=size or time.monotonic()>deadline:
            raise ValueError('Public track outside budget')
    return digest.hexdigest()



def same_frame(source, alternate, second, face):
    """Check both the full content and the exact face region before any tone adjustment."""
    import cv2
    import numpy as np
    def frame(path):
        result = subprocess.run(['ffmpeg','-loglevel','error','-ss',f'{second:.3f}',
            '-i',str(path),'-frames:v','1','-f','image2pipe','-vcodec','png','-'],
            check=True,capture_output=True,timeout=12)
        return cv2.imdecode(np.frombuffer(result.stdout,np.uint8),cv2.IMREAD_GRAYSCALE)
    original, alternative = frame(source),frame(alternate)
    h,w = alternative.shape
    if min(w,h)!=720 or abs(original.shape[1]/original.shape[0]-w/h)>.005:
        raise ValueError('Rendition framing changed')
    aligned = cv2.resize(original,(w,h),interpolation=cv2.INTER_AREA)
    x,y,fw,fh = face
    if min(fw,fh)<96 or min(x,y)<0 or x+fw>w or y+fh>h:
        raise ValueError('Invalid original face region')
    diff = cv2.absdiff(aligned,alternative)
    whole = float(diff.mean())
    local = float(diff[y:y+fh,x:x+fw].mean())
    if whole>6 or local>9:
        raise ValueError('Picture or speaker differs at selected time')
    return dict(frame_mae=round(whole,3),face_mae=round(local,3))


def try_public_portrait(source, url, duration, start, end, title, speaker, output,
                        reference, preferred_time, producer, *, scene_only=False):
    if not url or not duration:
        return False
    try:
        import signal
        if hasattr(signal,'getitimer') and 0 < signal.getitimer(signal.ITIMER_REAL)[0] < 300:
            return False
        width,height=producer.video_size(source)
        if min(width,height)<=720 or (scene_only and width<height):
            return False
        with tempfile.TemporaryDirectory(dir=output.parent,prefix='cover-public-') as tmp:
            temp = Path(tmp)
            alternate = temp/'public.mp4'
            receipt = public_copy(url,duration,alternate)
            if (min(producer.video_size(alternate))!=720
                    or abs(float(producer.probe(alternate,'format=duration'))-duration)>.5):
                return False
            picture = temp/output.name
            style='scene' if scene_only else 'editorial'
            producer.make_cover(alternate,start,end,title,speaker,picture,style=style,
                                clean_scene_crop=scene_only, reference_path=reference,
                                preferred_time=preferred_time)
            sidecar = Path(str(picture)+'.proof.json')
            proof = json.loads(sidecar.read_text())
            identity = proof['source_identity']
            face = identity['face_box']
            if scene_only:
                # Scene detection happens after the original-pixel crop. Map
                # back to video coordinates before comparing the source face.
                crop = identity['source_frame_crop']
                if (proof.get('style')!='scene' or crop.get('source_filter_applied') is not False
                        or not all(proof.get(k) is True for k in ('no_added_text','no_qr',
                            'no_black_bars','feed_safe_face','face_fully_visible'))):
                    return False
                second = crop['source_second']
                x,y,_,_=crop['crop']
                face = [x+face[0],y+face[1],*face[2:]]
            else:
                second = identity['source_second']
            # The alternative must clear the higher tier, never trade down.
            if not (start<=second<end and identity['sharpness']>=60 and identity['cosine_score']>=.55):
                return False
            receipt.update(same_frame(source,alternate,second,face))
            receipt.update(mother_sha256=producer._file_sha256(source),source_second=second)
            proof['public_rendition'] = receipt
            sidecar.write_text(json.dumps(proof,ensure_ascii=False,indent=2))
            files = [picture,sidecar,Path(str(picture)+'.identity.json'),
                     temp/proof['feed_preview'],temp/proof['thumbnail']]
            if not all(f.parent==temp and f.is_file() and not f.is_symlink() for f in files):
                return False
            # Keep an already usable primary intact even if a file operation fails.
            backups = {}
            try:
                for f in files:
                    dest = output.parent/f.name
                    backups[dest] = dest.read_bytes() if dest.exists() else None
                    f.replace(dest)
            except OSError:
                for dest,old in backups.items():
                    if old is None:
                        dest.unlink(missing_ok=True)
                    else:
                        dest.write_bytes(old)
                raise
            return True
    except Exception as exc:
        # This optional download must not expose a temporary stream URL in logs.
        import traceback
        location=traceback.extract_tb(exc.__traceback__)[-1]
        print('[封面] 同源公开版本未采用',type(exc).__name__,location.name,location.lineno,flush=True)
        return False
