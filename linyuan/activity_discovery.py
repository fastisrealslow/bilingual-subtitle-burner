"""Pure read-only Bilibili discovery. No archive, prior catalog or submitted titles."""
import json
import os
import re
import time
from pathlib import Path

from platform_collections import Client, CollectionError

TID = 207
WORDS = ('财经','商业','投资','消费','宏观经济','金融','理财','产业','股市','经济','企业','年度复盘')
BASE = '/x/vupre/web/topic/'
TASKS = ('arena/v2/task/list','arena/v2/my/tasks','creative_challenge_activity/task_list',
         'fri/task/list','fri/task/waiting_info','fri/task/tab/show')
FINANCE = re.compile('|'.join(WORDS)+r'|港股|可转债|基金|估值|白酒|医药|养老|制造业|股息|房地产|A股')


def feeds():
    yield 'type', 'type', dict(type_id=TID,pn=0,ps=20,title='')
    for page in range(3):
        yield 'type/v2:'+str(page),'type/v2',dict(type_id=TID,pn=page,ps=20,title='',platform='pc')
    for word in WORDS:
        yield 'search:'+word,'search',dict(keywords=word,page_size=30,offset=0)


def candidates(feeds_data):
    found={}
    for key,data in feeds_data.items():
        for rank,t in enumerate(data.get('result',data).get('topics') or [],1):
            tid=t.get('topic_id') or t.get('id')
            name=t.get('topic_name') or t.get('name')
            mission=t.get('mission_id')
            if not (type(tid) is int and tid>0 and type(mission) is int and mission>0
                    and isinstance(name,str) and 0<len(name)<=80):
                continue
            if re.search(r'考研|考试|考证|招聘|招生|校园招聘',name):
                continue
            if not FINANCE.search(name+' '+str(t.get('activity_description') or t.get('act_protocol') or '')):
                continue
            row=found.setdefault((tid,mission,name),dict(topic_id=tid,name=name,mission_id=mission,hits={}))
            row['hits'].setdefault(key,rank)
    return sorted(found.values(),key=lambda t:(-len(t['hits']),t['topic_id']))


def verify(row,call):
    tid=row['topic_id']
    info=call('info',topic_id=tid)
    if (info.get('id')!=tid or info.get('name')!=row['name'] or not info.get('is_valid')
            or info.get('mission_id')!=row['mission_id'] or info.get('mission_state')!=1):
        return 'inactive'
    link=call('mission/check',topic_id=tid)
    if link.get('state')!=1 or link.get('mission_id')!=row['mission_id']:
        return 'unbound'
    if call('type/check',topic_id=tid,type_id=TID).get('code')!=0:
        return 'category_excluded'
    # A topic lock date is NOT a task deadline.
    date=re.search(r'(20\d\d)年(\d{1,2})月(\d{1,2})日',str(link.get('content','')))
    row.update(label=info.get('activity_text',''),summary=info.get('activity_description',''),
               period_hint='-'.join(x.zfill(2) for x in date.groups()) if date else None)
    return 'active'


def task_rows(obj):
    if isinstance(obj,dict):
        if obj.get('task_id') and obj.get('task_title'):
            yield obj
        for item in obj.values():
            yield from task_rows(item)
    elif isinstance(obj,list):
        for item in obj:
            yield from task_rows(item)


def scan(c,now,pause=time.sleep):
    errors={}
    def read(path,public=False,**params):
        pause(.25)
        data=c.call(path if public else BASE+path,public=public,params=params)
        if not isinstance(data,dict):
            raise CollectionError('bad_schema')
        return data
    source={}
    for key,path,params in feeds():
        try:
            data=read(path,**params)
            if 'topics' not in data.get('result',data):
                raise CollectionError('missing_topics')
            source[key]=data
        except CollectionError as exc:
            errors[key]=str(exc)
    tasks={}
    for path in TASKS:
        try:
            data=read('/x/up-activity-interface/'+path,True)
            for t in task_rows(data):
                if int(t.get('end_time') or 0)>now>=int(t.get('start_time') or 0):
                    tasks[str(t['task_id'])]=t
        except CollectionError as exc:
            errors[path]=str(exc)
    pages={}
    for page in range(1,9):
        try:
            data=read('/x/activity/page/list',True,plat=1,pn=page,ps=20)
            for t in data['list'] or []:
                if (t.get('state')==1 and t['stime']<=now<t['etime'] and FINANCE.search(t['name'])
                        and t['pc_url'].startswith('https://www.bilibili.com/')):
                    pages[t['id']]={k:t[k] for k in ('name','pc_url','stime','etime')}
            if page*20>=data['total']:
                break
        except (CollectionError,KeyError) as exc:
            errors['public']=str(exc)
            break
    rows=candidates(source)
    for r in rows:
        try:
            r['status']=verify(r,read)
        except CollectionError as exc:
            errors['topic:'+str(r['topic_id'])]=str(exc)
            r['status']='unknown'
        r['task_matches']=sum(1 for t in tasks.values() if
            t.get('topic_id')==r['topic_id'] or '#'+r['name']+'#' in json.dumps(t,ensure_ascii=False))
    return dict(checked_at=now,feeds=len(source),errors=errors,topics=rows,public_calls=list(pages.values()),
                active_finance_tasks=sum(bool(FINANCE.search(str(t['task_title']))) for t in tasks.values()))


if __name__=='__main__':
    client=Client(os.environ['BILIBILI_COOKIES'])
    client.identity()
    result=scan(client,int(time.time()))
    from activity_topics import public_data,topic_card
    for row in result['topics']:
        if row['status']!='active':
            continue
        try:
            time.sleep(.3)
            data=public_data('app.bilibili.com','/x/topic/web/details/top',
                             topic_id=row['topic_id'],source='Web')
            row['card']=topic_card(row,data,result['checked_at'])
        except (OSError,KeyError,ValueError,TypeError):
            result['errors']['card:'+str(row['topic_id'])]='unavailable'
    Path('/tmp/discovery.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
