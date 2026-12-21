"""At most one short, evidence-based reading note per release. No pin or retry."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

from platform_chapters import plan, recent
from platform_collections import Client, CollectionError, OWNER_MID

ROOT = Path('linyuan/.automation')
TERMS = re.compile('白酒|茅台|五粮液|医药|牙科|眼科|老龄化|出生人口|房地产|服装|汽车|消费降级|生产效率|牛磺酸|片仔癀|可转债|港股|估值|市盈率|股息率|牛市|熊市|满仓|杠杆|垄断|能力圈|外资|现金流|股息|分红|复利|仓位|新能源|人工智能|风险管理|核心资产|商业模式|资产配置|选股|财务数据|供需')
ASPECT = re.compile('积压|库存|成本|定价|产能|股息率|分红|估值|仓位|风险|需求|价格|回报率|利润|股价|折价|盈利|供需|涨价|降价')


def valid(v, p):
    return (v.get('state') == 0 and v.get('bvid') == p['bvid']
            and v['owner']['mid'] == OWNER_MID and v['title'] == p['title']
            and abs(v['duration'] - p['duration_sec']) <= 2
            and abs(v['pubdate'] - p['ts']) < 86400
            and v['cid'] == p.get('replacement_cid', v['cid']))


def select(v, pool, lookup):
    cards = [c for c in plan(v['desc'],v['duration']) if c['from'] >= 8]
    terms = set(TERMS.findall(v['title']))
    by_term = {t:c for c in cards for t in TERMS.findall(c['content'])}
    terms.update(by_term)
    # Related company/industry clips may use different literal terms.
    family = {'白酒','茅台','五粮液'}
    ranked = []
    for p in pool:
        if (not 0 < v['pubdate'] - p['ts'] <= 14*86400 or p['bvid']==v['bvid']
                or p['title']==v['title'] or not re.fullmatch(r'BV\w{10}',p['bvid'])):
            continue
        common = terms.intersection(TERMS.findall(p['title']))
        exact = len(common)
        if not common and terms & family and '白酒' in terms | set(TERMS.findall(p['title'])):
            common = set(TERMS.findall(p['title'])) & family
        if common:
            ranked.append((exact,bool(common.intersection(by_term)),p['ts'],p,common))
    for *_, p, common in sorted(ranked,key=lambda r:r[:3],reverse=True)[:3]:
        other = lookup(p['bvid'])
        season = other.get('ugc_season') or {}
        if (not valid(other,p) or not season.get('id') or not season.get('title','').startswith('林园')
                or not 0 < v['pubdate']-other['pubdate'] <= 14*86400):
            continue
        term = min(common,key=lambda t:(t not in by_term,not re.search(re.escape(t)+"(?:"+ASPECT.pattern+")",p["title"]),-len(t),t))
        card = by_term.get(term)
        label = p['title'].removeprefix('林园：').rstrip('。')
        aspect = re.search(re.escape(term)+'('+ASPECT.pattern+')',label)
        if aspect and aspect[0] not in v['title']:
            second = ('另一段聊的是' if card else '这段也提到')+aspect[0]
        elif len(label)<=24 and term in label[:10] and re.fullmatch(r'[一-龥，、？0-9A-Za-z %]+',label):
            second = ('同一个话题，另一段讲的是' if card else '聊到'+term+'，还有这段')+'《'+label+'》'
        else:
            continue
        if card or not cards:
            return (stamp(card) if card else '') + second+' https://www.bilibili.com/video/'+p['bvid']
    if cards:
        card = max(cards,key=lambda c:len(c['content']))
        if len(card['content'])>=5:
            return stamp(card).rstrip()
    return ''


def stamp(card):
    m,s = divmod(card['from'],60)
    label = card['content']
    suffix = '？' if re.search('什么|为什么|怎么|多少|如何|吗$',label) else '。'
    prefix = '从这里听林园聊' if len(label)<=4 else ''
    return f'{m:02}:{s:02} '+prefix+label+suffix+'\n'


def replies(c,v):
    d=c.call('/x/v2/reply/main',public=True,params=dict(type=1,oid=v['aid'],next=0,mode=2))
    rows=list(d.get('replies') or [])
    rows.extend(d.get('top_replies') or [])
    if (d.get('top') or {}).get('upper'):
        rows.append(d['top']['upper'])
    cursor=d['cursor']
    return [r for r in rows if str(r['mid'])==str(OWNER_MID)],(cursor['all_count'] if cursor['is_end'] else 21)


def public_receipt(v,digest):
    public=Client(os.environ['BILIBILI_COOKIES'])
    public.session.cookies.clear()
    for r in replies(public,v)[0]:
        body=r['content']
        message=body['message']
        if r.get('state')!=0 or hashlib.sha256(message.encode()).hexdigest()!=digest:
            continue
        url=next((w for w in message.split() if w.startswith('https://')),None)
        return dict(status='public',rpid=str(r['rpid']),link_recognized=(
            (body.get('jump_url') or {}).get(url,{}).get('state')==0 if url else None))
    return dict(status='pending_verification')


def reserve(b,message):
    # Durable reservation before POST. A failed push, timeout or moderation
    # hold must never cause a second automatic submission.
    file=ROOT/'comment_receipts'/(b+'.json')
    file.parent.mkdir(exist_ok=True)
    with file.open('x') as f:
        json.dump(dict(reserved_at=int(time.time()),sha256=hashlib.sha256(message.encode()).hexdigest()),f)
    for args in [['add','-f',str(file)],['commit','-m','登记单次评论 '+b,'--',str(file)],['push','origin','HEAD:main']]:
        subprocess.run(['git',*args],check=True,stdout=subprocess.DEVNULL)


def process(c,p,pool,apply=False):
    b=p['bvid']
    receipt=ROOT/'comment_receipts'/(b+'.json')
    if receipt.exists():
        if time.time()-json.loads(receipt.read_text())['reserved_at']>7200:
            return dict(status='reserved')
        return public_receipt(c.video(b),json.loads(receipt.read_text())['sha256'])
    v=c.video(b)
    if not valid(v,p):
        return dict(status='changed')
    message=select(v,pool,c.video)
    if not message:
        return dict(status='no_match')
    rows,count=replies(c,v)
    if rows or count>20:
        return dict(status='existing_or_incomplete')
    if not apply:
        return dict(status='preview',message=message)
    reserve(b,message)
    current=c.video(b)
    if not valid(current,p) or current['cid']!=v['cid'] or current['desc']!=v['desc']:
        return dict(status='changed')
    c.session.headers.update(Referer='https://www.bilibili.com/video/'+b,Origin='https://www.bilibili.com')
    result=c.call('/x/v2/reply/add',public=True,form=True,
                  payload=dict(type=1,oid=v['aid'],message=message,plat=1,root=0,parent=0))
    rid=str(result['rpid'])
    time.sleep(5)
    observed=public_receipt(v,hashlib.sha256(message.encode()).hexdigest())
    return dict(observed,submitted_rpid=rid,message=message)


if __name__=='__main__':
    c=Client(os.environ['BILIBILI_COOKIES'])
    c.identity()
    state=json.loads((ROOT/'fc_state.json').read_bytes())
    pool=[p for r in state['published'].values() for p in r.get('parts',[])
          if p.get('status')=='published' and p.get('ts') and p.get('title')
          and p.get('duration_sec') and p.get('bvid')]
    for p in reversed(recent(state,time.time())):
        if p['ts'] < int(os.environ['START_TS']):
            continue
        try:
            print(p['bvid'],process(c,p,pool,apply=os.environ.get('APPLY')=='yes'),flush=True)
        except CollectionError as exc:
            print(p['bvid'],str(exc),flush=True)
            raise SystemExit(1)
