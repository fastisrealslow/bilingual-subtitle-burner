"""Public metadata discovery for a person profile. No media download/dispatch.
Search-index exports and public publisher directories are separate providers.
An index lead never counts as a video, a speaker match, or permission.
"""
from __future__ import annotations
import argparse, json, random, re, sys, time
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen, HTTPRedirectHandler, build_opener
from urllib.robotparser import RobotFileParser
from urllib.error import HTTPError

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from person_profiles.engine import load_profile
HERE=Path(__file__).resolve().parent
UA='PersonSourceResearch/1.0 (public metadata only)'
MAX_BYTES=4*1024*1024
RESTRICTED={401,403,412,429,451}
BLOCKED=set()
ROBOTS={}
ROUTES={
'yicai_video':('yicai.com',),'weibo_video':('weibo.com','weibo.cn'),
'p5w_video':('p5w.net',),'public_roadshow_catalog':('caltech.edu','usc.edu','umich.edu'),
'ifeng_video':('ifeng.com',),'competitor_reference':('bilibili.com','douyin.com','haokan.baidu.com'),
'bilibili_series':('bilibili.com',),'bilibili_search':('bilibili.com',),
'bilibili_collection':('bilibili.com',),'reference_origin_search':('buffett.cnbc.com','lifestories.org','youtube.com','acquired.fm','stripe.press'),
'xueqiu_search':('xueqiu.com',),'weibo_search':('weibo.com','weibo.cn'),
'tencent_live':('qq.com',),'douyin_video':('douyin.com',),'haokan_video':('haokan.baidu.com',),
'shareholder_meeting':('buffett.cnbc.com','dailyjournal.com','youtube.com'),
'netease_video':('163.com',),'publisher_catalog':('sina.com.cn','stcn.com','cctv.com','21jingji.com','nbd.com.cn','thepaper.cn'),
'official_interview_archive':('lifestories.org','buffett.cnbc.com'),
'overseas_video_search':('youtube.com','acquired.fm','stripe.press'),
}
# These sources are index-only; a blocked source is never probed using another path.
DIRECT={'lifestories.org','buffett.cnbc.com'}
TRACKING={'source','utm_source','utm_medium','utm_campaign','utm_content','utm_term','spm_id_from','from','share_source','mibextid','pd','tab'}
NOISE=re.compile(r'解读|领读|书摘|盘点|语录|模仿|AI配音|AI生成|AI芒格|悼念|去世|忆芒格|回忆与芒格|衣钵传人|summary|tribute|motivational',re.I)
VIDEO_PATH=re.compile(r'/video/|/stories/|/interviews/|/v/video/|/watch$|/v$|/video-detail/|/video/|/live/detail/',re.I)

def domain(url):
    return (urlsplit(url).hostname or '').lower()

def host_is(host, suffix):
    return host==suffix or host.endswith('.'+suffix)

def canonical(url):
    try:
        p=urlsplit(url)
        if p.scheme!='https' or not p.hostname or p.username or p.password or p.port not in (None,443): return ''
    except ValueError: return ''
    path=p.path.rstrip('/') or '/'
    query=urlencode(sorted((k,v) for k,v in parse_qsl(p.query,keep_blank_values=True) if k.lower() not in TRACKING))
    return urlunsplit(('https',p.hostname.lower(),path,query,''))

def relevant(title, profile):
    return (any(a.casefold() in title.casefold() for a in profile.aliases)
            or (profile.id=='munger' and ('芒格' in title or re.search(r'\bmunger\b',title,re.I))))

def routes_for(url,title):
    h=domain(url)
    routes=[r for r,hosts in ROUTES.items() if any(host_is(h,s) for s in hosts)]
    # Series and collection require explicit cues; they are not called verified collections.
    if not re.search(r'合集|全集|系列|\d+[-–]\d+年|视频选集|collection',title,re.I):
        routes=[r for r in routes if r not in ('bilibili_series','bilibili_collection')]
    return routes

class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True); self.links=[]; self.ld=[]; self.inside=False; self.buf=[]; self.meta={}
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='a' and a.get('href'): self.links.append(a['href'])
        if tag=='meta': self.meta[a.get('property',a.get('name',''))]=a.get('content','')
        if tag=='script' and a.get('type')=='application/ld+json': self.inside=True; self.buf=[]
    def handle_endtag(self,tag):
        if tag=='script' and self.inside:
            self.inside=False
            try:self.ld.append(json.loads(''.join(self.buf)))
            except (ValueError,TypeError):pass
    def handle_data(self,data):
        if self.inside:self.buf.append(data)

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None
OPENER=build_opener(NoRedirect())

