"""Own-account, free Bilibili collections; no copyright or publication changes.

Endpoints/payloads verified against the current official creator application.
Never bypass a permission/CAPTCHA error, retry a mutation, delete episodes,
move a video out of an existing collection, or touch an unmanaged collection.
"""
import argparse
import hashlib
import json
import os
import re
from pathlib import Path
import time
from datetime import datetime, timezone, timedelta
from audience_copy import collection_copy
from collection_registry import Store, RegistryError, validate as validate_registry

OWNER_MID=275211725
CREATOR='https://member.bilibili.com'
PUBLIC='https://api.bilibili.com'
MARKER='自动整理标识：ly-series:'
# Earlier receipts belong to the existing same-source workflow.
THEME_START = '2026-10-15'
THEME_SOURCE = 'editorial-theme:'
THEMES = (
    ('field-story', '现场故事', '收录林园的现场问答和完整讲述。', None),
    ('consumer-health', '白酒、消费与医药', '林园谈白酒、消费需求和医药行业。',
     re.compile(r'茅台|五粮液|白酒|消费|嘴巴经济|医药|制药|牙科|眼科|片仔癀|同仁堂|牛磺酸')),
    ('valuation-market', '市场、估值与可转债', '林园谈市场周期、估值和可转债。',
     re.compile(r'可转债|估值|市盈率|\bPE\b|港股|牛市|熊市|牛熊|低估|泡沫|核心资产', re.I)),
    ('business', '企业与商业模式', '林园谈好生意、行业龙头和企业竞争优势。',
     re.compile(r'商业模式|好生意|好公司|行业龙头|垄断|寡头|竞争优势|财务数据|盈利能力|供求|供需')),
    ('investing', '投资方法与风控', '林园谈选股、持有、仓位和风险管理。',
     re.compile(r'杠杆|选股|仓位|风控|承受力|风险|复利|持有|投资原则|投资方法|能力圈|归零|超额收益')),
)


def theme_for(part):
    if part.get('editorial_profile') == 'field-story-v1':
        return 'field-story'
    title = str(part.get('title') or '')
    return next((key for key, _, _, pattern in THEMES if pattern and pattern.search(title)), None)


def published_day(part):
    stamp = part.get('ts')
    if isinstance(stamp, bool) or not isinstance(stamp, (float, int)) or stamp <= 0:
        return None
    try: return datetime.fromtimestamp(stamp, timezone(timedelta(hours=8))).date().isoformat()
    except (ValueError, OSError, OverflowError): return None


class CollectionError(Exception):
    """Only a safe error tag; never include response text, cookies or URLs."""


