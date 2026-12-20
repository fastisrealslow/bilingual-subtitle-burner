"""Read-only discovery. No archives, campaign catalog or publication history as input."""
import json
import os
import time
from pathlib import Path

from platform_collections import Client, CollectionError

TID = 207
WORDS = ('财经','商业','投资','消费','宏观经济','金融','理财','产业','股市','年度观察')
BASE = '/x/vupre/web/topic/'

def feeds():
    for version in ('type','type/v2'):
        for page in range(3):
            yield version+':'+str(page),version,dict(type_id=TID,pn=page,ps=20,title='',platform='pc')
    for word in WORDS:
        yield 'search:'+word,'search',dict(keywords=word,page_size=30,offset=0)

def probe(c):
    rows={}
    for key,path,params in feeds():
        try:
            data=c.call(BASE+path,params=params)
            rows[key]=data
        except CollectionError as exc:
            rows[key]=dict(error=str(exc))
        time.sleep(.35)
    return rows

if __name__=='__main__':
    client=Client(os.environ['BILIBILI_COOKIES'])
    client.identity()
    Path('/tmp/discovery.json').write_text(json.dumps(probe(client),ensure_ascii=False))