def request_html(url,robots=True,redirects=0):
    h=domain(url)
    if h not in DIRECT or h in BLOCKED: raise ValueError('direct provider not permitted or blocked')
    if robots:
        if h not in ROBOTS:
            try:
                body=request_html('https://'+h+'/robots.txt',robots=False)
                rp=RobotFileParser();rp.parse(body.splitlines());ROBOTS[h]=rp
            except HTTPError as e:
                if e.code==404:
                    rp=RobotFileParser();rp.parse([]);ROBOTS[h]=rp
                else:raise
        if not ROBOTS[h].can_fetch(UA,url):
            BLOCKED.add(h);raise ValueError('robots restriction')
    try:
        with OPENER.open(Request(url,headers={'User-Agent':UA,'Accept':'text/html,text/plain,application/json'}),timeout=15) as r:
            content=r.headers.get_content_type()
            if content not in ('text/html','text/plain','application/xhtml+xml','application/json'):raise ValueError('not a metadata page')
            blob=r.read(MAX_BYTES+1)
            if len(blob)>MAX_BYTES:raise ValueError('page too large')
            result=blob.decode('utf-8',errors='replace')
            if re.search('<title>[^<]*(captcha|access denied|security check|验证码)',result,re.I):
                BLOCKED.add(h);raise ValueError('provider challenge')
            return result
    except HTTPError as e:
        if e.code in RESTRICTED:
            BLOCKED.add(h)
            raise
        if e.code in (301,302,303,307,308) and redirects<3:
            target=urljoin(url,e.headers.get('Location',''))
            if canonical(target) and domain(target)==h and target!=url:
                return request_html(target,robots=robots,redirects=redirects+1)
        raise

def duration(value):
    m=re.fullmatch(r'PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?',str(value))
    return sum(int(v or 0)*a for v,a in zip(m.groups(),[3600,60,1])) if m else None

def parse_page(body):
    p=Page();p.feed(body);return p

def video_metadata(page,profile):
    # Only top-level schema VideoObject, not nested related clips or ad metadata.
    for obj in page.ld:
        for v in obj if isinstance(obj,list) else [obj]:
            if not isinstance(v,dict) or v.get('@type')!='VideoObject':continue
            title=v.get('name','');sec=duration(v.get('duration'))
            if isinstance(title,str) and relevant(title,profile) and sec and sec>=20:
                return {'title':title,'duration_sec':sec,'evidence':'publisher_schema_videoobject','upload_date':v.get('uploadDate'),'speaker_status':'publisher_attribution_only','original_recording_group':(v.get('isPartOf') or {}).get('url') if isinstance(v.get('isPartOf'),dict) else None}
    return None

def search_plan(profile):
    zh=next((a for a in profile.aliases if re.search(r'[\u4e00-\u9fff]',a)),profile.display_name)
    en=next((a for a in profile.aliases if a.isascii()),profile.display_name)
    return {r:[f'{en if h in ("youtube.com","lifestories.org","buffett.cnbc.com","caltech.edu","usc.edu","umich.edu","dailyjournal.com","stripe.press","acquired.fm") else zh} {"interview speech annual meeting video" if h in ("youtube.com","lifestories.org","buffett.cnbc.com","caltech.edu","usc.edu","umich.edu","dailyjournal.com","stripe.press","acquired.fm") else "访谈 演讲 股东大会 视频"} site:{h}' for h in hosts] for r,hosts in ROUTES.items()}

def index_rows(snapshot,profile):
    rows={}; audits=[]
    for g in snapshot.get('groups',[]):
        audits.append({'query':g['query'],'count':len(g['rows']),'status':'partly_restricted' if g.get('blocked') else ('results' if g['rows'] else 'zero_index_hits')})
        for item in g['rows']:
            url=canonical(item['url']);title=item['title'].strip()
            if not url or not relevant(title,profile):continue
            r=routes_for(url,title)
            if not r:continue
            row=rows.setdefault(url,{'url':url,'title':title,'routes':r,'index_queries':[],'speaker_status':'unknown','rights_status':'unknown','media_verified':False,'dispatch_allowed':False})
            row['index_queries'].append(g['query'])
            if NOISE.search(title):row['status']='reference_or_commentary'
            elif host_is(domain(url),'xueqiu.com') or host_is(domain(url),'p5w.net') or not VIDEO_PATH.search(urlsplit(url).path):row['status']='reference_only'
            else:row['status']='indexed_video_lead'
    return rows,audits