class Client:
    def __init__(self, cookie_json, session=None):
        import requests
        self.session=session or requests.Session()
        try:
            rows=json.loads(cookie_json.lstrip('\ufeff'))['cookie_info']['cookies']
            cookies={r['name']:r['value'] for r in rows}
            self.csrf=cookies['bili_jct']
            if not cookies.get('SESSDATA') or not self.csrf:
                raise ValueError()
        except (KeyError,TypeError,ValueError):
            raise CollectionError('cookies_missing_or_invalid') from None
        for name,value in cookies.items():
            self.session.cookies.set(name,value,domain='.bilibili.com')
        self.session.headers.update({'Referer':CREATOR+'/',
            'Origin':CREATOR,'User-Agent':'Mozilla/5.0'})

    def call(self, path, *, public=False, payload=None, params=None, form=False):
        # Fixed hosts, no redirect credential propagation or blind POST retries.
        query=dict(params or {})
        body = {'json': payload}
        if form:
            body = {'data': dict(payload, csrf=self.csrf)}
        elif payload is not None:
            query['csrf'] = self.csrf
        try:
            r=self.session.request('POST' if payload is not None else 'GET',
                (PUBLIC if public else CREATOR)+path,params=query,
                timeout=25,allow_redirects=False,**body)
            if r.status_code!=200:raise CollectionError('http_'+str(r.status_code))
            value=r.json()
        except CollectionError:raise
        except Exception:raise CollectionError('transport_or_decode_error') from None
        if value.get('code')!=0:
            raise CollectionError('api_'+str(value.get('code')))
        return value.get('data')

    def identity(self):
        nav=self.call('/x/web-interface/nav',public=True)
        if not nav.get('isLogin') or nav.get('mid')!=OWNER_MID:
            raise CollectionError('login_or_owner_mismatch')
        white=self.call('/x/vupre/web/archive/white')
        return {'owner_mid':OWNER_MID,'logged_in':True,'season_enabled':bool(white.get('season'))}

    def seasons(self):
        rows=[]
        for page in range(1,21):
            d=self.call('/x2/creative/web/seasons',params=dict(pn=page,ps=30,
                order='mtime',sort='desc',draft=1,source=0))
            batch=d.get('seasons') or []
            rows.extend(batch)
            total=(d.get('page') or {}).get('total')
            if len(batch)<30 or (total is not None and len(rows)>=int(total)):
                return rows
        raise CollectionError('season_pagination_incomplete')

    def video(self,bvid):
        d=self.call('/x/web-interface/view',public=True,params={'bvid':bvid})
        if (d.get('owner') or {}).get('mid')!=OWNER_MID:
            raise CollectionError('video_owner_mismatch')
        pages=d.get('pages') or []
        if len(pages)!=1 or not pages[0].get('cid'):
            raise CollectionError('video_not_single_page')
        if (d.get('ugc_season') or {}).get('id'):
            d['_existing_season']=d['ugc_season']['id']
        return d

    def episodes(self,section):
        d=self.call('/x2/creative/web/season/section',params={'id':section})
        # Official creator getSection normalizes missing/null episodes to [].
        # A newly created empty section uses exactly this response shape.
        rows=d.get('episodes')
        if rows is None:rows=[]
        if not isinstance(rows,list):raise CollectionError('unrecognized_episode_response')
        return rows


def plans(state, registry=None):
    """Group public receipts by topic, keeping known collection membership stable."""
    result = []
    bindings = (registry or {}).get('collections', {})
    assigned = {bvid: binding['source_url'] for binding in bindings.values()
                if binding.get('season_id') or str(binding.get('source_url')).startswith(THEME_SOURCE)
                for bvid in binding.get('bvids', [])}
    themed = {}
    receipts = sorted((state.get('published') or {}).items())
    for slug, receipt in receipts:
        source = receipt.get('source_url')
        if not source:
            continue
        legacy = []
        for part in receipt.get('parts') or []:
            bvid = part.get('bvid')
            if not bvid or part.get('status', 'published') != 'published':
                continue
            day = published_day(part)
            if not day or day < THEME_START:
                legacy.append(part)
                continue
            assigned_source = assigned.get(bvid)
            if assigned_source and not assigned_source.startswith(THEME_SOURCE):
                continue
            topic = assigned_source.removeprefix(THEME_SOURCE) if assigned_source else theme_for(part)
            if topic:
                themed.setdefault(topic, {})[bvid] = part['ts']
        if not 2 <= len(legacy) <= 50:
            continue
        if len({p['bvid'] for p in legacy}) != len(legacy):
            continue
        if not all(isinstance(p.get('part_index'), int) and p['part_index'] >= 0 for p in legacy):
            continue
        if len({p['part_index'] for p in legacy}) != len(legacy):
            continue
        legacy.sort(key=lambda p: (p['part_index'], p.get('ts', 0)))
        key = hashlib.sha256((slug + '\n' + source).encode()).hexdigest()[:20]
        title, description = collection_copy(legacy[0].get('title'),
            episode_titles=[str(p.get('title') or '') for p in legacy])
        result.append(dict(key=key, slug=slug, source_url=source, title=title,
                           description=description, bvids=[p['bvid'] for p in legacy]))

    theme_plans = []
    for topic, title, description, _ in THEMES:
        parts = themed.get(topic, {})
        if len(parts) < 2:
            continue
        source = THEME_SOURCE + topic
        key = hashlib.sha256(source.encode()).hexdigest()[:20]
        theme_plans.append(dict(key=key, slug='theme-' + topic, source_url=source,
                                title='林园｜' + title, description=description,
                                bvids=sorted(parts, key=lambda bvid: (parts[bvid], bvid))))
    return theme_plans + result


