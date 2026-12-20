"""Join the blind scan to verified stock only after discovery has finished."""
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from activity_discovery import FINANCE
from activity_topics import resolve_topic,auto_option,auto_matches,evidence,content_score,automatic_media_ok

ROOT = Path('linyuan')
REPORT = Path('site/activity_discovery.json')
CATALOG = ROOT/'activity_topics.json'
MANAGED = 'stock-scan-v1'
TTL = 12*3600


def inventory():
    sys.path.insert(0,str(ROOT.resolve()/'fc'))
    from fc.index import source_inventory, automatic_cover_policy_current
    state=json.loads((ROOT/'.automation/fc_state.json').read_bytes())
    data=json.loads((ROOT/'.automation/source_inventory.json').read_bytes())
    ready=set()
    counts=source_inventory(state,data,ready_parts=ready)
    used=set()
    checks={}
    for release in state['published'].values():
        for p in release.get('parts') or []:
            used.add((p.get('fingerprints') or {}).get('sha256'))
            topic=p.get('activity_topic') or {}
            if topic.get('topic_id') and p.get('status')=='published':
                checks.setdefault(topic['topic_id'],[]).append(dict(
                    bvid=p.get('bvid'),status=(p.get('activity_topic_check') or {}).get('status','pending')))
    parts={}
    if counts['inventory_fresh']:
        for r in data['artifacts']:
            for p in r.get('parts',[]):
                digest=p.get('sha256')
                if ((r['artifact_id'],p['index'],digest) in ready and digest not in used
                        and p.get('render_mode')!='audio_card' and automatic_cover_policy_current(p,time.time())
                        and p.get('status')=='verified' and re.fullmatch('[a-f0-9]{64}',digest or '')):
                    parts[digest]=p
    return counts['inventory_fresh'],parts,checks


def verified_rule(rule,row,now):
    if not isinstance(rule,dict):
        return False
    link=urlsplit(str(rule.get('rule_url','')))
    fields=('opens_at','closes_at','min_duration_sec')
    return (rule.get('mission_id')==row['mission_id'] and rule.get('topic_name')==row['name']
            and rule.get('entry')=='official_topic_only' and rule.get('requirements_verified') is True
            and link.scheme=='https' and link.hostname=='www.bilibili.com' and link.path not in ('','/')
            and all(type(rule.get(f)) is int for f in fields)
            and rule['opens_at']<=now<rule['closes_at'] and rule['min_duration_sec']>=0)


def match(report,stock,catalog,previous):
    fresh,parts,checks=stock
    now=report['checked_at']
    old={(x['topic_id'],x['mission_id']):x for x in previous.get('topics',[]) if x['status']=='active'}
    originals=catalog.get('original_reviews',{})
    rules=catalog.get('verified_rules',{})
    campaigns=[c for c in catalog['campaigns'] if c.get('managed_by')!=MANAGED]
    report.update(inventory_fresh=fresh,stock_count=len(parts) if fresh else None,eligible_pairs=0)
    parts={sha:p for sha,p in parts.items() if automatic_media_ok(p)} if fresh else {}
    options=[]
    report['original_count']=sum(bool(evidence(catalog,sha,p)) for sha,p in parts.items()) if fresh else None
    for row in report['topics']:
        if row['status']!='active':
            continue
        tid=row['topic_id']
        prior=old.get((tid,row['mission_id']))
        row['first_seen']=prior.get('first_seen',now) if prior else now
        row['post_checks']=checks.get(tid,[])
        terms=set(FINANCE.findall(row['name']+' '+(row.get('summary') or '')))
        row['related']=sum(bool(terms.intersection(FINANCE.findall(p.get('title') or '')))
                           for p in parts.values()) if fresh else None
        row['eligible']=0
        rule=rules.get(str(tid))
        confirmed=verified_rule(rule,row,now)
        row['rule_verified']=confirmed
        option=auto_option(row,now) if rule is None else None
        if option:
            options.append(option)
        row['auto_topic']=bool(option)
        if option and option.get('prior_reward'):
            row['duration_floor']=option['min_duration_sec']
            row['prior_reward']=True
        row['content_matches']=sum(bool(content_score(option['topic_name'],p)) for p in parts.values()) if fresh and option else 0
        row.pop('card',None)
        if not fresh:
            continue
        # A title overlap is a hint only. A file requires separate evidence
        # of authorship and an exact rule/mission match, even on the same topic.
        if confirmed:
            row['deadline']=rule['closes_at']
            row['duration_floor']=rule['min_duration_sec']
            allowed={sha:originals[sha] for sha in parts if sha in originals and
                     rule['rule_url'] in originals[sha].get('approved_rules',[]) and
                     tid in originals[sha].get('approved_topic_ids',[])}
            candidate=dict(entry='official_topic_only',topic_id=tid,topic_name=row['name'],
                mission_id=row['mission_id'],opens_at=rule['opens_at'],closes_at=min(now+TTL,rule['closes_at']),
                min_duration_sec=rule['min_duration_sec'],rule_url=rule['rule_url'],
                original_reviews=allowed,approved_video_sha256=sorted(allowed),managed_by=MANAGED)
        else:
            candidate=None
        def verified_topic(*args,**kwargs):
            return {'top_details':{'topic_item':{'id':tid,'name':row['name']}}}
        rows=[c for c in campaigns if c.get('topic_id')==tid and c.get('topic_name')==row['name']]
        if candidate:
            approved=[sha for sha in candidate['approved_video_sha256']
                      if resolve_topic([candidate],sha,parts[sha]['duration_sec'],now,reader=verified_topic)]
            if approved:
                candidate['approved_video_sha256']=approved
                rows.append(candidate)
                campaigns.append(candidate)
        row['eligible']=sum(bool(resolve_topic(rows,sha,p['duration_sec'],now,reader=verified_topic))
                            for sha,p in parts.items())
        if option:
            row['eligible']+=sum(bool(auto_matches([option],catalog,sha,p,now)) and
                                 not resolve_topic(rows,sha,p['duration_sec'],now,reader=verified_topic)
                                 for sha,p in parts.items())
        report['eligible_pairs']+=row['eligible']
    catalog['auto_topics']=options
    catalog['campaigns']=campaigns
    return report