def cnbc_catalog(body,profile):
    # The Next.js page exposes a catalogue with title, canonical page URL,
    # and duration. Read only that metadata, not the media encodings.
    raw=body.replace('\\"','"')
    pattern=r'"title":"([^"\n]{1,240})","headline":"[^"\n]{1,240}","url":"(https://buffett\.cnbc\.com/video/[^"\s]+)"'
    for m in re.finditer(pattern,raw):
        title,url=m.groups()
        d=re.search(r'"duration":(\d+)',raw[m.end():m.end()+1800])
        # Refuse an ambiguous match that crossed into a different item.
        if not relevant(title,profile) or not d or re.search(r'"title":',raw[m.end():m.end()+d.start()]):continue
        sec=int(d.group(1))
        if sec<20:continue
        yield {'url':canonical(url),'title':title,'duration_sec':sec,'evidence':'publisher_interview_catalog_exact_item','speaker_status':'publisher_attribution_only','original_recording_group':canonical(url)}

def discover_archive(profile,rows):
    # public first-party directories, not media streams: profile aliases determine the page.
    if profile.id!='munger':return [],[]
    base='https://lifestories.org/index/people/charlie-munger'
    archive=[];fail=[];urls=set();visited=set()
    for i in range(1,5):
        url=base if i==1 else base+'?page_stories='+str(i)
        try:
            p=parse_page(request_html(url));visited.add(url)
            found={canonical(urljoin(base,a)) for a in p.links if a.startswith('/stories/')}
            found={a for a in found if a and domain(a)=='lifestories.org'}
            new=found-urls
            urls.update(found)
            if not new:break
        except Exception as e:
            fail.append({'url':url,'error':str(e)[:120]});break
    for u in sorted(urls)[:24]:
        try:
            p=parse_page(request_html(u));m=video_metadata(p,profile)
            if not m:continue
            r=rows.setdefault(u,{'url':u,'routes':routes_for(u,m['title']),'index_queries':[]})
            r.update(m,status='publisher_metadata_confirmed',rights_status='not_authorized_for_download_edit_or_commercial_reuse',rights_evidence='https://lifestories.org/terms-of-use',media_verified=False,dispatch_allowed=False)
            archive.append(u)
        except Exception as e:
            fail.append({'url':u,'error':str(e)[:120]})
            if domain(u) in BLOCKED:break
    try:
        for m in cnbc_catalog(request_html('https://buffett.cnbc.com/cnbc-interviews/'),profile):
            u=m.pop('url')
            r=rows.setdefault(u,{'url':u,'routes':routes_for(u,m['title']),'index_queries':[]})
            r.update(m,status='publisher_metadata_confirmed',rights_status='licensing_needed',rights_evidence='https://versantmediahub.com/clip-licensing',media_verified=False,dispatch_allowed=False)
            archive.append(u)
    except Exception as e:
        fail.append({'url':'https://buffett.cnbc.com/cnbc-interviews/','error':str(e)[:120]})
    return archive,fail

def sample(rows,seed):
    pool=sorted((r for r in rows.values() if r.get('status')=='publisher_metadata_confirmed' and 20<=r.get('duration_sec',0)<=300),key=lambda r:r['url'])
    return random.Random(seed).sample(pool,min(4,len(pool))),len(pool)

def run(profile,snapshot,seed,live):
    rows,queries=index_rows(snapshot,profile)
    archive,errors=discover_archive(profile,rows) if live else ([],[])
    chosen,n=sample(rows,seed)
    for r in rows.values():
        assert not r.get('dispatch_allowed') and not r.get('media_verified')
    tally={k:sum(k in r['routes'] for r in rows.values()) for k in ROUTES}
    return {'profile':profile.id,'captured_at':snapshot.get('captured_at'),'live_directory_probe':live,'seed':seed,
            'search_plan':search_plan(profile),'query_results':queries,'route_counts':tally,'unique_links':len(rows),'status_counts':dict(Counter(r['status'] for r in rows.values())),
            'publisher_metadata_count':len(archive),'short_preview_pool':n,'eligible_for_production':0,'random_four_preview_links':chosen,'first_party_confirmed':archive,'errors':errors,
            'blocked_providers':['weibo.com (index robots restriction)']+sorted(BLOCKED),'rows':sorted(rows.values(),key=lambda r:r['url'])}

def main():
    p=argparse.ArgumentParser();p.add_argument('--profile',default='munger');p.add_argument('--index',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--seed',type=int,default=20270102);p.add_argument('--live',action='store_true')
    a=p.parse_args();snapshot=json.loads(a.index.read_text());report=run(load_profile(a.profile),snapshot,a.seed,a.live)
    a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps(report,ensure_ascii=False,indent=2));print(json.dumps({k:v for k,v in report.items() if k not in ('rows','first_party_confirmed')},ensure_ascii=False,indent=2))
if __name__=='__main__':main()
