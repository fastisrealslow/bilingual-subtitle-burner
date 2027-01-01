"""Find unattempted original long-event posts. This grants no media approval."""
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

from seed_campaign import NO_MEDIA
from seed_pool_growth import held_programme_hint
from source_admission_guard import restriction
from weibo_long_admission import DISALLOWED, SEEDS


# Require attribution and an event/recorded programme, not a mere mention.
EVENT = re.compile(
    r'林园(?:老师|先生|总)?[】》]?\s*(?:'
    r'(?:\d{4}年)?(?:谈|讲)(?:价值投资|投资|牛市|熊市|股票|医药|消费|市场)|'
    r'(?:[0-9年月日.\-/]{0,12})(?:最新)?(?:讲话[：:]|交流会|投资交流会|圆桌论坛|答疑会|投资者问答)|'
    r'新书发布会.{0,22}互动交流|'
    r'(?:炒股秘籍|财富秘诀)《[^《》]{2,18}》\s*20\d\d[.年/-]\d{1,2}[.月/-]\d{1,2}|'
    r'(?:在)?(?:20\d\d年?)?[^。！？#]{0,12}(?:大咖课|投资策略会|高峰论坛|投资峰会))')
EXCLUDE = re.compile(r'//@|音频|录音|转述|二创|配音|仿声|剪辑|解盘|片段|剪辑版|合集|闭门|私下|内部|AI|人工智能|假冒|冒充|还原|复盘|讲解林园|林园的?弟子',re.I)


def media(item):
    x=item.get('extra')
    if not isinstance(x,dict):return None,None
    path=urlsplit(item.get('video_url') or x.get('video_url') or '').path
    return x.get('video_object_id'),hashlib.sha256(path.encode()).hexdigest() if path else None


def eligible(item, barred, fc):
    try:
        x=item['extra']
        if (item.get('source') not in ('weibo_search','weibo_video') or not isinstance(x,dict)
                or not fc.experiment.long_candidate(item) or x.get('has_video') is not True
                or type(x['duration']) not in (int,float) or not item.get('author','').strip()
                or item['author'].strip() in DISALLOWED | fc.COMPETITOR_AUTHORS):
            return False
        title=item['title']
        raw=x['raw_text']
        mid=x['mid']
        if (not re.fullmatch(r'\d{10,25}',mid) or mid in barred
                or item['id']!='weibo_search:'+mid or item['url']!='https://m.weibo.cn/detail/'+mid
                or not EVENT.search(title[:58]) or restriction(item['url'],[])
                or re.sub(r'(#[^#]{1,80})\[超话\](?=#)',r'\1',raw)[:300]!=title
                or any(pattern.search(raw) for pattern in (EXCLUDE,fc.THIRD_PARTY_TITLE_PAT,
                           fc.NOISE,fc.AI_NOISE,NO_MEDIA)) or held_programme_hint(raw)
                or (set(fc.CLIP_TITLE_PAT.findall(title))-{'股神','秘诀'})
                or ('秘诀' in title and ('林园财富秘诀《' not in title or title.count('秘诀')!=1))
                or any(r.get('no_reprint',0)!=0 or r.get('direct_dispatch',True) is not True
                       or r.get('source_role') in {'reference','catalog_only'}
                       or r.get('reuse_hold_reason') or r.get('diagnostic_only')
                       for r in (item,x))):
            return False
        obj,digest=media(item)
        url=urlsplit(item['video_url'])
        if (not re.fullmatch(r'1034:\d{10,25}',obj) or 'weibo:'+obj in barred
                or digest in barred or item['video_url']!=x['video_url'] or url.scheme!='https'
                or url.netloc!='f.video.weibocdn.com' or not url.path.endswith('.mp4')):
            return False
        params=parse_qs(url.query)
        size=re.fullmatch(r'([1-9]\d{2,3})x([1-9]\d{2,3})\.\d+\.\d+',
                          ','.join(params.get('template',[])))
        return bool(params.get('media_id')==[obj[5:]] and size
                    and int(size[1])>=960 and int(size[2])>=540)
    except (AttributeError,TypeError,ValueError,KeyError):
        return False


def nominations(items,state,fc,*,registry=SEEDS):
    """Do not give an attempted or quarantined video a new identity via a mirror."""
    data=json.loads(Path(registry).read_text())
    blocked=set(map(str,data['research_only_mids']))
    held=data['research_only_videos']+data['quarantined_non_target']
    for n,r in enumerate(held+data['verified_sources']):
        if (n<len(held) or str(r.get('mid')) in blocked
                or r.get('no_reprint') or r.get('direct_dispatch') is False
                or r.get('source_role') in ('catalog_only','reference')
                or r.get('reuse_hold_reason') or r.get('diagnostic_only')):
            blocked.update([str(r.get('mid')),r.get('source_parent_id'),r.get('video_identity_sha256')])
    history=state['dispatched']+state['rejected']+list(state['published'].values())+state.get('pending_retry',[])
    urls={e.get('source_url') or e.get('page_url') for e in history}
    keys={e.get('key') for e in history}
    rows=[i for i in items if i.get('source') in ('weibo_search','weibo_video') and isinstance(i.get('extra'),dict)]
    for i in rows:
        x=i['extra']
        if (i.get('url') in urls or i.get('id') in keys or str(x.get('mid')) in blocked
                or x.get('no_reprint') or x.get('direct_dispatch') is False
                or x.get('source_role') in ('reference','catalog_only')):
            obj,h=media(i)
            blocked.update(['weibo:'+str(obj),h])
    found={id(i) for i in rows if eligible(i,blocked,fc)}
    checked=state.get('_checked_event_pages')
    if checked:
        import time
        seeds=json.loads((SEEDS.parent/'bilibili_seeds.json').read_text())['seeds']
        for row in items:
            k=page_key(row,fc,seeds)
            if k and k in checked and 0<=time.monotonic()-checked[k]<600:
                found.add(id(row))
    return found