def managed(seasons,key):
    marker=MARKER+key
    hits=[r for r in seasons if marker in str((r.get('season') or {}).get('desc') or '')]
    if len(hits)>1:raise CollectionError('ambiguous_managed_collection')
    return hits[0] if hits else None


def section_id(row):
    sections=(row.get('sections') or {}).get('sections') or []
    if len(sections)!=1 or not sections[0].get('id'):
        raise CollectionError('ambiguous_collection_section')
    return sections[0]['id']


def sync(client,state,*,apply=False,max_new=1,registry=None,persist_registry=None):
    identity=client.identity()
    result=dict(version=1,checked_at=int(time.time()),apply=apply,identity=identity,
        created=0,added=0,verified_collections=[],errors=[],plans=[])
    if not identity['season_enabled']:
        result['errors'].append({'error':'account_season_permission_disabled'})
        return result
    if apply:
        if not callable(persist_registry):
            raise CollectionError('durable_registry_required')
        try:validate_registry(registry)
        except RegistryError as exc:raise CollectionError(str(exc)) from None
    def persist():
        try:persist_registry(registry)
        except Exception:raise CollectionError('registry_persistence_failed') from None
    seasons=client.seasons()
    for plan in plans(state, registry):
        detail=dict(key=plan['key'],slug=plan['slug'],title=plan['title'],episode_count=len(plan['bvids']))
        result['plans'].append(detail)
        if not apply:continue
        try:
            binding = registry['collections'].get(plan['key'])
            if binding:
                if (binding.get('slug') != plan['slug']
                        or binding.get('source_url') != plan['source_url']
                        or not set(binding.get('bvids', [])).issubset(plan['bvids'])):
                    raise CollectionError('registry_source_binding_mismatch')
                season_id = binding.get('season_id')
                if not season_id:
                    raise CollectionError('prior_creation_outcome_unknown')
                hits = [row for row in seasons if (row.get('season') or {}).get('id') == season_id]
                if len(hits) != 1:raise CollectionError('registered_collection_not_visible')
                collection = hits[0]
            else:
                # Migrate old positively marked collections to the ledger,
                # but never touch manually managed collections by title match.
                collection=managed(seasons,plan['key'])
                if collection:
                    binding=dict(slug=plan['slug'],source_url=plan['source_url'],
                        bvids=plan['bvids'],season_id=collection['season']['id'],status='legacy_bound')
                    registry['collections'][plan['key']]=binding
                    persist()
            if collection is None and result['created']>=max_new:
                detail['status']='new_collection_budget_deferred';continue
            season_id=(collection.get('season') or {}).get('id') if collection else None
            candidates = [(bvid, client.video(bvid)) for bvid in plan['bvids']]
            elsewhere = {bvid for bvid, video in candidates
                         if video.get('_existing_season') not in (None, season_id)}
            if elsewhere and (not plan['source_url'].startswith(THEME_SOURCE)
                              or elsewhere.intersection((binding or {}).get('bvids', []))):
                detail['status']='video_already_in_other_collection';continue
            bvids = [bvid for bvid, _ in candidates if bvid not in elsewhere]
            videos = [video for bvid, video in candidates if bvid not in elsewhere]
            if elsewhere:
                detail['already_in_other_collection'] = len(elsewhere)
            if len(videos) < 2:
                detail['status'] = 'insufficient_eligible_episodes'
                continue
            # Verify eligibility before creating a collection, avoiding empty debris.
            for v in videos:
                if season_id and v.get('_existing_season')==season_id:continue
                client.call('/x2/creative/web/season/section/episode/verify',
                    params={'aid':v['aid'],'from':0})
            if collection is None:
                cover=videos[0].get('pic','')
                if cover.startswith('http://'):cover='https://'+cover[7:]
                from urllib.parse import urlsplit
                host=urlsplit(cover).hostname or ''
                if not host.endswith('.hdslb.com') or not cover.startswith('https://'):
                    raise CollectionError('invalid_platform_cover')
                binding=dict(slug=plan['slug'],source_url=plan['source_url'],
                    bvids=bvids,status='create_requested',requested_at=int(time.time()))
                registry['collections'][plan['key']]=binding
                persist()  # Fail closed before the non-idempotent platform call.
                created=client.call('/x2/creative/web/season/add',payload={
                    'cover':cover,'title':plan['title'],'desc':plan['description'],'captcha_token':''})
                if not isinstance(created,int) or isinstance(created,bool) or created<=0:
                    raise CollectionError('unrecognized_create_response')
                result['created']+=1
                binding.update(season_id=created,status='created')
                persist()
                seasons=client.seasons()
                hits=[row for row in seasons if (row.get('season') or {}).get('id')==created]
                if len(hits)!=1:
                    raise CollectionError('created_collection_not_visible')
                collection=hits[0]
                season_id=created
            section=section_id(collection)
            existing=client.episodes(section)
            expected={v['aid'] for v in videos}
            if any(e.get('aid') not in expected for e in existing):
                raise CollectionError('unmanaged_episode_present')
            current={e['aid'] for e in existing}
            missing=[v for v in videos if v['aid'] not in current]
            if missing:
                client.call('/x2/creative/web/season/section/episodes/add',payload={
                    'sectionId':section,'csrf':client.csrf,'episodes':[
                        dict(aid=v['aid'],cid=v['pages'][0]['cid'],title=v['title'],charging_pay=0)
                        for v in missing]})
                result['added']+=len(missing)
            episodes=client.episodes(section)
            if len(episodes)!=len(videos) or {e.get('aid') for e in episodes}!=expected:
                raise CollectionError('episode_readback_mismatch')
            by_aid={e['aid']:e for e in episodes}
            desired=[by_aid[v['aid']] for v in videos]
            if [e['aid'] for e in episodes]!=[e['aid'] for e in desired]:
                client.call('/x2/creative/web/season/section/edit',payload={
                    'section':dict(id=section,type=1,seasonId=season_id,title='正片'),
                    'sorts':[dict(id=e['id'],sort=n) for n,e in enumerate(desired,1)],
                    'captcha_token':''})
                episodes=client.episodes(section)
                if [e.get('aid') for e in episodes]!=[v['aid'] for v in videos]:
                    raise CollectionError('sort_readback_mismatch')
            detail.update(status='verified',season_id=season_id)
            binding.update(status='verified',bvids=bvids)
            persist()
            result['verified_collections'].append(dict(season_id=season_id,key=plan['key'],
                bvids=bvids,episode_count=len(episodes)))
        except CollectionError as exc:
            detail['status']='blocked';result['errors'].append({'key':plan['key'],'error':str(exc)})
            # Stop all mutations on auth/permission/captcha/unknown outcomes.
            break
    return result


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--apply',action='store_true')
    ap.add_argument('--max-new', type=int, choices=range(1, len(THEMES) + 1), default=1)
    base=Path(__file__).resolve().parent
    ap.add_argument('--state',type=Path,default=base/'.automation/fc_state.json')
    ap.add_argument('--output',type=Path,default=base/'.automation/collection_sync_report.json')
    ap.add_argument('--registry',type=Path,default=base/'.automation/managed_collections.json')
    args=ap.parse_args()
    try:
        store=Store(args.registry)
        result=sync(Client(os.environ.get('BILIBILI_COOKIES','')),
                    json.loads(args.state.read_text()),apply=args.apply,max_new=args.max_new,
                    registry=store.load(),persist_registry=store.save)
    except (CollectionError,RegistryError) as exc:
        result=dict(checked_at=int(time.time()),apply=args.apply,errors=[{'error':str(exc)}])
    args.output.parent.mkdir(parents=True,exist_ok=True)
    from batch_delivery import write_json
    write_json(args.output,result)
    print(json.dumps(result,ensure_ascii=False))
    if result.get('errors'):raise SystemExit(1)


if __name__=='__main__':main()
