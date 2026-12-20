"""Owner-only inspection of the October cutoff. No deletion or media edits."""
import json
import os
import time
import subprocess
from pathlib import Path
from datetime import datetime,timezone,timedelta
from platform_collections import Client, OWNER_MID, CollectionError

CUTOFF=int(datetime(2026,10,9,tzinfo=timezone(timedelta(hours=8))).timestamp())

def archives(c):
    found={}
    for page in range(1,31):
        d=c.call('/x/web/archives',params=dict(status='pubed,not_pubed,is_pubing',pn=page,ps=50,coop=1,interactive=1))
        rows=d['arc_audits']
        for item in rows:
            a=item.get('Archive') or item['archive']
            assert a['mid']==OWNER_MID
            found[a['bvid']]={k:a.get(k) for k in ('aid','bvid','mid','title','state','state_desc','is_only_self','no_public','pubdate','ptime','online_time','ctime','duration','tid','copyright','mission_id')}
        count=d.get('page',{}).get('count')
        if len(rows)<50 or (count and page*50>=count):
            if count and len(found)!=count:raise ValueError('archive_count_changed')
            return found
        time.sleep(.5)
    raise ValueError('incomplete')

def save(data):
    subprocess.run(['openssl','cms','-encrypt','-binary','-aes-256-cbc','-outform','DER','-out','/tmp/archive.cms','linyuan/retirement_recipient.pem'],input=json.dumps(data,ensure_ascii=False).encode(),check=True)

import hashlib
EXPECTED='bde799d699af975a38792dd7796ee33cf97b2a153fa5da7fb32c92c8a9ba0997'

def target(a):
    selected={b:v for b,v in a.items() if 0<(v['ptime'] or 0)<CUTOFF and '林园' in v['title'] and v['tid']==207}
    digest=hashlib.sha256(json.dumps(sorted((b,v['aid'],v['ptime'],v['title']) for b,v in selected.items())).encode()).hexdigest()
    if len(selected)!=189 or digest!=EXPECTED:
        raise ValueError('Scope changed')
    return selected

def visible(v):
    return v['state']==0 and v['is_only_self']==0 and v['no_public']==0

def run(c):
    current=archives(c)
    chosen=target(current)
    todo=sorted([b for b in chosen if visible(chosen[b])],key=lambda b:chosen[b]['ptime'])
    log={}
    save(dict(archives=current,actions=log))
    for i,b in enumerate(todo):
        v=current[b]
        if v['is_only_self']==1:continue
        if not visible(v) or v['mid']!=OWNER_MID or v['aid']!=chosen[b]['aid']:raise ValueError('State changed')
        try:
            c.call('/x/vu/web/edit/visibility',form=True,params={'csrf':c.csrf},payload=dict(aid=v['aid'],is_only_self=1))
            log[b]='accepted'
        except CollectionError as exc:
            log[b]=str(exc)
            print('Visibility request stopped',i,str(exc),flush=True)
            if str(exc) in ('api_-412','api_-352','api_-509','api_-400','api_-101','api_-111') or not str(exc).startswith('api_') or sum(x!='accepted' for x in log.values())>=3 or i==0:
                break
        time.sleep(1.6)
        if i==0 or (i+1)%40==0:
            time.sleep(3)
            current=archives(c)
            target(current)
            save(dict(archives=current,actions=log))
            confirmed=sum(current[k]['is_only_self']==1 for k in chosen)
            print('Checked',i+1,'private',confirmed,flush=True)
            if i==0 and current[b]['is_only_self']!=1:break
    time.sleep(5)
    current=archives(c)
    save(dict(archives=current,actions=log))
    remaining=sum(v['is_only_self']!=1 for v in target(current).values())
    print('Unconfirmed',remaining,flush=True)
    if remaining:raise SystemExit(1)

if __name__=='__main__':
    c=Client(os.environ['BILIBILI_COOKIES'])
    c.identity()
    run(c)
