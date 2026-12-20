"""CI upload on the measured QN route, with a definite-before-submit fallback.

Only a positive publication BVID completes an upload. Lost submit responses
remain pending for the existing authenticated archive reconciliation.
"""
import base64
from contextlib import contextmanager, redirect_stdout, redirect_stderr
import hashlib
import io
import json
import logging
from pathlib import Path
import re
import signal
import subprocess
import time

from upload_transport import RemoteUploadPending


class UploadDeadlineExpired(RuntimeError):
    """Not TimeoutError: the SDK catches and retries that exception internally."""


class UploadNotSubmitted(RuntimeError):
    """Positive evidence that no archive creation was accepted on this route."""


def checksum(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024**2),b''):h.update(block)
    return h.hexdigest()


def command_values(cmd):
    i=cmd.index('upload')
    video=Path(cmd[i+1]);cookie=Path(cmd[cmd.index('-u')+1])
    tail=cmd[i+2:]
    if len(tail)%2:raise ValueError('Invalid upload argument pairs')
    values={}
    allowed={'--title','--tid','--copyright','--source','--desc','--tag','--limit','--submit','--cover'}
    for flag,value in zip(tail[::2],tail[1::2]):
        if flag not in allowed | {'--topic-id','--original-sha256','--mission-id','--topic-name'} or flag in values:raise ValueError('Unexpected upload option')
        values[flag]=str(value)
    if (set(values)-{'--topic-id','--original-sha256','--mission-id','--topic-name'}!=allowed or values['--tid']!='207' or values['--copyright']!='3'
            or values['--submit']!='web' or values['--limit']!='1'):
        raise ValueError('Upload does not preserve the approved publication policy')
    if '--topic-id' in values and not re.fullmatch(r'[1-9][0-9]{0,15}', values['--topic-id']):
        raise ValueError('Invalid official topic ID')
    if ('--topic-id' in values) != ('--original-sha256' in values):
        raise ValueError('Activity requires file-specific original review')
    if ('--mission-id' in values or '--topic-name' in values) and (
        '--topic-id' not in values or not re.fullmatch(r'[1-9][0-9]{0,15}',values.get('--mission-id',''))
        or not re.fullmatch(r'[\w·「」 ]{2,20}',values.get('--topic-name',''))):
        raise ValueError('Incomplete official binding')
    from audience_copy import publication_description
    publication_description(values['--title'])
    values['--desc']=publication_description(values['--desc'])
    return video,cookie,values


@contextmanager
def deadline(seconds):
    old=signal.getsignal(signal.SIGALRM)
    def expired(*_):raise UploadDeadlineExpired('CI upload deadline exceeded')
    signal.signal(signal.SIGALRM,expired)
    signal.setitimer(signal.ITIMER_REAL,seconds)
    try:yield
    finally:
        signal.setitimer(signal.ITIMER_REAL,0)
        signal.signal(signal.SIGALRM,old)


def sdk():
    # Same pinned uploader used by the successful upload-only route probes.
    from biliup.plugins.bili_webup import BiliBili,Data
    data=Data()
    return BiliBili(data),data


def current_binding(session, values):
    """A read failure can only remove a topic before submission, never cause a retry."""
    if '--mission-id' not in values:
        return True
    tid=int(values['--topic-id'])
    mission=int(values['--mission-id'])
    def read(endpoint,**params):
        reply=session.get('https://member.bilibili.com/x/vupre/web/topic/'+endpoint,
                          params=dict(params,topic_id=tid),timeout=5,allow_redirects=False).json()
        return reply.get('data') if reply.get('code')==0 else {}
    try:
        info=read('info')
        link=read('mission/check')
        return (info['id']==tid and info['name']==values['--topic-name'] and info['is_valid'] is True
                and info['mission_id']==mission and info['mission_state']==1 and link['mission_id']==mission
                and link['state']==1 and read('type/check',type_id=207)['code']==0)
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        return False


