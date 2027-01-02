"""Isolated public-index leads. Never promote a search result to a verified seed."""
from collections import Counter
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

from batch_delivery import write_json
from source_profile import require_review_workspace

INDEX_FILE = 'public_index_leads.json'


def identity(url):
    if not isinstance(url, str) or len(url) > 2048:
        return None
    try:
        page = urlsplit(url)
        if page.scheme != 'https' or page.username or page.password or page.port is not None:
            return None
    except ValueError:
        return None
    host, path = page.hostname, page.path
    if host == 'www.bilibili.com':
        m = re.fullmatch(r'/video/(BV[A-Za-z0-9]{10})/?', path)
        if m:
            return 'bilibili', m[1], 'https://www.bilibili.com/video/'+m[1]+'/'
    if host == 'www.youtube.com' and path == '/watch':
        values = parse_qs(page.query).get('v', [])
        if len(values) == 1 and re.fullmatch(r'[A-Za-z0-9_-]{11}', values[0]):
            return 'youtube', values[0], 'https://www.youtube.com/watch?v='+values[0]
    if host == 'haokan.baidu.com' and path == '/v':
        values = parse_qs(page.query).get('vid', [])
        if len(values) == 1 and re.fullmatch(r'[0-9]{10,25}', values[0]):
            return 'haokan', values[0], 'https://haokan.baidu.com/v?vid='+values[0]
    if host == 'buffett.cnbc.com' and re.fullmatch(r'/video/[0-9]{4}/[0-9]{2}/[0-9]{2}/[a-z0-9-]+[.]html', path):
        return 'cnbc_archive', path, 'https://buffett.cnbc.com'+path
    for domain, source, pattern in (
        ('www.douyin.com', 'douyin', r'/video/([0-9]{10,25})/?'),
        ('www.ixigua.com', 'ixigua', r'/([0-9]{10,25})/?'),
        ('v.qq.com', 'tencent', r'/x/page/([a-zA-Z0-9]{8,25})[.]html'),
        ('www.163.com', 'netease', r'/v/video/([a-zA-Z0-9]{5,20})[.]html'),
    ):
        if host == domain and (m := re.fullmatch(pattern, path)):
            return source, m[1], 'https://'+host+path.rstrip('/')
    return None


def load_leads(base, profile):
    base = require_review_workspace(base, profile)
    path = base / INDEX_FILE
    if not path.exists():
        return {}
    payload = json.loads(path.read_text())
    if payload.get('profile') != profile.id or payload.get('schema') != 1:
        raise ValueError('index profile mismatch')
    return {(r['source'], r['parent_id']): r for r in payload['leads']}


def import_index(base, profile, records):
    base = require_review_workspace(base, profile)
    if not isinstance(records, list) or len(records) > 50000:
        raise ValueError('invalid or oversized index batch')
    leads = load_leads(base, profile)
    before = len(leads)
    rejected = 0
    for raw in records:
        if not isinstance(raw, dict):
            rejected += 1
            continue
        title = raw.get('title')
        key = identity(raw.get('url'))
        if (not key or not isinstance(title, str) or len(title) > 300
                or not profile.title_allowed(title)):
            rejected += 1
            continue
        source, parent_id, canonical = key
        if (source, parent_id) in leads:
            continue
        leads[(source, parent_id)] = {
            'source':source, 'parent_id':parent_id, 'url':canonical, 'title':title,
            'speaker_title_hint':profile.speaker_title_hint(title),
            'index_only':True, 'metadata_verified':False, 'media_verified':False,
            'rights_status':'not_determined', 'direct_dispatch':False,
            'acquisition_status':'not_attempted', 'source_role':'reference_only',
        }
    write_json(base/INDEX_FILE, {'schema':1,'profile':profile.id,
               'counting_policy':'index_leads_not_verified_seeds_or_stock',
               'leads':list(leads.values())})
    return {'index_leads_before':before, 'index_leads_added':len(leads)-before,
            'index_leads_rejected':rejected, **index_summary(base,profile)}


def index_summary(base, profile):
    leads=load_leads(base,profile)
    return {'index_leads_total':len(leads),'index_leads_by_provider':dict(Counter(s for s,_ in leads)),
            'index_leads_are_verified_seeds':False, 'index_leads_are_media_stock':False}


def stage_bilibili(base, profile):
    """Queue references for the existing exact checker, without requesting it.

    Preserve existing pending evidence and provider cooldowns. Staging is not
    authority to initiate a provider lookup or override a restriction.
    """
    base = require_review_workspace(base,profile)
    from seed_growth import pending_leads, save_pending_leads, discovery_exclusion
    path = base/'.automation/seed_growth_leads.json'
    pending = pending_leads(path,profile=profile)
    known = {r['bvid'] for r in json.loads((base/'bilibili_seeds.json').read_text())['seeds']}
    before=len(pending)
    for (source,parent_id), row in load_leads(base,profile).items():
        if source != 'bilibili' or parent_id in known or parent_id in pending:
            continue
        # No automatic admission or retry; provider rights are checked afresh.
        lead={'bvid':parent_id,'catalog_title':row['title'],'catalog_duration':None,
              'discovery':'indexed_public_video'}
        if not discovery_exclusion(lead,profile=profile):
            pending[parent_id]=lead
    save_pending_leads(path,pending)
    return {'bilibili_pending_added':len(pending)-before,'bilibili_pending_total':len(pending),
            'provider_requests':0,'production_dispatch':False}
