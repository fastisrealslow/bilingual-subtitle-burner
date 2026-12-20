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

if __name__=='__main__':
    c=Client(os.environ['BILIBILI_COOKIES'])
    c.identity()
    a=archives(c)
    save(dict(archives=a))
    print('Verified rows',len(a))