def execute(cmd,expected_sha256,owner_mid,*,topic_closes_at=None):
    started=time.monotonic();submission_entered=False
    old_disable=logging.root.manager.disable
    try:
        video,cookie_path,values=command_values(cmd)
        if not re.fullmatch('[a-f0-9]{64}',str(expected_sha256 or '')) or checksum(video)!=expected_sha256:
            raise ValueError('Actual video checksum differs from the reviewed delivery')
        if '--topic-id' in values and values['--original-sha256'] != expected_sha256:
            raise ValueError('Activity review does not match file')
        payload=json.loads(cookie_path.read_text())
        entries=(payload.get('cookie_info') or {}).get('cookies') or payload.get('cookies') or []
        cookies={c['name']:str(c['value']) for c in entries}
        if cookies.get('DedeUserID')!=str(owner_mid) or not cookies.get('bili_jct'):
            raise ValueError('Uploader account identity mismatch')
        budget=min(600,max(90,video.stat().st_size/(500*1024)))
        with deadline(budget),redirect_stdout(io.StringIO()),redirect_stderr(io.StringIO()):
            logging.disable(logging.CRITICAL)
            client,data=sdk()
            from requests.adapters import HTTPAdapter
            session=client._BiliBili__session
            session.mount('https://',HTTPAdapter(max_retries=0))
            client.login_by_cookies(cookies)
            owner=session.get('https://api.bilibili.com/x/web-interface/nav',timeout=10).json()
            if owner.get('code')!=0 or str((owner.get('data') or {}).get('mid'))!=str(owner_mid):
                raise ValueError('Authenticated uploader is not the intended owner')
            uploaded=client.upload_file(str(video),lines='qn',tasks=1)
            if not isinstance(uploaded,dict) or not uploaded.get('filename'):
                raise ValueError('Upload-only stage has no complete filename')
            if checksum(video)!=expected_sha256:
                raise ValueError('Reviewed video changed during transfer')
            # Preserve the exact approved image. The SDK's cover_up method
            # crops to 16:10, which invalidates the delivered cover proof.
            cover_bytes=Path(values['--cover']).read_bytes()
            cover=session.post('https://member.bilibili.com/x/vu/web/cover/up',
                data={'cover':b'data:image/jpeg;base64,'+base64.b64encode(cover_bytes),
                      'csrf':cookies['bili_jct']},timeout=30).json()
            cover_url=(cover.get('data') or {}).get('url')
            if cover.get('code')!=0 or not isinstance(cover_url,str) or not cover_url.startswith(('http://','https://','//')):
                raise ValueError('Approved cover upload was not confirmed')
            uploaded['title']=values['--title'][:80]
            data.append(uploaded)
            data.title=values['--title'];data.desc=values['--desc'];data.tag=values['--tag']
            data.tid=207;data.copyright=3;data.source=values['--source'];data.cover=cover_url
            # One explicit web submit. Do not let the SDK switch to another
            # API or retry a request after a lost/ambiguous response.
            attached=('--topic-id' in values and current_binding(session,values)
                      and (topic_closes_at is None or time.time()<topic_closes_at))
            if attached:
                from dataclasses import asdict
                submission = asdict(data)
                submission['topic_id'] = int(values['--topic-id'])
                if '--mission-id' in values:
                    name=values['--topic-name']
                    submission.update(mission_id=int(values['--mission-id']),
                        topic_detail=dict(from_topic_id=submission['topic_id'],from_source='arc.web.activity'))
                    tags=[name]+[t.strip() for t in data.tag.split(',') if t.strip() and t.strip()!=name]
                    submission['tag']=','.join(tags[:10])
                    marker=f'#{name}#'
                    desc='\n'.join(line for line in data.desc.splitlines()
                                   if not re.match(r'^\s*素材来源[：:]',line)).strip()
                    if marker not in desc and len(desc)+len(marker)+1<=2000:
                        desc=marker+'\n'+desc
                    submission['desc']=desc
                submission['copyright'] = 1
                submission.pop('source',None)
                if submission.get('creation_statement'):
                    raise ValueError('Unexpected SDK declaration')
                submission.pop('creation_statement',None)
                submission_entered = True
                response = session.post('https://member.bilibili.com/x/vu/web/add',
                    params={'csrf': cookies['bili_jct']}, json=submission,
                    timeout=5, allow_redirects=False).json()
            else:
                submission_entered = True
                response=client.submit_web()
            info=response.get('data') or {}
            bvid=info.get('bvid')
            if response.get('code')==21138 and not info.get('bvid') and not info.get('aid'):
                # The pinned upstream uploader explicitly changes API after
                # this "web unsupported" rejection. It accepted no archive.
                raise UploadNotSubmitted('web_submit_explicitly_unsupported')
            if response.get('code')!=0 or not re.fullmatch(r'BV[a-zA-Z0-9]{10}',str(bvid or '')):
                pending=RemoteUploadPending('CI submit needs authenticated archive reconciliation')
                code=response.get('code')
                pending.safe_evidence=dict(backend='github-qn',phase='submit_response',
                    response_code=code if type(code) is int else None,
                    response_parsed=True,video_sha256=expected_sha256,checked_at=int(time.time()))
                raise pending
        process=subprocess.CompletedProcess(cmd,0,bvid,'')
        process.upload_metrics=dict(topic_attached=attached,backend='github-qn',upload_called=True,fc_invocations=0,
            video_sha256=expected_sha256,bvid=bvid,total_seconds=round(time.monotonic()-started,3),
            completed_at=int(time.time()))
        return process
    except (UploadNotSubmitted,RemoteUploadPending):raise
    except Exception as exc:
        if submission_entered:
            pending=RemoteUploadPending('CI submit outcome is unknown: '+type(exc).__name__)
            pending.safe_evidence=dict(backend='github-qn',phase='submit_response',
                response_parsed=False,error_type=type(exc).__name__,
                video_sha256=expected_sha256,checked_at=int(time.time()))
            raise pending from exc
        raise UploadNotSubmitted(type(exc).__name__) from exc
    finally:
        logging.disable(old_disable)