def verify_submission(archive,row,bvid):
    if (archive.get('bvid')!=bvid or archive.get('topic_id')!=row['topic_id']
            or archive.get('mission_id')!=row['mission_id'] or archive.get('tid')!=207
            or archive.get('copyright')!=1 or archive.get('state')!=0
            or archive.get('no_public')!=0 or archive.get('is_only_self')!=0
            or archive.get('source') or (archive.get('tag') or '').split(',')[0]!=row['name']
            or '素材来源：' in (archive.get('desc') or '')):
        return 'fields_differ'
    statement=archive.get('creation_statement')
    if statement and not (isinstance(statement,dict) and statement.get('id')==-1):
        return 'statement_present'
    return 'verified'


def reconcile_public(report, state, get, check, read_archive=None):
    """Only after discovery: reconcile recent posts, including unscheduled edits."""
    from platform_collections import OWNER_MID
    active={(r['mission_id'],r['name']):r for r in report['topics'] if r['status']=='active'}
    recent={p['bvid']:p['ts'] for v in state.get('published',{}).values() for p in v.get('parts',[])
            if p.get('status')=='published' and p.get('ts') and 0<=report['checked_at']-p['ts']<3*86400
            and re.fullmatch('BV[A-Za-z0-9]{10}',p.get('bvid') or '')}
    for b in sorted(recent,key=recent.get,reverse=True)[:16]:
        try:
            v=get('api.bilibili.com','/x/web-interface/view',bvid=b)
            if (v.get('owner',{}).get('mid')!=OWNER_MID or v.get('state')!=0
                    or v.get('bvid')!=b or not v.get('mission_id')):
                continue
            if read_archive and v.get('aid'):
                try:
                    archive=read_archive(v['aid'])
                    for row in active.values():
                        if row['mission_id']!=v['mission_id']:
                            continue
                        result=verify_submission(archive,row,b)
                        row.setdefault('submission_checks',[]).append(dict(bvid=b,result=result))
                except (KeyError,OSError,ValueError,TypeError,AttributeError):
                    report['errors']['submission_checks']='unavailable'
            for name in set(re.findall(r'#([^#\n]+)#',v.get('desc') or '')):
                row=active.get((v['mission_id'],name))
                if row is None or any(p['bvid']==b for p in row['post_checks']):
                    continue
                try:
                    status=check(b,row)
                except (KeyError,OSError,TypeError,ValueError):
                    status='binding_only'
                    report['errors']['topic_feed']='unavailable'
                row['post_checks'].append(dict(bvid=b,status=status))
        except (KeyError,OSError,TypeError,ValueError):
            report['errors']['post_checks']='unavailable'


if __name__=='__main__':
    report=json.loads(Path('/tmp/discovery.json').read_bytes())
    if not report['feeds'] or not any(k not in report['errors'] for k in ('search:财经','search:商业')):
        raise SystemExit('Industry search unavailable. Keep previous snapshot.')
    catalog=json.loads(CATALOG.read_bytes())
    previous=json.loads(REPORT.read_bytes()) if REPORT.exists() else {}
    match(report,inventory(),catalog,previous)
    from activity_topics import public_data,check_topic
    state=json.loads((ROOT/'.automation/fc_state.json').read_bytes())
    # Public API calls can be limited on shared workers. Reuse the verified
    # session for read-only Bilibili requests, without changing the seed set.
    from platform_collections import Client,CollectionError
    client=Client(os.environ['BILIBILI_COOKIES'])
    client.identity()
    def read(host,path,**params):
        if host!='api.bilibili.com' or path not in ('/x/web-interface/view','/x/polymer/web-dynamic/v1/feed/topic'):
            raise ValueError('Unexpected read')
        try:
            time.sleep(.35)
            return client.call(path,public=True,params=params)
        except CollectionError:
            return public_data(host,path,**params)
    def lookup(b,row):
        return check_topic(b,row,reader=read)
    def read_archive(aid):
        try:
            return client.call('/x/vupre/web/archive/view',params=dict(aid=aid))['archive']
        except CollectionError as exc:
            raise ValueError('creator read failed') from exc
    reconcile_public(report,state,read,lookup,read_archive)
    REPORT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    if catalog!=json.loads(CATALOG.read_bytes()):
        CATALOG.write_text(json.dumps(catalog,ensure_ascii=False,indent=2)+'\n')
    active=[r for r in report['topics'] if r['status']=='active']
    with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as f:
        print('## 财经活动核对',file=f)
        print(f"有效话题 {len(active)} 个，合规配对 {report['eligible_pairs']} 组，接口异常 {len(report['errors'])} 项。",file=f)
        for r in active:
            label=re.sub(r'[^一-龥a-zA-Z0-9 ]','',r['name'])
            print(f"- [{label}](https://www.bilibili.com/v/topic/detail/?topic_id={r['topic_id']}) · 可挂 {r['eligible']} 条",file=f)
    if report['eligible_pairs']:
        print('::notice::发现符合活动条件的已核验自制稿，按原时段发布。')