def page_key(row,fc,seeds):
    """Only a known long, attributable page with the same native content ID."""
    x=row.get('extra')
    if (row.get('source') not in ('bilibili_collection','bilibili_series','bilibili_search')
            or not isinstance(x,dict) or not fc.experiment.long_candidate(row)
            or x.get('metadata_status')!='known_duration' or x.get('source_role')!='mother_candidate'
            or x.get('direct_dispatch') is not True or type(x.get('no_reprint')) is not int
            or x['no_reprint']!=0 or row.get('video_url') or x.get('video_url') or x.get('mp4_url')
            or not row.get('author') or row['author'] in DISALLOWED | fc.COMPETITOR_AUTHORS
            or any(d.get('reuse_hold_reason') or d.get('diagnostic_only') or d.get('no_reprint')
                   or d.get('direct_dispatch') is False or d.get('source_role') in ('reference','catalog_only')
                   for d in (row,x))):
        return
    b,page,cid=x.get('bvid'),x.get('page'),x.get('cid')
    if (not re.fullmatch(r'BV[0-9A-Za-z]{10}',str(b)) or type(page) is not int or page<1
            or type(cid) is not int or cid<1 or type(x['duration']) not in (int,float)
            or row.get('id')!='bilibili_search:'+b+(f':p{page}' if page>1 else '')
            or row.get('url')!='https://www.bilibili.com/video/'+b+(f'?p={page}' if page>1 else '')):
        return
    title=row.get('title') or ''
    parent=x.get('collection_title') or title
    if (not (re.search(r'股神林园(?:说)?[：:]',title) or
             re.search(r'对话林园|专访林园|林园投资者教育课\d+[：:]',parent))
            or set(fc.CLIP_TITLE_PAT.findall(title))-{'股神','揭秘'}
            or any(p.search(t) for t in (title,parent) for p in
                   (fc.THIRD_PARTY_TITLE_PAT,fc.NOISE,fc.AI_NOISE,EXCLUDE,NO_MEDIA))
            or held_programme_hint(title+parent) or restriction(row['url'],seeds)):
        return
    return (b,page,cid,x['duration'],row['author'],parent,title)


def verify_page(key,data):
    b,page,cid,seconds,author,parent,title=key
    try:
        owner=data['owner']
        if (data['bvid']!=b or data['title']!=parent or owner['name']!=author
                or type(owner['mid']) is not int or owner['mid']<=0 or owner['mid'] in {1700344493,275211725}
                or type(data['rights']['no_reprint']) is not int or data['rights']['no_reprint']!=0):
            return False
        found,=[p for p in data['pages'] if p['page']==page]
        size=found['dimension']
        return (found['cid']==cid and found['duration']==seconds
                and title in (parent,f"林园 P{page} {found['part']}")
                and type(size['width']) is int and type(size['height']) is int
                and size['width']>=960 and size['height']>=540
                and size.get('rotate',0)==0)
    except (KeyError,IndexError,TypeError,ValueError,AttributeError):
        return False


def fetch_page(bvid,timeout):
    import urllib.request
    req=urllib.request.Request('https://api.bilibili.com/x/web-interface/view?bvid='+bvid,
        headers={'User-Agent':'Mozilla/5.0','Referer':'https://www.bilibili.com/'})
    with urllib.request.urlopen(req,timeout=timeout) as response:
        raw=response.read(200001)
    if len(raw)>200000:return {}
    result=json.loads(raw)
    return result.get('data') if result.get('code')==0 else {}


def refresh_pages(items,state,fc,seeds,fetch=fetch_page):
    """Run outside the publication/dispatch lease. Expire evidence in this process."""
    import time
    past=state['dispatched']+state['rejected']+list(state['published'].values())+state.get('pending_retry',[])
    used={r.get('source_url') or r.get('page_url') for r in past}
    keys={r.get('key') for r in past}
    todo=[]
    for i in items:
        if i.get('url') in used or i.get('id') in keys:continue
        k=page_key(i,fc,seeds)
        if k and k not in todo:todo.append(k)
    todo.sort(key=lambda k:(not re.search('对话|专访|教育课',k[5]),k))
    start=0 if len(todo)<=12 else (int(time.time()//1800)*12)%len(todo)
    verified={}
    deadline=time.monotonic()+16
    for k in (todo[start:]+todo[:start])[:12]:
        left=deadline-time.monotonic()
        if left<1:break
        try:
            if verify_page(k,fetch(k[0],min(4,left))):
                verified[k]=time.monotonic()
        except (ValueError,TypeError,AttributeError,OSError):
            continue
    print('长片实时元数据复核',len(todo),'待查，本轮匹配',len(verified),flush=True)
    return verified
